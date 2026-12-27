#define APPLEPIE_PLUGIN_IMPL
#define NOMINMAX
#include <windows.h>

#include <atomic>
#include <cctype>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <string>

#include "applepie_mgr.h"
#include "switcher_core.h"
#include "switcher_ui.h"
#include "switcher_version.h"

namespace fs = std::filesystem;

namespace {

HMODULE g_module = nullptr;
std::atomic<bool> g_enabled{true};
std::atomic<bool> g_stopping{false};
std::atomic<int> g_toggleVK{VK_END};
constexpr char kVersionTag[] = "EFF_MOD_SWITCHER_VERSION=" EFF_MOD_SWITCHER_VERSION;

SwitcherCore::Manager& GetManager() {
  static SwitcherCore::NoDestructor<SwitcherCore::Manager> manager;
  return *manager;
}

SwitcherUI::OverlayWindow& GetOverlayUi() {
  static SwitcherCore::NoDestructor<SwitcherUI::OverlayWindow> ui;
  return *ui;
}

int ParseVKName(std::string s) {
  s = SwitcherChars::ToLowerAscii(s);
  while (!s.empty() && (s.front() == ' ' || s.front() == '\t')) s.erase(s.begin());
  while (!s.empty() && (s.back() == ' ' || s.back() == '\t' || s.back() == '\r')) {
    s.pop_back();
  }
  if (s == "none" || s.empty()) return 0;
  if (s == "home") return VK_HOME;
  if (s == "end") return VK_END;
  if (s == "insert" || s == "ins") return VK_INSERT;
  if (s == "pageup" || s == "pgup") return VK_PRIOR;
  if (s == "pagedown" || s == "pgdn") return VK_NEXT;
  if (s.size() >= 2 && s[0] == 'f') {
    int n = std::atoi(s.c_str() + 1);
    if (n >= 1 && n <= 24) return VK_F1 + (n - 1);
  }
  if (s.size() == 1 && ((s[0] >= 'a' && s[0] <= 'z') || (s[0] >= '0' && s[0] <= '9'))) {
    return std::toupper(static_cast<unsigned char>(s[0]));
  }
  return VK_END;
}

fs::path GetPluginDir() {
  wchar_t buf[32768]{};
  DWORD n = GetModuleFileNameW(g_module, buf, 32768);
  if (n == 0) return fs::current_path();
  return fs::path(buf).parent_path();
}

void LoadConfig(const fs::path& pluginDir) {
  fs::path ini = pluginDir / L"eff_mod_switcher.ini";
  if (!fs::exists(ini)) {
    std::ofstream ofs(ini, std::ios::binary);
    if (ofs.is_open() && ofs.good()) {
      ofs << "; EFF Mod 角色切换器配置\r\n"
          << "; 同角色互斥：每个角色最多一个生效 Mod。生效 Mod 在 plugin\\mods\\ 且 mod.ini "
             "存活，\r\n"
          << "; 备用 Mod 放在 plugin\\mod_library\\（停用通过重命名 mod.ini 为 mod.ini.off "
             "实现，不受文件占用影响）\r\n"
          << "[gui]\r\n"
          << "; 游戏内呼出/收起面板热键（默认 END，支持 F1-F24 / HOME / END / PAGEUP / "
             "PAGEDOWN）\r\n"
          << "toggle_key=END\r\n"
          << "; 界面语言（auto / zh-CN / en-US；auto 依次跟随宿主 AP_SetLanguage 与系统 UI "
             "语言）\r\n"
          << "language=auto\r\n"
          << "; 扫描排除名单（每行一条，逗号/分号/竖线分隔，支持 * 和 ? 通配符）。\r\n"
          << "; 命中的文件夹不会被面板扫描、激活、重命名、移动或写入 .eff_managed。\r\n"
          << "; exclude=SomeTool*,AnotherMod\r\n";
    }
    g_toggleVK.store(VK_END);
    SwitcherI18n::SetConfiguredLanguage("auto");
    SwitcherCore::SetScanExclusions({});
    return;
  }
  std::ifstream ifs(ini, std::ios::binary);
  std::string line;
  std::string language = "auto";
  std::vector<std::wstring> exclusions;
  auto addExclusionList = [&](std::string raw) {
    std::string item;
    auto flush = [&]() {
      size_t b = item.find_first_not_of(" \t");
      size_t e = item.find_last_not_of(" \t");
      if (b != std::string::npos && e != std::string::npos && e >= b) {
        std::wstring w = SwitcherCore::Utf8ToWide(item.substr(b, e - b + 1));
        if (!w.empty()) exclusions.push_back(std::move(w));
      }
      item.clear();
    };
    for (char c : raw) {
      if (c == ',' || c == ';' || c == '|') {
        flush();
      } else {
        item.push_back(c);
      }
    }
    flush();
  };
  while (std::getline(ifs, line)) {
    if (!line.empty() && line.back() == '\r') line.pop_back();
    if (line.rfind("toggle_key=", 0) == 0) {
      g_toggleVK.store(ParseVKName(line.substr(11)));
      std::string keyName = line.substr(11);
      while (!keyName.empty() && (keyName.back() == ' ' || keyName.back() == '\t')) {
        keyName.pop_back();
      }
      for (char& ch : keyName) {
        ch = static_cast<char>(std::toupper(static_cast<unsigned char>(ch)));
      }
      SwitcherCore::ToggleKeyName() = std::wstring(keyName.begin(), keyName.end());
    } else if (line.rfind("language=", 0) == 0) {
      language = line.substr(9);
    } else if (line.rfind("exclude=", 0) == 0) {
      addExclusionList(line.substr(8));
    }
  }
  SwitcherCore::SetScanExclusions(std::move(exclusions));
  SwitcherI18n::SetConfiguredLanguage(language.c_str());
}

bool IsCurrentProcessForeground() {
  HWND fg = GetForegroundWindow();
  if (!fg) return false;
  DWORD pid = 0;
  GetWindowThreadProcessId(fg, &pid);
  return pid == GetCurrentProcessId();
}

DWORD WINAPI UiThreadProc(LPVOID) {
  Sleep(800);
  fs::path dir = GetPluginDir();
  LoadConfig(dir);
  auto& manager = GetManager();
  auto& ui = GetOverlayUi();
  manager.Init(dir);
  bool hookOk = EffHotkeyBridge::Install(dir);
  manager.Log("Plugin started (version=" + std::string(EFF_MOD_SWITCHER_VERSION) +
              ", toggleVK=" + std::to_string(g_toggleVK.load()) +
              ", effKeyHook=" + std::string(hookOk ? "1" : "0") +
              ", effControlApi=" + std::string(EffControlApi::Available() ? "1" : "0") +
              ", blockHotkeys=" + std::string(manager.blockModHotkeys ? "1" : "0") + ")");

  if (!ui.Create(&manager, false)) {
    manager.Log("OverlayWindow::Create failed");
    return 1;
  }

  bool prevDown = false;
  ULONGLONG lastHookRetry = GetTickCount64();
  MSG msg{};
  while (!g_stopping.load()) {
    while (PeekMessageW(&msg, nullptr, 0, 0, PM_REMOVE)) {
      if (msg.message == WM_QUIT) {
        g_stopping.store(true);
        break;
      }
      TranslateMessage(&msg);
      DispatchMessageW(&msg);
    }
    if (g_stopping.load()) break;

    // If eff.dll loaded slightly after us, retry the key hook quietly every 1s.
    if (!EffHotkeyBridge::IsInstalled()) {
      ULONGLONG now = GetTickCount64();
      if (now - lastHookRetry >= 1000) {
        lastHookRetry = now;
        bool keyBefore = EffHotkeyBridge::IsInstalled();
        EffHotkeyBridge::Install(dir);
        if (!keyBefore && EffHotkeyBridge::IsInstalled()) {
          manager.Log("EffHotkeyBridge attached to eff.dll (delayed)");
        }
      }
    }

    // Drive queued virtual switch pulses and sync EFF state.ini back into UI.
    bool needRedraw = false;
    if (manager.PollReloadScheduler()) needRedraw = true;
    if (manager.PollSwitchStateSync()) needRedraw = true;
    if (needRedraw && ui.visible) {
      ui.Render();
    }

    int vk = g_toggleVK.load();
    if (g_enabled.load() && vk > 0 && IsCurrentProcessForeground()) {
      bool down = (GetAsyncKeyState(vk) & 0x8000) != 0;
      if (down && !prevDown) {
        ui.Toggle();
      }
      prevDown = down;
    } else {
      prevDown = false;
    }
    Sleep(16);
  }

  ui.Destroy();
  EffHotkeyBridge::Uninstall();
  return 0;
}

AP_PluginInfo g_info = {
    APPLEPIE_PLUGIN_API_VERSION,
    "eff_mod_switcher",
    "EFF Mod Switcher",
    "In-game character mod switcher and temporary toggle overlay for EFF",
    "eff_mod_switcher.ini",
    true,
};

}  // namespace

APPLEPIE_PLUGIN_EXPORT AP_PluginInfo* AP_GetPluginInfo() { return &g_info; }

APPLEPIE_PLUGIN_EXPORT const char* EFFModSwitcher_GetVersion() {
  return EFF_MOD_SWITCHER_VERSION;
}

APPLEPIE_PLUGIN_EXPORT const char* EFFModSwitcher_GetVersionTag() { return kVersionTag; }

APPLEPIE_PLUGIN_EXPORT bool AP_PluginEnable() {
  g_enabled.store(true);
  return true;
}

APPLEPIE_PLUGIN_EXPORT bool AP_PluginDisable() {
  g_enabled.store(false);
  auto& ui = GetOverlayUi();
  if (ui.hwnd && ui.visible) {
    PostMessageW(ui.hwnd, WM_KEYDOWN, VK_ESCAPE, 0);
  }
  return true;
}

APPLEPIE_PLUGIN_EXPORT bool AP_ReloadConfig() {
  LoadConfig(GetPluginDir());
  GetManager().Refresh();
  auto& ui = GetOverlayUi();
  if (ui.hwnd) PostMessageW(ui.hwnd, SwitcherUI::OverlayWindow::kRefreshPanel, 0, 0);
  return true;
}

APPLEPIE_PLUGIN_EXPORT int AP_GetHotkeys(AP_HotkeyInfo* outArray, int maxCount) {
  if (outArray && maxCount > 0) {
    outArray[0] = {"Toggle EFF Mod Switcher", "toggle_key", g_toggleVK.load()};
    return 1;
  }
  return 0;
}

APPLEPIE_PLUGIN_EXPORT void AP_SetLanguage(const char* langCode) {
  SwitcherI18n::SetHostLanguage(langCode);
}

BOOL APIENTRY DllMain(HMODULE hMod, DWORD reason, LPVOID) {
  if (reason == DLL_PROCESS_ATTACH) {
    g_module = hMod;
    DisableThreadLibraryCalls(hMod);
    HANDLE th = CreateThread(nullptr, 0, UiThreadProc, nullptr, 0, nullptr);
    if (th) CloseHandle(th);
  } else if (reason == DLL_PROCESS_DETACH) {
    g_stopping.store(true);
  }
  return TRUE;
}
