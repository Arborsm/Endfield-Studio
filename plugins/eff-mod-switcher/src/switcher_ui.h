#ifndef PLUGINS_EFF_MOD_SWITCHER_SRC_SWITCHER_UI_H_
#define PLUGINS_EFF_MOD_SWITCHER_SRC_SWITCHER_UI_H_

#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <windowsx.h>
#include <objidl.h>
#include <gdiplus.h>

#include <filesystem>
#include <map>
#include <memory>
#include <string>
#include <utility>
#include <vector>

#include "switcher_core.h"
#include "switcher_panel.h"

#pragma comment(lib, "gdiplus.lib")
#pragma comment(lib, "user32.lib")
#pragma comment(lib, "gdi32.lib")
#pragma comment(lib, "ole32.lib")

namespace SwitcherUI {

// Dev-only: when non-empty, the next Render() also writes the frame to this PNG path.
std::wstring& DevScreenshotPath();

// The picker retains the last useful hue at grey, and saturation at black.
struct Picker {
  double hue = 0;
  double saturation = 0;
  double value = 0;
};

enum PanelAction {
  Appearance = 13, OriginalPanel, AllControls, SelectTab, Cycle, SetOption, Reset, Slider, SV, Hue,
  ToggleMultiMod,
  UiDisplayToggle, UiFoldToggle, UiThemePreset, UiSizePreset, UiDockPreset, UiResetDisplay,
  UiOpacitySlider, UiBgAlphaSlider, UiScaleSlider, UiFontScaleSlider, UiPopoverCatch
};

struct PanelView {
  std::optional<SwitcherCore::StudioPanel> panel;
  const SwitcherCore::PanelCanvas* drawnCanvas = nullptr;  // Owns the current hotspot indices.
  fs::path root;
  int tab = 0;
  PanelAction mode = Appearance;
  int parameterTab = -1;
  bool focus = false;
  std::map<const SwitcherCore::PanelItem*, Picker> pickers;
  std::map<fs::path, std::unique_ptr<Gdiplus::Bitmap>> images;

  Gdiplus::Bitmap* Image(const fs::path& path, UINT maxDim);
};

struct HitRect {
  Gdiplus::RectF rect;
  // 1=close, 2=globalToggle, 3=refresh, 4=reload, 5=charItem, 6=origSkin,
  // 7=modCard, 8=blockHotkeysToggle, 9=previewZoom, 10=switchChip,
  // 11=lightboxClose, 12=sliderTrack
  int kind = 0;
  int index = -1;
  std::string charKey;
  std::wstring folderName;
  // Panel pointers refer to the stable, UI-owned cache, never to a frame snapshot.
  PanelView* view = nullptr;
  const SwitcherCore::PanelItem* item = nullptr;
  double value = 0;
  Gdiplus::RectF track{};  // unclipped even when the hit region is scrolled out in part
  double minimum = 0;
  double maximum = 1;
};

struct ChipLayout {
  int switchIdx = 0;
  float relX = 0.0f;
  float relY = 0.0f;
  float w = 0.0f;
  float h = 26.0f;
  std::wstring title;
  std::wstring badge;
  bool isOn = false;
};

class OverlayWindow {
 public:
  static constexpr UINT kRefreshPanel = WM_APP + 1;
  static constexpr int kMinWindowWidth = 640;
  static constexpr int kMinWindowHeight = 440;
  int windowWidth = 1080;
  int windowHeight = 780;
  int expandedHeight = 780;
  static constexpr int kHeaderH = 54;
  static constexpr int kStatusH = 34;
  static constexpr int kLeftW = 216;
  static constexpr int kCharRowH = 44;
  static constexpr int kCardCols = 3;
  static constexpr float kCardGap = 12.0f;
  static constexpr float kCardImgH = 166.0f;
  static constexpr float kCardFootH = 92.0f;
  static constexpr float kCardH = kCardImgH + kCardFootH;

  SwitcherCore::Manager* mgr = nullptr;
  HWND hwnd = nullptr;
  bool visible = false;
  bool collapsed = false;
  bool appearanceOpen = false;
  int opacityPct = 96;
  int bgAlphaPct = 96;
  int themeId = 0;  // 0=Dark, 1=Glass, 2=PureBlack, 3=Light
  int uiScalePct = 100;    // 75..150
  int fontScalePct = 100;  // 80..140
  float dragStartScale = 1.0f;
  std::string selectedCharKey;
  int leftScroll = 0;
  int rightScroll = 0;
  int hoverHitIdx = -1;
  std::wstring panelHint;
  std::vector<HitRect> hits;

  // Preview lightbox state
  fs::path lightboxPath;
  std::wstring lightboxTitle;

  // Window dragging & 8-way edge resizing state
  bool dragging = false;
  int resizeEdge = 0;  // bitmask: 1=left, 2=right, 4=top, 8=bottom
  POINT dragStartScreen{};
  RECT dragStartWin{};

  // Snapshot survives hit-list rebuilds during slider / color drags.
  HitRect controlDrag;
  bool screenshotSaved = false;

  ULONG_PTR gdipToken = 0;
  std::map<std::string, Gdiplus::Bitmap*> avatarCache;
  std::map<std::wstring, Gdiplus::Bitmap*> previewCache;
  std::map<fs::path, PanelView> panelCache;

  // Load an image into a standalone memory Bitmap (scaled down to <= maxDim)
  // so zero OS file handles remain open against mod folders during folder moves.
  static Gdiplus::Bitmap* LoadBitmapUnlocked(const fs::path& filePath, UINT maxDim);

  Gdiplus::Bitmap* GetAvatarBitmap(const std::string& charKey);

  Gdiplus::Bitmap* GetPreviewBitmap(const fs::path& previewPath);

  void ClearImageCaches();

  PanelView* GetPanel(const SwitcherCore::ModEntry& mod);
  void ClearPanels();

  static const Gdiplus::FontFamily* UiFont(const Gdiplus::FontFamily& preferred);

  static void AddTopRoundedPath(Gdiplus::GraphicsPath& path, float x, float y, float w, float h,
                                float r);

  static void DrawAvatar(Gdiplus::Graphics& g, Gdiplus::Bitmap* bmp, const wchar_t* fallbackChar,
                         float x, float y, float sz, float radius, Gdiplus::Color ringColor,
                         bool activeDot);

  // Full-bleed card hero cover image (top-rounded corners, upper-center crop)
  static void DrawCardCover(Gdiplus::Graphics& g, Gdiplus::Bitmap* bmp, float x, float y, float w,
                            float h, float topRadius);

  static std::pair<std::wstring, bool> FormatSwitchBadge(const SwitcherCore::SwitchEntry& sw);

  static float LayoutSwitchChips(Gdiplus::Graphics& g, Gdiplus::Font& fChip, Gdiplus::Font& fBadge,
                                 const SwitcherCore::ModEntry& m, bool showKeyHints, float maxRowW,
                                 std::vector<ChipLayout>& outChips, float chipH = 27.0f);

  static Gdiplus::RectF ClipRectVert(const Gdiplus::RectF& r, float minY, float maxY);

  bool Create(SwitcherCore::Manager* manager, bool showNow = false);

  void Destroy();

  void SetVisible(bool show);

  void Toggle();

  void OpenLightboxForMod(const std::string& charKey, const std::wstring& folderName);

  void EnsureValidSelection();

  static void AddRoundedPath(Gdiplus::GraphicsPath& path, float x, float y, float w, float h,
                             float r);

  static void FillRoundRect(Gdiplus::Graphics& g, const Gdiplus::Brush& br, float x, float y,
                            float w, float h, float r);

  static void DrawRoundRect(Gdiplus::Graphics& g, const Gdiplus::Pen& pen, float x, float y,
                            float w, float h, float r);

  void Render();

  float UiScale() const { return static_cast<float>(std::clamp(uiScalePct, 75, 150)) / 100.0f; }
  float FontScale() const { return static_cast<float>(std::clamp(fontScalePct, 80, 140)) / 100.0f; }
  float LogicalWidth() const { return static_cast<float>(windowWidth) / UiScale(); }
  float LogicalHeight() const { return static_cast<float>(windowHeight) / UiScale(); }
  int CollapsedHeight() const;
  int EffectiveLeftWidth() const;
  int EffectiveCardCols(float rightWidth) const;
  void ApplySizePreset(int presetIdx);
  void DockWindow(int align);
  void ToggleCollapsed();
  void ResetDisplayPrefs();
  void PersistDisplayPrefs();

 private:
  int HitTest(float x, float y) const;
  int ResizeEdgeAt(float x, float y) const;
  void UpdateResizeCursor(int edge) const;
  void ClampAndMoveWindow(int x, int y, int w, int h);

  float PanelHeight(const PanelView& view, float galleryHeight) const;
  void DrawPanel(Gdiplus::Graphics& g, const Gdiplus::RectF& drawer,
                 const SwitcherCore::ModEntry& mod, PanelView& view, float clipTop,
                 float clipBottom, Gdiplus::Font& text, Gdiplus::Font& bold);
  void ApplyControlDrag(float x, float y);
  void CancelDrag();

  static LRESULT CALLBACK StaticWndProc(HWND h, UINT msg, WPARAM wp, LPARAM lp);

  LRESULT WndProc(HWND h, UINT msg, WPARAM wp, LPARAM lp);
};

}  // namespace SwitcherUI

#endif  // PLUGINS_EFF_MOD_SWITCHER_SRC_SWITCHER_UI_H_
