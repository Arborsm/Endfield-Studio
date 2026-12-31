#ifndef PLUGINS_EFF_MOD_SWITCHER_SRC_EFF_HOTKEY_BRIDGE_H_
#define PLUGINS_EFF_MOD_SWITCHER_SRC_EFF_HOTKEY_BRIDGE_H_

#include <filesystem>
#include <string>

namespace EffHotkeyBridge {

struct KeyChord {
  int vk = 0;
  int mods = 0;  // MOD_ALT=1, MOD_CONTROL=2, MOD_SHIFT=4
};

std::string TrimUpperAscii(std::string s);
int ParseSingleKeyToken(const std::string& tok);
KeyChord ParseKeyChord(const std::string& expr);

void LoadEffGlobalKeys(const std::filesystem::path& pluginDir);
bool ShouldAllowKeyWhileBlocking(int vKey);
bool Install(const std::filesystem::path& pluginDir);
void Uninstall();
bool IsInstalled();
void SetBlockModHotkeys(bool block);
bool GetBlockModHotkeys();

}  // namespace EffHotkeyBridge

#endif  // PLUGINS_EFF_MOD_SWITCHER_SRC_EFF_HOTKEY_BRIDGE_H_
