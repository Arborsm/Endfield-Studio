#include "switcher_core.h"
#include "seh_compat.h"

#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iterator>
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

bool Manager::EnsureModKeySwitchEnabledLocked(const fs::path& iniPath) {
  std::ifstream ifs(iniPath, std::ios::binary);
  if (!ifs) return false;
  std::string text((std::istreambuf_iterator<char>(ifs)), std::istreambuf_iterator<char>());
  ifs.close();
  size_t pos = text.find("key_switch_enabled=0");
  if (pos == std::string::npos) return true;
  text.replace(pos, 20, "key_switch_enabled=1");
  std::ofstream ofs(iniPath, std::ios::binary | std::ios::trunc);
  if (!ofs) return false;
  ofs << text;
  return ofs.good();
}

bool Manager::InvokeModSwitch(const std::string& charKey, const std::wstring& folderName,
                              int switchIdx) {
  std::lock_guard<std::mutex> lk(mtx);
  for (auto& grp : groups) {
    if (grp.charKey != charKey) continue;
    for (auto& m : grp.mods) {
      if (m.folderName != folderName) continue;
      if (!m.active) {
        lastStatus = SwitcherI18n::trf("core.switch.load_first", {{L"name", m.displayName}});
        return false;
      }
      if (switchIdx < 0 || switchIdx >= static_cast<int>(m.switches.size())) {
        return false;
      }
      auto& sw = m.switches[static_cast<size_t>(switchIdx)];
      if (!m.keySwitchEnabled && !m.iniPath.empty()) {
        if (EnsureModKeySwitchEnabledLocked(m.iniPath)) {
          m.keySwitchEnabled = true;
          std::wstring note;
          TriggerEffReload(note);
        }
      }
      bool effLoaded = GetModuleHandleW(L"eff.dll") != nullptr;
      auto invokeFn = EffControlApi::InvokeBindingFn();
      if (effLoaded && !invokeFn) {
        lastStatus = SwitcherI18n::tr("core.switch.unrecognized_eff");
        Log("InvokeModSwitch blocked: EFF_InvokeModBinding export missing (needs EFF v2.0.19+)");
        return false;
      }
      if (effLoaded && m.runtimeInstanceId.empty()) {
        lastStatus = SwitcherI18n::tr("core.switch.missing_runtime_id");
        Log("InvokeModSwitch blocked: empty runtime instance id mod=" + WideToUtf8(folderName));
        return false;
      }

      // Advance optimistically to match EFF's exact cycle semantics.
      if (sw.type == "cycle" && !sw.values.empty()) {
        auto it = std::find(sw.values.begin(), sw.values.end(), sw.currentVal);
        if (it == sw.values.end() || ++it == sw.values.end()) {
          sw.currentVal = sw.values.front();
        } else {
          sw.currentVal = *it;
        }
      } else if (!sw.values.empty()) {
        sw.currentVal = sw.values.front();
      }
      if (invokeFn) {
        std::string rootUtf8;
        if (!m.iniPath.empty()) {
          rootUtf8 = WideToUtf8(m.iniPath.parent_path().wstring());
        }
        if (!invokeFn(m.runtimeInstanceId.c_str(), sw.section.c_str(),
                      rootUtf8.empty() ? nullptr : rootUtf8.c_str())) {
          lastStatus = SwitcherI18n::tr("core.switch.unrecognized_eff");
          Log("InvokeModSwitch: official API rejected mod=" + m.runtimeInstanceId +
              " binding=" + sw.section);
          return false;
        }
      }
      pendingStateSyncTick = GetTickCount64() + 550;
      lastStatus = SwitcherI18n::trf(
          "core.switch.done",
          {{L"label", sw.label},
           {L"value", std::to_wstring(sw.currentVal)},
           {L"preview",
            effLoaded ? std::wstring() : SwitcherI18n::tr("core.switch.preview_suffix")}});
      Log("InvokeModSwitch: mod=" + WideToUtf8(folderName) + " sw=" + sw.section + " key=" +
          sw.keyExpr + " target=" + m.runtimeInstanceId + " next=" + std::to_string(sw.currentVal));
      return true;
    }
  }
  return false;
}

bool Manager::SetSliderValue(const std::string& charKey, const std::wstring& folderName,
                             int sliderIdx, double value) {
  std::lock_guard<std::mutex> lk(mtx);
  for (auto& grp : groups) {
    if (grp.charKey != charKey) continue;
    for (auto& m : grp.mods) {
      if (m.folderName != folderName) continue;
      if (!m.active) return false;
      if (sliderIdx < 0 || sliderIdx >= static_cast<int>(m.sliders.size())) {
        return false;
      }
      auto& sl = m.sliders[static_cast<size_t>(sliderIdx)];
      double clamped = (std::max)(sl.minimum, (std::min)(sl.maximum, value));
      sl.currentVal = clamped;
      if (m.runtimeInstanceId.empty()) return false;
      // Prefer the official v2.0.19+ thread-safe API when present; it is
      // callable from any thread and needs no capture. When it rejects
      // the write (unknown mod/variable, out of range, mods hidden) the
      // hook path would fail the same validation, so do not fall through.
      auto fn = EffControlApi::SetValueFn();
      if (!fn) {
        Log("SetSliderValue: EFF_SetModControlValue export missing (needs EFF v2.0.19+)");
        return false;
      }
      std::string rootUtf8;
      if (!m.iniPath.empty()) {
        rootUtf8 = WideToUtf8(m.iniPath.parent_path().wstring());
      }
      if (fn(m.runtimeInstanceId.c_str(), sl.variable.c_str(), clamped,
             rootUtf8.empty() ? nullptr : rootUtf8.c_str())) {
        return true;
      }
      Log("SetSliderValue: official API rejected mod=" + m.runtimeInstanceId +
          " var=" + sl.variable + " value=" + std::to_string(clamped));
      return false;
    }
  }
  return false;
}

bool Manager::PollSwitchStateSync() {
  std::lock_guard<std::mutex> lk(mtx);
  if (pendingStateSyncTick == 0) return false;
  if (GetTickCount64() < pendingStateSyncTick) return false;
  pendingStateSyncTick = 0;
  bool changed = false;
  for (auto& grp : groups) {
    for (auto& m : grp.mods) {
      if (!m.active || m.switches.empty() || m.iniPath.empty()) continue;
      if (LoadModStateIni(m.iniPath.parent_path() / L"state.ini", m)) {
        changed = true;
      }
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
