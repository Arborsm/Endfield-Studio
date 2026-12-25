#include "switcher_core.h"
#include "seh_compat.h"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <cwchar>
#include <fstream>
#include <set>
#include <string_view>
#include <system_error>

namespace SwitcherCore {

std::wstring& ToggleKeyName() {
  static NoDestructor<std::wstring> name(L"END");
  return *name;
}

bool SafeInvokeReload(bool (*fn)()) {
  EFF_SWITCHER_TRY {
    return fn();
  } EFF_SWITCHER_EXCEPT {
    return false;
  }
}

void Manager::Init(const fs::path& dir) {
  std::lock_guard<std::mutex> lk(mtx);
  pluginDir = dir;
  modsDir = pluginDir / L"mods";
  libraryDir = pluginDir / L"mod_library";
  stateFile = pluginDir / L"eff_mod_switcher_state.ini";
  logFile = pluginDir / L"eff_mod_switcher_log.txt";
  std::error_code ec;
  fs::create_directories(modsDir, ec);
  fs::create_directories(libraryDir, ec);
  LoadStateLocked();
  EffHotkeyBridge::SetBlockModHotkeys(blockModHotkeys);
  ScanLocked();
  // Enforce one-active-per-character at startup. No hot reload here:
  // EFF's initial scan may not have happened yet and picks the rename up naturally.
  if (EnforceMutexLocked(false)) {
    ScanLocked();
  }
}

void Manager::ToggleBlockModHotkeys() {
  std::lock_guard<std::mutex> lk(mtx);
  blockModHotkeys = !blockModHotkeys;
  EffHotkeyBridge::SetBlockModHotkeys(blockModHotkeys);
  SaveStateLocked();
  lastStatus = blockModHotkeys ? SwitcherI18n::tr("core.hotkeys.blocked.on")
                               : SwitcherI18n::tr("core.hotkeys.blocked.off");
  Log(std::string("ToggleBlockModHotkeys -> ") + (blockModHotkeys ? "BLOCKED" : "ALLOWED"));
}

ModEntry* Manager::ActiveModLocked(const std::string& charKey, const std::wstring& folderName) {
  for (auto& group : groups) {
    if (group.charKey != charKey) continue;
    for (auto& mod : group.mods) {
      if (mod.folderName != folderName) continue;
      if (mod.active) return &mod;
      lastStatus = SwitcherI18n::trf("core.switch.load_first", {{L"name", mod.displayName}});
      return nullptr;
    }
  }
  return nullptr;
}

namespace {

struct Write {
  SliderEntry* slider = nullptr;
  SwitchEntry* binding = nullptr;
  double value = 0;

  void SetSlider(SliderEntry& sl, double target, bool reset = false) {
    slider = &sl;
    if (reset) {
      value = sl.defaultVal;  // A valid author default may lie outside the UI range.
    } else if (sl.type == "int") {
      value = std::clamp(std::round(target), std::ceil(sl.minimum), std::floor(sl.maximum));
    } else {
      value = std::clamp(target, sl.minimum, sl.maximum);
    }
  }

  bool Prepare(ModEntry& mod, const std::string& variable, double target, bool reset = false) {
    if (!std::isfinite(target)) return false;
    for (auto& sl : mod.sliders) {
      if (sl.variable != variable) continue;
      SetSlider(sl, target, reset);
      return true;
    }
    for (auto& sw : mod.switches) {
      if (sw.variable != variable || sw.type != "cycle") continue;
      binding = &sw;
      value = reset ? sw.defaultVal : target;
      return std::find(sw.values.begin(), sw.values.end(), value) != sw.values.end();
    }
    return false;
  }
};

double Advance(const SwitchEntry& sw) {
  auto it = std::find(sw.values.begin(), sw.values.end(), sw.currentVal);
  return it == sw.values.end() || ++it == sw.values.end() ? sw.values.front() : *it;
}

// Both exports only enqueue commands. In particular, ExternalValue silently
// drops private Parameters and bare Key variables when the queue is drained.
// Never queue such a write: advance the actual Key binding instead.
bool Submit(Manager& manager, ModEntry& mod, const EffControlApi::Exports& api, const Write& write) {
  const auto* sw = write.binding;
  const auto& variable = sw ? sw->variable : write.slider->variable;
  auto accept = [&](double value) {
    for (auto& entry : mod.switches) {
      if (entry.variable == variable) entry.currentVal = value;
    }
    for (auto& sl : mod.sliders) {
      if (sl.variable == variable) sl.currentVal = value;
    }
    manager.pendingStateSyncTick = GetTickCount64() + 550;
  };
  if (!api.loaded) {
    accept(write.value);  // Standalone preview has no EFF queue or preference writer.
    return true;
  }
  if (mod.runtimeInstanceId.empty()) {
    manager.lastStatus = SwitcherI18n::tr("core.switch.missing_runtime_id");
    return false;
  }
  const char* id = mod.runtimeInstanceId.c_str();
  const char* root = mod.rootUtf8.c_str();
  if ((!sw || sw->direct) && api.setValue && api.setValue(id, variable.c_str(), write.value, root)) {
    accept(write.value);
    return true;
  }
  if (sw && !sw->section.empty() && api.invoke && mod.keySwitchEnabled) {
    // Stop at the first rejected step. Earlier steps were already queued;
    // keep the shadow aligned with them until EFF flushes preferences.
    for (size_t i = 0; i < sw->values.size(); ++i) {
      if (sw->type == "cycle" && sw->currentVal == write.value) return true;
      if (!api.invoke(id, sw->section.c_str(), root)) break;
      accept(Advance(*sw));
      if (sw->currentVal == write.value) return true;
    }
  }
  manager.lastStatus = SwitcherI18n::tr(!api.setValue && !api.invoke
                                           ? "core.switch.unrecognized_eff"
                                           : "core.switch.rejected");
  manager.Log("Control rejected: mod=" + mod.runtimeInstanceId + " variable=" + variable +
              " value=" + std::to_string(write.value));
  return false;
}

}  // namespace

bool Manager::InvokeModSwitch(const std::string& charKey, const std::wstring& folderName,
                              int switchIdx) {
  std::lock_guard<std::mutex> lk(mtx);
  auto* mod = ActiveModLocked(charKey, folderName);
  if (!mod || switchIdx < 0 || static_cast<size_t>(switchIdx) >= mod->switches.size()) return false;
  auto& sw = mod->switches[switchIdx];
  const auto api = probe_();
  if (!Submit(*this, *mod, api, {nullptr, &sw, Advance(sw)})) return false;
  wchar_t value[32];
  std::swprintf(value, 32, L"%.8g", sw.currentVal);
  lastStatus = SwitcherI18n::trf("core.switch.done",
      {{L"label", sw.label}, {L"value", value},
       {L"preview", api.loaded ? std::wstring() : SwitcherI18n::tr("core.switch.preview_suffix")}});
  return true;
}

bool Manager::SetSliderValue(const std::string& charKey, const std::wstring& folderName,
                             int sliderIdx, double value) {
  std::lock_guard<std::mutex> lk(mtx);
  auto* mod = ActiveModLocked(charKey, folderName);
  if (!mod || sliderIdx < 0 || static_cast<size_t>(sliderIdx) >= mod->sliders.size() ||
      !std::isfinite(value)) return false;
  Write write;
  write.SetSlider(mod->sliders[sliderIdx], value);
  return Submit(*this, *mod, probe_(), write);
}

bool Manager::SetControlValue(const std::string& charKey, const std::wstring& folderName,
                              const std::string& variable, double value) {
  std::lock_guard<std::mutex> lk(mtx);
  auto* mod = ActiveModLocked(charKey, folderName);
  Write write;
  return mod && write.Prepare(*mod, variable, value) && Submit(*this, *mod, probe_(), write);
}

bool Manager::SetColorRgb(const std::string& charKey, const std::wstring& folderName,
                          const std::string& rVar, const std::string& gVar, const std::string& bVar,
                          double r, double g, double b) {
  std::lock_guard<std::mutex> lk(mtx);
  auto* mod = ActiveModLocked(charKey, folderName);
  if (!mod || rVar == gVar || gVar == bVar || rVar == bVar) return false;
  Write rgb[3];
  if (!rgb[0].Prepare(*mod, rVar, r) || !rgb[1].Prepare(*mod, gVar, g) ||
      !rgb[2].Prepare(*mod, bVar, b)) return false;
  for (const auto& write : rgb) {
    if (!write.slider || write.slider->type != "float") return false;
  }
  const auto api = probe_();
  for (const auto& write : rgb) {
    if (!Submit(*this, *mod, api, write)) return false;
  }
  return true;
}

bool Manager::ResetControlVariables(const std::string& charKey, const std::wstring& folderName,
                                    const std::vector<std::string>& variables) {
  std::lock_guard<std::mutex> lk(mtx);
  auto* mod = ActiveModLocked(charKey, folderName);
  if (!mod || variables.empty()) return false;
  std::vector<Write> writes;
  writes.reserve(variables.size());
  std::set<std::string_view> seen;
  for (const auto& name : variables) {
    if (!seen.insert(name).second) continue;
    if (!writes.emplace_back().Prepare(*mod, name, 0, true)) return false;
  }
  const auto api = probe_();
  for (const auto& write : writes) {
    if (!Submit(*this, *mod, api, write)) return false;
  }
  return true;
}

bool Manager::PollSwitchStateSync() {
  std::lock_guard<std::mutex> lk(mtx);
  const auto now = GetTickCount64();
  if (now < pendingStateSyncTick) return false;
  // Catch delayed flushes and edits made through EFF or Studio. Only reopen
  // files whose timestamps changed, never roll back a drag to a stale file.
  pendingStateSyncTick = now + 1000;
  bool changed = false;
  for (auto& group : groups) {
    for (auto& mod : group.mods) {
      if (!mod.active || (mod.switches.empty() && mod.sliders.empty())) continue;
      if (LoadModStateIni(mod.iniPath.parent_path() / L"state.ini", mod, true)) changed = true;
    }
  }
  return changed;
}

void Manager::Log(const std::string& msg) const {
  if (logFile.empty()) return;
  std::ofstream ofs(logFile, std::ios::app | std::ios::binary);
  if (!ofs.is_open() || !ofs.good()) return;
  SYSTEMTIME st{};
  GetLocalTime(&st);
  char ts[32];
  std::snprintf(ts, sizeof(ts), "[%02u:%02u:%02u] ", st.wHour, st.wMinute, st.wSecond);
  ofs << ts << msg << "\r\n";
  ofs.flush();
}

void Manager::Refresh() {
  std::lock_guard<std::mutex> lk(mtx);
  LoadStateLocked();
  ScanLocked();
  // Enforce mutex and hot-reload if anything had to be disabled.
  bool enforced = EnforceMutexLocked(true);
  if (enforced) ScanLocked();
  // Organizational reconcile: fully disabled folders still sitting in mods/
  // (because an earlier post-reload move hit transient locks) get one quiet retry.
  ReconcileLibraryPlacementLocked();
  int totalMods = 0;
  int activeMods = 0;
  for (const auto& g : groups) {
    totalMods += static_cast<int>(g.mods.size());
    activeMods += g.activeCount;
  }
  lastStatus =
      SwitcherI18n::trf("core.refresh_summary", {{L"characters", std::to_wstring(groups.size())},
                                                 {L"mods", std::to_wstring(totalMods)},
                                                 {L"active", std::to_wstring(activeMods)}});
}

bool Manager::TriggerEffReload(std::wstring& noteOut) {
  HMODULE hEff = GetModuleHandleW(L"eff.dll");
  if (!hEff) {
    noteOut = SwitcherI18n::tr("core.reload.no_eff");
    Log("TriggerEffReload: eff.dll not loaded in process (standalone preview mode)");
    return false;
  }
  using FnReload = bool (*)();
  auto fn = reinterpret_cast<FnReload>(GetProcAddress(hEff, "AP_ReloadConfig"));
  if (!fn) {
    noteOut = SwitcherI18n::tr("core.reload.no_export");
    Log("TriggerEffReload: AP_ReloadConfig export missing");
    return false;
  }
  bool ok = SafeInvokeReload(fn);
  noteOut = ok ? SwitcherI18n::tr("core.reload.ok") : SwitcherI18n::tr("core.reload.fail");
  Log(std::string("TriggerEffReload: AP_ReloadConfig -> ") + (ok ? "true" : "false"));
  return ok;
}

void Manager::ScheduleReloadRetriesLocked() {
  ULONGLONG now = GetTickCount64();
  pendingReloadTicks = {now + 6000, now + 16000, now + 32000};
}

std::wstring Manager::ReadReloadFeedback() const {
  fs::path logPath = pluginDir / L"eff_log.txt";
  std::error_code ec;
  if (!fs::is_regular_file(logPath, ec)) return {};
  HANDLE h = CreateFileW(logPath.c_str(), GENERIC_READ,
                         FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr,
                         OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
  if (h == INVALID_HANDLE_VALUE) return {};
  LARGE_INTEGER size{};
  GetFileSizeEx(h, &size);
  const LONGLONG kTail = 96 * 1024;
  LONGLONG toRead = (size.QuadPart > kTail) ? kTail : size.QuadPart;
  LARGE_INTEGER off{};
  off.QuadPart = size.QuadPart - toRead;
  SetFilePointerEx(h, off, nullptr, FILE_BEGIN);
  std::string buf(static_cast<size_t>(toRead), '\0');
  DWORD got = 0;
  BOOL okRead = ReadFile(h, buf.data(), static_cast<DWORD>(toRead), &got, nullptr);
  CloseHandle(h);
  if (!okRead || got == 0) return {};
  buf.resize(got);

  size_t pos = buf.rfind("[DEMAND-F10-SETTLED]");
  if (pos == std::string::npos) return {};
  std::string line = buf.substr(pos, 400);
  auto parseField = [&](const char* key, long& out) -> bool {
    size_t k = line.find(key);
    if (k == std::string::npos) return false;
    out = std::atol(line.c_str() + k + std::strlen(key));
    return true;
  };
  long failed = -1;
  long failedPaths = -1;
  long paths = -1;
  long refreshed = -1;
  parseField("failed=", failed);
  parseField("failedPaths=", failedPaths);
  parseField("paths=", paths);
  parseField("refreshed=", refreshed);
  if (failed < 0) return {};
  // "failedPaths=" does not contain "failed=" since 'P' follows 'failed'.
  if (failed == 0 && failedPaths == 0) {
    return SwitcherI18n::tr("core.reload.all_ok");
  }
  return SwitcherI18n::tr("core.reload.partial");
}

bool Manager::PollReloadScheduler() {
  std::lock_guard<std::mutex> lk(mtx);
  if (pendingReloadTicks.empty()) return false;
  ULONGLONG now = GetTickCount64();
  if (now < pendingReloadTicks.front()) return false;
  pendingReloadTicks.erase(pendingReloadTicks.begin());

  std::wstring note;
  TriggerEffReload(note);
  std::wstring feedback = ReadReloadFeedback();
  if (!feedback.empty()) {
    lastStatus = feedback + (pendingReloadTicks.empty() ? std::wstring()
                                                        : SwitcherI18n::tr("core.reload.retrying"));
  }
  Log("PollReloadScheduler: retry fired, remaining=" + std::to_string(pendingReloadTicks.size()) +
      " feedback=" + WideToUtf8(feedback));
  return true;
}

}  // namespace SwitcherCore
