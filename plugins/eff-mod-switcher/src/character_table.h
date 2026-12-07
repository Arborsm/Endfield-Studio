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

inline bool IsAsciiAlnum(char c) {
  return std::isalnum(static_cast<unsigned char>(c)) != 0;
}

inline bool ContainsBoundedToken(const std::string& haystack, const std::string& needle) {
  size_t pos = 0;
  while ((pos = haystack.find(needle, pos)) != std::string::npos) {
    const bool leftOk = (pos == 0) || !IsAsciiAlnum(haystack[pos - 1]);
    const size_t end = pos + needle.size();
    const bool rightOk = (end == haystack.size()) || !IsAsciiAlnum(haystack[end]);
    if (leftOk && rightOk) return true;
    pos += 1;
  }
  return false;
}

inline std::string BaseCharKeyForVariant(const std::string& charKey) {
  const std::string low = ToLowerAscii(charKey);
  if (low == "zhuangfangyi_ult") return "zhuangfangyi";
  if (low == "si_boss") return "jsspsi";
  if (low == "endminfink" || low == "endminfunmasked") return "endminf";
  if (low == "endminmink" || low == "endminmunmasked") return "endminm";
  if (low == "chenpast") return "chen";
  if (low.size() > 4 && low.compare(low.size() - 4, 4, "_ult") == 0) {
    return low.substr(0, low.size() - 4);
  }
  if (low.size() > 5 && low.compare(low.size() - 5, 5, "_boss") == 0) {
    return low.substr(0, low.size() - 5);
  }
  return {};
}

inline bool IsDistinctFormVariant(const std::string& charKey) {
  const std::string low = ToLowerAscii(charKey);
  if (low == "zhuangfangyi_ult" || low == "si_boss") return true;
  if (low.size() > 4 && low.compare(low.size() - 4, 4, "_ult") == 0) return true;
  if (low.size() > 5 && low.compare(low.size() - 5, 5, "_boss") == 0) return true;
  return false;
}

inline bool MatchTokenInPath(const std::string& lowerPath, std::string& outKey,
                             std::wstring& outDisplay) {
  if (lowerPath.find("monster/boss/jsspsi") != std::string::npos ||
      lowerPath.find("boss/jsspsi") != std::string::npos) {
    if (const auto* entry = FindEntryByKeyOrToken("si_boss")) {
      outKey = entry->key;
      outDisplay = DisplayName(*entry);
      return true;
    }
  }
  for (const auto& e : kTable) {
    std::string tok = e.token;
    // Compound tokens with '_' (e.g. zhuangfy_body_02, monster_boss_jsspsi, eny_0134_jsspsi)
    // match on non-alphanumeric boundaries so paths/assets like s_actor_zhuangfy_body_02_lod0
    // and sk_monster_boss_jsspsi_01.fbx classify accurately without collapsing onto the base char.
    if (tok.find('_') != std::string::npos && ContainsBoundedToken(lowerPath, tok)) {
      outKey = e.key;
      outDisplay = DisplayName(e);
      return true;
    }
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
