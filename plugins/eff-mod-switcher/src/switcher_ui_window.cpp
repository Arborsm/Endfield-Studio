#include "switcher_ui.h"

#include <algorithm>
#include <cmath>

namespace SwitcherUI {

void OverlayWindow::CancelDrag() {
  dragging = false;
  resizeEdge = 0;
  controlDrag = {};
  if (hwnd && GetCapture() == hwnd) ReleaseCapture();
}

int OverlayWindow::CollapsedHeight() const {
  return std::max(kHeaderH + 2, static_cast<int>(std::lround(static_cast<float>(kHeaderH + 2) * UiScale())));
}

int OverlayWindow::EffectiveLeftWidth() const {
  return LogicalWidth() < 820.0f ? 168 : kLeftW;
}

int OverlayWindow::EffectiveCardCols(float rightWidth) const {
  if (rightWidth >= 900.0f) return 4;
  if (rightWidth >= 600.0f) return 3;
  if (rightWidth >= 380.0f) return 2;
  return 1;
}

int OverlayWindow::ResizeEdgeAt(float x, float y) const {
  if (!lightboxPath.empty()) return 0;
  constexpr float b = 7.0f;
  int edge = 0;
  if (x <= b) edge |= 1;
  else if (x >= static_cast<float>(windowWidth) - b) edge |= 2;
  if (!collapsed) {
    if (y <= b) edge |= 4;
    else if (y >= static_cast<float>(windowHeight) - b) edge |= 8;
    if (x >= static_cast<float>(windowWidth) - 18.0f &&
        y >= static_cast<float>(windowHeight) - 18.0f) {
      edge = 2 | 8;
    }
  }
  return edge;
}

void OverlayWindow::UpdateResizeCursor(int edge) const {
  WORD id = 32512;  // IDC_ARROW
  if (edge == (1 | 4) || edge == (2 | 8)) id = 32642;       // IDC_SIZENWSE
  else if (edge == (2 | 4) || edge == (1 | 8)) id = 32643;  // IDC_SIZENESW
  else if (edge == 1 || edge == 2) id = 32644;              // IDC_SIZEWE
  else if (edge == 4 || edge == 8) id = 32645;              // IDC_SIZENS
  SetCursor(LoadCursorW(nullptr, MAKEINTRESOURCEW(id)));
}

void OverlayWindow::ClampAndMoveWindow(int x, int y, int w, int h) {
  int sx = GetSystemMetrics(SM_CXSCREEN);
  int sy = GetSystemMetrics(SM_CYSCREEN);
  int maxW = std::max(kMinWindowWidth, sx - 20);
  int maxH = std::max(kMinWindowHeight, sy - 20);
  windowWidth = std::clamp(w, kMinWindowWidth, maxW);
  if (collapsed) {
    windowHeight = CollapsedHeight();
  } else {
    expandedHeight = windowHeight = std::clamp(h, kMinWindowHeight, maxH);
  }
  x = std::clamp(x, 0, std::max(0, sx - windowWidth));
  y = std::clamp(y, 0, std::max(0, sy - windowHeight));
  if (hwnd) {
    SetWindowPos(hwnd, HWND_TOPMOST, x, y, windowWidth, windowHeight, SWP_NOACTIVATE);
  }
}

void OverlayWindow::PersistDisplayPrefs() {
  if (!mgr) return;
  int x = INT_MIN, y = INT_MIN;
  if (hwnd) {
    RECT rc{};
    if (GetWindowRect(hwnd, &rc)) {
      x = rc.left;
      y = rc.top;
    }
  }
  mgr->SaveUiPrefs(x, y, windowWidth, collapsed ? expandedHeight : windowHeight, opacityPct,
                   bgAlphaPct, themeId, uiScalePct, fontScalePct);
}

void OverlayWindow::ApplySizePreset(int presetIdx) {
  int w = 1080, h = 780;
  if (presetIdx == 0) {
    w = 760;
    h = 620;
  } else if (presetIdx == 2) {
    w = 1360;
    h = 920;
  }
  collapsed = false;
  RECT rc{};
  int x = 0, y = 0;
  if (hwnd && GetWindowRect(hwnd, &rc)) {
    x = rc.left + (windowWidth - w) / 2;
    y = rc.top + (windowHeight - h) / 2;
  }
  ClampAndMoveWindow(x, y, w, h);
  PersistDisplayPrefs();
  Render();
}

void OverlayWindow::DockWindow(int align) {
  int sx = GetSystemMetrics(SM_CXSCREEN);
  int sy = GetSystemMetrics(SM_CYSCREEN);
  const int pad = 16;
  int x = pad;
  int y = std::max(pad, (sy - windowHeight) / 2);
  if (align == 0) {
    x = std::max(pad, (sx - windowWidth) / 2);
  } else if (align > 0) {
    x = std::max(pad, sx - windowWidth - pad);
  }
  ClampAndMoveWindow(x, y, windowWidth, collapsed ? expandedHeight : windowHeight);
  PersistDisplayPrefs();
  Render();
}

void OverlayWindow::ToggleCollapsed() {
  collapsed = !collapsed;
  if (collapsed) {
    appearanceOpen = false;
    if (windowHeight >= kMinWindowHeight) expandedHeight = windowHeight;
    windowHeight = CollapsedHeight();
  } else {
    windowHeight = std::max(kMinWindowHeight, expandedHeight);
  }
  RECT rc{};
  int x = 0, y = 0;
  if (hwnd && GetWindowRect(hwnd, &rc)) {
    x = rc.left;
    y = rc.top;
  }
  ClampAndMoveWindow(x, y, windowWidth, collapsed ? windowHeight : expandedHeight);
  Render();
}

void OverlayWindow::ResetDisplayPrefs() {
  opacityPct = 96;
  bgAlphaPct = 96;
  themeId = 0;
  uiScalePct = 100;
  fontScalePct = 100;
  collapsed = false;
  int sx = GetSystemMetrics(SM_CXSCREEN);
  int sy = GetSystemMetrics(SM_CYSCREEN);
  int w = std::clamp(sx - 40, kMinWindowWidth, 1080);
  int h = std::clamp(sy - 40, kMinWindowHeight, 780);
  ClampAndMoveWindow(std::max(0, (sx - w) / 2), std::max(0, (sy - h) / 2), w, h);
  PersistDisplayPrefs();
  Render();
}

bool OverlayWindow::Create(SwitcherCore::Manager* manager, bool showNow) {
  mgr = manager;
  Gdiplus::GdiplusStartupInput gsi;
  Gdiplus::GdiplusStartup(&gdipToken, &gsi, nullptr);

  WNDCLASSEXW wc{};
  wc.cbSize = sizeof(wc);
  wc.style = CS_DBLCLKS;
  wc.lpfnWndProc = StaticWndProc;
  wc.hInstance = GetModuleHandleW(nullptr);
  wc.hCursor = LoadCursorW(nullptr, MAKEINTRESOURCEW(32512));
  wc.lpszClassName = L"EffModSwitcherOverlayClass";
  RegisterClassExW(&wc);

  int sx = GetSystemMetrics(SM_CXSCREEN);
  int sy = GetSystemMetrics(SM_CYSCREEN);
  int savedX = INT_MIN, savedY = INT_MIN, savedW = 0, savedH = 0;
  if (mgr) {
    std::lock_guard<std::mutex> lk(mgr->mtx);
    savedX = mgr->uiPosX;
    savedY = mgr->uiPosY;
    savedW = mgr->uiWidth;
    savedH = mgr->uiHeight;
    opacityPct = std::clamp(mgr->uiOpacityPct, 35, 100);
    bgAlphaPct = std::clamp(mgr->uiBgAlphaPct, 20, 100);
    themeId = std::clamp(mgr->uiTheme, 0, 3);
    uiScalePct = std::clamp(mgr->uiScalePct, 75, 150);
    fontScalePct = std::clamp(mgr->uiFontScalePct, 80, 140);
  }
  int maxW = std::max(kMinWindowWidth, sx - 20);
  int maxH = std::max(kMinWindowHeight, sy - 20);
  windowWidth = savedW >= kMinWindowWidth ? std::clamp(savedW, kMinWindowWidth, maxW)
                                          : std::clamp(sx - 40, kMinWindowWidth, 1080);
  expandedHeight = windowHeight = savedH >= kMinWindowHeight
                                      ? std::clamp(savedH, kMinWindowHeight, maxH)
                                      : std::clamp(sy - 40, kMinWindowHeight, 780);
  int px = (savedX == INT_MIN) ? std::max(0, (sx - windowWidth) / 2)
                               : std::clamp(savedX, 0, std::max(0, sx - windowWidth));
  int py = (savedY == INT_MIN) ? std::max(0, (sy - windowHeight) / 2)
                               : std::clamp(savedY, 0, std::max(0, sy - windowHeight));

  hwnd = CreateWindowExW(WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_LAYERED, wc.lpszClassName,
                         SwitcherI18n::tr("overlay.title").c_str(), WS_POPUP, px, py,
                         windowWidth, windowHeight,
                         nullptr, nullptr, wc.hInstance, this);
  if (!hwnd) return false;

  EnsureValidSelection();
  Render();
  if (showNow) SetVisible(true);
  return true;
}

void OverlayWindow::Destroy() {
  ClearImageCaches();
  if (hwnd) {
    DestroyWindow(hwnd);
    hwnd = nullptr;
  }
  if (gdipToken) {
    Gdiplus::GdiplusShutdown(gdipToken);
    gdipToken = 0;
  }
}

void OverlayWindow::SetVisible(bool show) {
  if (!hwnd) return;
  visible = show;
  if (show) {
    lightboxPath.clear();
    lightboxTitle.clear();
    ClearPanels();
    mgr->Refresh();
    EnsureValidSelection();
    ClipCursor(nullptr);
    while (ShowCursor(TRUE) < 0) {
    }
    Render();
    ShowWindow(hwnd, SW_SHOW);
    SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW);
    SetForegroundWindow(hwnd);
  } else {
    lightboxPath.clear();
    lightboxTitle.clear();
    ClearPanels();
    ShowWindow(hwnd, SW_HIDE);
  }
}

void OverlayWindow::Toggle() { SetVisible(!visible); }

void OverlayWindow::OpenLightboxForMod(const std::string& charKey, const std::wstring& folderName) {
  fs::path foundPath;
  std::wstring foundTitle;
  {
    std::lock_guard<std::mutex> lk(mgr->mtx);
    for (const auto& g : mgr->groups) {
      if (g.charKey != charKey) continue;
      for (const auto& m : g.mods) {
        if (m.folderName == folderName && !m.previewPath.empty()) {
          foundPath = m.previewPath;
          foundTitle = m.displayName;
          break;
        }
      }
    }
  }
  if (!foundPath.empty()) {
    lightboxPath = std::move(foundPath);
    lightboxTitle = std::move(foundTitle);
    Render();
  }
}

void OverlayWindow::EnsureValidSelection() {
  std::lock_guard<std::mutex> lk(mgr->mtx);
  if (mgr->groups.empty()) {
    selectedCharKey.clear();
    return;
  }
  for (const auto& g : mgr->groups) {
    if (g.charKey == selectedCharKey) return;
  }
  selectedCharKey = mgr->groups[0].charKey;
  rightScroll = 0;
}

int OverlayWindow::HitTest(float x, float y) const {
  for (int i = static_cast<int>(hits.size()) - 1; i >= 0; --i) {
    if (hits[i].rect.Contains(x, y)) return i;
  }
  return -1;
}

LRESULT CALLBACK OverlayWindow::StaticWndProc(HWND h, UINT msg, WPARAM wp, LPARAM lp) {
  OverlayWindow* self = nullptr;
  if (msg == WM_NCCREATE) {
    auto* cs = reinterpret_cast<CREATESTRUCTW*>(lp);
    self = reinterpret_cast<OverlayWindow*>(cs->lpCreateParams);
    SetWindowLongPtrW(h, GWLP_USERDATA, reinterpret_cast<LONG_PTR>(self));
  } else {
    self = reinterpret_cast<OverlayWindow*>(GetWindowLongPtrW(h, GWLP_USERDATA));
  }
  if (self) return self->WndProc(h, msg, wp, lp);
  return DefWindowProcW(h, msg, wp, lp);
}

LRESULT OverlayWindow::WndProc(HWND h, UINT msg, WPARAM wp, LPARAM lp) {
  switch (msg) {
    case kRefreshPanel:
      ClearImageCaches();
      EnsureValidSelection();
      if (visible) Render();
      return 0;
    case WM_CANCELMODE:
    case WM_CAPTURECHANGED:
      CancelDrag();
      return 0;
    case WM_MOUSELEAVE:
      if (hoverHitIdx >= 0 && !controlDrag.kind) {
        hoverHitIdx = -1;
        Render();
      }
      return 0;
    case WM_MOUSEMOVE: {
      float x = static_cast<float>(GET_X_LPARAM(lp));
      float y = static_cast<float>(GET_Y_LPARAM(lp));
      if (resizeEdge != 0) {
        POINT cur{};
        GetCursorPos(&cur);
        int dx = cur.x - dragStartScreen.x;
        int dy = cur.y - dragStartScreen.y;
        int sx = GetSystemMetrics(SM_CXSCREEN);
        int sy = GetSystemMetrics(SM_CYSCREEN);
        int maxW = std::max(kMinWindowWidth, sx - 20);
        int maxH = std::max(kMinWindowHeight, sy - 20);
        int left = dragStartWin.left;
        int top = dragStartWin.top;
        int right = dragStartWin.right;
        int bottom = dragStartWin.bottom;
        if (resizeEdge & 1) {
          left = std::clamp<int>(static_cast<int>(dragStartWin.left) + dx, right - maxW,
                                 right - kMinWindowWidth);
        }
        if (resizeEdge & 2) {
          right = std::clamp<int>(static_cast<int>(dragStartWin.right) + dx,
                                  left + kMinWindowWidth, left + maxW);
        }
        if (!collapsed) {
          if (resizeEdge & 4) {
            top = std::clamp<int>(static_cast<int>(dragStartWin.top) + dy, bottom - maxH,
                                  bottom - kMinWindowHeight);
          }
          if (resizeEdge & 8) {
            bottom = std::clamp<int>(static_cast<int>(dragStartWin.bottom) + dy,
                                     top + kMinWindowHeight, top + maxH);
          }
        }
        UpdateResizeCursor(resizeEdge);
        ClampAndMoveWindow(left, top, right - left, collapsed ? windowHeight : (bottom - top));
        Render();
        return 0;
      }
      if (dragging) {
        POINT cur{};
        GetCursorPos(&cur);
        SetWindowPos(h, nullptr, dragStartWin.left + (cur.x - dragStartScreen.x),
                     dragStartWin.top + (cur.y - dragStartScreen.y), 0, 0,
                     SWP_NOSIZE | SWP_NOZORDER);
        return 0;
      }
      if (controlDrag.kind) {
        const float dragScale = dragStartScale > 0.0f ? dragStartScale : UiScale();
        ApplyControlDrag(x / dragScale, y / dragScale);
        Render();
        return 0;
      }
      int edge = ResizeEdgeAt(x, y);
      UpdateResizeCursor(edge);
      const float invScale = 1.0f / UiScale();
      int idx = edge ? -1 : HitTest(x * invScale, y * invScale);
      if (idx != hoverHitIdx) {
        if (hoverHitIdx < 0) {
          TRACKMOUSEEVENT leave{sizeof(TRACKMOUSEEVENT), TME_LEAVE, h, 0};
          TrackMouseEvent(&leave);
        }
        hoverHitIdx = idx;
        Render();
      }
      return 0;
    }
    case WM_SETCURSOR: {
      if (LOWORD(lp) == HTCLIENT) {
        POINT pt{};
        GetCursorPos(&pt);
        ScreenToClient(h, &pt);
        UpdateResizeCursor(resizeEdge ? resizeEdge : ResizeEdgeAt(static_cast<float>(pt.x),
                                                                  static_cast<float>(pt.y)));
        return TRUE;
      }
      break;
    }
    case WM_LBUTTONDBLCLK: {
      float x = static_cast<float>(GET_X_LPARAM(lp));
      float y = static_cast<float>(GET_Y_LPARAM(lp));
      const float invScale = 1.0f / UiScale();
      const float lx = x * invScale;
      const float ly = y * invScale;
      if (ly <= static_cast<float>(kHeaderH) && HitTest(lx, ly) < 0 && ResizeEdgeAt(x, y) == 0) {
        ToggleCollapsed();
        return 0;
      }
      return 0;
    }
    case WM_RBUTTONDOWN:
    case WM_LBUTTONDOWN: {
      float x = static_cast<float>(GET_X_LPARAM(lp));
      float y = static_cast<float>(GET_Y_LPARAM(lp));
      if (controlDrag.kind || dragging || resizeEdge) return 0;
      if (msg == WM_LBUTTONDOWN) {
        int edge = ResizeEdgeAt(x, y);
        if (edge != 0) {
          resizeEdge = edge;
          GetCursorPos(&dragStartScreen);
          GetWindowRect(h, &dragStartWin);
          SetCapture(h);
          UpdateResizeCursor(edge);
          return 0;
        }
      }
      const float curScale = UiScale();
      const float lx = x / curScale;
      const float ly = y / curScale;
      int idx = HitTest(lx, ly);
      if (msg == WM_RBUTTONDOWN && (idx < 0 || hits[idx].kind != Cycle)) return 0;
      if (appearanceOpen && msg == WM_LBUTTONDOWN) {
        bool inPopover = (idx >= 0 && (hits[idx].kind == UiDisplayToggle ||
                                       hits[idx].kind == UiThemePreset ||
                                       hits[idx].kind == UiSizePreset ||
                                       hits[idx].kind == UiDockPreset ||
                                       hits[idx].kind == UiResetDisplay ||
                                       hits[idx].kind == UiOpacitySlider ||
                                       hits[idx].kind == UiBgAlphaSlider ||
                                       hits[idx].kind == UiScaleSlider ||
                                       hits[idx].kind == UiFontScaleSlider ||
                                       hits[idx].kind == UiPopoverCatch));
        if (!inPopover) {
          appearanceOpen = false;
          Render();
        }
      }
      hoverHitIdx = idx;
      if (idx >= 0) {
        const HitRect hr = hits[idx];
        if (hr.kind == UiPopoverCatch) {
          return 0;
        } else if (hr.kind == UiDisplayToggle) {
          if (collapsed) ToggleCollapsed();
          appearanceOpen = !appearanceOpen;
          hoverHitIdx = -1;
          Render();
          return 0;
        } else if (hr.kind == UiFoldToggle) {
          ToggleCollapsed();
          return 0;
        } else if (hr.kind == UiThemePreset) {
          themeId = std::clamp(hr.index, 0, 3);
          if (themeId == 1 && bgAlphaPct > 78) bgAlphaPct = 62;
          else if (themeId != 1 && bgAlphaPct < 75) bgAlphaPct = 96;
          PersistDisplayPrefs();
          Render();
          return 0;
        } else if (hr.kind == UiSizePreset) {
          ApplySizePreset(hr.index);
          return 0;
        } else if (hr.kind == UiDockPreset) {
          DockWindow(hr.index);
          return 0;
        } else if (hr.kind == UiResetDisplay) {
          ResetDisplayPrefs();
          return 0;
        } else if (hr.kind == UiOpacitySlider || hr.kind == UiBgAlphaSlider ||
                   hr.kind == UiScaleSlider || hr.kind == UiFontScaleSlider) {
          controlDrag = hr;
          dragStartScale = curScale;
          SetCapture(h);
          ApplyControlDrag(lx, ly);
          Render();
          return 0;
        } else if (hr.kind == 11) {
          lightboxPath.clear();
          lightboxTitle.clear();
          Render();
        } else if (hr.kind == 1) {
          SetVisible(false);
        } else if (hr.kind == 2) {
          ClearPanels();
          mgr->ToggleGlobalSuspend();
          EnsureValidSelection();
          Render();
        } else if (hr.kind == 3) {
          ClearImageCaches();
          mgr->Refresh();
          EnsureValidSelection();
          Render();
        } else if (hr.kind == 4) {
          ClearImageCaches();
          std::wstring note;
          mgr->TriggerEffReload(note);
          {
            std::lock_guard<std::mutex> lk(mgr->mtx);
            mgr->lastStatus = note;
          }
          Render();
        } else if (hr.kind == 5) {
          ClearPanels();
          selectedCharKey = hr.charKey;
          rightScroll = 0;
          Render();
        } else if (hr.kind == ToggleMultiMod) {
          ClearPanels();
          mgr->ToggleMultiMod(hr.charKey);
          Render();
        } else if (hr.kind == 6) {
          ClearPanels();
          mgr->DisableCharacter(hr.charKey);
          Render();
        } else if (hr.kind == 7) {
          ClearPanels();
          mgr->SelectMod(hr.charKey, hr.folderName);
          Render();
        } else if (hr.kind == 8) {
          mgr->ToggleBlockModHotkeys();
          Render();
        } else if (hr.kind == 9) {
          OpenLightboxForMod(hr.charKey, hr.folderName);
        } else if (hr.kind == 10) {
          mgr->InvokeModSwitch(hr.charKey, hr.folderName, hr.index);
          Render();
        } else if (hr.kind == Appearance || hr.kind == OriginalPanel ||
                   hr.kind == AllControls || hr.kind == SelectTab) {
          hr.view->mode = hr.kind == SelectTab ? Appearance : static_cast<PanelAction>(hr.kind);
          if (hr.kind == SelectTab) hr.view->tab = hr.index;
          if (hr.kind == Appearance && hr.view->panel->canvas && hr.view->parameterTab >= 0) {
            hr.view->tab = hr.view->parameterTab;
          }
          hr.view->focus = true;
          hoverHitIdx = -1;
          Render();
        } else if (hr.kind == Cycle) {
          const int direction = msg == WM_RBUTTONDOWN ? -1 : 1;
          if (hr.item) {
            mgr->SetControlValue(hr.charKey, hr.folderName, hr.item->variable,
                                 CyclePanelValue(*hr.item, hr.value, direction));
          } else {
            const auto& spot = hr.view->drawnCanvas->hotspots[hr.index];
            mgr->SetControlValue(hr.charKey, hr.folderName, spot.variable,
                                 CyclePanelValue(spot, hr.value, direction));
          }
          Render();
        } else if (hr.kind == SetOption) {
          mgr->SetControlValue(hr.charKey, hr.folderName, hr.item->variable, hr.value);
          Render();
        } else if (hr.kind == Reset) {
          const auto& item = *hr.item;
          if (item.type == "color_rgb") {
            mgr->SetColorRgb(hr.charKey, hr.folderName, item.vars[0], item.vars[1], item.vars[2],
                             item.defaults[0], item.defaults[1], item.defaults[2]);
            hr.view->pickers.erase(&item);
          } else if (item.type == "slider") {
            mgr->SetControlValue(hr.charKey, hr.folderName, item.variable, item.defaultValue);
          } else {
            mgr->ResetControlVariables(hr.charKey, hr.folderName, item.variables);
            hr.view->pickers.clear();
          }
          Render();
        } else if (hr.kind == 12 || hr.kind == Slider || hr.kind == SV || hr.kind == Hue) {
          controlDrag = hr;
          dragStartScale = curScale;
          SetCapture(h);
          ApplyControlDrag(lx, ly);
          Render();
        }
        return 0;
      }
      if (ly <= static_cast<float>(kHeaderH)) {
        dragging = true;
        GetCursorPos(&dragStartScreen);
        GetWindowRect(h, &dragStartWin);
        SetCapture(h);
        return 0;
      }
      return 0;
    }
    case WM_LBUTTONUP: {
      const bool shouldPersist =
          dragging || resizeEdge != 0 || controlDrag.kind == UiOpacitySlider ||
          controlDrag.kind == UiBgAlphaSlider || controlDrag.kind == UiScaleSlider ||
          controlDrag.kind == UiFontScaleSlider;
      CancelDrag();
      if (shouldPersist) PersistDisplayPrefs();
      const float invScale = 1.0f / UiScale();
      int idx = HitTest(static_cast<float>(GET_X_LPARAM(lp)) * invScale,
                        static_cast<float>(GET_Y_LPARAM(lp)) * invScale);
      if (idx != hoverHitIdx) {
        hoverHitIdx = idx;
        Render();
      }
      return 0;
    }
    case WM_MOUSEWHEEL: {
      if (!lightboxPath.empty() || controlDrag.kind || collapsed || appearanceOpen) return 0;
      hoverHitIdx = -1;
      POINT pt{GET_X_LPARAM(lp), GET_Y_LPARAM(lp)};
      ScreenToClient(h, &pt);
      int delta = GET_WHEEL_DELTA_WPARAM(wp);
      int step = (delta > 0) ? -54 : 54;
      if (static_cast<float>(pt.x) / UiScale() < static_cast<float>(EffectiveLeftWidth())) {
        leftScroll += step;
      } else {
        rightScroll += step;
      }
      Render();
      return 0;
    }
    case WM_KEYDOWN: {
      if (wp == VK_ESCAPE) {
        if (!lightboxPath.empty()) {
          lightboxPath.clear();
          lightboxTitle.clear();
          Render();
        } else if (appearanceOpen) {
          appearanceOpen = false;
          Render();
        } else {
          SetVisible(false);
        }
        return 0;
      }
      break;
    }
    default:
      break;
  }
  return DefWindowProcW(h, msg, wp, lp);
}

}  // namespace SwitcherUI
