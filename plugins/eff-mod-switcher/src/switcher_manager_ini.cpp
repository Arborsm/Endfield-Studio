#include "switcher_core.h"
#include "switcher_panel.h"

#include <algorithm>
#include <charconv>
#include <cmath>
#include <fstream>
#include <iterator>
#include <limits>
#include <map>
#include <optional>
#include <set>
#include <string_view>

namespace SwitcherCore {
namespace {

std::string_view Trim(std::string_view text) {
  const size_t first = text.find_first_not_of(" \t\r");
  if (first == text.npos) return {};
  return text.substr(first, text.find_last_not_of(" \t\r") - first + 1);
}

bool ReadLine(std::ifstream& file, std::string& line, std::string_view& text) {
  if (!std::getline(file, line)) return false;
  text = line;
  if (text.substr(0, 3) == "\xef\xbb\xbf") text.remove_prefix(3);
  text = Trim(text);
  return true;
}

bool Assignment(std::string_view line, std::string_view& key, std::string_view& value) {
  if (line.empty() || line.front() == ';' || line.front() == '#') return false;
  const size_t eq = line.find('=');
  if (eq == line.npos) return false;
  key = Trim(line.substr(0, eq));
  value = Trim(line.substr(eq + 1));
  return !key.empty();
}

std::optional<double> Number(std::string_view text) {
  if (text == "true") return 1;
  if (text == "false") return 0;
  if (!text.empty() && text.front() == '+') {
    text.remove_prefix(1);
    if (!text.empty() && text.front() == '-') return {};
  }
  if (text.empty()) return {};
  double n;
  const auto end = text.data() + text.size();
  auto result = std::from_chars(text.data(), end, n);
  if (result.ec != std::errc{} || result.ptr != end || !std::isfinite(n)) return {};
  return n;
}

bool Variable(std::string_view name) {
  constexpr std::string_view letters = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_";
  return name.size() >= 2 && name.front() == '$' && name != "$dt" &&
         letters.find(name[1]) != letters.npos &&
         name.find_first_not_of("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_0123456789", 2) == name.npos;
}

std::wstring Label(std::string_view text) {
  if (text.substr(0, 5) == "EFMI_") text.remove_prefix(5);
  return Utf8ToWide(std::string(text));
}

// Collect only control declarations, never the package's mesh/material sections.
// Key, UI, Constants and Parameter may appear in any order in a Format-3 INI.
struct Declaration {
  std::string variable;
  std::wstring label;
  std::string type = "float";
  std::string uiType;
  std::optional<double> initial, minimum, maximum, uiMin, uiMax;
  bool exposed = false;
  bool derived = false;
  bool valid = true;

  void Read(std::string_view k, std::string_view v) {
    if (k == "variable") variable = v;
    else if (k == "label") label = Label(v);
    else if (k == "type") type = v;
    else if (k == "ui.type") uiType = v;
    else if (k == "public") exposed = v == "true" || v == "1";
    else if (k == "value") derived = true;
    else if (k == "default" || k == "min" || k == "max" || k == "ui.min" || k == "ui.max") {
      const auto n = Number(v);
      if (!n) valid = false;
      else if (k == "default") initial = n;
      else if (k == "min") minimum = n;
      else if (k == "max") maximum = n;
      else if (k == "ui.min") uiMin = n;
      else uiMax = n;
    }
  }
};

struct Control {
  std::optional<double> constant;
  std::optional<Declaration> parameter, shape;
  std::wstring uiLabel;
  bool cycle = false;

  double Default(double fallback) const {
    if (parameter && parameter->initial) return *parameter->initial;
    if (constant) return *constant;
    if (shape && shape->initial) return *shape->initial;
    return parameter ? 0.0 : fallback;
  }

  bool Writable() const {
    return parameter ? parameter->exposed && !parameter->derived : shape.has_value();
  }

  bool Valid(double value) const {
    if (parameter) {
      const auto& d = *parameter;
      if (d.derived || !d.valid || (d.minimum && value < *d.minimum) ||
          (d.maximum && value > *d.maximum)) return false;
      if (d.type == "bool" && value != 0 && value != 1) return false;
      if (d.type == "int" && value != std::trunc(value)) return false;
      if (d.type != "bool" && d.type != "int" && d.type != "float") return false;
    }
    return !shape || (shape->valid && value >= shape->minimum.value_or(0) &&
                      value <= shape->maximum.value_or(1));
  }

  std::wstring Display(const std::wstring& keyLabel, const std::string& fallback) const {
    if (!uiLabel.empty()) return uiLabel;
    if (!keyLabel.empty()) return keyLabel;
    if (parameter && !parameter->label.empty()) return parameter->label;
    if (shape && !shape->label.empty()) return shape->label;
    return Utf8ToWide(fallback);
  }

  void AddInput(ModEntry& out) const {
    if (cycle || !Writable()) return;
    const auto& d = parameter ? *parameter : *shape;
    const double initial = Default(0);
    if (!Valid(initial)) return;
    if (d.type == "bool") {
      if (!Valid(0) || !Valid(1)) return;
      SwitchEntry sw;
      sw.variable = d.variable;
      sw.label = Display({}, d.variable);
      sw.direct = true;
      sw.values = {0, 1};
      sw.defaultVal = sw.currentVal = initial;
      out.switches.push_back(std::move(sw));
      return;
    }
    SliderEntry sl;
    sl.variable = d.variable;
    sl.label = Display({}, d.variable);
    sl.type = d.type;
    sl.uiType = d.uiType.empty() ? "slider" : d.uiType;
    sl.minimum = d.uiMin.value_or(d.minimum.value_or(0));
    sl.maximum = d.uiMax.value_or(d.maximum.value_or(std::max(1.0, initial)));
    sl.hardMinimum = d.minimum.value_or(std::numeric_limits<double>::lowest());
    sl.hardMaximum = d.maximum.value_or(std::numeric_limits<double>::max());
    if (shape) {
      sl.hardMinimum = std::max(sl.hardMinimum, shape->minimum.value_or(0));
      sl.hardMaximum = std::min(sl.hardMaximum, shape->maximum.value_or(1));
      if (!d.minimum && !d.uiMin) sl.minimum = sl.hardMinimum;
      if (!d.maximum && !d.uiMax) sl.maximum = sl.hardMaximum;
    }
    if (sl.minimum >= sl.maximum || sl.minimum < sl.hardMinimum || sl.maximum > sl.hardMaximum ||
        (sl.type == "int" && std::ceil(sl.minimum) > std::floor(sl.maximum))) return;
    sl.defaultVal = sl.currentVal = initial;
    out.sliders.push_back(std::move(sl));
  }
};

bool ParseTargets(std::string_view value, std::vector<double>& targets) {
  std::set<double> seen;
  for (;;) {
    const size_t pos = value.find(',');
    const auto n = Number(Trim(value.substr(0, pos)));
    if (!n || !seen.insert(*n).second) return false;
    targets.push_back(*n);
    if (pos == value.npos) return true;
    value.remove_prefix(pos + 1);
  }
}

bool StateOwnerMatches(std::string_view tag, const std::string& owner) {
  if (owner.empty() || tag == owner) return true;
  // Legacy EFF used the installed ID. The directory hash can change after a move.
  constexpr std::string_view marker = "_INSTANCE_";
  if (tag.size() != owner.size() + marker.size() + 64 || tag.substr(0, owner.size()) != owner ||
      tag.substr(owner.size(), marker.size()) != marker) return false;
  return tag.find_first_not_of("0123456789ABCDEFabcdef", tag.size() - 64) == tag.npos;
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

bool Manager::LoadModStateIni(const fs::path& stateIniPath, ModEntry& out, bool polling) {
  std::error_code ec;
  const auto modified = fs::last_write_time(stateIniPath, ec);
  const bool fallback = ec == std::errc::no_such_file_or_directory && !polling;
  if (!fallback && (ec || modified == out.stateWriteTime)) return false;
  const auto preferences = stateIniPath.parent_path() / L"studio_preferences.json";
  std::map<std::string, double> values;
  std::ifstream file;
  if (fallback) {
    if (!ReadPanelPreferences(preferences, out.modId, values)) return false;
  } else {
    file.open(stateIniPath, std::ios::binary);
    if (!file) return false;
  }
  std::string line;
  std::string_view text, key, value;
  bool inValues = false, inSettings = false, tagged = false;
  bool keysEnabled = out.keySwitchEnabled;
  constexpr std::string_view tag = "; EFF Mod ID: ";
  while (!fallback && ReadLine(file, line, text)) {
    if (text.substr(0, tag.size()) == tag) {
      if (tagged || !StateOwnerMatches(text.substr(tag.size()), out.modId)) return false;
      tagged = true;
    } else if (!text.empty() && text.front() == '[') {
      inValues = text == "[Values]";
      inSettings = text == "[Settings]";
    } else if (Assignment(text, key, value)) {
      if (inValues && Variable(key)) {
        if (auto n = Number(value)) values.emplace(key, *n);
      } else if (inSettings && key == "key_switch_enabled") {
        if (value == "true" || value == "1") keysEnabled = true;
        if (value == "false" || value == "0") keysEnabled = false;
      }
    }
  }
  if (file.bad()) return false;
  if (!fallback) {
    out.stateWriteTime = modified;
    if (polling && fs::is_regular_file(stateIniPath.parent_path() / L"studio_panel.json", ec)) {
      WritePanelPreferences(preferences, out.modId, values);
    }
  }
  bool changed = keysEnabled != out.keySwitchEnabled;
  out.keySwitchEnabled = keysEnabled;
  auto update = [&](auto& entry, double n) {
    if (entry.currentVal != n) {
      entry.currentVal = n;
      changed = true;
    }
  };
  for (auto& sw : out.switches) {
    const auto it = values.find(sw.variable);
    if (it == values.end()) continue;
    if (sw.type == "cycle" &&
        std::find(sw.values.begin(), sw.values.end(), it->second) == sw.values.end()) continue;
    update(sw, it->second);
  }
  for (auto& sl : out.sliders) {
    const auto it = values.find(sl.variable);
    if (it == values.end()) continue;
    const double n = it->second;
    if (n < sl.hardMinimum || n > sl.hardMaximum || (sl.type == "int" && n != std::trunc(n))) continue;
    update(sl, n);
  }
  return changed;
}

void Manager::ParseModIni(const fs::path& iniPath, const fs::path& modRoot,
                          const std::wstring& folderName, ModEntry& out) {
  out.charKey = "other";
  out.charDisplay = SwitcherI18n::tr("core.other");
  out.displayName = folderName;
  out.iniPath = iniPath;
  std::ifstream file(iniPath, std::ios::binary);
  if (!file) return;

  std::map<std::string, int> targetVotes, sourceVotes;
  std::map<std::string, std::wstring> voteDisplay, srcDisplay;
  std::map<std::string, Control> controls;
  std::vector<Control*> order;
  std::string section;
  Declaration decl;
  SwitchEntry sw;
  bool validKey = true;
  enum class Kind { Other, Mod, Constants, Parameter, Shape, Key, UI } kind = Kind::Other;
  auto flush = [&] {
    if (kind == Kind::Key) {
      if (validKey && !sw.variable.empty() && !sw.keyExpr.empty() &&
          ((sw.type == "cycle" && sw.values.size() >= 2) ||
           (sw.type == "press" && sw.values.size() == 1))) {
        out.switches.push_back(std::move(sw));
      }
      sw = {};
      validKey = true;
    } else if (kind == Kind::Parameter || kind == Kind::Shape || kind == Kind::UI) {
      if (Variable(decl.variable)) {
        auto& c = controls[decl.variable];
        if (kind == Kind::UI) {
          if (!decl.label.empty()) c.uiLabel = std::move(decl.label);
        } else {
          if (!c.parameter && !c.shape) order.push_back(&c);
          (kind == Kind::Parameter ? c.parameter : c.shape) = std::move(decl);
        }
      }
      decl = {};
    }
  };

  std::string line;
  std::string_view text, key, value;
  while (ReadLine(file, line, text)) {
    if (text.size() >= 2 && text.front() == '[' && text.back() == ']') {
      flush();
      section = Trim(text.substr(1, text.size() - 2));
      if (section == "Mod") kind = Kind::Mod;
      else if (section == "Constants") kind = Kind::Constants;
      else if (section.rfind("Parameter", 0) == 0) kind = Kind::Parameter;
      else if (section.rfind("ShapeControl", 0) == 0 || section.rfind("Control", 0) == 0) kind = Kind::Shape;
      else if (section.rfind("UI", 0) == 0) kind = Kind::UI;
      else if (section.rfind("Key", 0) == 0) {
        kind = Kind::Key;
        sw.section = section;
      } else kind = Kind::Other;
      continue;
    }
    if (!Assignment(text, key, value)) continue;
    if (kind == Kind::Mod) {
      if (key == "id") out.modId = value;
      else if (key == "key_switch_enabled") out.keySwitchEnabled = value != "0" && value != "false";
    } else if (kind == Kind::Constants) {
      if (key.substr(0, 8) == "persist ") key = Trim(key.substr(8));
      if (Variable(key)) controls[std::string(key)].constant = Number(value);
    } else if (kind == Kind::Key) {
      if (key == "key") sw.keyExpr = value;
      else if (key == "type") sw.type = value;
      else if (key == "label") sw.label = Label(value);
      else if (key.front() == '$') {
        validKey = sw.variable.empty() && Variable(key) && ParseTargets(value, sw.values);
        sw.variable = key;
      }
    } else if (kind == Kind::Parameter || kind == Kind::Shape || kind == Kind::UI) {
      decl.Read(key, value);
    }
    if (kind == Kind::Other || kind == Kind::Mod) {
      const bool target = key == "target.path" || key == "target.asset";
      if (!target && key != "source.path" && key != "source.asset") continue;
      std::string k;
      std::wstring disp;
      if (SwitcherChars::MatchTokenInPath(SwitcherChars::ToLowerAscii(std::string(value)), k, disp)) {
        (target ? targetVotes : sourceVotes)[k]++;
        (target ? voteDisplay : srcDisplay)[k] = disp;
      }
    }
  }
  flush();
  size_t count = 0;
  for (auto& entry : out.switches) {
    auto& c = controls[entry.variable];
    entry.defaultVal = entry.currentVal = c.Default(entry.values.front());
    if (!c.Valid(entry.defaultVal) || !std::all_of(entry.values.begin(), entry.values.end(),
        [&](double n) { return c.Valid(n); })) continue;
    if (entry.type == "cycle") {
      if (std::find(entry.values.begin(), entry.values.end(), entry.defaultVal) == entry.values.end())
        continue;
      c.cycle = true;
    }
    entry.direct = c.Writable();
    entry.label = c.Display(entry.label, entry.section);
    if (&entry != &out.switches[count]) out.switches[count] = std::move(entry);
    ++count;
  }
  out.switches.resize(count);
  for (const auto* c : order) c->AddInput(out);
  out.switchCount = static_cast<int>(out.switches.size());
  const auto root = iniPath.parent_path();
  out.rootUtf8 = WideToUtf8(root.wstring());
  out.runtimeInstanceId = EffControlApi::InstalledInstanceId(out.modId, root);
  if (!out.switches.empty() || !out.sliders.empty()) LoadModStateIni(root / L"state.ini", out, false);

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
