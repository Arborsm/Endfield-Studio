#include "switcher_ui.h"

#include <algorithm>
#include <cmath>
#include <cwchar>
#include <fstream>
#include <system_error>

namespace SwitcherUI {

Gdiplus::Bitmap* OverlayWindow::LoadBitmapUnlocked(const fs::path& filePath, UINT maxDim) {
  std::ifstream ifs(filePath, std::ios::binary | std::ios::ate);
  if (!ifs) return nullptr;
  std::streamoff sz = ifs.tellg();
  if (sz <= 0 || sz > 32 * 1024 * 1024) return nullptr;
  ifs.seekg(0, std::ios::beg);
  HGLOBAL hMem = GlobalAlloc(GMEM_MOVEABLE, static_cast<SIZE_T>(sz));
  if (!hMem) return nullptr;
  void* dst = GlobalLock(hMem);
  if (!dst) {
    GlobalFree(hMem);
    return nullptr;
  }
  bool okRead = static_cast<bool>(ifs.read(reinterpret_cast<char*>(dst), sz));
  GlobalUnlock(hMem);
  ifs.close();
  if (!okRead) {
    GlobalFree(hMem);
    return nullptr;
  }
  IStream* stream = nullptr;
  if (FAILED(CreateStreamOnHGlobal(hMem, TRUE, &stream)) || !stream) {
    GlobalFree(hMem);
    return nullptr;
  }
  Gdiplus::Bitmap* decoded = Gdiplus::Bitmap::FromStream(stream, FALSE);
  Gdiplus::Bitmap* copy = nullptr;
  if (decoded && decoded->GetLastStatus() == Gdiplus::Ok) {
    UINT srcW = decoded->GetWidth();
    UINT srcH = decoded->GetHeight();
    // Bound expanded image memory as well as the compressed stream size.
    if (srcW > 0 && srcH > 0 && static_cast<UINT64>(srcW) * srcH <= 32 * 1024 * 1024) {
      UINT dstW = srcW;
      UINT dstH = srcH;
      if (maxDim > 0 && (srcW > maxDim || srcH > maxDim)) {
        double scale = static_cast<double>(maxDim) / static_cast<double>(std::max(srcW, srcH));
        dstW = std::max<UINT>(1, static_cast<UINT>(std::lround(srcW * scale)));
        dstH = std::max<UINT>(1, static_cast<UINT>(std::lround(srcH * scale)));
      }
      copy = new Gdiplus::Bitmap(static_cast<INT>(dstW), static_cast<INT>(dstH),
                                 PixelFormat32bppPARGB);
      if (copy->GetLastStatus() == Gdiplus::Ok) {
        Gdiplus::Graphics cg(copy);
        cg.SetInterpolationMode(Gdiplus::InterpolationModeHighQualityBicubic);
        cg.SetPixelOffsetMode(Gdiplus::PixelOffsetModeHalf);
        okRead = cg.DrawImage(decoded, Gdiplus::Rect(0, 0, static_cast<INT>(dstW),
                                                     static_cast<INT>(dstH))) == Gdiplus::Ok;
      } else {
        okRead = false;
      }
      if (!okRead) {
        delete copy;
        copy = nullptr;
      }
    }
  }
  delete decoded;
  stream->Release();
  return copy;
}

Gdiplus::Bitmap* OverlayWindow::GetAvatarBitmap(const std::string& charKey) {
  if (charKey.empty() || charKey == "other" || !mgr) return nullptr;
  auto it = avatarCache.find(charKey);
  if (it != avatarCache.end()) return it->second;
  const fs::path iconsDir = mgr->pluginDir / L"eff_mod_switcher_icons";
  fs::path iconPath = iconsDir / (SwitcherCore::Utf8ToWide(charKey) + L".png");
  Gdiplus::Bitmap* bmp = nullptr;
  std::error_code ec;
  if (!fs::is_regular_file(iconPath, ec)) {
    const std::string baseKey = SwitcherChars::BaseCharKeyForVariant(charKey);
    if (!baseKey.empty()) {
      iconPath = iconsDir / (SwitcherCore::Utf8ToWide(baseKey) + L".png");
    }
  }
  if (fs::is_regular_file(iconPath, ec)) {
    bmp = LoadBitmapUnlocked(iconPath, 128);
  }
  avatarCache[charKey] = bmp;
  return bmp;
}

Gdiplus::Bitmap* OverlayWindow::GetPreviewBitmap(const fs::path& previewPath) {
  if (previewPath.empty()) return nullptr;
  std::wstring key = previewPath.wstring();
  auto it = previewCache.find(key);
  if (it != previewCache.end()) return it->second;
  Gdiplus::Bitmap* bmp = nullptr;
  std::error_code ec;
  if (fs::is_regular_file(previewPath, ec)) {
    bmp = LoadBitmapUnlocked(previewPath, 960);
  }
  previewCache[key] = bmp;
  return bmp;
}

void OverlayWindow::ClearImageCaches() {
  ClearPanels();
  for (auto& kv : avatarCache) delete kv.second;
  avatarCache.clear();
  for (auto& kv : previewCache) delete kv.second;
  previewCache.clear();
}

const Gdiplus::FontFamily* OverlayWindow::UiFont(const Gdiplus::FontFamily& preferred) {
  return preferred.IsAvailable() ? &preferred : Gdiplus::FontFamily::GenericSansSerif();
}

void OverlayWindow::AddTopRoundedPath(Gdiplus::GraphicsPath& path, float x, float y, float w,
                                      float h, float r) {
  float d = r * 2.0f;
  path.AddArc(x, y, d, d, 180.0f, 90.0f);
  path.AddArc(x + w - d, y, d, d, 270.0f, 90.0f);
  path.AddLine(x + w, y + r, x + w, y + h);
  path.AddLine(x + w, y + h, x, y + h);
  path.AddLine(x, y + h, x, y + r);
  path.CloseFigure();
}

void OverlayWindow::DrawAvatar(Gdiplus::Graphics& g, Gdiplus::Bitmap* bmp,
                               const wchar_t* fallbackChar, float x, float y, float sz,
                               float radius, Gdiplus::Color ringColor, bool activeDot) {
  Gdiplus::GraphicsState st = g.Save();
  Gdiplus::GraphicsPath clip;
  AddRoundedPath(clip, x, y, sz, sz, radius);
  g.SetClip(&clip, Gdiplus::CombineModeIntersect);

  Gdiplus::SolidBrush bg(Gdiplus::Color(255, 28, 34, 46));
  g.FillRectangle(&bg, x, y, sz, sz);

  if (bmp) {
    g.SetInterpolationMode(Gdiplus::InterpolationModeHighQualityBicubic);
    g.DrawImage(bmp, Gdiplus::RectF(x, y, sz, sz));
  } else {
    Gdiplus::FontFamily ff(L"Microsoft YaHei UI");
    Gdiplus::Font f(UiFont(ff), sz * 0.48f, Gdiplus::FontStyleBold, Gdiplus::UnitPixel);
    Gdiplus::StringFormat sf;
    sf.SetAlignment(Gdiplus::StringAlignmentCenter);
    sf.SetLineAlignment(Gdiplus::StringAlignmentCenter);
    Gdiplus::SolidBrush fg(Gdiplus::Color(255, 203, 213, 225));
    wchar_t ch[2] = {(fallbackChar && fallbackChar[0]) ? fallbackChar[0] : L'?', L'\0'};
    g.DrawString(ch, 1, &f, Gdiplus::RectF(x, y, sz, sz), &sf, &fg);
  }
  g.Restore(st);

  Gdiplus::Pen ringPen(ringColor, 1.4f);
  DrawRoundRect(g, ringPen, x, y, sz, sz, radius);

  if (activeDot) {
    Gdiplus::SolidBrush outer(Gdiplus::Color(255, 19, 22, 29));
    Gdiplus::SolidBrush dot(Gdiplus::Color(255, 74, 222, 128));
    g.FillEllipse(&outer, x + sz - 9.0f, y + sz - 9.0f, 10.0f, 10.0f);
    g.FillEllipse(&dot, x + sz - 7.5f, y + sz - 7.5f, 7.0f, 7.0f);
  }
}

void OverlayWindow::DrawCardCover(Gdiplus::Graphics& g, Gdiplus::Bitmap* bmp, float x, float y,
                                  float w, float h, float topRadius) {
  Gdiplus::GraphicsState st = g.Save();
  Gdiplus::GraphicsPath clip;
  AddTopRoundedPath(clip, x, y, w, h, topRadius);
  g.SetClip(&clip, Gdiplus::CombineModeIntersect);

  Gdiplus::SolidBrush bg(Gdiplus::Color(255, 18, 22, 31));
  g.FillRectangle(&bg, x, y, w, h);

  if (bmp && bmp->GetWidth() > 0 && bmp->GetHeight() > 0) {
    float iw = static_cast<float>(bmp->GetWidth());
    float ih = static_cast<float>(bmp->GetHeight());
    float srcAspect = iw / ih;
    float dstAspect = w / h;
    float sx = 0.0f;
    float sy = 0.0f;
    float sw = iw;
    float sh = ih;
    if (srcAspect > dstAspect) {
      sw = ih * dstAspect;
      sx = (iw - sw) * 0.5f;
    } else {
      sh = iw / dstAspect;
      // Favor upper portion so character face/torso stay centered.
      sy = (ih - sh) * 0.22f;
    }
    g.SetInterpolationMode(Gdiplus::InterpolationModeHighQualityBicubic);
    g.DrawImage(bmp, Gdiplus::RectF(x, y, w, h), sx, sy, sw, sh, Gdiplus::UnitPixel);

    // Subtle bottom gradient vignette for crisp edge transition into card footer.
    Gdiplus::LinearGradientBrush grad(Gdiplus::PointF(x, y + h - 42.0f), Gdiplus::PointF(x, y + h),
                                      Gdiplus::Color(0, 18, 22, 31),
                                      Gdiplus::Color(195, 18, 22, 31));
    g.FillRectangle(&grad, x, y + h - 42.0f, w, 42.0f);
  } else {
    // Subtle decorative placeholder.
    Gdiplus::SolidBrush phBg(Gdiplus::Color(255, 22, 27, 38));
    g.FillRectangle(&phBg, x, y, w, h);
    Gdiplus::FontFamily ff(L"Microsoft YaHei UI");
    Gdiplus::Font f(UiFont(ff), 12.0f, Gdiplus::FontStyleRegular, Gdiplus::UnitPixel);
    Gdiplus::StringFormat sf;
    sf.SetAlignment(Gdiplus::StringAlignmentCenter);
    sf.SetLineAlignment(Gdiplus::StringAlignmentCenter);
    Gdiplus::SolidBrush fg(Gdiplus::Color(255, 100, 116, 139));
    g.DrawString(SwitcherI18n::tr("overlay.no_preview").c_str(), -1, &f, Gdiplus::RectF(x, y, w, h),
                 &sf, &fg);
  }
  g.Restore(st);
}

std::pair<std::wstring, bool> OverlayWindow::FormatSwitchBadge(
    const SwitcherCore::SwitchEntry& sw) {
  if (sw.values.size() == 2) {
    double a = sw.values[0];
    double b = sw.values[1];
    if ((a == 0 && b == 1) || (a == 1 && b == 0)) {
      bool on = (sw.currentVal != 0);
      return {on ? SwitcherI18n::tr("common.on") : SwitcherI18n::tr("common.off"), on};
    }
    if ((a == -1 && b == 0) || (a == 0 && b == -1)) {
      bool on = (sw.currentVal == 0);
      return {on ? SwitcherI18n::tr("common.on") : SwitcherI18n::tr("common.off"), on};
    }
  }
  if (sw.values.size() >= 2) {
    auto it = std::find(sw.values.begin(), sw.values.end(), sw.currentVal);
    if (it != sw.values.end()) {
      size_t idx = static_cast<size_t>(std::distance(sw.values.begin(), it)) + 1;
      std::wstring badge = std::to_wstring(idx) + L"/" + std::to_wstring(sw.values.size());
      return {badge, sw.currentVal != sw.defaultVal};
    }
  }
  wchar_t value[32];
  std::swprintf(value, 32, L"%.6g", static_cast<double>(sw.currentVal));
  return {value, sw.currentVal != sw.defaultVal};
}

float OverlayWindow::LayoutSwitchChips(Gdiplus::Graphics& g, Gdiplus::Font& fChip,
                                       Gdiplus::Font& fBadge, const SwitcherCore::ModEntry& m,
                                       bool showKeyHints, float maxRowW,
                                       std::vector<ChipLayout>& outChips, float chipH) {
  outChips.clear();
  if (!m.active || m.switches.empty()) return 0.0f;

  const float kChipH = std::max(27.0f, chipH);
  constexpr float kGapX = 7.0f;
  constexpr float kGapY = 7.0f;
  Gdiplus::StringFormat sfMeasure(Gdiplus::StringFormatFlagsMeasureTrailingSpaces |
                                  Gdiplus::StringFormatFlagsNoWrap);

  float cx = 0.0f;
  float cy = 0.0f;
  for (size_t j = 0; j < m.switches.size(); ++j) {
    const auto& sw = m.switches[j];
    auto [badge, isOn] = FormatSwitchBadge(sw);
    std::wstring title = SwitcherCore::CleanPanelLabel(sw.label);
    if (showKeyHints && !sw.keyExpr.empty()) {
      title += L" [" + SwitcherCore::Utf8ToWide(sw.keyExpr) + L"]";
    }

    Gdiplus::RectF tb{};
    Gdiplus::RectF bb{};
    g.MeasureString(title.c_str(), -1, &fChip, Gdiplus::PointF(0, 0), &sfMeasure, &tb);
    g.MeasureString(badge.c_str(), -1, &fBadge, Gdiplus::PointF(0, 0), &sfMeasure, &bb);
    float chipW = 14.0f + tb.Width + 10.0f + std::max(26.0f, bb.Width + 10.0f) + 8.0f;
    chipW = std::clamp(chipW, 96.0f, std::min(300.0f, maxRowW));

    if (cx > 0.0f && cx + chipW > maxRowW) {
      cx = 0.0f;
      cy += kChipH + kGapY;
    }
    outChips.push_back({static_cast<int>(j), cx, cy, chipW, kChipH, title, badge, isOn});
    cx += chipW + kGapX;
  }
  // Drawer header (30px) + rows + bottom padding (12px).
  return 30.0f + cy + kChipH + 12.0f;
}

Gdiplus::RectF OverlayWindow::ClipRectVert(const Gdiplus::RectF& r, float minY, float maxY) {
  Gdiplus::RectF out = r;
  if (out.Y < minY) {
    out.Height -= (minY - out.Y);
    out.Y = minY;
  }
  if (out.Y + out.Height > maxY) {
    out.Height = maxY - out.Y;
  }
  return out;
}

void OverlayWindow::AddRoundedPath(Gdiplus::GraphicsPath& path, float x, float y, float w, float h,
                                   float r) {
  float d = r * 2.0f;
  path.AddArc(x, y, d, d, 180.0f, 90.0f);
  path.AddArc(x + w - d, y, d, d, 270.0f, 90.0f);
  path.AddArc(x + w - d, y + h - d, d, d, 0.0f, 90.0f);
  path.AddArc(x, y + h - d, d, d, 90.0f, 90.0f);
  path.CloseFigure();
}

void OverlayWindow::FillRoundRect(Gdiplus::Graphics& g, const Gdiplus::Brush& br, float x, float y,
                                  float w, float h, float r) {
  Gdiplus::GraphicsPath p;
  AddRoundedPath(p, x, y, w, h, r);
  g.FillPath(&br, &p);
}

void OverlayWindow::DrawRoundRect(Gdiplus::Graphics& g, const Gdiplus::Pen& pen, float x, float y,
                                  float w, float h, float r) {
  Gdiplus::GraphicsPath p;
  AddRoundedPath(p, x, y, w, h, r);
  g.DrawPath(&pen, &p);
}

}  // namespace SwitcherUI
