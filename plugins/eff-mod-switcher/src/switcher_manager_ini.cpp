#include "switcher_core.h"

#include <algorithm>
#include <cstdlib>
#include <fstream>
#include <iterator>
#include <map>

namespace SwitcherCore {
namespace {

// state.ini stores raw floating point values; the int-cast map in
// LoadModStateIni is only correct for discrete switches.
void LoadSliderStateIni(const fs::path& stateIniPath, ModEntry& out) {
  if (out.sliders.empty()) return;
  std::ifstream ifs(stateIniPath, std::ios::binary);
  if (!ifs) return;
  std::string line;
  bool inValues = false;
  while (std::getline(ifs, line)) {
    if (!line.empty() && line.back() == '\r') line.pop_back();
    if (line == "[Values]") {
      inValues = true;
      continue;
    }
    if (!inValues || line.empty() || line[0] == ';') continue;
    if (line[0] == '[') {
      inValues = false;
      continue;
    }
    size_t eq = line.find('=');
    if (eq == std::string::npos) continue;
    std::string var = line.substr(0, eq);
    std::string val = line.substr(eq + 1);
    while (!var.empty() && (var.back() == ' ' || var.back() == '\t')) {
      var.pop_back();
    }
    while (!val.empty() && (val.front() == ' ' || val.front() == '\t')) {
      val.erase(val.begin());
    }
    for (auto& sl : out.sliders) {
      if (sl.variable == var) {
        sl.currentVal = std::strtod(val.c_str(), nullptr);
      }
    }
  }
}

std::string JsonStringField(const std::string& text, const std::string& key) {
  const std::string needle = "\"" + key + "\"";
  size_t pos = text.find(needle);
  if (pos == std::string::npos) return {};
  pos = text.find(':', pos + needle.size());
  if (pos == std::string::npos) return {};
  pos = text.find('"', pos + 1);
  if (pos == std::string::npos) return {};
  const size_t end = text.find('"', pos + 1);
  if (end == std::string::npos) return {};
  return text.substr(pos + 1, end - pos - 1);
}

bool ReadManifestGroupingFile(const fs::path& manifestPath, std::string& outKey,
                              std::wstring& outDisplay) {
  std::ifstream ifs(manifestPath, std::ios::binary);
  if (!ifs) return false;
  const std::string text((std::istreambuf_iterator<char>(ifs)),
                         std::istreambuf_iterator<char>());
  const std::string character = JsonStringField(text, "character");
  if (!character.empty()) {
    if (const auto* entry = SwitcherChars::FindEntryByKeyOrToken(character)) {
      outKey = entry->key;
      outDisplay = SwitcherChars::DisplayName(*entry);
      return true;
    }
  }
  std::string source = SwitcherChars::ToLowerAscii(JsonStringField(text, "source_package"));
  if (!source.empty()) {
    size_t slash = source.find_last_of("/\\");
    std::string stem = (slash == std::string::npos) ? source : source.substr(slash + 1);
    if (stem.size() > 4 && stem.compare(stem.size() - 4, 4, ".eff") == 0) {
      stem.resize(stem.size() - 4);
    }
    if (stem.size() > 10 && stem.compare(stem.size() - 10, 10, "_postmodel") == 0) {
      stem.resize(stem.size() - 10);
    }
    if (const auto* entry = SwitcherChars::FindEntryByKeyOrToken(stem)) {
      outKey = entry->key;
      outDisplay = SwitcherChars::DisplayName(*entry);
      return true;
    }
    std::string key;
    std::wstring display;
    if (SwitcherChars::MatchTokenInPath(source, key, display)) {
      outKey = key;
      outDisplay = display;
      return true;
    }
  }
  return false;
}

bool ManifestGrouping(const fs::path& iniPath, const fs::path& modRoot, std::string& outKey,
                      std::wstring& outDisplay) {
  if (ReadManifestGroupingFile(iniPath.parent_path() / L".eff-studio-export.json", outKey,
                               outDisplay)) {
    return true;
  }
  if (!modRoot.empty() && modRoot != iniPath.parent_path()) {
    if (ReadManifestGroupingFile(modRoot / L".eff-studio-export.json", outKey, outDisplay)) {
      return true;
    }
  }
  return false;
}

}  // namespace

bool Manager::LoadModStateIni(const fs::path& stateIniPath, ModEntry& out) {
  std::ifstream ifs(stateIniPath, std::ios::binary);
  if (!ifs) return false;
  std::map<std::string, int> vals;
  std::string line;
  bool inValues = false;
  while (std::getline(ifs, line)) {
    if (!line.empty() && line.back() == '\r') line.pop_back();
    if (line == "[Values]") {
      inValues = true;
      continue;
    }
    if (!inValues || line.empty() || line[0] == ';') continue;
    if (line[0] == '[') {
      inValues = false;
      continue;
    }
    size_t eq = line.find('=');
    if (eq == std::string::npos) continue;
    std::string var = line.substr(0, eq);
    std::string val = line.substr(eq + 1);
    while (!var.empty() && (var.back() == ' ' || var.back() == '\t')) {
      var.pop_back();
    }
    while (!val.empty() && (val.front() == ' ' || val.front() == '\t')) {
      val.erase(val.begin());
    }
    vals[var] = static_cast<int>(std::strtod(val.c_str(), nullptr));
  }
  bool any = false;
  for (auto& sw : out.switches) {
    auto it = vals.find(sw.variable);
    if (it != vals.end() && sw.currentVal != it->second) {
      sw.currentVal = it->second;
      any = true;
    }
  }
  return any;
}

void Manager::ParseModIni(const fs::path& iniPath, const fs::path& modRoot,
                          const std::wstring& folderName, ModEntry& out) {
  out.charKey = "other";
  out.charDisplay = SwitcherI18n::tr("core.other");
  out.displayName = folderName;
  out.modId.clear();
  out.runtimeInstanceId.clear();
  out.keySwitchEnabled = true;
  out.switchCount = 0;
  out.switches.clear();
  out.iniPath = iniPath;

  std::ifstream ifs(iniPath, std::ios::binary);
  if (!ifs) return;

  std::map<std::string, int> targetVotes;
  std::map<std::string, std::wstring> voteDisplay;
  std::map<std::string, int> sourceVotes;
  std::map<std::string, std::wstring> srcDisplay;
  std::map<std::string, int> constDefaults;
  std::map<std::string, double> constFloatDefaults;

  std::string curSec;
  SwitchEntry curSw;
  bool inKeySwitch = false;
  bool inShapeControl = false;
  SliderEntry curSl;
  auto flushSlider = [&]() {
    if (!inShapeControl) return;
    inShapeControl = false;
    if (curSl.variable.empty()) {
      curSl = SliderEntry{};
      return;
    }
    if (curSl.label.empty()) curSl.label = Utf8ToWide(curSl.variable);
    if (!(curSl.minimum < curSl.maximum)) {
      curSl = SliderEntry{};
      return;
    }
    auto defIt = constFloatDefaults.find(curSl.variable);
    if (defIt != constFloatDefaults.end()) curSl.defaultVal = defIt->second;
    curSl.defaultVal = (std::max)(curSl.minimum, (std::min)(curSl.maximum, curSl.defaultVal));
    curSl.currentVal = curSl.defaultVal;
    out.sliders.push_back(curSl);
    curSl = SliderEntry{};
  };
  auto flushSwitch = [&]() {
    if (!inKeySwitch) return;
    inKeySwitch = false;
    if (curSw.keyExpr.empty() && curSw.variable.empty()) return;
    auto defIt = constDefaults.find(curSw.variable);
    if (defIt != constDefaults.end()) {
      curSw.defaultVal = defIt->second;
      curSw.currentVal = defIt->second;
    } else if (!curSw.values.empty()) {
      curSw.defaultVal = curSw.values.front();
      curSw.currentVal = curSw.values.front();
    }
    if (curSw.label.empty()) {
      curSw.label = Utf8ToWide(curSw.section);
    }
    out.switches.push_back(std::move(curSw));
    curSw = SwitchEntry{};
  };

  std::string line;
  while (std::getline(ifs, line)) {
    if (!line.empty() && line.back() == '\r') line.pop_back();
    if (!line.empty() && line[0] == '[') {
      flushSwitch();
      flushSlider();
      size_t rb = line.find(']');
      curSec = (rb != std::string::npos) ? line.substr(1, rb - 1) : line.substr(1);
      if (curSec.rfind("KeySwitch", 0) == 0) {
        ++out.switchCount;
        inKeySwitch = true;
        curSw = SwitchEntry{};
        curSw.section = curSec;
      } else if (curSec.rfind("ShapeControl", 0) == 0) {
        inShapeControl = true;
        curSl = SliderEntry{};
      }
      continue;
    }
    if (curSec == "Mod") {
      if (line.rfind("id=", 0) == 0) {
        out.modId = line.substr(3);
      } else if (line.rfind("key_switch_enabled=", 0) == 0) {
        std::string v = line.substr(19);
        out.keySwitchEnabled = (v != "0" && v != "false");
      }
    } else if (curSec == "Constants") {
      size_t d = line.find('$');
      size_t eq = (d != std::string::npos) ? line.find('=', d) : std::string::npos;
      if (d != std::string::npos && eq != std::string::npos) {
        std::string var = line.substr(d, eq - d);
        while (!var.empty() && (var.back() == ' ' || var.back() == '\t')) {
          var.pop_back();
        }
        double rawVal = std::strtod(line.c_str() + eq + 1, nullptr);
        constDefaults[var] = static_cast<int>(rawVal);
        constFloatDefaults[var] = rawVal;
      }
    } else if (inShapeControl) {
      size_t eq = line.find('=');
      if (eq != std::string::npos) {
        std::string k = line.substr(0, eq);
        std::string v = line.substr(eq + 1);
        while (!k.empty() && (k.back() == ' ' || k.back() == '\t')) k.pop_back();
        while (!v.empty() && (v.front() == ' ' || v.front() == '\t')) {
          v.erase(v.begin());
        }
        if (!v.empty() && (v.back() == ' ' || v.back() == '\t')) v.pop_back();
        if (k == "variable") {
          curSl.variable = v;
        } else if (k == "label") {
          std::string lbl = v;
          if (lbl.rfind("EFMI_", 0) == 0) lbl = lbl.substr(5);
          curSl.label = Utf8ToWide(lbl);
        } else if (k == "min") {
          curSl.minimum = std::strtod(v.c_str(), nullptr);
        } else if (k == "max") {
          curSl.maximum = std::strtod(v.c_str(), nullptr);
        } else if (k == "default") {
          curSl.defaultVal = std::strtod(v.c_str(), nullptr);
        }
      }
      continue;
    } else if (inKeySwitch) {
      size_t eq = line.find('=');
      if (eq != std::string::npos) {
        std::string k = line.substr(0, eq);
        std::string v = line.substr(eq + 1);
        if (k == "key") {
          curSw.keyExpr = v;
        } else if (k == "type") {
          curSw.type = v;
        } else if (k == "label") {
          std::string lbl = v;
          if (lbl.rfind("EFMI_", 0) == 0) lbl = lbl.substr(5);
          curSw.label = Utf8ToWide(lbl);
        } else if (!k.empty() && k[0] == '$') {
          curSw.variable = k;
          curSw.values.clear();
          size_t pos = 0;
          while (pos < v.size()) {
            size_t comma = v.find(',', pos);
            std::string tok =
                (comma == std::string::npos) ? v.substr(pos) : v.substr(pos, comma - pos);
            if (!tok.empty()) {
              curSw.values.push_back(static_cast<int>(std::strtod(tok.c_str(), nullptr)));
            }
            if (comma == std::string::npos) break;
            pos = comma + 1;
          }
        }
      }
      continue;
    }
    if (line.rfind("target.path=", 0) == 0 || line.rfind("target.asset=", 0) == 0) {
      std::string low = SwitcherChars::ToLowerAscii(line);
      std::string k;
      std::wstring disp;
      if (SwitcherChars::MatchTokenInPath(low, k, disp)) {
        targetVotes[k]++;
        voteDisplay[k] = disp;
      }
    } else if (line.rfind("source.path=", 0) == 0 || line.rfind("source.asset=", 0) == 0) {
      std::string low = SwitcherChars::ToLowerAscii(line);
      std::string k;
      std::wstring disp;
      if (SwitcherChars::MatchTokenInPath(low, k, disp)) {
        sourceVotes[k]++;
        srcDisplay[k] = disp;
      }
    }
  }
  flushSwitch();
  flushSlider();
  out.runtimeInstanceId = EffControlApi::InstalledInstanceId(out.modId, iniPath.parent_path());

  // Populate live persisted switch values from EFF's state.ini if present.
  if (!out.switches.empty()) {
    LoadModStateIni(iniPath.parent_path() / L"state.ini", out);
  }
  LoadSliderStateIni(iniPath.parent_path() / L"state.ini", out);

  const auto& chosenVotes = !targetVotes.empty() ? targetVotes : sourceVotes;
  const auto& chosenDisp = !targetVotes.empty() ? voteDisplay : srcDisplay;
  int bestCnt = 0;
  for (const auto& kv : chosenVotes) {
    if (kv.second > bestCnt) {
      bestCnt = kv.second;
      out.charKey = kv.first;
      out.charDisplay = chosenDisp.at(kv.first);
    }
  }
  // Variant forms (ult/boss) share the base character's texture paths; if any
  // target explicitly hits a distinct form whose base won the raw vote count,
  // classify the mod under that form so it never collides with the base group.
  if (!out.charKey.empty() && out.charKey != "other") {
    for (const auto& kv : chosenVotes) {
      if (kv.first == out.charKey) continue;
      if (SwitcherChars::IsDistinctFormVariant(kv.first) &&
          SwitcherChars::BaseCharKeyForVariant(kv.first) == out.charKey) {
        out.charKey = kv.first;
        out.charDisplay = chosenDisp.at(kv.first);
        break;
      }
    }
  }
  // Ultimate/alternate prefabs reuse the base character's asset names, so the
  // target/source token vote above collapses them onto the base group.  Studio
  // writes the authoritative character id into the export manifest; trust it.
  std::string manifestKey;
  std::wstring manifestDisplay;
  if (ManifestGrouping(iniPath, modRoot, manifestKey, manifestDisplay)) {
    out.charKey = manifestKey;
    out.charDisplay = manifestDisplay;
  }
}

}  // namespace SwitcherCore
