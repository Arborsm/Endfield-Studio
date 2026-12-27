#include "switcher_ui.h"

#include <algorithm>

namespace SwitcherUI {

void OverlayWindow::CancelDrag() {
  dragging = false;
  controlDrag = {};
  if (hwnd && GetCapture() == hwnd) ReleaseCapture();
}

bool OverlayWindow::Create(SwitcherCore::Manager* manager, bool showNow) {
  mgr = manager;
  Gdiplus::GdiplusStartupInput gsi;
  Gdiplus::GdiplusStartup(&gdipToken, &gsi, nullptr);

  WNDCLASSEXW wc{};
  wc.cbSize = sizeof(wc);
  wc.lpfnWndProc = StaticWndProc;
  wc.hInstance = GetModuleHandleW(nullptr);
  wc.hCursor = LoadCursorW(nullptr, MAKEINTRESOURCEW(32512));
  wc.lpszClassName = L"EffModSwitcherOverlayClass";
  RegisterClassExW(&wc);

  int sx = GetSystemMetrics(SM_CXSCREEN);
  int sy = GetSystemMetrics(SM_CYSCREEN);
  windowWidth = std::clamp(sx - 40, 980, windowWidth);
  windowHeight = std::clamp(sy - 40, 600, windowHeight);
  int px = std::max(0, (sx - windowWidth) / 2);
  int py = std::max(0, (sy - windowHeight) / 2);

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
      if (dragging) {
        POINT cur{};
        GetCursorPos(&cur);
        SetWindowPos(h, nullptr, dragStartWin.left + (cur.x - dragStartScreen.x),
                     dragStartWin.top + (cur.y - dragStartScreen.y), 0, 0,
                     SWP_NOSIZE | SWP_NOZORDER);
        return 0;
      }
      if (controlDrag.kind) {
        ApplyControlDrag(x, y);
        Render();
        return 0;
      }
      int idx = HitTest(x, y);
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
    case WM_RBUTTONDOWN:
    case WM_LBUTTONDOWN: {
      float x = static_cast<float>(GET_X_LPARAM(lp));
      float y = static_cast<float>(GET_Y_LPARAM(lp));
      int idx = HitTest(x, y);
      if (controlDrag.kind || dragging) return 0;
      if (msg == WM_RBUTTONDOWN && (idx < 0 || hits[idx].kind != Cycle)) return 0;
      hoverHitIdx = idx;
      if (idx >= 0) {
        const HitRect hr = hits[idx];
        if (hr.kind == 11) {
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
          SetCapture(h);
          ApplyControlDrag(x, y);
          Render();
        }
        return 0;
      }
      if (y <= static_cast<float>(kHeaderH)) {
        dragging = true;
        GetCursorPos(&dragStartScreen);
        GetWindowRect(h, &dragStartWin);
        SetCapture(h);
        return 0;
      }
      return 0;
    }
    case WM_LBUTTONUP: {
      CancelDrag();
      int idx = HitTest(static_cast<float>(GET_X_LPARAM(lp)), static_cast<float>(GET_Y_LPARAM(lp)));
      if (idx != hoverHitIdx) {
        hoverHitIdx = idx;
        Render();
      }
      return 0;
    }
    case WM_MOUSEWHEEL: {
      if (!lightboxPath.empty() || controlDrag.kind) return 0;
      hoverHitIdx = -1;
      POINT pt{GET_X_LPARAM(lp), GET_Y_LPARAM(lp)};
      ScreenToClient(h, &pt);
      int delta = GET_WHEEL_DELTA_WPARAM(wp);
      int step = (delta > 0) ? -54 : 54;
      if (pt.x < kLeftW) {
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
