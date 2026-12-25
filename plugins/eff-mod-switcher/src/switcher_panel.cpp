#include "switcher_panel.h"

#include <algorithm>
#include <charconv>
#include <cmath>
#include <initializer_list>
#include <map>
#include <memory>
#include <set>
#include <string_view>

#include "switcher_core.h"

namespace SwitcherCore {
namespace {

constexpr size_t kMaxBytes = 512 * 1024;
constexpr size_t kMaxTabs = 16;
constexpr size_t kMaxGroups = 64;
constexpr size_t kMaxItems = 256;
constexpr size_t kMaxImages = 128;
constexpr size_t kMaxOptions = 128;
constexpr size_t kMaxVariants = 16;
constexpr size_t kMaxTextBytes = 1024;
constexpr size_t kMaxPreferences = 4096;

struct InvalidPanel {};

void Require(bool valid) {
  if (!valid) throw InvalidPanel{};
}

// Schema-driven JSON reader. The optional canvas is first isolated as a view
// so its field order, image budget or errors cannot affect legacy controls.
class Json {
 public:
  explicit Json(std::string_view input) : input_(input) {}

  bool Done() {
    Space();
    return input_.empty();
  }

  void VersionOne() {
    Space();
    Require(Eat('1'));  // Only the integer literal 1, not "1", 1.0 or 1e0.
  }

  std::string String(bool decode = true) {
    Space();
    Require(Eat('"'));
    std::string text;
    while (!Eat('"')) {
      if (decode) Require(text.size() < kMaxTextBytes);
      const char c = Next();
      Require(static_cast<unsigned char>(c) >= 0x20);
      if (c != '\\') {
        if (decode) text += c;
        continue;
      }
      const char escaped = Next();
      if (!decode) {
        if (escaped == 'u') HexUnit();
        else Require(std::string_view("\"/\\bfnrt").find(escaped) != std::string_view::npos);
        continue;
      }
      switch (escaped) {
        case '"': case '/': case '\\': text += escaped; break;
        case 'b': text += '\b'; break;
        case 'f': text += '\f'; break;
        case 'n': text += '\n'; break;
        case 'r': text += '\r'; break;
        case 't': text += '\t'; break;
        case 'u': AppendUnicode(text); break;
        default: throw InvalidPanel{};
      }
    }
    Require(text.size() <= kMaxTextBytes);
    return text;
  }

  std::string Text() {
    auto text = String();
    Require(text.find_first_not_of(' ') != std::string::npos);
    for (unsigned char c : text) Require(c >= 0x20);
    return text;
  }

  double Number() {
    const auto token = NumericToken();
    double value = 0;
    const auto result = std::from_chars(token.data(), input_.data(), value);
    Require(result.ec == std::errc{} && result.ptr == input_.data() && std::isfinite(value));
    return value;
  }

  int Integer() {
    const auto token = NumericToken();
    int value = 0;
    const auto result = std::from_chars(token.data(), input_.data(), value);
    Require(result.ec == std::errc{} && result.ptr == input_.data());
    return value;
  }

  std::string_view Value() {
    Space();
    const auto start = input_;
    SkipValue(0);
    return start.substr(0, start.size() - input_.size());
  }

  struct Fields {
    std::set<std::string, std::less<>> keys;

    void Expect(std::initializer_list<const char*> required,
                std::initializer_list<const char*> optional = {}) const {
      for (const char* key : required) Require(keys.count(key) != 0);
      size_t count = required.size();
      for (const char* key : optional) count += keys.count(key);
      Require(keys.size() == count);
    }
  };

  template <typename Read>
  Fields Object(Read read) {
    Space();
    Require(Eat('{'));
    Fields fields;
    Space();
    if (Eat('}')) return fields;
    do {
      const auto field = fields.keys.emplace(String());
      Require(field.second);
      Space();
      Require(Eat(':'));
      read(*field.first);
      Space();
    } while (Eat(','));
    Require(Eat('}'));
    return fields;
  }

  template <typename Read>
  size_t Array(size_t limit, Read read, bool allowEmpty = false) {
    Space();
    Require(Eat('['));
    Space();
    if (allowEmpty && Eat(']')) return 0;
    size_t count = 0;
    do {
      Require(count < limit);
      read(count++);
      Space();
    } while (Eat(','));
    Require(Eat(']'));
    return count;
  }

  template <size_t N>
  void Numbers(std::array<double, N>& values) {
    Require(Array(N, [&](size_t i) { values[i] = Number(); }) == N);
  }

 private:
  std::string_view input_;

  char Next() {
    Require(!input_.empty());
    const char c = input_.front();
    input_.remove_prefix(1);
    return c;
  }

  bool Eat(char c) {
    if (input_.empty() || input_.front() != c) return false;
    input_.remove_prefix(1);
    return true;
  }

  void Space() {
    while (Eat(' ') || Eat('\t') || Eat('\r') || Eat('\n')) {}
  }

  void Digits() {
    const auto start = input_.size();
    while (!input_.empty() && input_.front() >= '0' && input_.front() <= '9') {
      input_.remove_prefix(1);
    }
    Require(input_.size() != start);
  }

  std::string_view NumericToken() {
    Space();
    const auto start = input_;
    Eat('-');
    if (!Eat('0')) Digits();
    if (Eat('.')) Digits();
    if (Eat('e') || Eat('E')) {
      if (!Eat('-')) Eat('+');
      Digits();
    }
    return start.substr(0, start.size() - input_.size());
  }

  // Skip valid JSON syntax only, never build an arbitrary object tree. The
  // second pass enforces text length, Unicode, uniqueness and numeric ranges.
  void SkipValue(unsigned depth) {
    Space();
    Require(depth <= 64 && !input_.empty());
    const bool object = Eat('{');
    if (object || Eat('[')) {
      const char end = object ? '}' : ']';
      Space();
      if (Eat(end)) return;
      do {
        if (object) {
          String(false);
          Space();
          Require(Eat(':'));
        }
        SkipValue(depth + 1);
        Space();
      } while (Eat(','));
      Require(Eat(end));
    } else if (input_.front() == '"') {
      String(false);
    } else if (input_.substr(0, 4) == "null" || input_.substr(0, 4) == "true") {
      input_.remove_prefix(4);
    } else if (input_.substr(0, 5) == "false") {
      input_.remove_prefix(5);
    } else {
      NumericToken();
    }
  }

  wchar_t HexUnit() {
    unsigned value = 0;
    for (int i = 0; i < 4; ++i) {
      const char c = Next();
      value *= 16;
      if (c >= '0' && c <= '9') value += c - '0';
      else if (c >= 'a' && c <= 'f') value += c - 'a' + 10;
      else if (c >= 'A' && c <= 'F') value += c - 'A' + 10;
      else throw InvalidPanel{};
    }
    return static_cast<wchar_t>(value);
  }

  void AppendUnicode(std::string& text) {
    wchar_t units[2] = {HexUnit(), 0};
    Require(units[0] != 0 && !(units[0] >= 0xdc00 && units[0] <= 0xdfff));
    if (units[0] >= 0xd800 && units[0] <= 0xdbff) {
      Require(Eat('\\') && Eat('u'));
      units[1] = HexUnit();
      Require(units[1] >= 0xdc00 && units[1] <= 0xdfff);
    }
    char bytes[4];
    const int n = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, units, units[1] ? 2 : 1,
                                      bytes, sizeof(bytes), nullptr, nullptr);
    Require(n > 0);
    text.append(bytes, static_cast<size_t>(n));
  }
};

// Windows junctions and other reparse points must be rejected as well as
// symlinks. Check each component before walking through it.
bool PlainPath(const fs::path& path, bool directory) {
  const DWORD attr = GetFileAttributesW(path.c_str());
  return attr != INVALID_FILE_ATTRIBUTES &&
         !(attr & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DEVICE)) &&
         ((attr & FILE_ATTRIBUTE_DIRECTORY) != 0) == directory;
}

class PanelReader {
 public:
  PanelReader(std::string_view text, const fs::path& root, const ModEntry& mod)
      : json_(text), root_(root), mod_(mod) {}

  StudioPanel Read() {
    StudioPanel panel;
    std::string_view canvas;
    json_.Object([&](const std::string& key) {
      if (key == "version") json_.VersionOne();
      else if (key == "title") panel.title = Utf8ToWide(json_.Text());
      else if (key == "sourceKind") panel.sourceKind = json_.Text();
      else if (key == "background") panel.background = Image();
      else if (key == "tabs") Children(panel.tabs, kMaxTabs);
      else if (key == "canvas") canvas = json_.Value();
      else throw InvalidPanel{};
    }).Expect({"version", "title", "sourceKind", "tabs"}, {"background", "canvas"});
    Require(json_.Done() && panel.sourceKind == "efmi_ui_panel" && hasControl_);
    if (!canvas.empty()) {
      json_ = Json(canvas);
      try {
        ReadCanvas(panel.canvas.emplace());
        Require(json_.Done());
      } catch (const InvalidPanel&) {
        panel.canvas.reset();
      }
    }
    return panel;
  }

 private:
  Json json_;
  const fs::path& root_;
  const ModEntry& mod_;
  size_t groups_ = 0;
  size_t items_ = 0;
  bool hasControl_ = false;
  std::map<std::string, fs::path> images_;

  fs::path Image() {
    auto name = json_.Text();
    const auto cached = images_.find(name);
    if (cached != images_.end()) return cached->second;
    Require(images_.size() < kMaxImages && name.compare(0, 3, "ui/") == 0);
    Require(name.find('\\') == std::string::npos && name.find("//") == std::string::npos);
    const auto path = root_ / Utf8ToWide(name);
    Require(IsSafePanelImage(root_, path));
    images_.emplace(std::move(name), path);
    return path;
  }

  template <typename Child>
  void Children(std::vector<Child>& children, size_t limit, bool allowEmpty = false) {
    json_.Array(limit, [&](size_t) {
      Child child;
      ReadChild(child);
      for (const auto& sibling : children) Require(child.id != sibling.id);
      children.push_back(std::move(child));
    }, allowEmpty);
  }

  void ReadChild(PanelTab& tab) {
    json_.Object([&](const std::string& key) {
      if (key == "id") tab.id = json_.Text();
      else if (key == "label") tab.label = Utf8ToWide(json_.Text());
      else if (key == "groups") Children(tab.groups, kMaxGroups);
      else throw InvalidPanel{};
    }).Expect({"id", "label", "groups"});
  }

  void ReadChild(PanelGroup& group) {
    Require(++groups_ <= kMaxGroups);
    json_.Object([&](const std::string& key) {
      if (key == "id") group.id = json_.Text();
      else if (key == "label") group.label = Utf8ToWide(json_.Text());
      else if (key == "items") Children(group.items, kMaxItems);
      else throw InvalidPanel{};
    }).Expect({"id", "label", "items"});
  }

  PanelOption Option() {
    PanelOption option;
    const auto fields = json_.Object([&](const std::string& key) {
      if (key == "value") option.value = json_.Number();
      else if (key == "label") option.label = CleanPanelLabel(Utf8ToWide(json_.Text()));
      else if (key == "icon") option.icon = Image();
      else if (key == "uv") json_.Numbers(option.uv);
      else throw InvalidPanel{};
    });
    fields.Expect({"value", "label"}, {"icon", "uv"});
    Require(!option.icon.empty() || !fields.keys.count("uv"));
    const auto& uv = option.uv;
    Require(0 <= uv[0] && uv[0] < uv[2] && uv[2] <= 1 &&
            0 <= uv[1] && uv[1] < uv[3] && uv[3] <= 1);
    return option;
  }

  static std::set<double> CycleDomain(const SwitchEntry& sw) {
    // The option order can differ from cycle order. Each distinct value must
    // be reachable exactly once, and the default must be reachable too.
    std::set<double> remaining;
    for (double value : sw.values) {
      Require(std::isfinite(value));
      remaining.insert(value);
      Require(remaining.size() <= kMaxOptions);
    }
    Require(remaining.size() >= 2 && remaining.count(sw.defaultVal) != 0);
    return remaining;
  }

  template <typename Item>
  std::set<double> SwitchDomain(const Item& item) const {
    const auto sw = std::find_if(mod_.switches.begin(), mod_.switches.end(), [&](const auto& s) {
      return s.variable == item.variable && s.section == item.keySection;
    });
    Require(sw != mod_.switches.end() && sw->type == "cycle" && item.defaultValue == sw->defaultVal);
    return CycleDomain(*sw);
  }

  void CheckSwitch(const PanelItem& item) const {
    auto remaining = SwitchDomain(item);
    if (item.type == "toggle") {
      Require(remaining.erase(item.offValue) && remaining.erase(item.onValue));
    } else {
      Require(!item.keySection.empty());
      for (const auto& option : item.options) Require(remaining.erase(option.value) != 0);
    }
    Require(remaining.empty());
  }

  void CheckSlider(const PanelItem& item, const std::string& variable, double initial) const {
    const auto sl = std::find_if(mod_.sliders.begin(), mod_.sliders.end(),
                                 [&](const auto& s) { return s.variable == variable; });
    Require(sl != mod_.sliders.end() && (item.type != "color_rgb" || sl->type != "int") &&
            sl->minimum == item.min && sl->maximum == item.max &&
            sl->defaultVal == initial && item.min < item.max && std::isfinite(item.max - item.min) &&
            item.min <= initial && initial <= item.max);
  }

  void ResetVariables(PanelItem& item) {
    json_.Array(kMaxItems, [&](size_t) {
      auto variable = json_.Text();
      Require(std::find(item.variables.begin(), item.variables.end(), variable) ==
              item.variables.end());
      const auto matches = [&](const auto& s) { return s.variable == variable; };
      Require(std::any_of(mod_.switches.begin(), mod_.switches.end(), [&](const auto& sw) {
                return matches(sw) && sw.type == "cycle";
              }) || std::any_of(mod_.sliders.begin(), mod_.sliders.end(), matches));
      item.variables.push_back(std::move(variable));
    });
  }

  void ReadChild(PanelItem& item) {
    Require(++items_ <= kMaxItems);
    ReadItem(item, nullptr);
  }

  void ReadChild(PanelWidget& widget) { ReadItem(widget, &widget); }

  void ReadItem(PanelItem& item, PanelWidget* widget) {
    const auto fields = json_.Object([&](const std::string& key) {
      if (key == "type") item.type = json_.Text();
      else if (key == "id") item.id = json_.Text();
      else if (key == "label") item.label = CleanPanelLabel(Utf8ToWide(json_.Text()));
      else if (widget && key == "rect") widget->rect = Rect();
      else if (widget && key == "hueRect") widget->hueRect = Rect();
      else if (widget && key == "trackImage") widget->trackImage = Image();
      else if (key == "variable") item.variable = json_.Text();
      else if (key == "keySection") item.keySection = json_.String();
      else if (key == "default") item.defaultValue = json_.Number();
      else if (key == "onValue") item.onValue = json_.Number();
      else if (key == "offValue") item.offValue = json_.Number();
      else if (key == "icon") item.icon = Image();
      else if (key == "min") item.min = json_.Number();
      else if (key == "max") item.max = json_.Number();
      else if (key == "step") item.step = json_.Number();
      else if (key == "variables") ResetVariables(item);
      else if (key == "defaults") json_.Numbers(item.defaults);
      else if (key == "vars") {
        Require(json_.Array(3, [&](size_t i) { item.vars[i] = json_.Text(); }) == 3);
      } else if (key == "options") {
        json_.Array(kMaxOptions, [&](size_t) { item.options.push_back(Option()); });
      } else throw InvalidPanel{};
    });
    if (widget) Require(item.type == "slider" || item.type == "color_rgb");
    if (item.type == "reset") {
      fields.Expect({"type", "id", "label", "variables"});
      return;
    }
    if (item.type == "choice") {
      fields.Expect({"type", "id", "label", "variable", "keySection", "default", "options"});
      CheckSwitch(item);
    } else if (item.type == "toggle") {
      fields.Expect({"type", "id", "label", "variable", "default", "onValue", "offValue"},
                    {"keySection", "icon"});
      CheckSwitch(item);
    } else if (item.type == "slider") {
      if (widget) {
        fields.Expect({"type", "id", "label", "variable", "min", "max", "default", "rect"},
                      {"step", "trackImage"});
      } else {
        fields.Expect({"type", "id", "label", "variable", "min", "max", "default", "step"});
      }
      Require(!fields.keys.count("step") || item.step > 0);
      CheckSlider(item, item.variable, item.defaultValue);
    } else if (item.type == "color_rgb") {
      if (widget) {
        fields.Expect({"type", "id", "label", "vars", "defaults", "min", "max", "rect"}, {"hueRect"});
      } else {
        fields.Expect({"type", "id", "label", "vars", "defaults", "min", "max"});
      }
      Require(item.vars[0] != item.vars[1] && item.vars[0] != item.vars[2] &&
              item.vars[1] != item.vars[2]);
      for (size_t i = 0; i < 3; ++i) CheckSlider(item, item.vars[i], item.defaults[i]);
    } else throw InvalidPanel{};
    hasControl_ = true;
  }

  PanelRect Rect(bool uv = false) {
    PanelRect rect;
    json_.Numbers(rect);
    const auto [x, y, w, h] = rect;
    const double low = uv ? 0 : -0.25, high = uv ? 1 : 1.25;
    Require(w > 0 && h > 0 && x >= low && y >= low && x + w <= high && y + h <= high);
    return rect;
  }

  void ReadChild(PanelLayer& layer) {
    json_.Object([&](const std::string& key) {
      if (key == "id") layer.id = json_.Text();
      else if (key == "kind") Require(json_.Text() == "image");
      else if (key == "image") layer.image = Image();
      else if (key == "rect") layer.rect = Rect();
      else if (key == "uv") layer.uv = Rect(true);
      else if (key == "opacity") layer.opacity = json_.Number();
      else if (key == "zOrder") layer.zOrder = json_.Integer();
      else throw InvalidPanel{};
    }).Expect({"id", "kind", "image", "rect"}, {"uv", "opacity", "zOrder"});
    Require(layer.opacity >= 0 && layer.opacity <= 1);
  }

  static double StateKey(const std::string& key) {
    Require(key.find_first_of(" \t\r\n") == std::string::npos);
    Json number(key);
    const double value = number.Number();
    Require(number.Done());
    return value;
  }

  void ReadChild(PanelHotspot& spot) {
    json_.Object([&](const std::string& key) {
      if (key == "id") spot.id = json_.Text();
      else if (key == "rect") spot.rect = Rect();
      else if (key == "variable") spot.variable = json_.Text();
      else if (key == "keySection") spot.keySection = json_.String();
      else if (key == "label") spot.label = CleanPanelLabel(Utf8ToWide(json_.Text()));
      else if (key == "default") spot.defaultValue = json_.Number();
      else if (key == "offValue") spot.offValue = json_.Number();
      else if (key == "icon") spot.icon = Image();
      else if (key == "slotImage") spot.slotImage = Image();
      else if (key == "hoverImage") spot.hoverImage = Image();
      else if (key == "iconRect") spot.iconRect = Rect();
      else if (key == "uv") spot.uv = Rect(true);
      else if (key == "values") {
        json_.Array(kMaxOptions, [&](size_t) { spot.values.push_back(json_.Number()); });
      } else if (key == "valueLabels") {
        json_.Object([&](const std::string& state) {
          Require(spot.valueLabels.size() < kMaxOptions &&
                  spot.valueLabels.emplace(StateKey(state), Utf8ToWide(json_.Text())).second);
        });
      } else if (key == "stateIcons") {
        json_.Object([&](const std::string& state) {
          Require(spot.stateIcons.size() < kMaxOptions);
          auto entry = spot.stateIcons.try_emplace(StateKey(state));
          Require(entry.second);
          auto& icon = entry.first->second;
          json_.Object([&](const std::string& field) {
            if (field == "image") icon.image = Image();
            else if (field == "uv") icon.uv = Rect(true);
            else throw InvalidPanel{};
          }).Expect({"image"}, {"uv"});
        });
      } else throw InvalidPanel{};
    }).Expect({"id", "rect", "variable", "label", "values", "default"},
              {"keySection", "offValue", "icon", "iconRect", "slotImage", "hoverImage", "uv",
               "stateIcons", "valueLabels"});
    auto remaining = SwitchDomain(spot);
    if (spot.offValue) Require(remaining.count(*spot.offValue));
    for (const auto& entry : spot.stateIcons) Require(remaining.count(entry.first));
    for (const auto& entry : spot.valueLabels) Require(remaining.count(entry.first));
    for (double value : spot.values) Require(remaining.erase(value));
    Require(remaining.empty());
  }

  void ReadVariants(PanelCanvas& canvas) {
    json_.Array(kMaxVariants, [&](size_t) {
      auto& variant = canvas.variants.emplace_back();
      json_.Object([&](const std::string& key) {
        if (key == "variable") variant.variable = json_.Text();
        else if (key == "value") variant.value = json_.Number();
        else if (key == "canvas") ReadCanvas(variant.canvas, false);
        else throw InvalidPanel{};
      }).Expect({"variable", "value", "canvas"});
    });
    const auto& selector = canvas.variants.front().variable;
    const auto sw = std::find_if(mod_.switches.begin(), mod_.switches.end(), [&](const auto& s) {
      return s.variable == selector && s.type == "cycle";
    });
    Require(sw != mod_.switches.end());
    auto remaining = CycleDomain(*sw);
    remaining.erase(sw->defaultVal);
    for (const auto& variant : canvas.variants) {
      Require(variant.variable == selector && remaining.erase(variant.value));
    }
  }

  void ReadCanvas(PanelCanvas& canvas, bool allowVariants = true) {
    json_.Object([&](const std::string& key) {
      if (key == "width") canvas.width = json_.Integer();
      else if (key == "height") canvas.height = json_.Integer();
      else if (key == "aspectRatio") canvas.aspectRatio = json_.Number();
      else if (key == "layers") Children(canvas.layers, kMaxItems, true);
      else if (key == "hotspots") Children(canvas.hotspots, kMaxItems);
      else if (key == "widgets") Children(canvas.widgets, kMaxItems, true);
      else if (key == "variants" && allowVariants) ReadVariants(canvas);
      else throw InvalidPanel{};
    }).Expect({"width", "height", "aspectRatio", "layers", "hotspots"}, {"widgets", "variants"});
    Require(canvas.width >= 1 && canvas.width <= 16384 &&
            canvas.height >= 1 && canvas.height <= 16384 &&
            (canvas.hotspots.size() >= 2 || !canvas.layers.empty() || !canvas.widgets.empty()));
    const double ratio = static_cast<double>(canvas.width) / canvas.height;
    Require(0.99 * ratio <= canvas.aspectRatio && canvas.aspectRatio <= 1.01 * ratio);
    std::stable_sort(canvas.layers.begin(), canvas.layers.end(),
                     [](const auto& a, const auto& b) { return a.zOrder < b.zOrder; });
  }
};

bool Utf8(std::string_view text) {
  return !text.empty() && text.size() <= kMaxBytes &&
         MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, text.data(),
                             static_cast<int>(text.size()), nullptr, 0) != 0;
}

// Check the opened file itself, without following a link substituted between
// the directory lookup and CreateFile. Deny concurrent writes while reading.
bool ReadJsonFile(const fs::path& file, std::string& text) {
  if (!PlainPath(file.parent_path(), true)) return false;
  HANDLE handle = CreateFileW(file.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING,
                              FILE_FLAG_OPEN_REPARSE_POINT, nullptr);
  if (handle == INVALID_HANDLE_VALUE) return false;
  std::unique_ptr<void, decltype(&CloseHandle)> close(handle, CloseHandle);
  BY_HANDLE_FILE_INFORMATION info{};
  if (!GetFileInformationByHandle(handle, &info) ||
      (info.dwFileAttributes & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DIRECTORY |
                                FILE_ATTRIBUTE_DEVICE)) ||
      info.nFileSizeHigh || !info.nFileSizeLow || info.nFileSizeLow > kMaxBytes) return false;
  text.resize(info.nFileSizeLow);
  DWORD count = 0;
  return ReadFile(handle, text.data(), info.nFileSizeLow, &count, nullptr) &&
         count == info.nFileSizeLow && Utf8(text);
}

bool PreferenceName(std::string_view name) {
  constexpr std::string_view letters = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_";
  return name.size() >= 2 && name.size() <= kMaxTextBytes && name.front() == '$' &&
         letters.find(name[1]) != letters.npos &&
         name.find_first_not_of("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_0123456789", 2) ==
             name.npos;
}

bool ParsePreferences(const fs::path& file, std::string_view owner,
                      std::map<std::string, double>* values) {
  std::string text;
  if (!ReadJsonFile(file, text)) return false;
  Json json(text);
  try {
    json.Object([&](const std::string& field) {
      if (field == "version") json.VersionOne();
      else if (field == "modId") Require(json.Text() == owner);
      else if (field == "values") {
        size_t count = 0;
        json.Object([&](const std::string& name) {
          Require(++count <= kMaxPreferences && PreferenceName(name));
          const double value = json.Number();
          if (values) values->emplace(name, value);
        });
      } else throw InvalidPanel{};
    }).Expect({"version", "modId", "values"});
    return json.Done();
  } catch (const InvalidPanel&) {
    return false;
  }
}

template <typename ValueAt>
double CycleValue(size_t count, double current, int direction, ValueAt value) {
  const bool reverse = direction < 0;
  for (size_t i = 0; i < count; ++i) {
    if (current == value(i)) return value((i + (reverse ? count - 1 : 1)) % count);
  }
  return value(reverse ? count - 1 : 0);
}

}  // namespace

const PanelCanvas& SelectPanelCanvas(const PanelCanvas& canvas, const ModEntry& mod) {
  if (canvas.variants.empty()) return canvas;
  const auto& selector = canvas.variants.front().variable;
  for (const auto& sw : mod.switches) {
    if (sw.variable != selector || sw.type != "cycle") continue;
    for (const auto& variant : canvas.variants) {
      if (variant.value == sw.currentVal) return variant.canvas;
    }
    break;
  }
  return canvas;
}

double CyclePanelValue(const PanelHotspot& spot, double current, int direction) {
  return CycleValue(spot.values.size(), current, direction, [&](size_t i) { return spot.values[i]; });
}

double CyclePanelValue(const PanelItem& item, double current, int direction) {
  if (item.type == "toggle") return current == item.onValue ? item.offValue : item.onValue;
  return CycleValue(item.options.size(), current, direction,
                    [&](size_t i) { return item.options[i].value; });
}

const PanelOption* SharedPanelIcon(const PanelItem& item) {
  const PanelOption* first = nullptr;
  for (const auto& option : item.options) {
    if (option.icon.empty()) continue;
    if (!first) first = &option;
    else if (first->icon != option.icon || first->uv != option.uv) return nullptr;
  }
  return first;
}

std::wstring CleanPanelLabel(const std::wstring& label) {
  std::wstring_view id(label);
  if (!id.empty() && id.front() == L'$') id.remove_prefix(1);
  if (id.empty() || id.find_first_not_of(L"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_0123456789")
                        != id.npos) return label;
  for (std::wstring_view prefix : {L"swapvar_toggle_", L"efmi_shape_"}) {
    if (id.substr(0, prefix.size()) == prefix) id.remove_prefix(prefix.size());
  }
  if (id.size() > 5 && id.substr(id.size() - 5) == L"_mode") id.remove_suffix(5);
  std::wstring result;
  bool word = true;
  for (wchar_t c : id) {
    if (c == L'_') {
      word = true;
      continue;
    }
    if (word && !result.empty()) result += L' ';
    if (word && c >= L'a' && c <= L'z') c -= L'a' - L'A';
    result += c;
    word = false;
  }
  return result.empty() ? label : result;
}

bool IsSafePanelImage(const fs::path& root, const fs::path& image) {
  if (root.empty() || !image.is_absolute()) return false;
  std::error_code ec;
  fs::path path = fs::absolute(root, ec);
  if (ec || !PlainPath(path, true)) return false;
  const auto relative = image.lexically_relative(path);
  if (relative.empty() || *relative.begin() != L"ui") return false;
  const auto ext = relative.extension();
  if (_wcsicmp(ext.c_str(), L".png") && _wcsicmp(ext.c_str(), L".jpg") &&
      _wcsicmp(ext.c_str(), L".jpeg")) return false;
  for (auto it = relative.begin(); it != relative.end();) {
    const auto& part = *it;
    const auto& name = part.native();
    // Win32 strips trailing dots/spaces (including ".. ") and treats colons
    // as stream separators. Never pass such a component to a filesystem API.
    if (name.empty() || name.back() == L'.' || name.back() == L' ' ||
        name.find_first_of(L":<>\"|?*") != std::wstring::npos) return false;
    for (wchar_t c : name) if (c < 0x20) return false;
    path /= part;
    ++it;
    if (!PlainPath(path, it != relative.end())) return false;
  }
  return true;
}

std::optional<StudioPanel> LoadStudioPanel(const ModEntry& mod) {
  if (mod.iniPath.empty()) return std::nullopt;
  std::error_code ec;
  const auto root = fs::absolute(mod.iniPath, ec).parent_path();
  std::string text;
  if (ec || !ReadJsonFile(root / L"studio_panel.json", text)) return std::nullopt;
  try {
    return PanelReader(text, root, mod).Read();
  } catch (const InvalidPanel&) {
    return std::nullopt;
  }
}

bool ReadPanelPreferences(const fs::path& file, std::string_view owner,
                          std::map<std::string, double>& out) {
  std::map<std::string, double> values;
  if (!ParsePreferences(file, owner, &values)) return false;
  out.swap(values);
  return true;
}

bool WritePanelPreferences(const fs::path& file, std::string_view owner,
                           const std::map<std::string, double>& values) {
  if (owner.size() > kMaxTextBytes || !Utf8(owner) || owner.find_first_not_of(' ') == owner.npos ||
      values.size() > kMaxPreferences || !PlainPath(file.parent_path(), true)) return false;
  std::string text = R"({"version":1,"modId":")";
  for (unsigned char c : owner) {
    if (c < 0x20) return false;
    if (c == '\\' || c == '"') text += '\\';
    text += static_cast<char>(c);
  }
  text += R"(","values":{)";
  for (const auto& [name, value] : values) {
    if (!PreferenceName(name) || !std::isfinite(value)) return false;
    if (text.back() != '{') text += ',';
    text += '"';
    text += name;
    text += "\":";
    char number[32];
    auto result = std::to_chars(number, number + sizeof(number), value);
    if (result.ec != std::errc{}) return false;
    text.append(number, result.ptr);
    if (text.size() > kMaxBytes) return false;
  }
  text += "}}\n";
  if (text.size() > kMaxBytes) return false;

  // CREATE_NEW won't follow or truncate a pre-existing temporary path. Only
  // opt into replacement after validating the current file and exact owner.
  auto temp = file;
  temp += L"." + std::to_wstring(GetCurrentProcessId()) + L"." +
          std::to_wstring(GetCurrentThreadId()) + L".tmp";
  HANDLE handle = CreateFileW(temp.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_NEW,
                              FILE_ATTRIBUTE_NORMAL, nullptr);
  if (handle == INVALID_HANDLE_VALUE) return false;
  DWORD count = 0;
  bool ok = WriteFile(handle, text.data(), static_cast<DWORD>(text.size()), &count, nullptr) &&
            count == text.size() && FlushFileBuffers(handle);
  if (!CloseHandle(handle)) ok = false;
  DWORD flags = MOVEFILE_WRITE_THROUGH;
  if (ok) {
    if (GetFileAttributesW(file.c_str()) == INVALID_FILE_ATTRIBUTES) {
      ok = GetLastError() == ERROR_FILE_NOT_FOUND;
    } else {
      ok = ParsePreferences(file, owner, nullptr);
      flags |= MOVEFILE_REPLACE_EXISTING;
    }
  }
  if (ok && MoveFileExW(temp.c_str(), file.c_str(), flags)) return true;
  DeleteFileW(temp.c_str());
  return false;
}

}  // namespace SwitcherCore
