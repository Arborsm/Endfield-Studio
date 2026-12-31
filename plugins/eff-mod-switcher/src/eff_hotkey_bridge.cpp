#include "eff_hotkey_bridge.h"
#include "seh_compat.h"

#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>

#include <atomic>
#include <cctype>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <string>

namespace fs = std::filesystem;

namespace EffHotkeyBridge {
namespace {

using FnGetAsyncKeyState = SHORT(WINAPI*)(int);

std::atomic<bool> g_hookInstalled{false};
std::atomic<bool> g_blockModHotkeys{false};
FnGetAsyncKeyState g_origGetAsyncKeyState = nullptr;
void** g_iatSlot = nullptr;

// EFF global hotkeys read from eff.ini (always allowed to pass through)
std::atomic<int> g_effReloadVk{VK_F10};
std::atomic<int> g_effReloadMods{0};
std::atomic<int> g_effGuiVk{VK_INSERT};
std::atomic<int> g_effGuiMods{0};

bool IsMouseButtonKey(int vKey) {
  return vKey == VK_LBUTTON || vKey == VK_RBUTTON || vKey == VK_MBUTTON ||
         vKey == VK_XBUTTON1 || vKey == VK_XBUTTON2;
}

bool IsGlobalKeyOrActiveMod(int vKey) {
  int rVk = g_effReloadVk.load(std::memory_order_relaxed);
  int gVk = g_effGuiVk.load(std::memory_order_relaxed);
  if ((rVk && vKey == rVk) || (gVk && vKey == gVk)) return true;
  int rMods = g_effReloadMods.load(std::memory_order_relaxed);
  int gMods = g_effGuiMods.load(std::memory_order_relaxed);
  if (rMods || gMods) {
    if (vKey == VK_CONTROL || vKey == VK_LCONTROL || vKey == VK_RCONTROL) {
      return ((rMods | gMods) & MOD_CONTROL) != 0;
    }
    if (vKey == VK_SHIFT || vKey == VK_LSHIFT || vKey == VK_RSHIFT) {
      return ((rMods | gMods) & MOD_SHIFT) != 0;
    }
    if (vKey == VK_MENU || vKey == VK_LMENU || vKey == VK_RMENU) {
      return ((rMods | gMods) & MOD_ALT) != 0;
    }
  }
  return false;
}

SHORT WINAPI HookedGetAsyncKeyState(int vKey) {
  if (g_blockModHotkeys.load(std::memory_order_relaxed)) {
    if (ShouldAllowKeyWhileBlocking(vKey) && g_origGetAsyncKeyState) {
      return g_origGetAsyncKeyState(vKey);
    }
    return 0;
  }
  return g_origGetAsyncKeyState ? g_origGetAsyncKeyState(vKey) : 0;
}

bool PatchIatEntry(HMODULE hMod, const char* dllTarget, const char* funcTarget, void* replacement,
                   void**& outSlot, void*& outOrig) {
  if (!hMod) return false;
  auto* base = reinterpret_cast<BYTE*>(hMod);
  auto* dos = reinterpret_cast<IMAGE_DOS_HEADER*>(base);
  if (dos->e_magic != IMAGE_DOS_SIGNATURE) return false;
  auto* nt = reinterpret_cast<IMAGE_NT_HEADERS*>(base + dos->e_lfanew);
  if (nt->Signature != IMAGE_NT_SIGNATURE) return false;
  auto& dir = nt->OptionalHeader.DataDirectory[IMAGE_DIRECTORY_ENTRY_IMPORT];
  if (!dir.VirtualAddress || !dir.Size) return false;

  auto* desc = reinterpret_cast<IMAGE_IMPORT_DESCRIPTOR*>(base + dir.VirtualAddress);
  for (; desc->Name; ++desc) {
    const char* dllName = reinterpret_cast<const char*>(base + desc->Name);
    if (_stricmp(dllName, dllTarget) != 0) continue;
    auto* origThunk = reinterpret_cast<IMAGE_THUNK_DATA*>(
        base + (desc->OriginalFirstThunk ? desc->OriginalFirstThunk : desc->FirstThunk));
    auto* firstThunk = reinterpret_cast<IMAGE_THUNK_DATA*>(base + desc->FirstThunk);
    for (; origThunk->u1.AddressOfData; ++origThunk, ++firstThunk) {
      if (IMAGE_SNAP_BY_ORDINAL(origThunk->u1.Ordinal)) continue;
      auto* byName = reinterpret_cast<IMAGE_IMPORT_BY_NAME*>(base + origThunk->u1.AddressOfData);
      if (std::strcmp(reinterpret_cast<const char*>(byName->Name), funcTarget) == 0) {
        DWORD oldProt = 0;
        void** slot = reinterpret_cast<void**>(&firstThunk->u1.Function);
        if (!VirtualProtect(slot, sizeof(void*), PAGE_READWRITE, &oldProt)) return false;
        outOrig = *slot;
        *slot = replacement;
        outSlot = slot;
        VirtualProtect(slot, sizeof(void*), oldProt, &oldProt);
        return true;
      }
    }
  }
  return false;
}

}  // namespace

std::string TrimUpperAscii(std::string s) {
  while (!s.empty() &&
         (s.front() == ' ' || s.front() == '\t' || s.front() == '\r' || s.front() == '\n')) {
    s.erase(s.begin());
  }
  while (!s.empty() &&
         (s.back() == ' ' || s.back() == '\t' || s.back() == '\r' || s.back() == '\n')) {
    s.pop_back();
  }
  for (char& c : s) {
    if (c >= 'a' && c <= 'z') c = static_cast<char>(c - 'a' + 'A');
  }
  return s;
}

int ParseSingleKeyToken(const std::string& tok) {
  if (tok.empty() || tok == "NONE") return 0;
  if (tok.size() == 1) {
    char c = tok[0];
    if ((c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9')) {
      return static_cast<unsigned char>(c);
    }
  }
  if (tok.size() >= 2 && tok[0] == 'F') {
    int n = std::atoi(tok.c_str() + 1);
    if (n >= 1 && n <= 24) return VK_F1 + (n - 1);
  }
  if (tok.rfind("NUMPAD", 0) == 0 && tok.size() == 7 && tok[6] >= '0' && tok[6] <= '9') {
    return VK_NUMPAD0 + (tok[6] - '0');
  }
  if (tok == "INSERT" || tok == "INS") return VK_INSERT;
  if (tok == "DELETE" || tok == "DEL") return VK_DELETE;
  if (tok == "HOME") return VK_HOME;
  if (tok == "END") return VK_END;
  if (tok == "PAGEUP" || tok == "PGUP") return VK_PRIOR;
  if (tok == "PAGEDOWN" || tok == "PGDN") return VK_NEXT;
  if (tok == "SPACE") return VK_SPACE;
  if (tok == "TAB") return VK_TAB;
  if (tok == "ENTER" || tok == "RETURN") return VK_RETURN;
  if (tok == "ESCAPE" || tok == "ESC") return VK_ESCAPE;
  if (tok == "UP") return VK_UP;
  if (tok == "DOWN") return VK_DOWN;
  if (tok == "LEFT") return VK_LEFT;
  if (tok == "RIGHT") return VK_RIGHT;
  if (tok == "OEM_MINUS" || tok == "-" || tok == "MINUS") return VK_OEM_MINUS;
  if (tok == "OEM_PLUS" || tok == "=" || tok == "PLUS") return VK_OEM_PLUS;
  if (tok == "OEM_4" || tok == "[") return VK_OEM_4;
  if (tok == "OEM_6" || tok == "]") return VK_OEM_6;
  if (tok == "OEM_1" || tok == ";") return VK_OEM_1;
  if (tok == "OEM_2" || tok == "/") return VK_OEM_2;
  if (tok == "OEM_3" || tok == "`") return VK_OEM_3;
  if (tok == "OEM_COMMA" || tok == ",") return VK_OEM_COMMA;
  if (tok == "OEM_PERIOD" || tok == ".") return VK_OEM_PERIOD;
  return 0;
}

KeyChord ParseKeyChord(const std::string& expr) {
  KeyChord out{};
  std::string up = TrimUpperAscii(expr);
  if (up.empty()) return out;
  size_t start = 0;
  while (start < up.size()) {
    size_t pos = up.find_first_of("+ ", start);
    std::string part =
        (pos == std::string::npos) ? up.substr(start) : up.substr(start, pos - start);
    if (!part.empty()) {
      if (part == "CTRL" || part == "CONTROL") {
        out.mods |= MOD_CONTROL;
      } else if (part == "SHIFT") {
        out.mods |= MOD_SHIFT;
      } else if (part == "ALT") {
        out.mods |= MOD_ALT;
      } else {
        int vk = ParseSingleKeyToken(part);
        if (vk != 0) out.vk = vk;
      }
    }
    if (pos == std::string::npos) break;
    start = pos + 1;
  }
  return out;
}

void LoadEffGlobalKeys(const fs::path& pluginDir) {
  KeyChord reload{VK_F10, 0};
  KeyChord gui{VK_INSERT, 0};
  std::ifstream ifs(pluginDir / L"eff.ini", std::ios::binary);
  if (ifs) {
    std::string line;
    bool inHotkeys = false;
    while (std::getline(ifs, line)) {
      if (!line.empty() && line.back() == '\r') line.pop_back();
      std::string trimmed = line;
      while (!trimmed.empty() && (trimmed.front() == ' ' || trimmed.front() == '\t')) {
        trimmed.erase(trimmed.begin());
      }
      if (trimmed.empty() || trimmed[0] == ';') continue;
      if (trimmed.front() == '[') {
        inHotkeys = (_stricmp(trimmed.c_str(), "[Hotkeys]") == 0);
        continue;
      }
      if (!inHotkeys) continue;
      size_t eq = trimmed.find('=');
      if (eq == std::string::npos) continue;
      std::string k = TrimUpperAscii(trimmed.substr(0, eq));
      std::string v = trimmed.substr(eq + 1);
      if (k == "RELOAD") {
        KeyChord c = ParseKeyChord(v);
        if (c.vk) reload = c;
      } else if (k == "GUI") {
        KeyChord c = ParseKeyChord(v);
        if (c.vk) gui = c;
      }
    }
  }
  g_effReloadVk.store(reload.vk, std::memory_order_relaxed);
  g_effReloadMods.store(reload.mods, std::memory_order_relaxed);
  g_effGuiVk.store(gui.vk, std::memory_order_relaxed);
  g_effGuiMods.store(gui.mods, std::memory_order_relaxed);
}

bool ShouldAllowKeyWhileBlocking(int vKey) {
  return IsMouseButtonKey(vKey) || IsGlobalKeyOrActiveMod(vKey);
}

bool Install(const fs::path& pluginDir) {
  LoadEffGlobalKeys(pluginDir);
  HMODULE hEff = GetModuleHandleW(L"eff.dll");
  if (!hEff) return false;

  if (g_hookInstalled.load()) return true;
  void** slot = nullptr;
  void* orig = nullptr;
  bool ok = false;
  EFF_SWITCHER_TRY {
    ok = PatchIatEntry(hEff, "user32.dll", "GetAsyncKeyState",
                       reinterpret_cast<void*>(&HookedGetAsyncKeyState), slot, orig);
  } EFF_SWITCHER_EXCEPT {
    ok = false;
  }
  if (ok && slot && orig) {
    g_origGetAsyncKeyState = reinterpret_cast<FnGetAsyncKeyState>(orig);
    g_iatSlot = slot;
    g_hookInstalled.store(true);
    return true;
  }
  return false;
}

void Uninstall() {
  if (g_hookInstalled.exchange(false)) {
    if (g_iatSlot && g_origGetAsyncKeyState) {
      DWORD oldProt = 0;
      EFF_SWITCHER_TRY {
        if (VirtualProtect(g_iatSlot, sizeof(void*), PAGE_READWRITE, &oldProt)) {
          *g_iatSlot = reinterpret_cast<void*>(g_origGetAsyncKeyState);
          VirtualProtect(g_iatSlot, sizeof(void*), oldProt, &oldProt);
        }
      } EFF_SWITCHER_EXCEPT {
      }
    }
  }
  g_iatSlot = nullptr;
  g_origGetAsyncKeyState = nullptr;
}

bool IsInstalled() { return g_hookInstalled.load(std::memory_order_relaxed); }

void SetBlockModHotkeys(bool block) { g_blockModHotkeys.store(block, std::memory_order_relaxed); }

bool GetBlockModHotkeys() { return g_blockModHotkeys.load(std::memory_order_relaxed); }

}  // namespace EffHotkeyBridge
