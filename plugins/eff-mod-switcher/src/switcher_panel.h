#ifndef PLUGINS_EFF_MOD_SWITCHER_SRC_SWITCHER_PANEL_H_
#define PLUGINS_EFF_MOD_SWITCHER_SRC_SWITCHER_PANEL_H_

#include <array>
#include <filesystem>
#include <map>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

namespace SwitcherCore {

struct ModEntry;

struct PanelOption {
  double value = 0;
  std::wstring label;
  std::filesystem::path icon;
  std::array<double, 4> uv{0, 0, 1, 1};
};

struct PanelItem {
  std::string type;
  std::string id;
  std::wstring label;
  std::string variable;
  std::string keySection;
  double defaultValue = 0;
  std::vector<PanelOption> options;
  double onValue = 1;
  double offValue = 0;
  std::filesystem::path icon;
  double min = 0;
  double max = 1;
  double step = 0;
  std::array<std::string, 3> vars;
  std::array<double, 3> defaults{};
  std::vector<std::string> variables;
};

struct PanelGroup {
  std::string id;
  std::wstring label;
  std::vector<PanelItem> items;
};

struct PanelTab {
  std::string id;
  std::wstring label;
  std::vector<PanelGroup> groups;
};

// Canvas geometry and crops are x, y, width, height. Legacy PanelOption::uv
// remains left, top, right, bottom.
using PanelRect = std::array<double, 4>;

struct PanelIcon {
  std::filesystem::path image;
  PanelRect uv{0, 0, 1, 1};
};

struct PanelLayer : PanelIcon {
  std::string id;
  PanelRect rect{};
  double opacity = 1;
  int zOrder = 0;
};

struct PanelHotspot {
  std::string id;
  PanelRect rect{};
  std::string variable;
  std::string keySection;
  std::wstring label;
  std::vector<double> values;
  double defaultValue = 0;
  std::optional<double> offValue;
  std::filesystem::path slotImage;
  std::filesystem::path hoverImage;
  std::filesystem::path icon;
  std::optional<PanelRect> iconRect;
  PanelRect uv{0, 0, 1, 1};
  std::map<double, PanelIcon> stateIcons;
  std::map<double, std::wstring> valueLabels;
};

struct PanelWidget : PanelItem {
  PanelRect rect{};
  std::optional<PanelRect> hueRect;
  std::filesystem::path trackImage;
};

struct PanelVariant;

struct PanelCanvas {
  int width = 0;
  int height = 0;
  double aspectRatio = 0;
  std::vector<PanelLayer> layers;  // Stable zOrder, back to front.
  std::vector<PanelHotspot> hotspots;
  std::vector<PanelWidget> widgets;
  std::vector<PanelVariant> variants;
};

struct PanelVariant {
  std::string variable;
  double value = 0;
  PanelCanvas canvas;
};

struct StudioPanel {
  int version = 1;
  std::wstring title;
  std::string sourceKind;
  std::filesystem::path background;
  std::vector<PanelTab> tabs;
  std::optional<PanelCanvas> canvas;
};

// Cycle in presentation order, not sorted EFF value order. Negative = reverse.
double CyclePanelValue(const PanelHotspot& hotspot, double current, int direction);
double CyclePanelValue(const PanelItem& item, double current, int direction);
// Returns the one representative icon, or nullptr for text-only or distinct art.
const PanelOption* SharedPanelIcon(const PanelItem& item);
std::wstring CleanPanelLabel(const std::wstring& label);

// Return the state-dependent canvas for a discrete control, or the base canvas
// when no variant matches the current value.
const PanelCanvas& SelectPanelCanvas(const PanelCanvas& canvas, const ModEntry& mod);

// Missing, malformed or stale panels fall back to the mod's ordinary controls.
// All non-empty image paths are absolute and validated against the INI directory.
std::optional<StudioPanel> LoadStudioPanel(const ModEntry& mod);

// Recheck immediately before lazily opening an image (the package may have moved).
bool IsSafePanelImage(const std::filesystem::path& root, const std::filesystem::path& image);

// Fallback only: callers must prefer the runtime's state.ini.
bool ReadPanelPreferences(const std::filesystem::path& file, std::string_view owner,
                          std::map<std::string, double>& out);
bool WritePanelPreferences(const std::filesystem::path& file, std::string_view owner,
                           const std::map<std::string, double>& values);

}  // namespace SwitcherCore

#endif  // PLUGINS_EFF_MOD_SWITCHER_SRC_SWITCHER_PANEL_H_
