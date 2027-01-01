#define NOMINMAX
#define APPLEPIE_PLUGIN_IMPL
#include "applepie_mgr.h"
#include <filesystem>
#include <map>
#include <cstdarg>
#include "unity.h"
#include "ui_textures.h"
#include "runtime.h"
#include "standalone_hook.h"
#include "standalone_panel.h"

namespace fs = std::filesystem;
namespace T = Entry::UiTextures;
static fs::path folder;
static std::mutex logLock;
static std::atomic<bool> enabled{true};
static std::atomic<int> pending{0}, status{0};
static HMODULE module = nullptr;

static fs::path EnsurePluginFolder() noexcept {
  if (!folder.empty()) return folder;
  HMODULE mod = module;
  if (!mod) return {};
  wchar_t path[32768]{};
  if (GetModuleFileNameW(mod, path, 32768) == 0) return {};
  try {
    folder = fs::path(path).parent_path();
  } catch (...) {
  }
  return folder;
}

void Log(const char* fmt, ...) {
  std::lock_guard<std::mutex> lock(logLock);
  const fs::path dir = EnsurePluginFolder();
  if (dir.empty()) return;
  FILE* f = nullptr;
  if (_wfopen_s(&f, (dir / L"eff_ui_textures.log").c_str(), L"ab")) return;
  SYSTEMTIME t{};
  GetLocalTime(&t);
  fprintf(f, "[%02u:%02u:%02u tid=%lu] ", t.wHour, t.wMinute, t.wSecond, GetCurrentThreadId());
  va_list args;
  va_start(args, fmt);
  vfprintf(f, fmt, args);
  va_end(args);
  fputs("\r\n", f);
  fclose(f);
}

// The panel thread only exchanges commands and counters; Unity owns all objects.
APPLEPIE_PLUGIN_EXPORT int EFF_UI_CommandV1(int action) {
  if (!enabled) return -1;
  if (action >= 1 && action <= 16) {
    if (action == 8) {
      T::pickingRequested = true;
      std::lock_guard<std::mutex> lock(T::panelLock);
      T::hover.clear();
    }
    pending.store(action);
    return -2;
  }
  return pending.load() ? -2 : status.load();
}

static std::atomic<bool> sceneChanged{false};
APPLEPIE_PLUGIN_EXPORT void EFF_UI_SceneChangeV1() {
  T::pickingRequested = false;
  sceneChanged = true;
}
APPLEPIE_PLUGIN_EXPORT int EFF_UI_PickV1(float x, float y, float* box, char* text, int capacity) {
  if (!T::pickingRequested || !enabled) return -1;
  std::lock_guard<std::mutex> lock(T::panelLock);
  T::mouse = {x, y};
  if (T::hover.empty()) return 0;
  memcpy(box, T::bounds, sizeof(T::bounds));
  strncpy_s(text, capacity, T::hover.c_str(), _TRUNCATE);
  return 1;
}
APPLEPIE_PLUGIN_EXPORT void EFF_UI_StatusV1(char* buffer, int capacity) {
  std::lock_guard<std::mutex> lock(T::panelLock);
  if (buffer && capacity > 0) strncpy_s(buffer, capacity, T::panelText.c_str(), _TRUNCATE);
}
APPLEPIE_PLUGIN_EXPORT void EFF_UI_SelectedV1(char* buffer, int capacity) {
  std::lock_guard<std::mutex> lock(T::panelLock);
  if (buffer && capacity > 0) strncpy_s(buffer, capacity, T::selectedName.c_str(), _TRUNCATE);
}
APPLEPIE_PLUGIN_EXPORT void EFF_UI_PanelStateV2(char* buffer, int capacity) {
  std::lock_guard<std::mutex> lock(T::panelLock);
  if (buffer && capacity > 0) strncpy_s(buffer, capacity, T::panelState.c_str(), _TRUNCATE);
}
APPLEPIE_PLUGIN_EXPORT void EFF_UI_SelectTargetV2(const char* key) {
  if (!enabled || !key || !*key) return;
  {
    std::lock_guard<std::mutex> lock(T::panelLock);
    T::requestedTarget = key;
  }
  int expected = 0;
  pending.compare_exchange_strong(expected, 17);
}
APPLEPIE_PLUGIN_EXPORT void EFF_UI_SelectCandidateV2(int index) {
  if (!enabled || index < 0) return;
  {
    std::lock_guard<std::mutex> lock(T::panelLock);
    T::requestedCandidate = index;
  }
  int expected = 0;
  pending.compare_exchange_strong(expected, 17);
}
static std::string RequestField(const std::string& text, const std::string& key) {
  auto pos = text.find("\"" + key + "\"");
  if (pos == std::string::npos) return {};
  pos = text.find(':', pos + key.size() + 2);
  if (pos == std::string::npos) return {};
  pos = text.find('"', pos + 1);
  if (pos == std::string::npos) return {};
  auto end = text.find('"', pos + 1);
  if (end == std::string::npos) return {};
  return Workshop::Id(text.substr(pos + 1, end - pos - 1));
}
APPLEPIE_PLUGIN_EXPORT void EFF_UI_FrameV1() noexcept {
  static ULONGLONG next = 0, heartbeat = 0, discovery = 0;
  static bool busy = false, started = false, active = true;
  if (busy || !Entry::UnityApi::managedAlive) return;
  int action = pending.exchange(0);
  auto now = GetTickCount64();
  if (!action && !enabled) {
    if (!T::prefetch.queue.empty()) T::prefetch.Prune(T::revision);
    return;
  }
  if (!action && now < next) return;
  busy = true;
  next = now + (T::pickingRequested ? 150 : 500);
  static std::string request, id, revision, operation;
  static bool reportedLoading = false;
  try {
    if (folder.empty()) {
      wchar_t path[32768]{};
      Entry::Require(GetModuleFileNameW(module, path, 32768) != 0, "plugin path missing");
      folder = fs::path(path).parent_path();
    }
    static const T::Api api = [] {
      Entry::UnityApi::Bind();
      return T::Api{};
    }();
    static const std::string instance = std::to_string(GetCurrentProcessId()) + "-" + std::to_string(now);
    static std::string seen;
    auto state = folder / L"ui_texture_state";
    if (action == 1 || action == 2) request.clear();
    if (now >= heartbeat) {
      heartbeat = now + 1000;
      T::Write(state / "heartbeat.json", T::Diagnostics(instance));
    }
    auto file = state / "request.json";
    if (!action && fs::exists(file) && fs::file_size(file) < 4096) {
      std::ifstream in(file);
      std::string text((std::istreambuf_iterator<char>(in)), {});
      if (RequestField(text, "instance") == instance && RequestField(text, "requestId") != seen) {
        request.clear();
        id = RequestField(text, "id");
        revision = RequestField(text, "revision");
        operation = RequestField(text, "operation");
        request = seen = RequestField(text, "requestId");
        reportedLoading = false;
        action = 1;
      }
    }
    if (sceneChanged.exchange(false)) {
      discovery = 0;
      T::Clear(api);
      T::picking = false;
      T::locked = false;
      T::candidates.clear();
      {
        std::lock_guard<std::mutex> lock(T::panelLock);
        T::selectedName.clear();
        T::hover.clear();
      }
    }
    if (action == 8) active = true;
    if (action == 2 || !enabled) {
      active = false;
      T::Clear(api);
      T::candidates.clear();
      T::picking = false;
      T::pickingRequested = false;
    }
    if (enabled && action != 2 && (!started || action == 1)) {
      started = true;
      T::Reload(folder);
      active = true;
    }
    if (active && (!T::rules.empty() || T::picking || action || !T::bindings.empty())) {
      const bool discover = (action && action != 17) || T::picking || now >= discovery;
      T::Update(api, state, action, action == 1 && request.empty(), discover);
      if (discover) discovery = now + 500;
    }
    if (active &&
        std::any_of(T::players.begin(), T::players.end(), [](const auto& p) { return p.second.loading; }))
      next = now + 150;
    if (!active || T::rules.empty()) T::prefetch.Prune(T::revision);
    T::lastUpdate = GetTickCount64() - now;
    status = int(T::bindings.size());
    if (!request.empty()) {
      auto report = T::CheckRefresh(id, revision, operation == "disable");
      if (report.result != "loading" || !reportedLoading) {
        T::Write(state / "reply.json",
                 "{\"instance\":" + T::Json(instance) + ",\"requestId\":" + T::Json(request) +
                     ",\"id\":" + T::Json(id) + ",\"revision\":" + T::Json(revision) +
                     ",\"operation\":" + T::Json(operation) + ",\"hits\":" + std::to_string(report.hits) +
                     ",\"conflicts\":" + std::to_string(report.blocked) + ",\"waiting\":" +
                     std::to_string(report.waiting) + ",\"skipped\":" + std::to_string(report.skipped) +
                     ",\"failures\":" + std::to_string(report.failures) +
                     ",\"result\":" + T::Json(report.result) + "}");
        reportedLoading = true;
        if (report.result != "loading") request.clear();
      }
    }
  } catch (const std::exception& ex) {
    status = -1;
    request.clear();
    Log("failed: %s", ex.what());
    next = now + 3000;
  }
  busy = false;
}

APPLEPIE_PLUGIN_EXPORT AP_PluginInfo* AP_GetPluginInfo() {
  static AP_PluginInfo info{APPLEPIE_PLUGIN_API_VERSION,
                            "eff_ui_textures",
                            "EFF UI Textures",
                            "Standalone UI texture override plugin (Press Home to open panel)",
                            "",
                            false};
  return &info;
}
static bool IsIgnoredAuxiliaryHostProcess() noexcept {
  wchar_t exePath[1024]{};
  const DWORD len = GetModuleFileNameW(nullptr, exePath, _countof(exePath));
  if (len == 0 || len >= _countof(exePath)) return false;
  const wchar_t* name = exePath;
  for (const wchar_t* p = exePath; *p; ++p) {
    if (*p == L'\\' || *p == L'/') name = p + 1;
  }
  auto containsCI = [](const wchar_t* hay, const wchar_t* needle) -> bool {
    for (const wchar_t* h = hay; *h; ++h) {
      const wchar_t* a = h;
      const wchar_t* b = needle;
      while (*a && *b) {
        const wchar_t ca = (*a >= L'A' && *a <= L'Z') ? wchar_t(*a - L'A' + L'a') : *a;
        const wchar_t cb = (*b >= L'A' && *b <= L'Z') ? wchar_t(*b - L'A' + L'a') : *b;
        if (ca != cb) break;
        ++a;
        ++b;
      }
      if (!*b) return true;
    }
    return false;
  };
  return containsCI(name, L"platformprocess") || containsCI(name, L"qtwebengine") ||
         containsCI(name, L"crashhandler") || containsCI(name, L"crashreport") ||
         containsCI(name, L"zfgamebrowser") || containsCI(name, L"hgwebview");
}

static DWORD WINAPI BootstrapWorker(LPVOID) noexcept {
  EnsurePluginFolder();
  Log("[UI-TEX] standalone plugin v1.1.1 loaded (pid=%lu)", GetCurrentProcessId());
  Entry::StandaloneHook::Start();
  Entry::StandalonePanel::Start(module);
  return 0;
}

APPLEPIE_PLUGIN_EXPORT bool AP_PluginEnable() {
  if (!enabled.exchange(true)) pending = 1;
  EnsurePluginFolder();
  Entry::StandaloneHook::Start();
  Entry::StandalonePanel::Start(module);
  return true;
}
APPLEPIE_PLUGIN_EXPORT bool AP_PluginDisable() {
  enabled = false;
  pending = 2;
  Entry::StandalonePanel::Hide();
  return true;
}
APPLEPIE_PLUGIN_EXPORT bool AP_ReloadConfig() {
  if (enabled.load()) pending = 1;
  return true;
}
APPLEPIE_PLUGIN_EXPORT int AP_GetHotkeys(AP_HotkeyInfo* out, int maxCount) {
  if (out && maxCount > 0) {
    out[0].name = "Toggle UI Textures panel";
    out[0].configKey = "toggle_key";
    out[0].currentVK = VK_HOME;
    return 1;
  }
  return 1;
}
APPLEPIE_PLUGIN_EXPORT void AP_SetLanguage(const char* lang) {
  Entry::StandalonePanel::SetLanguage(lang);
}
APPLEPIE_PLUGIN_EXPORT void EFF_UI_TogglePanelV1() {
  EnsurePluginFolder();
  Entry::StandalonePanel::Start(module);
  Entry::StandalonePanel::Toggle();
}

BOOL WINAPI DllMain(HMODULE instance, DWORD reason, LPVOID reserved) {
  if (reason == DLL_PROCESS_ATTACH) {
    if (IsIgnoredAuxiliaryHostProcess()) return FALSE;
    module = instance;
    DisableThreadLibraryCalls(instance);
    // EFF's vulkan-1.dll loader only calls LoadLibrary without invoking AP_PluginEnable,
    // so launch a Win32 bootstrap thread (never std::thread under loader lock) to start
    // the standalone main-thread hook and the Home-key ImGui panel immediately.
    HANDLE th = CreateThread(nullptr, 0, BootstrapWorker, nullptr, 0, nullptr);
    if (th) CloseHandle(th);
  } else if (reason == DLL_PROCESS_DETACH) {
    Entry::UnityApi::managedAlive = false;
    Entry::StandalonePanel::Stop();
    // Never call MH_DisableHook/MH_RemoveHook under the loader lock during process
    // termination (reserved != nullptr), since sibling threads may already be stopped.
    Entry::StandaloneHook::Stop(reserved != nullptr);
  }
  return TRUE;
}
