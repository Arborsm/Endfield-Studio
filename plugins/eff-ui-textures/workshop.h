#pragma once
#include <algorithm>
#include <array>
#include <cmath>
#include <optional>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <map>
#include <random>
#include <set>
#include <sstream>
#include <stdexcept>
#include <string>
#include <tuple>
#include <vector>

namespace Workshop {
namespace fs = std::filesystem;
using Fields = std::map<std::string, std::string>;
using Ini = std::map<std::string, Fields>;
inline void Check(bool ok, const std::string& why) {
  if (!ok) throw std::runtime_error(why);
}
inline std::string Trim(std::string text) {
  auto first = text.find_first_not_of(" \t\r\n");
  return first == std::string::npos ? "" : text.substr(first, text.find_last_not_of(" \t\r\n") - first + 1);
}
inline std::string Lower(std::string text) {
  for (auto& c : text)
    if (c >= 'A' && c <= 'Z') c = char(c + 32);
  return text;
}
inline std::string Id(const std::string& value) {
  Check(!value.empty() && value.size() <= 96 && value.front() != '.' && value.back() != '.' &&
            value.find_first_not_of("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_.") ==
                std::string::npos,
        "invalid id");
  return value;
}
inline Ini Read(const fs::path& path) {
  Check(fs::file_size(path) < 4 * 1024 * 1024, "oversized ini");
  std::ifstream f(path, std::ios::binary);
  Check(bool(f), "cannot open ini");
  Ini ini;
  Fields* fields = nullptr;
  std::string line;
  while (std::getline(f, line)) {
    if (line.compare(0, 3, "\xef\xbb\xbf") == 0) line.erase(0, 3);
    line = Trim(line);
    if (line.empty() || line.front() == ';' || line.front() == '#') continue;
    if (line.front() == '[' && line.back() == ']') {
      auto result = ini.try_emplace(line.substr(1, line.size() - 2));
      Check(result.second, "duplicate section");
      fields = &result.first->second;
    } else {
      auto at = line.find('=');
      Check(fields && at != std::string::npos, "invalid ini");
      Check(fields->emplace(Lower(Trim(line.substr(0, at))), Trim(line.substr(at + 1))).second,
            "duplicate field");
    }
  }
  return ini;
}
inline int Number(const std::string& text, int fallback = 0) {
  if (text.empty()) return fallback;
  size_t n = 0;
  auto value = std::stoi(text, &n);
  Check(n == text.size(), "invalid number");
  return value;
}
inline fs::path Child(const fs::path& root, const std::string& value) {
  auto rel = fs::u8path(value);
  Check(!rel.empty() && !rel.has_root_path() && value.find(':') == std::string::npos,
        "invalid relative path");
  auto p = root;
  for (auto& part : rel) {
    auto name = part.u8string();
    Check(!name.empty() && name.back() != '.' && name.back() != ' ', "invalid path component");
    p /= part;
    auto attr = GetFileAttributesW(p.c_str());
    Check(attr == INVALID_FILE_ATTRIBUTES || !(attr & FILE_ATTRIBUTE_REPARSE_POINT), "linked path");
  }
  return p;
}
using Quad = std::array<float, 4>;
inline std::optional<Quad> Geometry(const std::string& value, size_t count = 4) {
  if (value.empty()) return {};
  std::istringstream stream(value);
  stream.imbue(std::locale::classic());
  Quad result{};
  for (size_t i = 0; i < count; ++i) {
    if (i) Check((stream >> std::ws).get() == ',', "missing coordinate");
    Check((stream >> result.at(i)) && std::isfinite(result[i]), "invalid coordinate");
  }
  Check((stream >> std::ws).eof(), "extra coordinate");
  return result;
}
inline bool SameGeometry(const std::optional<Quad>& expected, const Quad& actual) {
  if (!expected) return true;
  for (size_t i = 0; i < 4; ++i)
    if (!std::isfinite(actual[i]) ||
        std::abs((*expected)[i] - actual[i]) > 1e-6f * std::max(1.f, std::abs(actual[i])))
      return false;
  return true;
}
struct Rule {
  std::optional<Quad> uv, border, pivot, ppu;
  Fields spec;
  std::string id, pack, revision, key, name, mode, group;
  int w = 0, h = 0, priority = 0, seconds = 10, rank = 0;
  bool control = false, shuffle = false, master = false, raw = false, legacy = false;
  std::vector<fs::path> files;
  std::vector<std::string> items;
  auto Rank() const { return std::make_tuple(!legacy, priority, control, rank); }
  std::string Identity() const { return pack + "/" + revision + "/" + id; }
};
inline std::vector<Rule> Package(const fs::path& root) {
  for (auto it = fs::recursive_directory_iterator(root); it != fs::recursive_directory_iterator(); ++it) {
    auto path = it->path();
    auto name = Lower(path.filename().u8string());
    Check(!(GetFileAttributesW(path.c_str()) & FILE_ATTRIBUTE_REPARSE_POINT), "linked file");
    Check(name != "mod.ini" && name != "mod.ini.off" && (name != "texture.ini" || path.parent_path() == root),
          "nested package");
  }
  auto ini = Read(root / L"texture.ini");
  auto mod = ini.at("Mod");
  Check(mod["format"] == "1", "unsupported format");
  std::vector<Rule> rules;
  std::set<std::string> ids;
  for (auto& [title, v] : ini) {
    if (title == "Mod") continue;
    Check(title.rfind("Texture.", 0) == 0, "unknown section");
    Rule r;
    r.id = Id(title.substr(8));
    r.pack = Id(mod["id"]);
    r.revision = mod["revision"];
    Check(ids.insert(Lower(r.id)).second, "duplicate binding");
    if (v.count("binding")) {
      auto extra = Read(Child(root, v.at("binding"))).at("Binding");
      for (auto& kv : extra) Check(v.insert(kv).second, "duplicate binding field");
    }
    if (!v["target"].empty()) Child(root, v["target"]);
    if (!r.revision.empty()) Id(r.revision);
    r.name = v["name"];
    r.w = Number(v["width"]);
    r.h = Number(v["height"]);
    Check(r.w <= 8192 && r.h <= 8192 && r.w > 0 && r.h > 0 && r.w * r.h <= 16777216, "invalid dimensions");
    r.uv = Geometry(v["uv"]);
    r.border = Geometry(v["border"]);
    r.pivot = Geometry(v["pivot"], 2);
    r.ppu = Geometry(v["ppu"], 1);
    if (r.ppu) Check(r.ppu->front() > 0, "invalid pixels per unit");
    if (r.border) {
      auto [l, b, right, t] = *r.border;
      Check(l >= 0 && right >= 0 && l + right <= r.w, "invalid horizontal border");
      Check(b >= 0 && t >= 0 && b + t <= r.h, "invalid vertical border");
    }
    r.control = v["scope"] == "control";
    r.raw = v["type"] == "RawImage";
    Check((r.raw || v["type"] == "Sprite") && !r.name.empty() && r.w > 0 && r.h > 0, "invalid target");
    Check(r.control ? (!v["page"].empty() && !v["control"].empty())
                    : (v["scope"] == "resource" && v["all"] == "1"),
          "unconfirmed scope");
    r.priority = Number(mod["priority"]);
    r.rank = Number(v["rank"]);
    r.seconds = Number(v["interval_seconds"], 10);
    r.mode = v["playback"].empty() ? "on_enter" : v["playback"];
    r.shuffle = v["order"] == "shuffle";
    Check((r.shuffle || v["order"].empty() || v["order"] == "sequential") && r.seconds >= 1 &&
              r.seconds <= 3600 && (r.mode == "on_enter" || r.mode == "interval" || r.mode == "manual"),
          "invalid playback");
    r.group = v["group"];
    r.master = r.group.empty() || v["master"] == "1";
    r.key = r.pack + "/" + (r.group.empty() ? "b/" + r.id : "g/" + Id(r.group));
    size_t n = 0;
    for (auto& kv : v)
      if (kv.first.rfind("frame.", 0) == 0) ++n;
    Check((n > 0) != bool(v.count("file")), "invalid playlist");
    std::set<std::string> items;
    for (size_t i = 1; i <= std::max<size_t>(1, n); ++i) {
      auto index = std::to_string(i);
      auto file = v.at(n ? "frame." + index : "file");
      auto item = v.count("item." + index) ? Id(v.at("item." + index)) : index;
      Check(items.insert(item).second, "duplicate item");
      r.items.push_back(item);
      if ((!r.group.empty() || n == 0) && file == "@original")
        r.files.emplace_back();
      else {
        auto path = Child(root, file);
        Check(Lower(path.extension().u8string()) == ".png", "PNG expected");
        r.files.push_back(path);
      }
    }
    r.spec = v;
    rules.push_back(std::move(r));
  }
  Check(!rules.empty(), "empty package");
  for (auto& r : rules)
    if (!r.group.empty()) {
      int masters = 0;
      for (auto& c : rules)
        if (c.key == r.key) {
          Check(c.items == r.items && c.mode == r.mode && c.seconds == r.seconds && c.shuffle == r.shuffle,
                "misaligned group");
          masters += c.master;
        }
      Check(masters == 1, "one master required");
    }
  return rules;
}
struct Player {
  std::string current;
  std::vector<std::string> bag, back, forward, previousOrder;
  std::set<std::string> invalid;
  bool visible = false, paused = false, restored = false, resuming = false, loading = false;
  ULONGLONG elapsed = 0, last = 0;
  ULONGLONG savedElapsed = 0;
  bool progressDirty = false;
  size_t Index(const Rule& r) const {
    return size_t(std::find(r.items.begin(), r.items.end(), current) - r.items.begin());
  }
  size_t Peek(const Rule& r, bool previous = false) {
    const size_t n = r.items.size();
    auto indexOf = [&](const std::string& id) {
      return invalid.count(id) ? n : size_t(std::find(r.items.begin(), r.items.end(), id) - r.items.begin());
    };
    auto& history = previous ? back : forward;
    while (!history.empty() && indexOf(history.back()) == n) history.pop_back();
    if (!history.empty()) return indexOf(history.back());
    if (r.shuffle) {
      if (previous) return n;
      while (!bag.empty() && indexOf(bag.back()) == n) bag.pop_back();
      if (bag.empty()) {
        static std::mt19937 engine(std::random_device{}());
        for (auto& item : r.items)
          if (!invalid.count(item)) bag.push_back(item);
        std::shuffle(bag.begin(), bag.end(), engine);
        const auto& lastPlayed = invalid.count(current) && !back.empty() ? back.back() : current;
        if (bag.size() > 1 && bag.back() == lastPlayed) std::swap(bag.front(), bag.back());
      }
      return bag.empty() ? n : indexOf(bag.back());
    }
    size_t index = Index(r);
    for (size_t i = 0; i < n; ++i) {
      index = index == n ? 0 : (index + (previous ? n - 1 : 1)) % n;
      if (!invalid.count(r.items[index])) return index;
    }
    return n;
  }
  bool Step(const Rule& r, bool previous = false) {
    const size_t next = Peek(r, previous);
    if (next == r.items.size()) return false;
    auto& history = previous ? back : forward;
    auto& opposite = previous ? forward : back;
    if (!invalid.count(current) && Index(r) < r.items.size() && current != r.items[next]) {
      opposite.push_back(current);
      if (opposite.size() > 256) opposite.erase(opposite.begin());
    }
    if (!history.empty())
      history.pop_back();
    else if (r.shuffle)
      bag.pop_back();
    current = r.items[next];
    elapsed = 0;
    last = 0;
    return true;
  }
  bool Reject(const Rule& r) {
    invalid.insert(current);
    return Step(r);
  }
  void Tick(const Rule& r, bool shown, ULONGLONG now) {
    if (Index(r) >= r.items.size()) {
      auto old = std::find(previousOrder.begin(), previousOrder.end(), current);
      current.clear();
      if (!r.shuffle && old != previousOrder.end()) {
        std::set<std::string> remaining(r.items.begin(), r.items.end());
        for (size_t i = 1; i < previousOrder.size(); ++i) {
          const auto& candidate =
              previousOrder[(size_t(old - previousOrder.begin()) + i) % previousOrder.size()];
          if (remaining.count(candidate)) {
            current = candidate;
            elapsed = 0;
            forward.clear();
            break;
          }
        }
      }
      if (current.empty()) Step(r);
      // An invisible first scan or a banner arriving before its master is not an entry.
      resuming = !shown;
    } else if (shown && !paused && !restored && !loading && r.items.size() > 1) {
      if (!visible && !resuming && r.mode == "on_enter") Step(r);
      if (visible && last && r.mode == "interval") {
        elapsed += now - last;
        if (elapsed >= ULONGLONG(r.seconds) * 1000) Step(r);
      }
    }
    if (previousOrder != r.items) previousOrder = r.items;
    if (shown) resuming = false;
    visible = shown;
    last = now;
  }
  void Load(const fs::path& file) {
    std::ifstream in(file);
    if (!(in >> current >> elapsed >> paused >> restored)) return;
    resuming = true;
    savedElapsed = elapsed;
    for (auto items : {&bag, &back, &forward, &previousOrder}) {
      size_t count = 0;
      in >> count;
      std::string value;
      while (count-- && items->size() < 10000 && in >> value) items->push_back(value);
    }
  }
  bool Save(const fs::path& file) {
    if (current.empty()) return false;
    fs::create_directories(file.parent_path());
    auto tmp = file;
    tmp += L".tmp";
    std::ofstream out(tmp);
    out << current << ' ' << elapsed << ' ' << paused << ' ' << restored << '\n';
    for (auto items : {&bag, &back, &forward, &previousOrder}) {
      out << items->size();
      for (auto& s : *items) out << ' ' << s;
      out << '\n';
    }
    out.close();
    if (!out || !MoveFileExW(tmp.c_str(), file.c_str(), MOVEFILE_REPLACE_EXISTING)) return false;
    savedElapsed = elapsed;
    progressDirty = false;
    return true;
  }
};
}  // namespace Workshop
