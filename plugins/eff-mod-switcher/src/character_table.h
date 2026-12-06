#ifndef PLUGINS_EFF_MOD_SWITCHER_SRC_CHARACTER_TABLE_H_
#define PLUGINS_EFF_MOD_SWITCHER_SRC_CHARACTER_TABLE_H_

#include <algorithm>
#include <cctype>
#include <string>

#include "i18n/switcher_i18n.h"

namespace SwitcherChars {

struct Entry {
  const char* token;  // actor token appearing in target.path / target.asset (lowercase)
  const char* key;    // canonical group key
  const wchar_t* displayZhCN;
  const wchar_t* displayEnUS;
};

// Ordered with longer/more-specific tokens first so prefix collisions never mis-classify.
static constexpr Entry kTable[] = {
#include "i18n/generated/character_table.inc"
};

inline std::string ToLowerAscii(std::string s) {
  std::transform(s.begin(), s.end(), s.begin(),
                 [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
  return s;
}

inline const wchar_t* DisplayName(const Entry& entry) {
  return SwitcherI18n::CurrentLanguage() == SwitcherI18n::Language::EnUS ? entry.displayEnUS
                                                                         : entry.displayZhCN;
}

inline const Entry* FindEntryByKeyOrToken(const std::string& raw) {
  const std::string low = ToLowerAscii(raw);
  for (const auto& e : kTable) {
    if (low == e.key || low == e.token) return &e;
  }
  return nullptr;
}

inline bool MatchTokenInPath(const std::string& lowerPath, std::string& outKey,
                             std::wstring& outDisplay) {
  for (const auto& e : kTable) {
    std::string tok = e.token;
    // Match "/<tok>/" or "_<tok>_" to avoid false substring hits (e.g. "chen" in "kitchen")
    if (lowerPath.find("/" + tok + "/") != std::string::npos ||
        lowerPath.find("_" + tok + "_") != std::string::npos ||
        lowerPath.find("actor_" + tok + "_") != std::string::npos) {
      outKey = e.key;
      outDisplay = DisplayName(e);
      return true;
    }
  }
  return false;
}

}  // namespace SwitcherChars

#endif  // PLUGINS_EFF_MOD_SWITCHER_SRC_CHARACTER_TABLE_H_
