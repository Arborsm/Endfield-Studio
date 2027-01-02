#include "switcher_ui.h"

#include <algorithm>
#include <cmath>
#include <cwchar>
#include <optional>

namespace SwitcherUI {

std::wstring& DevScreenshotPath() {
  static SwitcherCore::NoDestructor<std::wstring> path;
  return *path;
}

namespace {

struct ThemePalette {
  Gdiplus::Color mainBg;
  Gdiplus::Color headerBg;
  Gdiplus::Color leftBg;
  Gdiplus::Color statusBg;
  Gdiplus::Color sep;
  Gdiplus::Color outerBorder;
  Gdiplus::Color txtPrimary;
  Gdiplus::Color txtMuted;
  Gdiplus::Color statusFg;
  Gdiplus::Color rowBg;
  Gdiplus::Color rowHover;
  Gdiplus::Color rowSel;
  Gdiplus::Color rowBd;
  Gdiplus::Color cardBg;
  Gdiplus::Color cardHover;
  Gdiplus::Color cardActive;
  Gdiplus::Color cardBd;
  Gdiplus::Color btnBg;
  Gdiplus::Color btnFg;
  Gdiplus::Color btnBd;
  Gdiplus::Color popBg;
  Gdiplus::Color popBd;
  Gdiplus::Color trackBg;
  Gdiplus::Color accent;
  bool isLight = false;
};

ThemePalette BuildThemePalette(int themeId, int bgAlphaPct) {
  const BYTE bgA = static_cast<BYTE>(std::clamp(static_cast<int>(std::lround(bgAlphaPct * 2.55)), 50, 255));
  const BYTE chromeA = static_cast<BYTE>(std::min(255, int(bgA) + 18));
  const BYTE cardA = static_cast<BYTE>(std::min(255, std::max(175, int(bgA) + 28)));
  ThemePalette t{};
  t.accent = Gdiplus::Color(255, 242, 194, 0);
  if (themeId == 1) {
    // Translucent Glass
    t.mainBg = Gdiplus::Color(bgA, 14, 19, 28);
    t.headerBg = Gdiplus::Color(chromeA, 20, 27, 40);
    t.leftBg = Gdiplus::Color(bgA, 11, 16, 24);
    t.statusBg = Gdiplus::Color(chromeA, 12, 17, 26);
    t.sep = Gdiplus::Color(180, 62, 78, 108);
    t.outerBorder = Gdiplus::Color(220, 88, 110, 148);
    t.txtPrimary = Gdiplus::Color(255, 244, 248, 255);
    t.txtMuted = Gdiplus::Color(255, 168, 184, 208);
    t.statusFg = Gdiplus::Color(255, 214, 224, 238);
    t.rowBg = Gdiplus::Color(cardA, 20, 28, 42);
    t.rowHover = Gdiplus::Color(cardA, 28, 38, 56);
    t.rowSel = Gdiplus::Color(245, 36, 56, 92);
    t.rowBd = Gdiplus::Color(190, 56, 70, 96);
    t.cardBg = Gdiplus::Color(cardA, 22, 30, 44);
    t.cardHover = Gdiplus::Color(245, 32, 42, 62);
    t.cardActive = Gdiplus::Color(245, 20, 46, 40);
    t.cardBd = Gdiplus::Color(200, 62, 78, 106);
    t.btnBg = Gdiplus::Color(235, 34, 46, 66);
    t.btnFg = Gdiplus::Color(255, 236, 242, 250);
    t.btnBd = Gdiplus::Color(220, 76, 96, 130);
    t.popBg = Gdiplus::Color(248, 18, 24, 36);
    t.popBd = Gdiplus::Color(255, 242, 194, 0);
    t.trackBg = Gdiplus::Color(220, 48, 60, 84);
  } else if (themeId == 2) {
    // Pure Black / OLED
    t.mainBg = Gdiplus::Color(bgA, 8, 9, 12);
    t.headerBg = Gdiplus::Color(chromeA, 13, 15, 20);
    t.leftBg = Gdiplus::Color(bgA, 6, 7, 10);
    t.statusBg = Gdiplus::Color(chromeA, 10, 11, 15);
    t.sep = Gdiplus::Color(255, 34, 38, 48);
    t.outerBorder = Gdiplus::Color(255, 64, 70, 86);
    t.txtPrimary = Gdiplus::Color(255, 248, 250, 252);
    t.txtMuted = Gdiplus::Color(255, 148, 158, 176);
    t.statusFg = Gdiplus::Color(255, 208, 216, 228);
    t.rowBg = Gdiplus::Color(cardA, 16, 18, 24);
    t.rowHover = Gdiplus::Color(cardA, 24, 27, 36);
    t.rowSel = Gdiplus::Color(255, 30, 44, 72);
    t.rowBd = Gdiplus::Color(255, 34, 38, 48);
    t.cardBg = Gdiplus::Color(cardA, 16, 18, 24);
    t.cardHover = Gdiplus::Color(255, 26, 30, 40);
    t.cardActive = Gdiplus::Color(255, 16, 36, 28);
    t.cardBd = Gdiplus::Color(255, 40, 45, 58);
    t.btnBg = Gdiplus::Color(255, 26, 30, 40);
    t.btnFg = Gdiplus::Color(255, 236, 240, 248);
    t.btnBd = Gdiplus::Color(255, 54, 62, 78);
    t.popBg = Gdiplus::Color(252, 12, 14, 19);
    t.popBd = Gdiplus::Color(255, 242, 194, 0);
    t.trackBg = Gdiplus::Color(255, 38, 42, 54);
  } else if (themeId == 3) {
    // Light Frost
    t.isLight = true;
    t.accent = Gdiplus::Color(255, 202, 142, 6);
    t.mainBg = Gdiplus::Color(bgA, 241, 244, 249);
    t.headerBg = Gdiplus::Color(chromeA, 250, 251, 254);
    t.leftBg = Gdiplus::Color(bgA, 232, 237, 245);
    t.statusBg = Gdiplus::Color(chromeA, 235, 239, 246);
    t.sep = Gdiplus::Color(255, 203, 213, 225);
    t.outerBorder = Gdiplus::Color(255, 176, 190, 210);
    t.txtPrimary = Gdiplus::Color(255, 22, 30, 46);
    t.txtMuted = Gdiplus::Color(255, 92, 106, 128);
    t.statusFg = Gdiplus::Color(255, 58, 72, 96);
    t.rowBg = Gdiplus::Color(cardA, 248, 250, 253);
    t.rowHover = Gdiplus::Color(255, 226, 234, 246);
    t.rowSel = Gdiplus::Color(255, 214, 230, 254);
    t.rowBd = Gdiplus::Color(255, 204, 214, 228);
    t.cardBg = Gdiplus::Color(cardA, 252, 253, 255);
    t.cardHover = Gdiplus::Color(255, 236, 242, 252);
    t.cardActive = Gdiplus::Color(255, 224, 247, 234);
    t.cardBd = Gdiplus::Color(255, 196, 208, 224);
    t.btnBg = Gdiplus::Color(255, 228, 234, 244);
    t.btnFg = Gdiplus::Color(255, 28, 38, 56);
    t.btnBd = Gdiplus::Color(255, 184, 196, 216);
    t.popBg = Gdiplus::Color(252, 250, 252, 255);
    t.popBd = Gdiplus::Color(255, 202, 142, 6);
    t.trackBg = Gdiplus::Color(255, 206, 216, 230);
  } else {
    // Classic Endfield Dark
    t.mainBg = Gdiplus::Color(bgA, 17, 20, 27);
    t.headerBg = Gdiplus::Color(chromeA, 23, 27, 36);
    t.leftBg = Gdiplus::Color(bgA, 14, 17, 23);
    t.statusBg = Gdiplus::Color(chromeA, 14, 17, 23);
    t.sep = Gdiplus::Color(255, 42, 49, 64);
    t.outerBorder = Gdiplus::Color(255, 58, 67, 88);
    t.txtPrimary = Gdiplus::Color(255, 241, 245, 249);
    t.txtMuted = Gdiplus::Color(255, 148, 163, 184);
    t.statusFg = Gdiplus::Color(255, 203, 213, 225);
    t.rowBg = Gdiplus::Color(cardA, 21, 25, 34);
    t.rowHover = Gdiplus::Color(255, 28, 33, 44);
    t.rowSel = Gdiplus::Color(255, 34, 48, 76);
    t.rowBd = Gdiplus::Color(255, 36, 42, 56);
    t.cardBg = Gdiplus::Color(cardA, 24, 29, 40);
    t.cardHover = Gdiplus::Color(255, 31, 38, 52);
    t.cardActive = Gdiplus::Color(255, 20, 40, 34);
    t.cardBd = Gdiplus::Color(255, 44, 52, 68);
    t.btnBg = Gdiplus::Color(255, 34, 42, 58);
    t.btnFg = Gdiplus::Color(255, 226, 232, 240);
    t.btnBd = Gdiplus::Color(255, 58, 70, 94);
    t.popBg = Gdiplus::Color(250, 20, 24, 34);
    t.popBd = Gdiplus::Color(255, 242, 194, 0);
    t.trackBg = Gdiplus::Color(255, 44, 52, 70);
  }
  return t;
}

int FindEncoderClsid(const WCHAR* format, CLSID* clsid) {
  UINT num = 0;
  UINT size = 0;
  Gdiplus::GetImageEncodersSize(&num, &size);
  if (size == 0) return -1;
  std::vector<BYTE> buf(size);
  auto* info = reinterpret_cast<Gdiplus::ImageCodecInfo*>(buf.data());
  Gdiplus::GetImageEncoders(num, size, info);
  for (UINT i = 0; i < num; ++i) {
    if (std::wcscmp(info[i].MimeType, format) == 0) {
      *clsid = info[i].Clsid;
      return 0;
    }
  }
  return -1;
}

}  // namespace

void OverlayWindow::Render() {
  if (!hwnd) return;

  struct SidebarRow {
    std::string charKey;
    std::wstring charDisplay;
    size_t count;
    int activeCount;
  };
  std::vector<SidebarRow> groups;
  SwitcherCore::CharacterGroup selected;
  const SwitcherCore::CharacterGroup* selGroup = nullptr;
  bool suspended = false;
  bool blockHotkeys = false;
  bool multi = false;
  std::wstring status;
  {
    std::lock_guard<std::mutex> lk(mgr->mtx);
    // Sliders and color drags repaint continuously. Don't copy every installed
    // mod's parameter definitions just to render the sidebar.
    groups.reserve(mgr->groups.size());
    for (const auto& group : mgr->groups) {
      groups.push_back({group.charKey, group.charDisplay, group.mods.size(), group.activeCount});
      if (group.charKey == selectedCharKey) {
        selected = group;
        selGroup = &selected;
      }
    }
    suspended = mgr->globalSuspended;
    blockHotkeys = mgr->blockModHotkeys;
    multi = mgr->multiModCharacters.count(selectedCharKey) != 0;
    status = mgr->lastStatus;
  }

  BITMAPINFO bmi{};
  bmi.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
  bmi.bmiHeader.biWidth = windowWidth;
  bmi.bmiHeader.biHeight = -windowHeight;
  bmi.bmiHeader.biPlanes = 1;
  bmi.bmiHeader.biBitCount = 32;
  bmi.bmiHeader.biCompression = BI_RGB;

  void* bits = nullptr;
  HDC screenDC = GetDC(nullptr);
  HDC memDC = CreateCompatibleDC(screenDC);
  HBITMAP dib = CreateDIBSection(screenDC, &bmi, DIB_RGB_COLORS, &bits, nullptr, 0);
  HGDIOBJ oldBmp = SelectObject(memDC, dib);

  hits.clear();
  panelHint.clear();

  {
    Gdiplus::Graphics g(memDC);
    g.SetSmoothingMode(Gdiplus::SmoothingModeAntiAlias);
    g.SetTextRenderingHint(Gdiplus::TextRenderingHintAntiAliasGridFit);
    g.Clear(Gdiplus::Color(0, 0, 0, 0));

    const float uiScale = UiScale();
    const float fontScale = FontScale();
    const float lw = LogicalWidth();
    const float lh = LogicalHeight();
    g.ScaleTransform(uiScale, uiScale);

    Gdiplus::FontFamily preferred(L"Microsoft YaHei UI");
    // GenericSansSerif under Wine often has no glyphs for author captions.
    std::optional<Gdiplus::FontFamily> cjk;
    if (!preferred.IsAvailable()) cjk.emplace(L"Noto Sans CJK SC");
    const auto& fontFam = *UiFont(cjk ? *cjk : preferred);
    Gdiplus::Font fTitle(&fontFam, 13.5f * fontScale, Gdiplus::FontStyleBold, Gdiplus::UnitPixel);
    Gdiplus::Font fSub(&fontFam, 11.0f * fontScale, Gdiplus::FontStyleRegular, Gdiplus::UnitPixel);
    Gdiplus::Font fBody(&fontFam, 12.5f * fontScale, Gdiplus::FontStyleRegular, Gdiplus::UnitPixel);
    Gdiplus::Font fBodyBold(&fontFam, 12.5f * fontScale, Gdiplus::FontStyleBold, Gdiplus::UnitPixel);
    Gdiplus::Font fCardTitle(&fontFam, 12.0f * fontScale, Gdiplus::FontStyleBold, Gdiplus::UnitPixel);
    Gdiplus::Font fBtn(&fontFam, 11.5f * fontScale, Gdiplus::FontStyleBold, Gdiplus::UnitPixel);
    Gdiplus::Font fChip(&fontFam, 11.5f * fontScale, Gdiplus::FontStyleRegular, Gdiplus::UnitPixel);
    Gdiplus::Font fBadge(&fontFam, 10.5f * fontScale, Gdiplus::FontStyleBold, Gdiplus::UnitPixel);
    const float popFs = std::clamp(fontScale, 0.90f, 1.12f);
    Gdiplus::Font fPopBold(&fontFam, 12.0f * popFs, Gdiplus::FontStyleBold, Gdiplus::UnitPixel);
    Gdiplus::Font fPopSub(&fontFam, 11.0f * popFs, Gdiplus::FontStyleRegular, Gdiplus::UnitPixel);
    Gdiplus::Font fPopBtn(&fontFam, 11.0f * popFs, Gdiplus::FontStyleBold, Gdiplus::UnitPixel);
    Gdiplus::Font fPopHint(&fontFam, 10.0f * popFs, Gdiplus::FontStyleRegular, Gdiplus::UnitPixel);

    Gdiplus::StringFormat fmtLeft;
    fmtLeft.SetAlignment(Gdiplus::StringAlignmentNear);
    fmtLeft.SetLineAlignment(Gdiplus::StringAlignmentCenter);
    fmtLeft.SetTrimming(Gdiplus::StringTrimmingEllipsisCharacter);
    fmtLeft.SetFormatFlags(Gdiplus::StringFormatFlagsNoWrap);

    Gdiplus::StringFormat fmtRight;
    fmtRight.SetAlignment(Gdiplus::StringAlignmentFar);
    fmtRight.SetLineAlignment(Gdiplus::StringAlignmentCenter);
    fmtRight.SetFormatFlags(Gdiplus::StringFormatFlagsNoWrap);

    Gdiplus::StringFormat fmtCenter;
    fmtCenter.SetAlignment(Gdiplus::StringAlignmentCenter);
    fmtCenter.SetLineAlignment(Gdiplus::StringAlignmentCenter);
    fmtCenter.SetFormatFlags(Gdiplus::StringFormatFlagsNoWrap);

    const ThemePalette theme = BuildThemePalette(themeId, bgAlphaPct);
    const int leftW = EffectiveLeftWidth();

    // Main rounded panel
    Gdiplus::SolidBrush bgMain(theme.mainBg);
    FillRoundRect(g, bgMain, 1.0f, 1.0f, lw - 2.0f, lh - 2.0f, 12.0f);

    Gdiplus::GraphicsPath clipWin;
    AddRoundedPath(clipWin, 1.0f, 1.0f, lw - 2.0f, lh - 2.0f, 12.0f);
    g.SetClip(&clipWin);

    // Top Endfield gold accent stripe
    Gdiplus::SolidBrush goldBar(theme.accent);
    g.FillRectangle(&goldBar, 0.0f, 0.0f, lw, 3.0f);

    // Header bar background
    Gdiplus::SolidBrush bgHeader(theme.headerBg);
    g.FillRectangle(&bgHeader, 0.0f, 3.0f, lw, static_cast<float>(kHeaderH - 3));
    Gdiplus::Pen sepPen(theme.sep, 1.0f);
    if (!collapsed) g.DrawLine(&sepPen, 0.0f, static_cast<float>(kHeaderH), lw, static_cast<float>(kHeaderH));

    Gdiplus::SolidBrush txtLight(theme.txtPrimary);
    Gdiplus::SolidBrush txtMuted(theme.txtMuted);
    g.DrawString(SwitcherI18n::tr("overlay.title").c_str(), -1, &fTitle,
                 Gdiplus::RectF(18.0f, 6.0f, 240.0f, 24.0f), &fmtLeft, &txtLight);
    const std::wstring& toggleKey = SwitcherCore::ToggleKeyName();
    g.DrawString(SwitcherI18n::trf("overlay.subtitle",
                                   {{L"key", toggleKey.empty() ? std::wstring(L"END") : toggleKey}})
                     .c_str(),
                 -1, &fSub, Gdiplus::RectF(18.0f, 30.0f, 220.0f, 20.0f), &fmtLeft, &txtMuted);

    auto addBtnWithFont = [&](float x, float y, float w, float h, const wchar_t* label, int kind,
                              Gdiplus::Color bg, Gdiplus::Color fg, Gdiplus::Color bd,
                              Gdiplus::Font& font, int idxArg = -1) {
      int idx = static_cast<int>(hits.size());
      Gdiplus::RectF r(x, y, w, h);
      hits.push_back({r, kind, idxArg, "", L""});
      if (kind == ToggleMultiMod) hits.back().charKey = selectedCharKey;
      bool hov = (hoverHitIdx == idx && lightboxPath.empty());
      Gdiplus::Color useBg =
          hov ? Gdiplus::Color(bg.GetA(),
                               static_cast<BYTE>(theme.isLight ? std::max(0, bg.GetR() - 14)
                                                               : std::min(255, bg.GetR() + 18)),
                               static_cast<BYTE>(theme.isLight ? std::max(0, bg.GetG() - 14)
                                                               : std::min(255, bg.GetG() + 18)),
                               static_cast<BYTE>(theme.isLight ? std::max(0, bg.GetB() - 14)
                                                               : std::min(255, bg.GetB() + 18)))
              : bg;
      Gdiplus::SolidBrush b(useBg);
      Gdiplus::Pen p(bd, 1.1f);
      FillRoundRect(g, b, r.X, r.Y, r.Width, r.Height, 6.0f);
      DrawRoundRect(g, p, r.X, r.Y, r.Width, r.Height, 6.0f);
      Gdiplus::SolidBrush fb(fg);
      g.DrawString(label, -1, &font, r, &fmtCenter, &fb);
    };
    auto addBtn = [&](float x, float y, float w, float h, const wchar_t* label, int kind,
                      Gdiplus::Color bg, Gdiplus::Color fg, Gdiplus::Color bd, int idxArg = -1) {
      addBtnWithFont(x, y, w, h, label, kind, bg, fg, bd, fBtn, idxArg);
    };

    // Header action buttons (right aligned, width measured per label so long translations
    // never clip).
    auto measureBtn = [&](const wchar_t* label) -> float {
      Gdiplus::RectF bb;
      g.MeasureString(label, -1, &fBtn, Gdiplus::RectF(0.0f, 0.0f, 1024.0f, 40.0f), &bb);
      return bb.Width + 20.0f;
    };
    float bx = lw - 12.0f;
    auto placeBtn = [&](const wchar_t* label, int kind, Gdiplus::Color bg, Gdiplus::Color fg,
                        Gdiplus::Color bd, float fixedW) {
      float w = fixedW > 0.0f ? fixedW : measureBtn(label);
      if (bx - w < 210.0f && kind != 1 && kind != UiFoldToggle && kind != UiDisplayToggle) return;
      bx -= w;
      addBtn(bx, 13.0f, w, 28.0f, label, kind, bg, fg, bd);
      bx -= 7.0f;
    };
    placeBtn(L"×", 1, theme.btnBg, theme.btnFg, theme.btnBd, 28.0f);
    placeBtn(collapsed ? L"▾" : L"—", UiFoldToggle, theme.btnBg, theme.btnFg, theme.btnBd, 28.0f);
    placeBtn(SwitcherI18n::tr("overlay.appearance").c_str(), UiDisplayToggle,
             appearanceOpen ? (theme.isLight ? Gdiplus::Color(255, 250, 232, 180)
                                             : Gdiplus::Color(255, 68, 52, 16))
                            : theme.btnBg,
             appearanceOpen ? (theme.isLight ? Gdiplus::Color(255, 132, 86, 0)
                                             : Gdiplus::Color(255, 253, 224, 71))
                            : theme.btnFg,
             appearanceOpen ? theme.accent : theme.btnBd, 0.0f);
    if (!collapsed) {
      placeBtn(SwitcherI18n::tr("overlay.reload").c_str(), 4, theme.btnBg, theme.btnFg,
               theme.btnBd, 0.0f);
      placeBtn(SwitcherI18n::tr("overlay.refresh").c_str(), 3, theme.btnBg, theme.btnFg,
               theme.btnBd, 0.0f);
      if (suspended) {
        placeBtn(SwitcherI18n::tr("overlay.restore_all").c_str(), 2, Gdiplus::Color(255, 22, 163, 74),
                 Gdiplus::Color(255, 255, 255, 255), Gdiplus::Color(255, 34, 197, 94), 0.0f);
      } else {
        placeBtn(SwitcherI18n::tr("overlay.suspend_all").c_str(), 2, Gdiplus::Color(255, 185, 28, 28),
                 Gdiplus::Color(255, 255, 255, 255), Gdiplus::Color(255, 239, 68, 68), 0.0f);
      }
      if (blockHotkeys) {
        placeBtn(SwitcherI18n::tr("overlay.hotkeys.blocked").c_str(), 8,
                 Gdiplus::Color(255, 18, 56, 46), Gdiplus::Color(255, 110, 231, 183),
                 Gdiplus::Color(255, 16, 185, 129), 0.0f);
      } else {
        placeBtn(SwitcherI18n::tr("overlay.hotkeys.native").c_str(), 8,
                 Gdiplus::Color(255, 66, 45, 18), Gdiplus::Color(255, 253, 224, 71),
                 Gdiplus::Color(255, 234, 179, 8), 0.0f);
      }
    }

    if (!collapsed) {
    // Body region
    float bodyTop = static_cast<float>(kHeaderH);
    float bodyH = std::max(80.0f, lh - static_cast<float>(kHeaderH + kStatusH));
    const int charRowH =
        std::max(kCharRowH, static_cast<int>(std::lround(44.0f * std::max(1.0f, 0.65f + 0.35f * fontScale))));
    const float chipH = std::max(27.0f, std::ceil(20.0f * fontScale + 7.0f));
    const float cardFootH = std::max(kCardFootH, std::ceil(92.0f + 18.0f * std::max(0.0f, fontScale - 1.0f)));
    const float cardH = kCardImgH + cardFootH;

    // Left sidebar (Characters)
    Gdiplus::SolidBrush bgLeft(theme.leftBg);
    g.FillRectangle(&bgLeft, 0.0f, bodyTop, static_cast<float>(leftW), bodyH);
    g.DrawLine(&sepPen, static_cast<float>(leftW), bodyTop, static_cast<float>(leftW),
               bodyTop + bodyH);

    g.DrawString(SwitcherI18n::tr("overlay.character_list").c_str(), -1, &fSub,
                 Gdiplus::RectF(14, bodyTop + 6, 110, 20), &fmtLeft, &txtMuted);
    std::wstring cntTxt =
        SwitcherI18n::trf("overlay.character_count", {{L"count", std::to_wstring(groups.size())}});
    g.DrawString(cntTxt.c_str(), -1, &fSub, Gdiplus::RectF(leftW - 62.0f, bodyTop + 6, 50, 20),
                 &fmtRight, &txtMuted);

    float leftListY = bodyTop + 28.0f;
    float leftListH = bodyH - 34.0f;
    int maxLeftScroll = std::max(
        0, static_cast<int>(groups.size()) * (charRowH + 4) - static_cast<int>(leftListH));
    leftScroll = std::clamp(leftScroll, 0, maxLeftScroll);

    Gdiplus::Region leftClip(
        Gdiplus::RectF(0.0f, leftListY, static_cast<float>(leftW), leftListH));
    g.SetClip(&leftClip, Gdiplus::CombineModeIntersect);

    for (size_t i = 0; i < groups.size(); ++i) {
      const auto& grp = groups[i];
      bool isSel = (grp.charKey == selectedCharKey);

      float ry =
          leftListY + static_cast<float>(i) * (charRowH + 4) - static_cast<float>(leftScroll);
      if (ry + charRowH < leftListY || ry > leftListY + leftListH) continue;

      Gdiplus::RectF r(10.0f, ry, leftW - 20.0f, static_cast<float>(charRowH));
      int hitIdx = static_cast<int>(hits.size());
      Gdiplus::RectF clippedR = ClipRectVert(r, leftListY, leftListY + leftListH);
      if (clippedR.Height > 0.0f) {
        hits.push_back({clippedR, 5, static_cast<int>(i), grp.charKey, L""});
      }
      bool hov = (hoverHitIdx == hitIdx && lightboxPath.empty() && !appearanceOpen);

      Gdiplus::Color rowBg = isSel ? theme.rowSel : (hov ? theme.rowHover : theme.rowBg);
      Gdiplus::Color rowBd = isSel ? Gdiplus::Color(255, 59, 130, 246) : theme.rowBd;
      Gdiplus::SolidBrush rb(rowBg);
      Gdiplus::Pen rp(rowBd, isSel ? 1.5f : 1.0f);
      FillRoundRect(g, rb, r.X, r.Y, r.Width, r.Height, 7.0f);
      DrawRoundRect(g, rp, r.X, r.Y, r.Width, r.Height, 7.0f);

      Gdiplus::Bitmap* avBmp = GetAvatarBitmap(grp.charKey);
      Gdiplus::Color avRing = isSel ? Gdiplus::Color(255, 242, 194, 0)
                                    : (grp.activeCount > 0 ? Gdiplus::Color(255, 74, 222, 128)
                                                           : Gdiplus::Color(255, 62, 72, 92));
      DrawAvatar(g, avBmp, grp.charDisplay.c_str(), r.X + 7.0f, r.Y + (r.Height - 30.0f) * 0.5f,
                 30.0f, 7.0f, avRing, grp.activeCount > 0);

      g.DrawString(grp.charDisplay.c_str(), -1, isSel ? &fBodyBold : &fBody,
                   Gdiplus::RectF(r.X + 43.0f, r.Y, r.Width - 80.0f, r.Height), &fmtLeft,
                   &txtLight);

      std::wstring badge = std::to_wstring(grp.count);
      const float badgeH = std::max(20.0f, std::ceil(15.0f * fontScale + 5.0f));
      Gdiplus::RectF brRect(r.X + r.Width - 34.0f, r.Y + (r.Height - badgeH) * 0.5f, 25.0f, badgeH);
      Gdiplus::SolidBrush badgeBg(isSel ? Gdiplus::Color(255, 59, 130, 246)
                                        : Gdiplus::Color(255, 36, 42, 56));
      FillRoundRect(g, badgeBg, brRect.X, brRect.Y, brRect.Width, brRect.Height, 9.0f);
      Gdiplus::SolidBrush badgeFg(isSel ? Gdiplus::Color(255, 255, 255, 255)
                                        : Gdiplus::Color(255, 148, 163, 184));
      g.DrawString(badge.c_str(), -1, &fSub, brRect, &fmtCenter, &badgeFg);
    }

    // Reset clip to main window for right panel
    g.SetClip(&clipWin);

    float rx0 = static_cast<float>(leftW) + 14.0f;
    float rw = std::max(180.0f, lw - static_cast<float>(leftW) - 28.0f);

    if (selGroup) {
      // Fixed right header: Character avatar + title + compact restore-original button on right
      Gdiplus::Bitmap* hdrBmp = GetAvatarBitmap(selGroup->charKey);
      Gdiplus::Color hdrRing = selGroup->activeCount > 0 ? Gdiplus::Color(255, 74, 222, 128)
                                                         : Gdiplus::Color(255, 242, 194, 0);
      DrawAvatar(g, hdrBmp, selGroup->charDisplay.c_str(), rx0, bodyTop + 10.0f, 36.0f, 8.0f,
                 hdrRing, selGroup->activeCount > 0);
      std::wstring rTitle = SwitcherI18n::trf(
          "overlay.character_header",
          {{L"name", selGroup->charDisplay},
           {L"count", std::to_wstring(selGroup->mods.size())},
           {L"state", selGroup->activeCount > 0 ? SwitcherI18n::tr("overlay.state.enabled")
                                                : SwitcherI18n::tr("overlay.state.original")}});
      // Compact restore-original pill button aligned right in character header
      bool isOrigNow = (selGroup->activeCount == 0);
      std::wstring origTxt = isOrigNow ? SwitcherI18n::tr("overlay.original.current")
                                       : SwitcherI18n::tr("overlay.original.restore");
      Gdiplus::RectF origBounds;
      g.MeasureString(origTxt.c_str(), -1, &fBtn, Gdiplus::RectF(0.0f, 0.0f, 512.0f, 36.0f),
                      &origBounds);
      float origW = std::max(166.0f, std::ceil(origBounds.Width) + 22.0f);
      float titleW = rw - origW - 56.0f;
      if (selGroup->charKey != "other") {
        const auto label = SwitcherI18n::tr(multi ? "overlay.multi.on" : "overlay.multi.off");
        const float width = measureBtn(label.c_str());
        titleW -= width + 8.0f;
        addBtn(rx0 + rw - origW - width - 8.0f, bodyTop + 13.0f, width, 30.0f, label.c_str(),
               ToggleMultiMod, multi ? Gdiplus::Color(18, 56, 46) : Gdiplus::Color(34, 42, 58),
               multi ? Gdiplus::Color(110, 231, 183) : Gdiplus::Color(226, 232, 240),
               multi ? Gdiplus::Color(16, 185, 129) : Gdiplus::Color(84, 94, 116));
      }
      g.DrawString(rTitle.c_str(), -1, &fTitle,
                   Gdiplus::RectF(rx0 + 44.0f, bodyTop + 14.0f, titleW, 26.0f),
                   &fmtLeft, &txtLight);

      Gdiplus::RectF origRect(rx0 + rw - origW, bodyTop + 13.0f, origW, 30.0f);
      int origHit = static_cast<int>(hits.size());
      hits.push_back({origRect, 6, -1, selGroup->charKey, L""});
      bool origHov = (hoverHitIdx == origHit && lightboxPath.empty());
      Gdiplus::SolidBrush ob(isOrigNow ? Gdiplus::Color(255, 38, 46, 62)
                                       : (origHov ? Gdiplus::Color(255, 62, 38, 42)
                                                  : Gdiplus::Color(255, 34, 38, 50)));
      Gdiplus::Pen op(
          isOrigNow ? Gdiplus::Color(255, 242, 194, 0) : Gdiplus::Color(255, 84, 94, 116),
          isOrigNow ? 1.4f : 1.0f);
      FillRoundRect(g, ob, origRect.X, origRect.Y, origRect.Width, origRect.Height, 7.0f);
      DrawRoundRect(g, op, origRect.X, origRect.Y, origRect.Width, origRect.Height, 7.0f);
      Gdiplus::SolidBrush origFg(isOrigNow ? Gdiplus::Color(255, 250, 204, 21)
                                           : Gdiplus::Color(255, 226, 232, 240));
      g.DrawString(origTxt.c_str(), -1, &fBtn, origRect, &fmtCenter, &origFg);

      // Scrollable responsive visual card gallery (1-4 columns based on panel width)
      const int cardCols = EffectiveCardCols(rw);
      float galleryY = bodyTop + 56.0f;
      float galleryH = bodyTop + bodyH - galleryY - 8.0f;
      float cardW =
          (rw - kCardGap * static_cast<float>(cardCols - 1)) / static_cast<float>(cardCols);

      // Every active mod gets its own drawer, even in the non-exclusive Other group.
      struct Drawer {
        size_t modIndex;
        PanelView* view;
        float height;
        std::vector<ChipLayout> chips;
      };
      struct RowBlock {
        size_t startIdx;
        size_t endIdx;
        std::vector<Drawer> drawers;
      };
      std::vector<RowBlock> rows;
      float totalContentH = 0.0f;
      const size_t nMods = selGroup->mods.size();
      for (size_t i = 0; i < nMods; i += static_cast<size_t>(cardCols)) {
        rows.push_back({i, std::min(nMods, i + static_cast<size_t>(cardCols)), {}});
        auto& row = rows.back();
        totalContentH += cardH + 12.0f;
        for (size_t k = i; k < row.endIdx; ++k) {
          const auto& m = selGroup->mods[k];
          if (!m.active) continue;
          const bool opening = visible && !multi && selGroup->activeCount == 1 &&
                               !panelCache.count(m.iniPath);
          PanelView* view = GetPanel(m);
          if (!view && m.switches.empty() && m.sliders.empty()) continue;
          row.drawers.push_back({k, view, 0, {}});
          auto& drawer = row.drawers.back();
          if (view) {
            drawer.height = PanelHeight(*view, galleryH);
            // Keep the whole original sheet in the viewport on selection,
            // without snapping back when the user scrolls up to other mods.
            if (view->focus || (opening && view->mode == OriginalPanel)) {
              rightScroll = static_cast<int>(totalContentH) - 8;
              view->focus = false;
            }
          }
          if (!view || view->mode == AllControls) {
            float chipsH = LayoutSwitchChips(g, fChip, fBadge, m, !blockHotkeys, rw - 24.0f,
                                             drawer.chips, chipH);
            drawer.height += chipsH > 0.0f ? chipsH : 42.0f;
            if (!m.sliders.empty()) drawer.height += 22.0f + m.sliders.size() * 30.0f;
          }
          totalContentH += drawer.height + 12.0f;
        }
      }

      int maxRightScroll =
          std::max(0, static_cast<int>(std::ceil(totalContentH)) - static_cast<int>(galleryH));
      rightScroll = std::clamp(rightScroll, 0, maxRightScroll);

      Gdiplus::Region rightClip(Gdiplus::RectF(rx0 - 2.0f, galleryY, rw + 4.0f, galleryH));
      g.SetClip(&rightClip, Gdiplus::CombineModeIntersect);

      float curY = galleryY - static_cast<float>(rightScroll);
      for (const auto& rb : rows) {
        float rowY = curY;
        curY += cardH + 12.0f;

        // Render up to 4 visual cards in this row
        if (rowY + cardH >= galleryY && rowY <= galleryY + galleryH) {
          for (size_t k = rb.startIdx; k < rb.endIdx; ++k) {
            const auto& m = selGroup->mods[k];
            size_t col = k - rb.startIdx;
            float cx = rx0 + static_cast<float>(col) * (cardW + kCardGap);
            Gdiplus::RectF cardRect(cx, rowY, cardW, cardH);

            int cardHitIdx = static_cast<int>(hits.size());
            Gdiplus::RectF clippedCard = ClipRectVert(cardRect, galleryY, galleryY + galleryH);
            if (clippedCard.Height > 0.0f) {
              hits.push_back(
                  {clippedCard, 7, static_cast<int>(k), selGroup->charKey, m.folderName});
            }
            bool cardHov = (hoverHitIdx == cardHitIdx && lightboxPath.empty());

            // Card shell
            Gdiplus::Color cBg = m.active ? theme.cardActive
                                          : (cardHov ? theme.cardHover : theme.cardBg);
            Gdiplus::Color cBd = m.active ? Gdiplus::Color(255, 34, 197, 94)
                                          : (cardHov ? Gdiplus::Color(255, 59, 130, 246)
                                                     : theme.cardBd);
            Gdiplus::SolidBrush cBr(cBg);
            FillRoundRect(g, cBr, cardRect.X, cardRect.Y, cardRect.Width, cardRect.Height, 10.0f);

            // Top hero cover image
            Gdiplus::Bitmap* prevBmp = GetPreviewBitmap(m.previewPath);
            DrawCardCover(g, prevBmp, cardRect.X + 1.0f, cardRect.Y + 1.0f, cardRect.Width - 2.0f,
                          kCardImgH, 9.0f);

            // Floating top-left badge over cover (Active or Switch count)
            if (m.active) {
              std::wstring actTxt = SwitcherI18n::tr("overlay.active");
              Gdiplus::RectF actBounds;
              g.MeasureString(actTxt.c_str(), -1, &fBadge,
                              Gdiplus::RectF(0.0f, 0.0f, 256.0f, 32.0f), &actBounds);
              float actPillW = std::max(64.0f, std::ceil(actBounds.Width) + 18.0f);
              Gdiplus::RectF stPill(cardRect.X + 8.0f, cardRect.Y + 8.0f, actPillW, 22.0f);
              Gdiplus::SolidBrush spBg(Gdiplus::Color(232, 22, 163, 74));
              FillRoundRect(g, spBg, stPill.X, stPill.Y, stPill.Width, stPill.Height, 11.0f);
              Gdiplus::SolidBrush spFg(Gdiplus::Color(255, 255, 255, 255));
              g.DrawString(actTxt.c_str(), -1, &fBadge, stPill, &fmtCenter, &spFg);
            } else if (m.switchCount > 0) {
              std::wstring swTxt = SwitcherI18n::trf("overlay.switch_count",
                                                     {{L"count", std::to_wstring(m.switchCount)}});
              Gdiplus::RectF swBounds;
              g.MeasureString(swTxt.c_str(), -1, &fBadge, Gdiplus::RectF(0.0f, 0.0f, 256.0f, 32.0f),
                              &swBounds);
              float swPillW = std::min(cardRect.Width - 68.0f,
                                       std::max(54.0f, std::ceil(swBounds.Width) + 16.0f));
              Gdiplus::RectF stPill(cardRect.X + 8.0f, cardRect.Y + 8.0f, swPillW, 22.0f);
              Gdiplus::SolidBrush spBg(Gdiplus::Color(205, 15, 23, 42));
              Gdiplus::Pen spBd(Gdiplus::Color(180, 71, 85, 105), 1.0f);
              FillRoundRect(g, spBg, stPill.X, stPill.Y, stPill.Width, stPill.Height, 11.0f);
              DrawRoundRect(g, spBd, stPill.X, stPill.Y, stPill.Width, stPill.Height, 11.0f);
              Gdiplus::SolidBrush spFg(Gdiplus::Color(255, 226, 232, 240));
              g.DrawString(swTxt.c_str(), -1, &fBadge, stPill, &fmtCenter, &spFg);
            }

            // Floating top-right zoom pill button when preview image exists (kind=9, pushed on
            // top of card hit).
            if (prevBmp) {
              std::wstring zTxt = SwitcherI18n::tr("overlay.zoom");
              Gdiplus::RectF zBounds;
              g.MeasureString(zTxt.c_str(), -1, &fBadge, Gdiplus::RectF(0.0f, 0.0f, 256.0f, 32.0f),
                              &zBounds);
              float zW = std::max(44.0f, std::ceil(zBounds.Width) + 14.0f);
              Gdiplus::RectF zRect(cardRect.X + cardRect.Width - zW - 8.0f, cardRect.Y + 8.0f, zW,
                                   22.0f);
              Gdiplus::RectF clippedZ = ClipRectVert(zRect, galleryY, galleryY + galleryH);
              bool zHov = false;
              if (clippedZ.Height > 0.0f) {
                int zHit = static_cast<int>(hits.size());
                hits.push_back({clippedZ, 9, static_cast<int>(k), selGroup->charKey, m.folderName});
                zHov = (hoverHitIdx == zHit && lightboxPath.empty());
              }
              Gdiplus::SolidBrush zBg(zHov ? Gdiplus::Color(240, 242, 194, 0)
                                           : Gdiplus::Color(205, 15, 23, 42));
              Gdiplus::Pen zBd(
                  zHov ? Gdiplus::Color(255, 250, 204, 21) : Gdiplus::Color(180, 100, 116, 139),
                  1.0f);
              FillRoundRect(g, zBg, zRect.X, zRect.Y, zRect.Width, zRect.Height, 11.0f);
              DrawRoundRect(g, zBd, zRect.X, zRect.Y, zRect.Width, zRect.Height, 11.0f);
              Gdiplus::SolidBrush zFg(zHov ? Gdiplus::Color(255, 15, 23, 42)
                                           : Gdiplus::Color(255, 241, 245, 249));
              g.DrawString(zTxt.c_str(), -1, &fBadge, zRect, &fmtCenter, &zFg);
            }

            // Card footer: Name, metadata, full-width primary action button
            float footY = cardRect.Y + kCardImgH;
            const float titleH = std::max(20.0f, std::ceil(15.0f * fontScale + 5.0f));
            const float metaH = std::max(16.0f, std::ceil(13.0f * fontScale + 4.0f));
            g.DrawString(
                m.displayName.c_str(), -1, &fCardTitle,
                Gdiplus::RectF(cardRect.X + 10.0f, footY + 6.0f, cardRect.Width - 20.0f, titleH),
                &fmtLeft, &txtLight);

            wchar_t sizeText[32];
            std::swprintf(sizeText, 32, L"%.1f", m.sizeMb);
            std::wstring meta = SwitcherI18n::trf(
                m.switchCount > 0 ? "overlay.switch_meta" : "overlay.switch_meta_none",
                {{L"size", sizeText}, {L"count", std::to_wstring(m.switchCount)}});
            g.DrawString(
                meta.c_str(), -1, &fSub,
                Gdiplus::RectF(cardRect.X + 10.0f, footY + 6.0f + titleH + 1.0f,
                               cardRect.Width - 20.0f, metaH),
                &fmtLeft, &txtMuted);

            const float actBtnH = 28.0f;
            Gdiplus::RectF actBtn(cardRect.X + 10.0f, cardRect.GetBottom() - actBtnH - 10.0f,
                                  cardRect.Width - 20.0f, actBtnH);
            Gdiplus::SolidBrush actBg(m.active ? Gdiplus::Color(255, 22, 163, 74)
                                               : (cardHov ? Gdiplus::Color(255, 59, 130, 246)
                                                          : Gdiplus::Color(255, 37, 99, 235)));
            FillRoundRect(g, actBg, actBtn.X, actBtn.Y, actBtn.Width, actBtn.Height, 6.0f);
            Gdiplus::SolidBrush actFg(Gdiplus::Color(255, 255, 255, 255));
            const char* action = m.active ? (multi ? "overlay.disable_mod" : "overlay.active")
                                          : "overlay.load_mod";
            g.DrawString(SwitcherI18n::tr(action).c_str(), -1, &fBtn, actBtn, &fmtCenter, &actFg);

            // Outer card border drawn last so it cleanly wraps cover + footer.
            Gdiplus::Pen cPen(cBd, m.active ? 1.8f : (cardHov ? 1.4f : 1.0f));
            DrawRoundRect(g, cPen, cardRect.X, cardRect.Y, cardRect.Width, cardRect.Height, 10.0f);
          }
        }

        for (const auto& drawer : rb.drawers) {
          const auto& am = selGroup->mods[drawer.modIndex];
          float dy = curY - 4.0f;
          curY += drawer.height + 12.0f;
          if (dy + drawer.height >= galleryY && dy <= galleryY + galleryH) {
            Gdiplus::RectF drawerRect(rx0, dy, rw, drawer.height);
            Gdiplus::SolidBrush dBg(drawer.view ? Gdiplus::Color(17, 23, 32)
                                               : Gdiplus::Color(18, 34, 30));
            Gdiplus::Pen dBd(drawer.view ? Gdiplus::Color(54, 69, 85)
                                         : Gdiplus::Color(34, 197, 94), 1.3f);
            FillRoundRect(g, dBg, drawerRect.X, drawerRect.Y, drawerRect.Width, drawerRect.Height,
                          9.0f);
            DrawRoundRect(g, dBd, drawerRect.X, drawerRect.Y, drawerRect.Width, drawerRect.Height,
                          9.0f);

            // Small indicator notch aligned under the active card's column
            size_t actCol = drawer.modIndex - rb.startIdx;
            float notchX = rx0 + static_cast<float>(actCol) * (cardW + kCardGap) + cardW * 0.5f;
            Gdiplus::SolidBrush notchBr(Gdiplus::Color(255, 34, 197, 94));
            g.FillRectangle(&notchBr, notchX - 18.0f, dy - 2.0f, 36.0f, 3.0f);

            if (drawer.view) {
              DrawPanel(g, drawerRect, am, *drawer.view, galleryY, galleryY + galleryH, fBody,
                        fBodyBold);
              if (drawer.view->mode != AllControls) continue;
              drawerRect.Y += PanelHeight(*drawer.view, galleryH);
            }

            std::wstring modeTxt = blockHotkeys ? SwitcherI18n::tr("overlay.keyboard.blocked")
                                                : SwitcherI18n::tr("overlay.keyboard.enabled");
            Gdiplus::RectF modeBounds;
            g.MeasureString(modeTxt.c_str(), -1, &fSub, Gdiplus::RectF(0.0f, 0.0f, 512.0f, 32.0f),
                            &modeBounds);
            float modeW = std::max(144.0f, std::ceil(modeBounds.Width) + 12.0f);

            std::wstring cap =
                SwitcherI18n::trf("overlay.part_switches", {{L"name", am.displayName}});
            Gdiplus::SolidBrush capFg(Gdiplus::Color(255, 134, 239, 172));
            g.DrawString(cap.c_str(), -1, &fBtn,
                         Gdiplus::RectF(drawerRect.X + 12.0f, drawerRect.Y + 6.0f,
                                        drawerRect.Width - modeW - 28.0f, 20.0f),
                         &fmtLeft, &capFg);

            Gdiplus::SolidBrush modeFg(blockHotkeys ? Gdiplus::Color(255, 110, 231, 183)
                                                    : Gdiplus::Color(255, 253, 224, 71));
            g.DrawString(modeTxt.c_str(), -1, &fSub,
                         Gdiplus::RectF(drawerRect.X + drawerRect.Width - modeW - 12.0f,
                                        drawerRect.Y + 6.0f, modeW, 20.0f),
                         &fmtRight, &modeFg);

            float chipsOriginX = drawerRect.X + 12.0f;
            float chipsOriginY = drawerRect.Y + 30.0f;
            for (const auto& cl : drawer.chips) {
              Gdiplus::RectF cr(chipsOriginX + cl.relX, chipsOriginY + cl.relY, cl.w, cl.h);
              Gdiplus::RectF clippedCr = ClipRectVert(cr, galleryY, galleryY + galleryH);
              bool chipHov = false;
              if (clippedCr.Height > 0.0f) {
                int cHit = static_cast<int>(hits.size());
                hits.push_back({clippedCr, 10, cl.switchIdx, selGroup->charKey, am.folderName});
                chipHov = (hoverHitIdx == cHit && lightboxPath.empty());
              }

              Gdiplus::Color chipBg = cl.isOn ? (chipHov ? Gdiplus::Color(255, 26, 82, 65)
                                                         : Gdiplus::Color(255, 20, 66, 52))
                                              : (chipHov ? Gdiplus::Color(255, 44, 52, 68)
                                                         : Gdiplus::Color(255, 30, 36, 48));
              Gdiplus::Color chipBd = cl.isOn ? Gdiplus::Color(255, 52, 211, 153)
                                              : (chipHov ? Gdiplus::Color(255, 96, 165, 250)
                                                         : Gdiplus::Color(255, 58, 68, 86));
              Gdiplus::SolidBrush chipBr(chipBg);
              Gdiplus::Pen chipPen(chipBd, 1.0f);
              FillRoundRect(g, chipBr, cr.X, cr.Y, cr.Width, cr.Height, 6.0f);
              DrawRoundRect(g, chipPen, cr.X, cr.Y, cr.Width, cr.Height, 6.0f);

              Gdiplus::SolidBrush dotBr(cl.isOn ? Gdiplus::Color(255, 74, 222, 128)
                                                : Gdiplus::Color(255, 100, 116, 139));
              g.FillEllipse(&dotBr, cr.X + 7.0f, cr.Y + (cr.Height - 6.0f) * 0.5f, 6.0f, 6.0f);

              float badgeW = std::max(26.0f, static_cast<float>(cl.badge.size()) * 8.5f + 10.0f);
              Gdiplus::RectF bRect(cr.X + cr.Width - badgeW - 4.0f, cr.Y + 4.0f, badgeW,
                                   cr.Height - 8.0f);
              Gdiplus::SolidBrush bBg(cl.isOn ? Gdiplus::Color(255, 16, 185, 129)
                                              : Gdiplus::Color(255, 48, 56, 72));
              FillRoundRect(g, bBg, bRect.X, bRect.Y, bRect.Width, bRect.Height, 4.0f);
              Gdiplus::SolidBrush bFg(cl.isOn ? Gdiplus::Color(255, 10, 20, 16)
                                              : Gdiplus::Color(255, 203, 213, 225));
              g.DrawString(cl.badge.c_str(), -1, &fBadge, bRect, &fmtCenter, &bFg);

              Gdiplus::SolidBrush tFg(cl.isOn ? Gdiplus::Color(255, 236, 253, 245)
                                              : Gdiplus::Color(255, 203, 213, 225));
              g.DrawString(cl.title.c_str(), -1, &fChip,
                           Gdiplus::RectF(cr.X + 17.0f, cr.Y, cr.Width - badgeW - 24.0f, cr.Height),
                           &fmtLeft, &tFg);
            }

            // Continuous shape sliders (EFF ShapeControl declarations) below the chips
            if (!am.sliders.empty()) {
              float chipsBodyH =
                  drawer.chips.empty() ? 0.0f : (drawer.chips.back().relY + drawer.chips.back().h + 7.0f);
              float slTitleY = drawerRect.Y + 30.0f + chipsBodyH;
              bool captured = EffControlApi::Available();
              std::wstring slCap = captured ? SwitcherI18n::tr("overlay.sliders_title")
                                            : SwitcherI18n::tr("overlay.sliders_waiting");
              Gdiplus::SolidBrush slCapFg(captured ? Gdiplus::Color(255, 134, 239, 172)
                                                   : Gdiplus::Color(255, 253, 224, 71));
              g.DrawString(
                  slCap.c_str(), -1, &fSub,
                  Gdiplus::RectF(drawerRect.X + 12.0f, slTitleY, drawerRect.Width - 24.0f, 18.0f),
                  &fmtLeft, &slCapFg);

              float rowY = slTitleY + 22.0f;
              float labelW = 150.0f;
              float valueW = 52.0f;
              float trackX = drawerRect.X + 12.0f + labelW + 8.0f;
              float trackW = drawerRect.Width - 24.0f - labelW - 8.0f - valueW - 8.0f;
              for (size_t si = 0; si < am.sliders.size(); ++si) {
                const auto& sl = am.sliders[si];
                float ry = rowY + static_cast<float>(si) * 30.0f;

                g.DrawString(SwitcherCore::CleanPanelLabel(sl.label).c_str(), -1, &fChip,
                             Gdiplus::RectF(drawerRect.X + 12.0f, ry, labelW, 24.0f), &fmtLeft,
                             &txtLight);

                // Track hit rect (kind=12) spans the full row height for easy grabbing
                Gdiplus::RectF trackHit(trackX, ry, trackW, 24.0f);
                Gdiplus::RectF clippedT = ClipRectVert(trackHit, galleryY, galleryY + galleryH);
                bool trHov = false;
                if (clippedT.Height > 0.0f) {
                  int tHit = static_cast<int>(hits.size());
                  hits.push_back(
                      {clippedT, 12, static_cast<int>(si), selGroup->charKey, am.folderName});
                  hits.back().track = trackHit;
                  hits.back().minimum = sl.minimum;
                  hits.back().maximum = sl.maximum;
                  trHov = (hoverHitIdx == tHit && lightboxPath.empty());
                }

                float range = static_cast<float>(sl.maximum - sl.minimum);
                float frac =
                    range > 0.0f ? static_cast<float>((sl.currentVal - sl.minimum) / range) : 0.0f;
                frac = std::clamp(frac, 0.0f, 1.0f);

                float barY = ry + 8.0f;
                Gdiplus::SolidBrush trackBr(Gdiplus::Color(255, 30, 36, 48));
                Gdiplus::Pen trackPen(
                    trHov ? Gdiplus::Color(255, 96, 165, 250) : Gdiplus::Color(255, 58, 68, 86),
                    1.0f);
                FillRoundRect(g, trackBr, trackX, barY, trackW, 8.0f, 4.0f);
                DrawRoundRect(g, trackPen, trackX, barY, trackW, 8.0f, 4.0f);
                if (frac > 0.0f) {
                  Gdiplus::SolidBrush fillBr(Gdiplus::Color(255, 52, 211, 153));
                  FillRoundRect(g, fillBr, trackX, barY, trackW * frac, 8.0f, 4.0f);
                }
                float knobX = trackX + trackW * frac;
                Gdiplus::SolidBrush knobBr(trHov ? Gdiplus::Color(255, 250, 204, 21)
                                                 : Gdiplus::Color(255, 241, 245, 249));
                g.FillEllipse(&knobBr, knobX - 6.0f, barY - 3.0f, 12.0f, 14.0f);

                wchar_t valText[32];
                std::swprintf(valText, 32, L"%.2f", sl.currentVal);
                Gdiplus::SolidBrush valFg(Gdiplus::Color(255, 203, 213, 225));
                g.DrawString(valText, -1, &fSub,
                             Gdiplus::RectF(trackX + trackW + 8.0f, ry, valueW, 24.0f), &fmtLeft,
                             &valFg);
              }
            }
          }
        }
      }
      if (maxRightScroll > 0) {
        g.SetClip(&clipWin);
        float thumbH = std::max(24.0f, galleryH * galleryH / totalContentH);
        float thumbY = galleryY + (galleryH - thumbH) * rightScroll / maxRightScroll;
        Gdiplus::SolidBrush thumb(Gdiplus::Color(185, 110, 143, 162));
        FillRoundRect(g, thumb, rx0 + rw + 5.0f, thumbY, 4.0f, thumbH, 2.0f);
      }
    } else {
      g.DrawString(SwitcherI18n::tr("overlay.empty").c_str(), -1, &fBody,
                   Gdiplus::RectF(rx0, bodyTop + 60, rw, 40), &fmtCenter, &txtMuted);
    }

    // Bottom status bar
    g.SetClip(&clipWin);
    float stY = lh - static_cast<float>(kStatusH);
    Gdiplus::SolidBrush bgStatus(theme.statusBg);
    g.FillRectangle(&bgStatus, 0.0f, stY, lw, static_cast<float>(kStatusH));
    g.DrawLine(&sepPen, 0.0f, stY, lw, stY);
    Gdiplus::SolidBrush stFg(theme.statusFg);
    float statusWidth = panelHint.empty() ? lw - 48.0f : static_cast<float>(leftW) + 74.0f;
    g.DrawString(status.c_str(), -1, &fSub,
                 Gdiplus::RectF(16.0f, stY, statusWidth, static_cast<float>(kStatusH)), &fmtLeft,
                 &stFg);
    if (!panelHint.empty()) {
      const float hintX = statusWidth + 32.0f;
      Gdiplus::SolidBrush hintInk(theme.isLight ? Gdiplus::Color(255, 160, 104, 0)
                                                : Gdiplus::Color(255, 253, 221, 134));
      g.DrawLine(&sepPen, hintX - 10.0f, stY + 7.0f, hintX - 10.0f,
                 stY + static_cast<float>(kStatusH) - 7.0f);
      g.DrawString(panelHint.c_str(), -1, &fBodyBold,
                   Gdiplus::RectF(hintX, stY, std::max(40.0f, lw - hintX - 24.0f),
                                  static_cast<float>(kStatusH)),
                   &fmtLeft, &hintInk);
    }

    // Bottom-right visual resize grip
    Gdiplus::Pen gripPen(theme.txtMuted, 1.25f);
    for (float inset : {5.0f, 9.0f, 13.0f}) {
      g.DrawLine(&gripPen, lw - 17.0f + inset, lh - 4.0f, lw - 4.0f, lh - 17.0f + inset);
    }

    // Floating Display & Appearance Popover
    if (appearanceOpen && lightboxPath.empty()) {
      const float popW = std::min(388.0f, std::max(280.0f, lw - 24.0f));
      const float popH = 314.0f;
      const float popX = std::max(8.0f, lw - popW - 12.0f);
      const float popY = std::clamp(static_cast<float>(kHeaderH) + 8.0f, 4.0f,
                                    std::max(4.0f, lh - popH - 8.0f));

      Gdiplus::SolidBrush shadowBr(Gdiplus::Color(110, 0, 0, 0));
      FillRoundRect(g, shadowBr, popX + 4.0f, popY + 6.0f, popW, popH, 10.0f);
      Gdiplus::SolidBrush popFill(theme.popBg);
      Gdiplus::Pen popPen(theme.popBd, 1.25f);
      FillRoundRect(g, popFill, popX, popY, popW, popH, 10.0f);
      DrawRoundRect(g, popPen, popX, popY, popW, popH, 10.0f);
      hits.push_back({Gdiplus::RectF(popX, popY, popW, popH), UiPopoverCatch, -1, "", L""});

      float cy = popY + 12.0f;
      const float innerX = popX + 14.0f;
      const float innerW = popW - 28.0f;
      g.DrawString(SwitcherI18n::tr("overlay.appearance.title").c_str(), -1, &fPopBold,
                   Gdiplus::RectF(innerX, cy, innerW - 130.0f, 20.0f), &fmtLeft, &txtLight);
      std::wstring dimText = std::to_wstring(windowWidth) + L"×" + std::to_wstring(windowHeight) +
                             L" · " + std::to_wstring(uiScalePct) + L"%";
      g.DrawString(dimText.c_str(), -1, &fPopSub,
                   Gdiplus::RectF(innerX + innerW - 130.0f, cy, 130.0f, 20.0f), &fmtRight, &txtMuted);
      cy += 28.0f;

      auto drawSliderCell = [&](float sx, float sy, float sw, const wchar_t* label, int valPct,
                                int minPct, int maxPct, int kind, Gdiplus::Color fillCol) {
        g.DrawString(label, -1, &fPopSub, Gdiplus::RectF(sx, sy, sw - 46.0f, 18.0f), &fmtLeft,
                     &txtLight);
        std::wstring pctStr = std::to_wstring(valPct) + L"%";
        g.DrawString(pctStr.c_str(), -1, &fPopSub,
                     Gdiplus::RectF(sx + sw - 46.0f, sy, 46.0f, 18.0f), &fmtRight, &txtMuted);
        const float trackY = sy + 20.0f;
        Gdiplus::RectF tr(sx, trackY + 5.0f, sw, 6.0f);
        Gdiplus::SolidBrush trBg(theme.trackBg);
        FillRoundRect(g, trBg, tr.X, tr.Y, tr.Width, tr.Height, 3.0f);
        float frac = std::clamp(
            static_cast<float>(valPct - minPct) / static_cast<float>(maxPct - minPct), 0.0f, 1.0f);
        if (frac > 0.0f) {
          Gdiplus::SolidBrush trFg(fillCol);
          FillRoundRect(g, trFg, tr.X, tr.Y, std::max(6.0f, tr.Width * frac), tr.Height, 3.0f);
        }
        float kx = tr.X + tr.Width * frac;
        Gdiplus::SolidBrush knobBr(fillCol);
        Gdiplus::Pen knobBd(theme.popBg, 1.5f);
        g.FillEllipse(&knobBr, kx - 6.5f, tr.Y - 3.5f, 13.0f, 13.0f);
        g.DrawEllipse(&knobBd, kx - 6.5f, tr.Y - 3.5f, 13.0f, 13.0f);

        HitRect slHit{};
        slHit.rect = Gdiplus::RectF(tr.X - 6.0f, trackY - 2.0f, tr.Width + 12.0f, 20.0f);
        slHit.kind = kind;
        slHit.track = tr;
        slHit.minimum = minPct;
        slHit.maximum = maxPct;
        hits.push_back(slHit);
      };

      const float colGap = 14.0f;
      const float colW = (innerW - colGap) * 0.5f;
      drawSliderCell(innerX, cy, colW, SwitcherI18n::tr("overlay.appearance.opacity").c_str(),
                     opacityPct, 35, 100, UiOpacitySlider, theme.accent);
      drawSliderCell(innerX + colW + colGap, cy, colW,
                     SwitcherI18n::tr("overlay.appearance.bg_alpha").c_str(), bgAlphaPct, 20, 100,
                     UiBgAlphaSlider, Gdiplus::Color(255, 56, 189, 248));
      cy += 44.0f;

      drawSliderCell(innerX, cy, colW, SwitcherI18n::tr("overlay.appearance.ui_scale").c_str(),
                     uiScalePct, 75, 150, UiScaleSlider, Gdiplus::Color(255, 52, 211, 153));
      drawSliderCell(innerX + colW + colGap, cy, colW,
                     SwitcherI18n::tr("overlay.appearance.font_scale").c_str(), fontScalePct, 80,
                     140, UiFontScaleSlider, Gdiplus::Color(255, 167, 139, 250));
      cy += 44.0f;

      auto drawPillRow = [&](const wchar_t* label, const std::vector<std::pair<std::wstring, int>>& opts,
                             int activeVal, int kind) {
        g.DrawString(label, -1, &fPopSub, Gdiplus::RectF(innerX, cy, innerW, 18.0f), &fmtLeft,
                     &txtMuted);
        cy += 20.0f;
        const float gap = 6.0f;
        const float bw = (innerW - gap * static_cast<float>(opts.size() - 1)) /
                         static_cast<float>(opts.size());
        for (size_t i = 0; i < opts.size(); ++i) {
          const bool active = (opts[i].second == activeVal);
          Gdiplus::Color pBg = active
                                   ? (theme.isLight ? Gdiplus::Color(255, 250, 232, 180)
                                                    : Gdiplus::Color(255, 68, 52, 16))
                                   : theme.btnBg;
          Gdiplus::Color pFg = active
                                   ? (theme.isLight ? Gdiplus::Color(255, 132, 86, 0)
                                                    : Gdiplus::Color(255, 253, 224, 71))
                                   : theme.btnFg;
          Gdiplus::Color pBd = active ? theme.accent : theme.btnBd;
          addBtnWithFont(innerX + static_cast<float>(i) * (bw + gap), cy, bw, 25.0f,
                         opts[i].first.c_str(), kind, pBg, pFg, pBd, fPopBtn, opts[i].second);
        }
        cy += 32.0f;
      };

      drawPillRow(SwitcherI18n::tr("overlay.appearance.theme").c_str(),
                  {{SwitcherI18n::tr("overlay.appearance.theme.dark"), 0},
                   {SwitcherI18n::tr("overlay.appearance.theme.glass"), 1},
                   {SwitcherI18n::tr("overlay.appearance.theme.obsidian"), 2},
                   {SwitcherI18n::tr("overlay.appearance.theme.light"), 3}},
                  themeId, UiThemePreset);

      int activeSize = (windowWidth <= 840) ? 0 : (windowWidth >= 1240 ? 2 : 1);
      drawPillRow(SwitcherI18n::tr("overlay.appearance.size").c_str(),
                  {{SwitcherI18n::tr("overlay.appearance.size.compact"), 0},
                   {SwitcherI18n::tr("overlay.appearance.size.standard"), 1},
                   {SwitcherI18n::tr("overlay.appearance.size.large"), 2}},
                  activeSize, UiSizePreset);

      g.DrawString(SwitcherI18n::tr("overlay.appearance.dock").c_str(), -1, &fPopSub,
                   Gdiplus::RectF(innerX, cy, innerW, 18.0f), &fmtLeft, &txtMuted);
      cy += 20.0f;
      const float dGap = 6.0f;
      const float dW = (innerW - dGap * 3.0f) / 4.0f;
      addBtnWithFont(innerX, cy, dW, 25.0f, SwitcherI18n::tr("overlay.appearance.dock.left").c_str(),
                     UiDockPreset, theme.btnBg, theme.btnFg, theme.btnBd, fPopBtn, -1);
      addBtnWithFont(innerX + (dW + dGap), cy, dW, 25.0f,
                     SwitcherI18n::tr("overlay.appearance.dock.center").c_str(), UiDockPreset,
                     theme.btnBg, theme.btnFg, theme.btnBd, fPopBtn, 0);
      addBtnWithFont(innerX + 2.0f * (dW + dGap), cy, dW, 25.0f,
                     SwitcherI18n::tr("overlay.appearance.dock.right").c_str(), UiDockPreset,
                     theme.btnBg, theme.btnFg, theme.btnBd, fPopBtn, 1);
      addBtnWithFont(innerX + 3.0f * (dW + dGap), cy, dW, 25.0f,
                     SwitcherI18n::tr("overlay.appearance.reset").c_str(), UiResetDisplay,
                     theme.btnBg, theme.btnFg, theme.btnBd, fPopBtn, 0);
      cy += 30.0f;

      g.DrawString(SwitcherI18n::tr("overlay.appearance.resize_hint").c_str(), -1, &fPopHint,
                   Gdiplus::RectF(innerX, cy, innerW, 16.0f), &fmtLeft, &txtMuted);
    }

    // Preview lightbox overlay
    if (!lightboxPath.empty()) {
      Gdiplus::SolidBrush scrim(Gdiplus::Color(218, 8, 10, 15));
      g.FillRectangle(&scrim, 0.0f, 0.0f, lw, lh);
      hits.push_back({Gdiplus::RectF(0.0f, 0.0f, lw, lh), 11, -1, "", L""});

      Gdiplus::Bitmap* lbBmp = GetPreviewBitmap(lightboxPath);
      float maxImgW = std::max(160.0f, lw - 120.0f);
      float maxImgH = std::max(140.0f, lh - 130.0f);
      float drawW = 480.0f;
      float drawH = 360.0f;
      if (lbBmp && lbBmp->GetWidth() > 0 && lbBmp->GetHeight() > 0) {
        float iw = static_cast<float>(lbBmp->GetWidth());
        float ih = static_cast<float>(lbBmp->GetHeight());
        float scale = std::min(maxImgW / iw, maxImgH / ih);
        drawW = std::max(120.0f, iw * scale);
        drawH = std::max(120.0f, ih * scale);
      }
      float frameW = std::max(320.0f, drawW + 24.0f);
      float frameH = drawH + 56.0f;
      float fx = (lw - frameW) * 0.5f;
      float fy = (lh - frameH) * 0.5f;

      Gdiplus::SolidBrush frameBg(Gdiplus::Color(255, 22, 26, 36));
      Gdiplus::Pen frameBd(Gdiplus::Color(255, 242, 194, 0), 1.5f);
      FillRoundRect(g, frameBg, fx, fy, frameW, frameH, 10.0f);
      DrawRoundRect(g, frameBd, fx, fy, frameW, frameH, 10.0f);

      if (lbBmp) {
        float ix = fx + (frameW - drawW) * 0.5f;
        float iy = fy + 12.0f;
        Gdiplus::GraphicsState st = g.Save();
        Gdiplus::GraphicsPath imgClip;
        AddRoundedPath(imgClip, ix, iy, drawW, drawH, 6.0f);
        g.SetClip(&imgClip, Gdiplus::CombineModeIntersect);
        g.SetInterpolationMode(Gdiplus::InterpolationModeHighQualityBicubic);
        g.DrawImage(lbBmp, Gdiplus::RectF(ix, iy, drawW, drawH));
        g.Restore(st);
      }
      std::wstring closeTxt = SwitcherI18n::tr("overlay.click_close");
      Gdiplus::RectF closeBounds;
      g.MeasureString(closeTxt.c_str(), -1, &fSub, Gdiplus::RectF(0.0f, 0.0f, 512.0f, 36.0f),
                      &closeBounds);
      float closeW = std::max(106.0f, std::ceil(closeBounds.Width) + 12.0f);
      g.DrawString(lightboxTitle.c_str(), -1, &fBodyBold,
                   Gdiplus::RectF(fx + 14.0f, fy + drawH + 18.0f, frameW - closeW - 32.0f, 28.0f),
                   &fmtLeft, &txtLight);
      g.DrawString(closeTxt.c_str(), -1, &fSub,
                   Gdiplus::RectF(fx + frameW - closeW - 14.0f, fy + drawH + 18.0f, closeW, 28.0f),
                   &fmtRight, &txtMuted);
    }
    }  // end if (!collapsed)

    // Outer border
    g.ResetClip();
    Gdiplus::Pen outerBorder(theme.outerBorder, 1.2f);
    DrawRoundRect(g, outerBorder, 1.0f, 1.0f, lw - 2.0f, lh - 2.0f, 12.0f);
  }

  POINT ptSrc{0, 0};
  SIZE sz{windowWidth, windowHeight};
  BLENDFUNCTION bf{};
  bf.BlendOp = AC_SRC_OVER;
  bf.SourceConstantAlpha =
      static_cast<BYTE>(std::clamp(static_cast<int>(std::lround(opacityPct * 2.55)), 89, 255));
  bf.AlphaFormat = AC_SRC_ALPHA;
  UpdateLayeredWindow(hwnd, screenDC, nullptr, &sz, memDC, &ptSrc, 0, &bf, ULW_ALPHA);

  std::wstring& shotPath = DevScreenshotPath();
  if (!shotPath.empty()) {
    screenshotSaved = false;
    CLSID pngClsid;
    if (FindEncoderClsid(L"image/png", &pngClsid) == 0) {
      Gdiplus::Bitmap bmp(windowWidth, windowHeight, windowWidth * 4, PixelFormat32bppPARGB, static_cast<BYTE*>(bits));
      screenshotSaved = bmp.Save(shotPath.c_str(), &pngClsid, nullptr) == Gdiplus::Ok;
    }
    shotPath.clear();
  }

  SelectObject(memDC, oldBmp);
  DeleteObject(dib);
  DeleteDC(memDC);
  ReleaseDC(nullptr, screenDC);
}

}  // namespace SwitcherUI
