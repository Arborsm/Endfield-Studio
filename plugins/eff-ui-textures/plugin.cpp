#define NOMINMAX
#define APPLEPIE_PLUGIN_IMPL
#include "applepie_mgr.h"
#include <filesystem>
#include <map>
#include <cstdarg>
#include "unity.h"
#include "ui_textures.h"

namespace fs = std::filesystem;
namespace T = Entry::UiTextures;
static fs::path folder;
static std::atomic<bool> enabled{true};
static std::atomic<int> pending{0}, status{0};
static HMODULE module;

void Log(const char* fmt, ...) {
  if (folder.empty()) return;
  FILE* f = nullptr;
  if (_wfopen_s(&f,(folder/L"eff_ui_textures.log").c_str(),L"ab")) return;
  SYSTEMTIME t{};
  GetLocalTime(&t);
  fprintf(f,"[%02u:%02u:%02u tid=%lu] ",t.wHour,t.wMinute,t.wSecond,GetCurrentThreadId());
  va_list args;
  va_start(args,fmt);
  vfprintf(f,fmt,args);
  va_end(args);
  fputs("\r\n",f);
  fclose(f);
}

// The panel thread only exchanges commands and counters; Unity owns all objects.
APPLEPIE_PLUGIN_EXPORT int EFF_UI_CommandV1(int action) {
  if (!enabled) return -1;
  if (action==1 || action==2) {
    pending.store(action);
    return -2;
  }
  return pending.load() ? -2 : status.load();
}

APPLEPIE_PLUGIN_EXPORT void EFF_UI_FrameV1() noexcept {
  static ULONGLONG next = 0;
  static bool busy = false;
  if (busy || !Entry::UnityApi::managedAlive) return;
  int action = pending.exchange(0);
  if (!action && (T::bindings.empty() || GetTickCount64()<next)) return;
  if (!enabled) action=2;
  busy=true;
  next=GetTickCount64()+250;
  if (action) status=-2;
  try {
    if (folder.empty()) {
      wchar_t path[32768]{};
      Entry::Require(GetModuleFileNameW(module,path,32768)!=0,"plugin path missing");
      folder=fs::path(path).parent_path();
      Log("connected to EFF frame");
    }
    static const T::Api api = [] { Entry::UnityApi::Bind(); return T::Api{}; }();
    T::Restore(api,action==0);
    if (action==1) T::Apply(api,folder/L"ui_textures");
    status = action==1 && T::bindings.empty() ? -3 : int(T::bindings.size());
    if (action) Log("action=%d overrides=%zu",action,T::bindings.size());
  } catch (const std::exception& ex) {
    status=-1;
    Log("failed: %s",ex.what());
  }
  busy=false;
}

APPLEPIE_PLUGIN_EXPORT AP_PluginInfo* AP_GetPluginInfo() {
  static AP_PluginInfo info{APPLEPIE_PLUGIN_API_VERSION,"eff_ui_textures","EFF UI Textures",
    "UI texture overrides for the EFF panel", "", false};
  return &info;
}
APPLEPIE_PLUGIN_EXPORT bool AP_PluginEnable() { enabled=true; return true; }
APPLEPIE_PLUGIN_EXPORT bool AP_PluginDisable() { enabled=false; pending=2; return true; }
APPLEPIE_PLUGIN_EXPORT bool AP_ReloadConfig() { return true; }
APPLEPIE_PLUGIN_EXPORT int AP_GetHotkeys(AP_HotkeyInfo*,int) { return 0; }
APPLEPIE_PLUGIN_EXPORT void AP_SetLanguage(const char*) {}

BOOL WINAPI DllMain(HMODULE instance,DWORD reason,LPVOID) {
  if (reason==DLL_PROCESS_ATTACH) {
    module=instance;
    DisableThreadLibraryCalls(instance);
  } else if (reason==DLL_PROCESS_DETACH) {
    Entry::UnityApi::managedAlive=false;
  }
  return TRUE;
}