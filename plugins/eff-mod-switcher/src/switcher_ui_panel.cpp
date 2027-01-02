#include "switcher_ui.h"

#include <algorithm>
#include <cmath>
#include <cwchar>

namespace SwitcherUI {
namespace {

using Gdiplus::Color;
using Gdiplus::Graphics;
using Gdiplus::Pen;
using Gdiplus::PointF;
using Gdiplus::RectF;
using Gdiplus::SolidBrush;
using SwitcherCore::PanelItem;
using SwitcherCore::PanelRect;
using SwitcherCore::ModEntry;
using SwitcherI18n::tr;
using Rgb = std::array<double, 3>;

constexpr int kColumns = 5;
constexpr float kGap = 8;
constexpr float kHeader = 44;
constexpr float kGroup = 30;
constexpr float kSlider = 43;
constexpr float kPicker = 154;
constexpr float kCard = 90;
constexpr float kPill = 34;
constexpr float kSegment = 23;
constexpr int kSegmentColumns = 24;
constexpr float kLabel = 22;
constexpr float kTab = 34;

// Match both the generator id and its exact default wording. Author labels,
// including labels on tabs with the same ids, are never translated by guesswork.
void LocalizeGeneratedLabel(const std::string& id, std::wstring& label) {
  if (id == "outfit" && label == L"服装切换") label = tr("overlay.panel.outfit");
  if (id == "material" && label == L"调色与材质") label = tr("overlay.panel.material");
  if (id == "shape" && label == L"形态控制") label = tr("overlay.panel.shape");
  if (id == "reset_all" && label == L"恢复默认") label = tr("overlay.panel.reset_all");
}

// Distinct thumbnails (including different atlas regions) get their own cards.
// All other cycles, including text-only ones, take just one tile in the grid.
bool SingleTile(const PanelItem& item) {
  return item.type == "toggle" || (item.type == "choice" &&
      (SharedPanelIcon(item) || std::none_of(item.options.begin(), item.options.end(),
          [](const auto& option) { return !option.icon.empty(); })));
}

int SegmentRows(const PanelItem& item) {
  return (static_cast<int>(item.options.size()) + kSegmentColumns - 1) / kSegmentColumns;
}

// The same pass computes scroll extents and visits visible rows. Vary the
// column count for long labels and keep direct targets large on long cycles.
template <class Visit>
float Layout(const PanelView& view, Visit visit) {
  const auto& tabs = view.panel->tabs;
  const auto& tab = tabs[view.tab];
  float y = kHeader + kTab * ((tabs.size() + kColumns - 1) / kColumns);
  for (const auto& group : tab.groups) {
    if (tab.groups.size() == 1 && group.label == tab.label) {
      y += kGap;
    } else {
      visit(y, kGroup, &group.label, nullptr, -1, 0);
      y += kGroup;
    }
    const auto& items = group.items;
    for (size_t i = 0; i < items.size();) {
      const auto& item = items[i];
      if (item.type != "choice" && item.type != "toggle") {
        float height = item.type == "color_rgb" ? kPicker : kSlider;
        visit(y, height, nullptr, &item, -1, 0);
        y += height;
        ++i;
        continue;
      }
      const bool grid = SingleTile(item);
      size_t count = 1;
      if (grid) {
        while (i + count < items.size() && SingleTile(items[i + count])) ++count;
      } else {
        visit(y, kLabel, &item.label, nullptr, -1, 0);
        y += kLabel;
        count = item.options.size();
      }
      for (size_t first = 0; first < count;) {
        int columns = kColumns;
        bool art = false;
        int rows = 0;
        size_t end = first;
        for (; end < count && end - first < size_t(columns); ++end) {
          const auto& tile = grid ? items[i + end] : item;
          const auto& title = grid ? tile.label : tile.options[end].label;
          int width = 20;
          for (wchar_t c : title) width += c < 128 ? 8 : 14;
          if (grid) width = std::max(width, 12 + int(tile.options.size()) * 24);
          const int fit = std::max(1, 700 / width);
          if (end - first >= size_t(fit)) break;
          columns = std::min(columns, fit);
          art |= grid ? !tile.icon.empty() || SharedPanelIcon(tile) : !tile.options[end].icon.empty();
          if (grid) rows = std::max(rows, SegmentRows(tile));
        }
        const float height = (art ? kCard : kPill) + rows * kSegment;
        for (size_t j = first; j < end; ++j) {
          visit(y, height, nullptr, grid ? &items[i + j] : &item,
                grid ? -1 : static_cast<int>(j), static_cast<int>(j - first), columns);
        }
        y += height + kGap;
        first = end;
      }
      i += grid ? count : 1;
    }
  }
  return y + kGap;
}

double Fraction(double value, double low, double high) {
  return std::clamp((value - low) / (high - low), 0.0, 1.0);
}

Rgb ToRgb(const Picker& picker) {
  const double h = picker.hue * 6.0;
  const double c = picker.value * picker.saturation;
  const double x = c * (1 - std::abs(std::fmod(h, 2.0) - 1));
  const double m = picker.value - c;
  switch (static_cast<int>(h) % 6) {
    case 0: return {m + c, m + x, m};
    case 1: return {m + x, m + c, m};
    case 2: return {m, m + c, m + x};
    case 3: return {m, m + x, m + c};
    case 4: return {m + x, m, m + c};
    default: return {m + c, m, m + x};
  }
}

void FromRgb(Picker& picker, const Rgb& rgb) {
  const auto [r, g, b] = rgb;
  const double high = std::max({r, g, b});
  const double delta = high - std::min({r, g, b});
  picker.value = high;
  if (high > 0) picker.saturation = delta / high;
  if (delta == 0) return;
  double h = high == r ? (g - b) / delta : high == g ? 2 + (b - r) / delta : 4 + (r - g) / delta;
  if (h < 0) h += 6;
  // The bottom and top of the hue strip are both red. Keep the selected end.
  if (h != 0 || picker.hue < 0.5) picker.hue = h / 6;
  else picker.hue = 1;
}

Color Swatch(const Rgb& rgb) {
  auto byte = [](double c) { return static_cast<BYTE>(std::round(255 * c)); };
  return Color(255, byte(rgb[0]), byte(rgb[1]), byte(rgb[2]));
}

void DrawPicker(Graphics& g, const Picker& picker, const RectF& sv, const RectF& hue) {
  const Color white(255, 255, 255), black(0, 0, 0);
  Gdiplus::LinearGradientBrush sat(PointF(sv.X, sv.Y), PointF(sv.GetRight(), sv.Y),
                                   white, Swatch(ToRgb({picker.hue, 1, 1})));
  Gdiplus::LinearGradientBrush val(PointF(sv.X, sv.Y), PointF(sv.X, sv.GetBottom()),
                                   Color(0, 0, 0, 0), black);
  g.FillRectangle(&sat, sv);
  g.FillRectangle(&val, sv);
  const bool horizontal = hue.Width >= hue.Height;
  PointF finish = horizontal ? PointF(hue.GetRight(), hue.Y) : PointF(hue.X, hue.GetBottom());
  Gdiplus::LinearGradientBrush spectrum(PointF(hue.X, hue.Y), finish,
                                        Color(255, 0, 0), Color(255, 0, 0));
  Color colors[7];
  float stops[7];
  for (int i = 0; i <= 6; ++i) {
    stops[i] = i / 6.0f;
    colors[i] = Swatch(ToRgb({i / 6.0, 1, 1}));
  }
  spectrum.SetInterpolationColors(colors, stops, 7);
  g.FillRectangle(&spectrum, hue);
  Pen outline(black, 3.5f), marker(white, 1.8f);
  float sx = sv.X + sv.Width * static_cast<float>(picker.saturation);
  float sy = sv.GetBottom() - sv.Height * static_cast<float>(picker.value);
  float hx = hue.X + hue.Width * static_cast<float>(picker.hue);
  float hy = hue.Y + hue.Height * static_cast<float>(picker.hue);
  for (auto* pen : {&outline, &marker}) {
    g.DrawEllipse(pen, sx - 5, sy - 5, 10.0f, 10.0f);
    if (horizontal) g.DrawRectangle(pen, hx - 2, hue.Y - 2, 4.0f, hue.Height + 4);
    else g.DrawRectangle(pen, hue.X - 2, hy - 2, hue.Width + 4, 4.0f);
  }
}

constexpr PanelRect kFull{0, 0, 1, 1};

// All UVs here are xywh; legacy choice endpoints are converted at the call site.
void DrawArt(Graphics& g, Gdiplus::Bitmap& bitmap, RectF dest, const PanelRect& uv = kFull,
             bool dim = false, double opacity = 1, bool contain = false) {
  const float w = static_cast<float>(bitmap.GetWidth());
  const float h = static_cast<float>(bitmap.GetHeight());
  const float sw = w * static_cast<float>(uv[2]), sh = h * static_cast<float>(uv[3]);
  if (contain) {
    const float scale = std::min(dest.Width / sw, dest.Height / sh);
    dest.X += (dest.Width - sw * scale) / 2;
    dest.Y += (dest.Height - sh * scale) / 2;
    dest.Width = sw * scale;
    dest.Height = sh * scale;
  }
  auto draw = [&](Gdiplus::ImageAttributes* attr) {
    g.DrawImage(&bitmap, dest, w * static_cast<float>(uv[0]), h * static_cast<float>(uv[1]),
                sw, sh, Gdiplus::UnitPixel, attr);
  };
  if (!dim && opacity == 1) return draw(nullptr);
  // Blend toward luminance at 45% brightness without darkening transparent edges.
  const float red = dim ? 0.06f : 0, green = dim ? 0.18f : 0, blue = dim ? 0.03f : 0;
  const float channel = dim ? 0.18f : 1;
  Gdiplus::ColorMatrix matrix{{
      {channel + red, red, red, 0, 0}, {green, channel + green, green, 0, 0},
      {blue, blue, channel + blue, 0, 0}, {0, 0, 0, static_cast<float>(opacity), 0},
      {0, 0, 0, 0, 1}}};
  Gdiplus::ImageAttributes attr;
  attr.SetColorMatrix(&matrix);
  draw(&attr);
}

std::wstring Number(double n) {
  wchar_t buf[32];
  std::swprintf(buf, 32, L"%.5g", n);
  return buf;
}

std::wstring Progress(size_t index, size_t count) {
  return std::to_wstring(index + 1) + L"/" + std::to_wstring(count);
}

std::wstring StateTitle(const std::wstring& title, size_t index, bool off, bool binary) {
  if (title == L"Default") return tr("overlay.panel.initial");
  if (title == L"Off") return tr("common.off");
  if (title == L"On") return tr("common.on");
  if (title == L"Style " + std::to_wstring(index + 1)) {
    return SwitcherI18n::trf("overlay.panel.state", {{L"index", std::to_wstring(index + 1)}});
  }
  if (!title.empty() && title.find_first_not_of(L"+-.0123456789eE") != std::wstring::npos) {
    return title;
  }
  if (off || binary) return tr(off ? "common.off" : "common.on");
  return SwitcherI18n::trf("overlay.panel.state", {{L"index", std::to_wstring(index + 1)}});
}

bool ChoiceOff(const PanelItem& item, double value) {
  if (item.type == "toggle") return value == item.offValue;
  // Older exporters remapped negative IDs to positive EFF values, retaining
  // the original number only in the option label.
  for (const auto& opt : item.options) {
    if (opt.label == L"-1" || opt.value == -1) return value == opt.value;
  }
  return item.options.size() == 2 && value == 0;
}

bool SpotOff(const SwitcherCore::PanelHotspot& spot, double value) {
  if (spot.offValue) return value == *spot.offValue;
  if (std::find(spot.values.begin(), spot.values.end(), -1) != spot.values.end()) return value == -1;
  return spot.values.size() == 2 && value == 0;
}

struct PanelPainter {
  OverlayWindow& window;
  Graphics& g;
  const ModEntry& mod;
  PanelView& view;
  RectF clip;

  bool Hit(RectF r, PanelAction action, const PanelItem* item = nullptr, double value = 0,
           int index = -1) {
    // MinGW's RectF::Intersect rounds via INT. Keep the fractional transform
    // identical to the artwork, and retain the entire track for captured drags.
    const float x = std::max(r.X, clip.X), y = std::max(r.Y, clip.Y);
    const float w = std::min(r.GetRight(), clip.GetRight()) - x;
    const float h = std::min(r.GetBottom(), clip.GetBottom()) - y;
    if (w <= 0 || h <= 0) return false;
    bool hover = window.lightboxPath.empty() && window.hoverHitIdx == int(window.hits.size());
    window.hits.push_back({RectF(x, y, w, h), action, index, mod.charKey, mod.folderName, &view,
                           item, value, r});
    return hover;
  }

  double Current(const std::string& variable, double fallback) const {
    for (const auto& sw : mod.switches) if (sw.variable == variable) return sw.currentVal;
    for (const auto& sl : mod.sliders) if (sl.variable == variable) return sl.currentVal;
    return fallback;
  }

  double DrawSlider(const PanelItem& item, const RectF& track, Gdiplus::Bitmap* image) {
    const bool hover = Hit(track, Slider, &item);
    const bool vertical = track.Height > track.Width;
    const double value = Current(item.variable, item.defaultValue);
    auto position = [&](double v) {
      const float t = static_cast<float>(Fraction(v, item.min, item.max));
      return vertical ? PointF(track.X + track.Width / 2, track.GetBottom() - t * track.Height)
                      : PointF(track.X + t * track.Width, track.Y + track.Height / 2);
    };
    const PointF knob = position(value);
    if (image) {
      DrawArt(g, *image, track);
    } else {
      Pen rail(Color(59, 76, 93), 6), fill(Color(110, 231, 183), 6), tick(Color(253, 211, 72), 2);
      const PointF start = position(item.min), mark = position(item.defaultValue);
      g.DrawLine(&rail, start, position(item.max));
      g.DrawLine(&fill, start, knob);
      if (vertical) g.DrawLine(&tick, mark.X - 7, mark.Y, mark.X + 7, mark.Y);
      else g.DrawLine(&tick, mark.X, mark.Y - 7, mark.X, mark.Y + 7);
    }
    SolidBrush dot(hover ? Color(253, 211, 72) : Color(245, 250, 255));
    Pen outline(Color(25, 33, 43), 2);
    g.FillEllipse(&dot, knob.X - 6, knob.Y - 6, 12.0f, 12.0f);
    g.DrawEllipse(&outline, knob.X - 6, knob.Y - 6, 12.0f, 12.0f);
    if (hover) {
      window.panelHint = item.label + L"  ·  " + Number(value) + L"    —    " + tr("overlay.panel.drag");
    }
    return value;
  }

  Color DrawColor(const PanelItem& item, const RectF& sv, const RectF& hue, Rgb& actual) {
    Rgb normalized;
    for (int i = 0; i < 3; ++i) {
      actual[i] = Current(item.vars[i], item.defaults[i]);
      normalized[i] = Fraction(actual[i], item.min, item.max);
    }
    auto& picker = view.pickers[&item];
    FromRgb(picker, normalized);
    DrawPicker(g, picker, sv, hue);
    const bool overSV = Hit(sv, SV, &item);
    const bool overHue = Hit(hue, Hue, &item);
    if (overSV || overHue) {
      window.panelHint = item.label + L"  ·  RGB  " + Number(actual[0]) + L"   " + Number(actual[1]) +
                         L"   " + Number(actual[2]) + L"    —    " + tr("overlay.panel.drag");
    }
    return Swatch(normalized);
  }

  void DrawCanvas(const RectF& area);
};

void PanelPainter::DrawCanvas(const RectF& area) {
  const auto& canvas = SelectPanelCanvas(*view.panel->canvas, mod);
  if (view.drawnCanvas && view.drawnCanvas != &canvas) window.hoverHitIdx = -1;
  view.drawnCanvas = &canvas;
  const float aspect = static_cast<float>(canvas.aspectRatio);
  const float width = std::min(area.Width, area.Height * aspect), height = width / aspect;
  RectF sheet(area.X + (area.Width - width) / 2, area.Y + (area.Height - height) / 2, width, height);
  clip = OverlayWindow::ClipRectVert(sheet, clip.Y, clip.GetBottom());
  if (clip.Height <= 0) return;
  g.SetClip(sheet, Gdiplus::CombineModeIntersect);
  g.SetInterpolationMode(Gdiplus::InterpolationModeHighQualityBicubic);
  g.SetPixelOffsetMode(Gdiplus::PixelOffsetModeHalf);
  auto pixels = [&](const PanelRect& r) {
    return RectF(sheet.X + width * float(r[0]), sheet.Y + height * float(r[1]),
                 width * float(r[2]), height * float(r[3]));
  };
  for (const auto& layer : canvas.layers) {
    if (layer.opacity == 0) continue;
    if (auto* image = view.Image(layer.image, 1024)) {
      DrawArt(g, *image, pixels(layer.rect), layer.uv, false, layer.opacity);
    }
  }
  const Color gold(253, 211, 72);
  for (size_t i = 0; i < canvas.hotspots.size(); ++i) {
    const auto& spot = canvas.hotspots[i];
    const RectF slot = pixels(spot.rect);
    const double value = Current(spot.variable, spot.defaultValue);
    const bool hover = Hit(slot, Cycle, nullptr, value, static_cast<int>(i));
    const bool off = SpotOff(spot, value);
    auto* frame = view.Image(spot.slotImage, 512);
    auto* highlight = hover ? view.Image(spot.hoverImage, 512) : nullptr;
    auto state = spot.stateIcons.find(value);
    const auto* art = state == spot.stateIcons.end() ? nullptr : &state->second;
    auto* icon = view.Image(art ? art->image : spot.icon, 512);
    if (frame) {
      DrawArt(g, *frame, slot, kFull, !icon && off);
    } else if (icon) {
      // Unframed dark line art can disappear entirely against dark artwork.
      // Keep the contrast wash strictly inside the authored target.
      SolidBrush wash(Color(hover ? 160 : off ? 85 : 120, 255, 239, 213));
      g.FillRectangle(&wash, slot);
    }
    if (icon) {
      RectF dest = spot.iconRect ? pixels(*spot.iconRect) : slot;
      if (!spot.iconRect) dest.Inflate(-0.045f * slot.Width, -0.045f * slot.Height);
      if (hover && !highlight) dest.Inflate(0.02f * dest.Width, 0.02f * dest.Height);
      DrawArt(g, *icon, dest, art ? art->uv : spot.uv, off);
    }
    if (highlight) {
      DrawArt(g, *highlight, slot);
    } else if (hover) {
      Pen shadow(Color(110, 24, 14, 3), 4), edge(gold, 2);
      const float radius = std::min(7.0f, std::min(slot.Width, slot.Height) / 5);
      for (auto* pen : {&shadow, &edge}) {
        OverlayWindow::DrawRoundRect(g, *pen, slot.X, slot.Y, slot.Width, slot.Height, radius);
      }
    }
    const size_t count = spot.values.size();
    if (!hover && count <= 2) continue;
    auto selected = std::find(spot.values.begin(), spot.values.end(), value);
    const size_t index = static_cast<size_t>(selected - spot.values.begin());
    if (count > 2 && index < count && slot.Width >= 12 && slot.Height >= 12) {
      const float w = std::min({slot.Width - 2, 50.0f, 6.0f * count + 4});
      const float x = slot.GetRight() - w - 1, y = slot.GetBottom() - 11;
      SolidBrush bg(Color(225, 15, 21, 29)), active(gold), muted(Color(136, 152, 175));
      OverlayWindow::FillRoundRect(g, bg, x, y, w, 10, 5);
      if (w >= 6 * count + 4) {
        for (size_t j = 0; j < count; ++j) {
          const float r = j == index ? 2.3f : 1.5f;
          g.FillEllipse(j == index ? &active : &muted, x + 5 + 6 * j - r, y + 5 - r, 2 * r, 2 * r);
        }
      } else {
        const float offset = (w - 10) * index / (count - 1);
        g.FillEllipse(&active, x + 2.5f + offset, y + 2.5f, 5.0f, 5.0f);
      }
    }
    if (hover) {
      auto name = spot.valueLabels.find(value);
      std::wstring caption = name == spot.valueLabels.end() ? Number(value) : name->second;
      if (index < count) {
        caption = StateTitle(caption, index, off, count == 2);
        caption += L"  (" + Progress(index, count) + L")";
      }
      window.panelHint = spot.label + L"  ·  " + caption + L"    —    " + tr("overlay.panel.cycle");
    }
  }
  for (const auto& widget : canvas.widgets) {
    RectF r = pixels(widget.rect);
    if (widget.type == "slider") {
      DrawSlider(widget, r, view.Image(widget.trackImage, 512));
    } else {
      RectF hue;
      if (widget.hueRect) {
        hue = pixels(*widget.hueRect);
      } else {
        float strip = std::min(18.0f, r.Height * 0.18f);
        hue = RectF(r.X, r.GetBottom() - strip, r.Width, strip);
        r.Height -= 1.35f * strip;
      }
      Rgb actual;
      DrawColor(widget, r, hue, actual);
    }
  }
}

}  // namespace

PanelView* OverlayWindow::GetPanel(const SwitcherCore::ModEntry& mod) {
  auto [it, inserted] = panelCache.try_emplace(mod.iniPath);
  auto& view = it->second;
  if (inserted) {
    view.panel = SwitcherCore::LoadStudioPanel(mod);
    if (view.panel) {
      view.root = mod.iniPath.parent_path();
      if (view.panel->canvas) view.mode = OriginalPanel;
      for (size_t i = 0; i < view.panel->tabs.size(); ++i) {
        auto& tab = view.panel->tabs[i];
        LocalizeGeneratedLabel(tab.id, tab.label);
        for (auto& group : tab.groups) {
          LocalizeGeneratedLabel(group.id, group.label);
          for (auto& item : group.items) {
            if (item.type == "reset") LocalizeGeneratedLabel(item.id, item.label);
            if (view.parameterTab < 0 && (item.type == "slider" || item.type == "color_rgb")) {
              view.parameterTab = static_cast<int>(i);
            }
          }
        }
      }
    }
  }
  return view.panel ? &view : nullptr;
}

void OverlayWindow::ClearPanels() {
  CancelDrag();
  hoverHitIdx = -1;
  hits.clear();
  panelCache.clear();
}

Gdiplus::Bitmap* PanelView::Image(const fs::path& path, UINT maxDim) {
  if (path.empty()) return nullptr;
  auto [it, inserted] = images.try_emplace(path);
  if (inserted && SwitcherCore::IsSafePanelImage(root, path)) {
    it->second.reset(OverlayWindow::LoadBitmapUnlocked(path, maxDim));
  }
  return it->second.get();
}

void OverlayWindow::ApplyControlDrag(float x, float y) {
  const HitRect& hit = controlDrag;
  const auto& track = hit.track;
  double u = Fraction(x, track.X, track.GetRight());
  if (hit.kind == UiOpacitySlider) {
    opacityPct = std::clamp(static_cast<int>(std::lround(35.0 + u * 65.0)), 35, 100);
    return;
  }
  if (hit.kind == UiBgAlphaSlider) {
    bgAlphaPct = std::clamp(static_cast<int>(std::lround(20.0 + u * 80.0)), 20, 100);
    return;
  }
  if (hit.kind == UiScaleSlider) {
    const int snapped = static_cast<int>(std::lround((75.0 + u * 75.0) / 5.0)) * 5;
    const int next = std::clamp(snapped, 75, 150);
    if (next != uiScalePct) {
      uiScalePct = next;
      if (collapsed && hwnd) {
        RECT rc{};
        if (GetWindowRect(hwnd, &rc)) {
          ClampAndMoveWindow(rc.left, rc.top, windowWidth, CollapsedHeight());
        }
      }
    }
    return;
  }
  if (hit.kind == UiFontScaleSlider) {
    const int snapped = static_cast<int>(std::lround((80.0 + u * 60.0) / 5.0)) * 5;
    fontScalePct = std::clamp(snapped, 80, 140);
    return;
  }
  if (hit.kind == 12) {
    mgr->SetSliderValue(hit.charKey, hit.folderName, hit.index,
                        hit.minimum + u * (hit.maximum - hit.minimum));
    return;
  }
  const auto& item = *hit.item;
  if (hit.kind == Slider) {
    if (track.Height > track.Width) u = 1 - Fraction(y, track.Y, track.GetBottom());
    double value = item.min + u * (item.max - item.min);
    if (item.step > 0 && u < 1) {
      value = item.min + std::round((value - item.min) / item.step) * item.step;
    }
    mgr->SetControlValue(hit.charKey, hit.folderName, item.variable,
                         std::clamp(value, item.min, item.max));
    return;
  }
  auto& picker = hit.view->pickers[&item];
  const double v = Fraction(y, track.Y, track.GetBottom());
  if (hit.kind == Hue) {
    picker.hue = track.Width >= track.Height ? u : v;
  } else {
    picker.saturation = u;
    picker.value = 1 - v;
  }
  auto rgb = ToRgb(picker);
  for (double& channel : rgb) channel = item.min + channel * (item.max - item.min);
  mgr->SetColorRgb(hit.charKey, hit.folderName, item.vars[0], item.vars[1], item.vars[2],
                   rgb[0], rgb[1], rgb[2]);
}

float OverlayWindow::PanelHeight(const PanelView& view, float galleryHeight) const {
  if (view.mode == AllControls) return kHeader;
  if (view.mode == OriginalPanel) return galleryHeight - 12;
  return Layout(view, [](float, float, const std::wstring*, const PanelItem*, int, int, int = 0) {});
}

void OverlayWindow::DrawPanel(Graphics& g, const RectF& drawer,
                              const SwitcherCore::ModEntry& mod, PanelView& view,
                              float clipTop, float clipBottom, Gdiplus::Font& text,
                              Gdiplus::Font& bold) {
  const auto& panel = *view.panel;
  const float x = drawer.X + 14, width = drawer.Width - 28, end = x + width;
  const float column = (width + kGap) / kColumns;
  const auto saved = g.Save();
  g.SetInterpolationMode(Gdiplus::InterpolationModeHighQualityBicubic);
  PanelPainter paint{*this, g, mod, view, RectF(x, clipTop, width, clipBottom - clipTop)};
  const Color ink(240, 245, 250), muted(181, 199, 213), mint(110, 231, 183), gold(253, 211, 72);
  Gdiplus::StringFormat fmt;
  fmt.SetLineAlignment(Gdiplus::StringAlignmentCenter);
  fmt.SetTrimming(Gdiplus::StringTrimmingEllipsisCharacter);
  fmt.SetFormatFlags(Gdiplus::StringFormatFlagsNoWrap);
  auto label = [&](const std::wstring& s, RectF r, Color color, bool strong, bool center = false) {
    fmt.SetAlignment(center ? Gdiplus::StringAlignmentCenter : Gdiplus::StringAlignmentNear);
    SolidBrush brush(color);
    g.DrawString(s.c_str(), -1, strong ? &bold : &text, r, &fmt, &brush);
  };
  auto box = [&](RectF r, bool active, bool hover, float radius) {
    SolidBrush bg(active ? Color(22, 78, 65) : hover ? Color(46, 61, 78) : Color(27, 37, 49));
    Pen border(hover ? gold : active ? mint : Color(64, 82, 99), active ? 1.8f : 1.0f);
    FillRoundRect(g, bg, r.X, r.Y, r.Width, r.Height, radius);
    DrawRoundRect(g, border, r.X, r.Y, r.Width, r.Height, radius);
  };
  auto button = [&](RectF r, const std::wstring& title, PanelAction action, bool active,
                    const PanelItem* item = nullptr, int index = -1) {
    bool hover = paint.Hit(r, action, item, 0, index);
    box(r, active, hover, action == Reset || action == SelectTab ? 6.0f : r.Height / 2);
    label(title, r, active ? mint : ink, true, true);
  };
  const float top = drawer.Y + 8;
  const float flowWidth = panel.canvas && view.parameterTab >= 0 ? 162.0f : 116.0f;
  const float flowX = end - 118 - flowWidth;
  const float originalX = flowX - 134;
  label(panel.title, RectF(x, top, (panel.canvas ? originalX : flowX) - x - 10, 28), ink, true);
  if (panel.canvas) {
    button(RectF(originalX, top, 126, 28), tr("overlay.panel.original"), OriginalPanel,
           view.mode == OriginalPanel);
  }
  button(RectF(flowX, top, flowWidth, 28),
         tr(panel.canvas && view.parameterTab >= 0 ? "overlay.panel.parameters" : "overlay.panel.appearance"),
         Appearance, view.mode == Appearance);
  button(RectF(end - 110, top, 110, 28), tr("overlay.panel.all"), AllControls,
         view.mode == AllControls);
  if (view.mode == OriginalPanel) {
    paint.DrawCanvas(RectF(x, drawer.Y + kHeader, width, drawer.Height - kHeader - kGap));
  }
  if (view.mode != Appearance) {
    g.Restore(saved);
    return;
  }
  for (int t = 0; t < static_cast<int>(panel.tabs.size()); ++t) {
    RectF tab(x + column * (t % kColumns), drawer.Y + kHeader + kTab * (t / kColumns),
              column - kGap, kTab - 6);
    button(tab, panel.tabs[t].label, SelectTab, view.tab == t, nullptr, t);
  }
  Layout(view, [&](float offset, float height, const std::wstring* heading, const PanelItem* item,
                   int option, int col, int columns = kColumns) {
    float y = drawer.Y + offset;
    if (y >= clipBottom || y + height <= clipTop) return;
    if (heading) {
      if (height == kGroup) {
        SolidBrush accent(gold);
        g.FillRectangle(&accent, x, y + 8, 3.0f, 14.0f);
        label(*heading, RectF(x + 9, y, width - 9, height), gold, true);
      } else {
        label(*heading, RectF(x, y, width, height), ink, true);
      }
      return;
    }
    if (item->type == "reset") {
      button(RectF(x, y + 4, width, 30), item->label, Reset, false, item);
    } else if (item->type == "slider") {
      label(item->label, RectF(x, y, 190, 22), ink, true);
      label(SwitcherI18n::trf("overlay.panel.default", {{L"value", Number(item->defaultValue)}}),
            RectF(x, y + 19, 190, 20), muted, false);
      RectF track(x + 202, y + 4, width - 360, 30);
      double value = paint.DrawSlider(*item, track, nullptr);
      label(Number(value), RectF(end - 150, y + 4, 77, 30), mint, true, true);
      button(RectF(end - 69, y + 5, 69, 28), tr("overlay.panel.reset"), Reset, false, item);
    } else if (item->type == "color_rgb") {
      SolidBrush bg(Color(225, 23, 32, 45));
      FillRoundRect(g, bg, x, y + 3, width, height - 10, 8);
      RectF sv(x + 270, y + 35, width - 348, 98), hue(end - 52, y + 35, 34, 98);
      Rgb actual;
      const Color color = paint.DrawColor(*item, sv, hue, actual);
      SolidBrush swatch(color);
      label(item->label, RectF(x + 12, y + 10, 239, 22), ink, true);
      FillRoundRect(g, swatch, x + 14, y + 41, 48, 48, 7);
      Pen edge(muted);
      DrawRoundRect(g, edge, x + 14, y + 41, 48, 48, 7);
      wchar_t hex[12];
      std::swprintf(hex, 12, L"#%02X%02X%02X", unsigned(color.GetR()), unsigned(color.GetG()),
                    unsigned(color.GetB()));
      label(hex, RectF(x + 73, y + 41, 165, 20), ink, true);
      std::wstring values = L"RGB   " + Number(actual[0]) + L"   " + Number(actual[1]) + L"   " +
                            Number(actual[2]);
      label(values, RectF(x + 12, y + 105, 250, 26), muted, false);
      button(RectF(x + 75, y + 66, 77, 26), tr("overlay.panel.reset"), Reset, false, item);
      label(tr("overlay.panel.sv"), RectF(sv.X, y + 10, sv.Width, 20), muted, false);
      label(tr("overlay.panel.hue"), RectF(hue.X - 10, y + 10, 54, 20), muted, false, true);
    } else {
      const auto& options = item->options;
      const auto* opt = option >= 0 ? &options[option] : nullptr;
      const auto* art = opt ? opt : SharedPanelIcon(*item);
      const double value = paint.Current(item->variable, item->defaultValue);
      const bool active = opt ? opt->value == value : !ChoiceOff(*item, value);
      const bool cycle = !opt && !options.empty();
      auto* icon = view.Image(art ? art->icon : item->icon, 512);
      const float cellWidth = (width + kGap) / columns;
      RectF card(x + cellWidth * col, y, cellWidth - kGap, height);
      const bool hover = opt ? paint.Hit(card, SetOption, item, opt->value)
                             : paint.Hit(card, Cycle, item, value);
      box(card, active, hover, 8);
      const auto stateName = [&](size_t i) {
        return StateTitle(options[i].label, i, ChoiceOff(*item, options[i].value), options.size() == 2);
      };
      const float segmentHeight = cycle ? kSegment * SegmentRows(*item) : 0;
      const float bodyHeight = card.Height - segmentHeight;
      RectF caption(card.X + 4, card.Y, card.Width - 8, bodyHeight);
      if (icon) {
        PanelRect uv = art ? art->uv : kFull;
        uv[2] -= uv[0];
        uv[3] -= uv[1];
        RectF dest(card.X + 6, card.Y + 6, card.Width - 12, bodyHeight - 34);
        if (hover) dest.Inflate(dest.Width * 0.02f, dest.Height * 0.02f);
        DrawArt(g, *icon, dest, uv, !active, 1, true);
        caption.Y += bodyHeight - 26;
        caption.Height = 22;
      }
      if (opt) {
        const auto name = stateName(option);
        label(name, caption, active ? mint : ink, active, true);
        if (hover) panelHint = item->label + L"  ·  " + name + L"  (" + Progress(option, options.size()) + L")";
        return;
      }
      label(item->label, caption, active ? mint : ink, true, true);
      if (!cycle) {
        SolidBrush dot(active ? mint : Color(111, 128, 147));
        if (icon) g.FillEllipse(&dot, card.X + 10, card.Y + 10, 7.0f, 7.0f);
        if (hover) panelHint = item->label + L"  ·  " + tr(active ? "common.on" : "common.off") +
                               L"    —    " + tr("overlay.panel.cycle");
        return;
      }
      // Draw hit targets after the tile so reverse-order hit testing selects
      // the exact state rather than advancing the cycle beneath the pointer.
      const int perRow = std::min(kSegmentColumns, int(options.size()));
      const float pitch = std::min(42.0f, (card.Width - 10) / perRow);
      const float left = card.X + (card.Width - perRow * pitch) / 2;
      for (size_t i = 0; i < options.size(); ++i) {
        const bool selected = value == options[i].value;
        RectF target(left + (i % perRow) * pitch, y + bodyHeight + (i / perRow) * kSegment,
                     pitch, kSegment);
        const bool over = paint.Hit(target, SetOption, item, options[i].value);
        SolidBrush mark(over ? gold : selected ? (active ? mint : ink) : Color(95, 116, 137));
        FillRoundRect(g, mark, target.X + 2, target.Y + 6, pitch - 4, 8, 4);
        if (over || (selected && hover)) {
          panelHint = item->label + L"  ·  " + stateName(i) + L"  (" + Progress(i, options.size()) + L")";
          if (hover) panelHint += L"    —    " + tr("overlay.panel.cycle");
        }
      }
    }
  });
  g.Restore(saved);
}

}  // namespace SwitcherUI
