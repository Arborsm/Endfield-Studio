#pragma once
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <windowsx.h>
#include <d3d11.h>
#include <wrl/client.h>

#include "imgui.h"
#include "imgui_impl_win32.h"
#include "imgui_impl_dx11.h"

#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <string>
#include <thread>
#include <vector>

extern IMGUI_IMPL_API LRESULT ImGui_ImplWin32_WndProcHandler(HWND hWnd, UINT msg, WPARAM wParam, LPARAM lParam);

void Log(const char* fmt, ...);
extern "C" __declspec(dllexport) int EFF_UI_CommandV1(int action);
extern "C" __declspec(dllexport) int EFF_UI_PickV1(float x, float y, float* box, char* text, int capacity);
extern "C" __declspec(dllexport) void EFF_UI_StatusV1(char* buffer, int capacity);
extern "C" __declspec(dllexport) void EFF_UI_PanelStateV2(char* buffer, int capacity);
extern "C" __declspec(dllexport) void EFF_UI_SelectTargetV2(const char* key);
extern "C" __declspec(dllexport) void EFF_UI_SelectCandidateV2(int index);

namespace Entry::StandalonePanel {

using Microsoft::WRL::ComPtr;

struct Palette {
  ImVec4 windowBg{0.075f, 0.086f, 0.114f, 1.0f};
  ImVec4 cardBg{0.105f, 0.120f, 0.158f, 1.0f};
  ImVec4 frameBg{0.145f, 0.165f, 0.215f, 1.0f};
  ImVec4 frameHover{0.200f, 0.230f, 0.300f, 1.0f};
  ImVec4 frameActive{0.240f, 0.280f, 0.360f, 1.0f};
  ImVec4 popupBg{0.090f, 0.105f, 0.140f, 0.98f};
  ImVec4 borderSubtle{0.235f, 0.268f, 0.345f, 0.72f};
  ImVec4 textPrimary{0.935f, 0.948f, 0.975f, 1.0f};
  ImVec4 textSecondary{0.735f, 0.775f, 0.855f, 1.0f};
  ImVec4 textMuted{0.560f, 0.605f, 0.695f, 1.0f};
  ImVec4 accent{0.953f, 0.765f, 0.055f, 1.0f};
  ImVec4 accentSoft{0.953f, 0.765f, 0.055f, 0.20f};
  ImVec4 cyan{0.345f, 0.790f, 0.965f, 1.0f};
  ImVec4 cyanSoft{0.345f, 0.790f, 0.965f, 0.18f};
  ImVec4 good{0.255f, 0.820f, 0.520f, 1.0f};
  ImVec4 goodSoft{0.255f, 0.820f, 0.520f, 0.18f};
  ImVec4 warn{0.965f, 0.690f, 0.220f, 1.0f};
  ImVec4 warnSoft{0.965f, 0.690f, 0.220f, 0.20f};
  ImVec4 danger{0.950f, 0.375f, 0.395f, 1.0f};
  ImVec4 dangerSoft{0.950f, 0.375f, 0.395f, 0.20f};
  bool isLight = false;
};

inline Palette MakeThemePalette(int themeId) noexcept {
  Palette p{};
  if (themeId == 1) {
    // Glass / Translucent cool slate
    p.windowBg = {0.060f, 0.078f, 0.112f, 1.0f};
    p.cardBg = {0.095f, 0.120f, 0.168f, 1.0f};
    p.frameBg = {0.145f, 0.180f, 0.245f, 1.0f};
    p.frameHover = {0.195f, 0.238f, 0.320f, 1.0f};
    p.frameActive = {0.235f, 0.285f, 0.380f, 1.0f};
    p.borderSubtle = {0.345f, 0.430f, 0.565f, 0.76f};
  } else if (themeId == 2) {
    // Pure Black / OLED high-contrast
    p.windowBg = {0.025f, 0.028f, 0.036f, 1.0f};
    p.cardBg = {0.055f, 0.060f, 0.075f, 1.0f};
    p.frameBg = {0.105f, 0.115f, 0.142f, 1.0f};
    p.frameHover = {0.155f, 0.170f, 0.210f, 1.0f};
    p.frameActive = {0.195f, 0.215f, 0.265f, 1.0f};
    p.popupBg = {0.045f, 0.050f, 0.064f, 0.99f};
    p.borderSubtle = {0.220f, 0.240f, 0.295f, 0.85f};
  } else if (themeId == 3) {
    // Light Frost
    p.isLight = true;
    p.windowBg = {0.945f, 0.955f, 0.975f, 1.0f};
    p.cardBg = {0.990f, 0.992f, 0.998f, 1.0f};
    p.frameBg = {0.885f, 0.905f, 0.940f, 1.0f};
    p.frameHover = {0.825f, 0.855f, 0.905f, 1.0f};
    p.frameActive = {0.770f, 0.810f, 0.875f, 1.0f};
    p.popupBg = {0.985f, 0.988f, 0.995f, 0.99f};
    p.borderSubtle = {0.720f, 0.760f, 0.830f, 0.92f};
    p.textPrimary = {0.100f, 0.125f, 0.180f, 1.0f};
    p.textSecondary = {0.260f, 0.305f, 0.395f, 1.0f};
    p.textMuted = {0.420f, 0.465f, 0.555f, 1.0f};
    p.accent = {0.760f, 0.530f, 0.020f, 1.0f};
    p.accentSoft = {0.880f, 0.650f, 0.040f, 0.18f};
    p.cyan = {0.060f, 0.480f, 0.720f, 1.0f};
    p.cyanSoft = {0.080f, 0.540f, 0.800f, 0.14f};
    p.good = {0.070f, 0.540f, 0.300f, 1.0f};
    p.goodSoft = {0.090f, 0.620f, 0.350f, 0.15f};
    p.warn = {0.760f, 0.430f, 0.040f, 1.0f};
    p.warnSoft = {0.850f, 0.520f, 0.080f, 0.16f};
    p.danger = {0.780f, 0.160f, 0.190f, 1.0f};
    p.dangerSoft = {0.850f, 0.220f, 0.250f, 0.15f};
  }
  return p;
}

namespace {

std::atomic<bool> g_started{false};
std::atomic<bool> g_stopping{false};
std::atomic<bool> g_english{false};
std::atomic<bool> g_requestHide{false};
std::atomic<bool> g_requestToggle{false};
float g_uiScale = 1.0f;
HMODULE g_module = nullptr;

bool DetectDefaultEnglish() noexcept {
  const LANGID lang = GetUserDefaultUILanguage();
  return PRIMARYLANGID(lang) != LANG_CHINESE;
}

const char* Loc(const char* zh, const char* en) noexcept {
  return g_english.load(std::memory_order_relaxed) ? en : zh;
}

HWND FindGameWindow() noexcept {
  struct Finder {
    DWORD pid;
    HWND best = nullptr;
    LONG bestArea = 0;
  } finder{GetCurrentProcessId()};
  EnumWindows(
      [](HWND w, LPARAM lp) -> BOOL {
        auto* f = reinterpret_cast<Finder*>(lp);
        DWORD pid = 0;
        GetWindowThreadProcessId(w, &pid);
        if (pid != f->pid || !IsWindowVisible(w)) return TRUE;
        wchar_t cls[128]{};
        GetClassNameW(w, cls, 128);
        if (wcscmp(cls, L"EFF.UiTexturesPanel.V1") == 0 || wcscmp(cls, L"EFF.TexturePick.V1") == 0 ||
            wcsstr(cls, L"EFF.") == cls)
          return TRUE;
        RECT rc{};
        GetClientRect(w, &rc);
        const LONG area = (rc.right - rc.left) * (rc.bottom - rc.top);
        if (area > f->bestArea) {
          f->bestArea = area;
          f->best = w;
        }
        return TRUE;
      },
      reinterpret_cast<LPARAM>(&finder));
  return finder.best;
}

bool IsGameOrSelfForeground(HWND panelHwnd, HWND pickHwnd) noexcept {
  HWND fg = GetForegroundWindow();
  if (!fg) return false;
  if (fg == panelHwnd || (pickHwnd && fg == pickHwnd)) return true;
  DWORD pid = 0;
  GetWindowThreadProcessId(fg, &pid);
  return pid == GetCurrentProcessId();
}

void DrawPillBadge(const char* text, ImVec4 bg, ImVec4 fg) {
  const float s = g_uiScale;
  ImGui::PushStyleColor(ImGuiCol_Button, bg);
  ImGui::PushStyleColor(ImGuiCol_ButtonHovered, bg);
  ImGui::PushStyleColor(ImGuiCol_ButtonActive, bg);
  ImGui::PushStyleColor(ImGuiCol_Text, fg);
  ImGui::PushStyleVar(ImGuiStyleVar_FrameRounding, 10.f * s);
  ImGui::PushStyleVar(ImGuiStyleVar_FramePadding, {8.f * s, 2.5f * s});
  ImGui::SmallButton(text);
  ImGui::PopStyleVar(2);
  ImGui::PopStyleColor(4);
}

bool DrawAccentButton(const char* label, const Palette& p, bool primary) {
  const float s = g_uiScale;
  ImVec4 bg = primary ? ImVec4(0.88f, 0.70f, 0.06f, 1.0f) : p.frameBg;
  ImVec4 hov = primary ? ImVec4(0.96f, 0.79f, 0.14f, 1.0f) : p.frameHover;
  ImVec4 act = primary ? ImVec4(0.76f, 0.59f, 0.04f, 1.0f) : p.frameActive;
  ImVec4 fg = primary ? ImVec4(0.06f, 0.07f, 0.09f, 1.0f) : p.textPrimary;
  ImGui::PushStyleColor(ImGuiCol_Button, bg);
  ImGui::PushStyleColor(ImGuiCol_ButtonHovered, hov);
  ImGui::PushStyleColor(ImGuiCol_ButtonActive, act);
  ImGui::PushStyleColor(ImGuiCol_Text, fg);
  ImGui::PushStyleVar(ImGuiStyleVar_FrameRounding, 6.f * s);
  ImGui::PushStyleVar(ImGuiStyleVar_FramePadding, {10.f * s, 5.f * s});
  const bool clicked = ImGui::Button(label);
  ImGui::PopStyleVar(2);
  ImGui::PopStyleColor(4);
  return clicked;
}

bool DrawNavPill(const char* label, bool active, const Palette& p) {
  const float s = g_uiScale;
  ImVec4 bg = active ? p.accentSoft : p.frameBg;
  ImVec4 hov = active ? ImVec4(p.accent.x, p.accent.y, p.accent.z, 0.28f) : p.frameHover;
  ImVec4 fg = active ? p.accent : p.textSecondary;
  ImGui::PushStyleColor(ImGuiCol_Button, bg);
  ImGui::PushStyleColor(ImGuiCol_ButtonHovered, hov);
  ImGui::PushStyleColor(ImGuiCol_ButtonActive, hov);
  ImGui::PushStyleColor(ImGuiCol_Text, fg);
  ImGui::PushStyleVar(ImGuiStyleVar_FrameRounding, 6.f * s);
  ImGui::PushStyleVar(ImGuiStyleVar_FramePadding, {9.f * s, 4.5f * s});
  const bool clicked = ImGui::Button(label);
  ImGui::PopStyleVar(2);
  ImGui::PopStyleColor(4);
  return clicked;
}

void TextColoredWrapped(ImVec4 col, const char* text) {
  ImGui::PushStyleColor(ImGuiCol_Text, col);
  ImGui::TextWrapped("%s", text);
  ImGui::PopStyleColor();
}

void TextDisabledWrapped(const char* text, const Palette& p) {
  ImGui::PushStyleColor(ImGuiCol_Text, p.textMuted);
  ImGui::TextWrapped("%s", text);
  ImGui::PopStyleColor();
}

using CreateD3D11DeviceFn = decltype(&D3D11CreateDevice);
CreateD3D11DeviceFn ResolveSystemD3D11CreateDevice() noexcept {
  wchar_t sysDir[MAX_PATH]{};
  if (GetSystemDirectoryW(sysDir, MAX_PATH) > 0) {
    std::wstring path = std::wstring(sysDir) + L"\\d3d11.dll";
    if (HMODULE sys = LoadLibraryW(path.c_str())) {
      if (auto fn = reinterpret_cast<CreateD3D11DeviceFn>(GetProcAddress(sys, "D3D11CreateDevice"))) {
        return fn;
      }
    }
  }
  return &D3D11CreateDevice;
}

class PanelWindow {
 public:
  static constexpr int kMinWidth = 360;
  static constexpr int kMinHeight = 280;
  static constexpr int kCollapsedHeight = 46;
  static constexpr UINT_PTR kSizeMoveTimer = 7;

  HWND hwnd = nullptr;
  HWND pickOverlay = nullptr;
  bool shown = false;
  int posX = INT_MIN;
  int posY = INT_MIN;
  int width = 560;
  int height = 520;
  int expandedHeight = 520;
  float opacity = 0.94f;
  int themeId = 0;  // 0=Dark, 1=Glass, 2=PureBlack, 3=Light
  float uiScale = 1.0f;
  float fontScale = 1.0f;
  bool collapsed = false;
  bool showAppearance = false;
  int headerButtonsWidth = 136;

  int CollapsedHeight() const noexcept {
    return std::max(kCollapsedHeight, int(std::lround(float(kCollapsedHeight) * uiScale)));
  }

  int HeaderDragHeight() const noexcept {
    return std::max(34, int(std::lround(38.0f * uiScale)));
  }
  ULONGLONG copiedUntil = 0;
  Palette palette{};

  ComPtr<ID3D11Device> device;
  ComPtr<ID3D11DeviceContext> context;
  ComPtr<ID3D11Texture2D> surface;
  ComPtr<ID3D11Texture2D> readback;
  ComPtr<ID3D11RenderTargetView> rtv;
  UINT surfaceW = 0, surfaceH = 0;
  std::vector<uint32_t> pixels;
  ImGuiContext* gui = nullptr;
  bool win32Ready = false;
  bool dx11Ready = false;

  ~PanelWindow() { Destroy(); }

  static std::filesystem::path SettingsFilePath() noexcept {
    try {
      wchar_t buf[32768]{};
      HMODULE mod = g_module ? g_module : GetModuleHandleW(nullptr);
      if (GetModuleFileNameW(mod, buf, 32768) == 0) return {};
      return std::filesystem::path(buf).parent_path() / L"eff_ui_textures_ui.ini";
    } catch (...) {
      return {};
    }
  }

  void LoadSettings() noexcept {
    const auto path = SettingsFilePath();
    if (path.empty()) return;
    try {
      std::ifstream in(path);
      if (!in.is_open()) return;
      std::string line;
      while (std::getline(in, line)) {
        if (!line.empty() && line.back() == '\r') line.pop_back();
        const auto eq = line.find('=');
        if (eq == std::string::npos) continue;
        const std::string k = line.substr(0, eq);
        const std::string v = line.substr(eq + 1);
        try {
          if (k == "x") posX = std::stoi(v);
          else if (k == "y") posY = std::stoi(v);
          else if (k == "w") width = std::clamp(std::stoi(v), kMinWidth, 1600);
          else if (k == "h") expandedHeight = height = std::clamp(std::stoi(v), kMinHeight, 1200);
          else if (k == "opacity") opacity = std::clamp(std::stof(v), 0.35f, 1.0f);
          else if (k == "theme") themeId = std::clamp(std::stoi(v), 0, 3);
          else if (k == "ui_scale") uiScale = std::clamp(std::stof(v), 0.75f, 1.50f);
          else if (k == "font_scale") fontScale = std::clamp(std::stof(v), 0.80f, 1.40f);
        } catch (...) {
        }
      }
    } catch (...) {
    }
  }

  void SaveSettings() const noexcept {
    const auto path = SettingsFilePath();
    if (path.empty()) return;
    try {
      int saveX = posX;
      int saveY = posY;
      if (hwnd) {
        RECT rc{};
        if (GetWindowRect(hwnd, &rc)) {
          saveX = rc.left;
          saveY = rc.top;
        }
      }
      std::ofstream out(path, std::ios::trunc | std::ios::binary);
      if (!out.is_open()) return;
      out << "x=" << saveX << "\r\n";
      out << "y=" << saveY << "\r\n";
      out << "w=" << width << "\r\n";
      out << "h=" << (collapsed ? expandedHeight : height) << "\r\n";
      out << "opacity=" << opacity << "\r\n";
      out << "theme=" << themeId << "\r\n";
      out << "ui_scale=" << uiScale << "\r\n";
      out << "font_scale=" << fontScale << "\r\n";
    } catch (...) {
    }
  }

  RECT TargetWorkArea() const noexcept {
    RECT area{0, 0, GetSystemMetrics(SM_CXSCREEN), GetSystemMetrics(SM_CYSCREEN)};
    if (HWND game = FindGameWindow()) {
      RECT rc{};
      if (GetWindowRect(game, &rc) && (rc.right - rc.left) >= 400 && (rc.bottom - rc.top) >= 300) {
        return rc;
      }
    }
    RECT wa{};
    if (SystemParametersInfoW(SPI_GETWORKAREA, 0, &wa, 0)) return wa;
    return area;
  }

  void ApplyOpacity() noexcept {
    if (!hwnd) return;
    const BYTE alpha = static_cast<BYTE>(std::clamp(int(std::lround(opacity * 255.0f)), 89, 255));
    SetLayeredWindowAttributes(hwnd, 0, alpha, LWA_ALPHA);
  }

  void ApplyTheme() noexcept {
    palette = MakeThemePalette(themeId);
    g_uiScale = std::clamp(uiScale, 0.75f, 1.50f);
    if (hwnd) {
      if (HMODULE dwm = LoadLibraryW(L"dwmapi.dll")) {
        using DwmSetAttrFn = HRESULT(WINAPI*)(HWND, DWORD, LPCVOID, DWORD);
        if (auto setAttr = reinterpret_cast<DwmSetAttrFn>(GetProcAddress(dwm, "DwmSetWindowAttribute"))) {
          BOOL dark = palette.isLight ? FALSE : TRUE;
          setAttr(hwnd, 20 /* DWMWA_USE_IMMERSIVE_DARK_MODE */, &dark, sizeof(dark));
        }
      }
    }
    if (!gui) return;
    ImGui::SetCurrentContext(gui);
    ImGuiStyle st{};
    if (palette.isLight) ImGui::StyleColorsLight(&st);
    else ImGui::StyleColorsDark(&st);
    st.WindowRounding = 0.f;
    st.ChildRounding = 9.f;
    st.FrameRounding = 6.f;
    st.PopupRounding = 7.f;
    st.ScrollbarRounding = 6.f;
    st.WindowBorderSize = 0.f;
    st.ScaleAllSizes(g_uiScale);
    st.FontScaleMain = g_uiScale * std::clamp(fontScale, 0.80f, 1.40f);
    st.Colors[ImGuiCol_WindowBg] = palette.windowBg;
    st.Colors[ImGuiCol_ChildBg] = palette.cardBg;
    st.Colors[ImGuiCol_Border] = palette.borderSubtle;
    st.Colors[ImGuiCol_Text] = palette.textPrimary;
    st.Colors[ImGuiCol_FrameBg] = palette.frameBg;
    st.Colors[ImGuiCol_FrameBgHovered] = palette.frameHover;
    st.Colors[ImGuiCol_FrameBgActive] = palette.frameActive;
    st.Colors[ImGuiCol_PopupBg] = palette.popupBg;
    st.Colors[ImGuiCol_Header] = palette.accentSoft;
    st.Colors[ImGuiCol_HeaderHovered] = ImVec4(palette.accent.x, palette.accent.y, palette.accent.z, 0.28f);
    st.Colors[ImGuiCol_HeaderActive] = ImVec4(palette.accent.x, palette.accent.y, palette.accent.z, 0.38f);
    st.Colors[ImGuiCol_SliderGrab] = palette.accent;
    st.Colors[ImGuiCol_SliderGrabActive] = palette.accent;
    ImGui::GetStyle() = st;
  }

  void ApplyWindowSize(int newW, int newH) noexcept {
    RECT wa = TargetWorkArea();
    const int maxW = std::max(kMinWidth, int(wa.right - wa.left) - 24);
    const int maxH = std::max(kMinHeight, int(wa.bottom - wa.top) - 24);
    width = std::clamp(newW, kMinWidth, maxW);
    expandedHeight = std::clamp(newH, kMinHeight, maxH);
    height = collapsed ? CollapsedHeight() : expandedHeight;
    if (hwnd) {
      RECT rc{};
      GetWindowRect(hwnd, &rc);
      int nx = std::clamp(int(rc.left), int(wa.left) + 8, std::max(int(wa.left) + 8, int(wa.right) - width - 8));
      int ny = std::clamp(int(rc.top), int(wa.top) + 8, std::max(int(wa.top) + 8, int(wa.bottom) - height - 8));
      posX = nx;
      posY = ny;
      SetWindowPos(hwnd, HWND_TOPMOST, nx, ny, width, height, SWP_NOACTIVATE);
    }
    SaveSettings();
  }

  void DockWindow(int align) noexcept {
    // align: -1=left, 0=center, 1=right
    RECT wa = TargetWorkArea();
    const int pad = 18;
    int nx = wa.left + pad;
    if (align == 0) nx = wa.left + std::max(pad, int((wa.right - wa.left) - width) / 2);
    else if (align > 0) nx = std::max(int(wa.left) + pad, int(wa.right) - width - pad);
    int ny = wa.top + std::max(pad, int((wa.bottom - wa.top) - height) / 2);
    if (align != 0) ny = wa.top + 54;
    posX = nx;
    posY = ny;
    if (hwnd) {
      SetWindowPos(hwnd, HWND_TOPMOST, nx, ny, width, height, SWP_NOACTIVATE);
    }
    SaveSettings();
  }

  void SetCollapsed(bool fold) noexcept {
    if (collapsed == fold) return;
    collapsed = fold;
    if (collapsed) {
      if (height >= kMinHeight) expandedHeight = height;
      height = CollapsedHeight();
    } else {
      height = std::max(kMinHeight, expandedHeight);
    }
    if (hwnd) {
      SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, width, height, SWP_NOMOVE | SWP_NOACTIVATE);
    }
    SaveSettings();
  }

  void ResetAppearance() noexcept {
    opacity = 0.94f;
    themeId = 0;
    uiScale = 1.0f;
    fontScale = 1.0f;
    collapsed = false;
    ApplyTheme();
    ApplyOpacity();
    ApplyWindowSize(560, 520);
    DockWindow(0);
  }

  void ClosePick(bool cancel) {
    if (pickOverlay) {
      HWND w = pickOverlay;
      pickOverlay = nullptr;
      DestroyWindow(w);
    }
    if (cancel) {
      EFF_UI_CommandV1(11);
    }
  }

  static LRESULT CALLBACK PickProc(HWND window, UINT msg, WPARAM wp, LPARAM lp) {
    if (msg == WM_NCCREATE) {
      SetWindowLongPtrW(window, GWLP_USERDATA,
                        reinterpret_cast<LONG_PTR>(reinterpret_cast<CREATESTRUCTW*>(lp)->lpCreateParams));
    }
    auto* self = reinterpret_cast<PanelWindow*>(GetWindowLongPtrW(window, GWLP_USERDATA));
    if (!self) return DefWindowProcW(window, msg, wp, lp);
    if (msg == WM_TIMER) {
      HWND game = FindGameWindow();
      if (!self->shown || !game || !IsWindow(game) || IsIconic(game)) {
        self->ClosePick(true);
        return 0;
      }
      RECT bounds{};
      POINT origin{};
      if (GetClientRect(game, &bounds) && ClientToScreen(game, &origin)) {
        SetWindowPos(window, HWND_TOPMOST, origin.x, origin.y, bounds.right, bounds.bottom, SWP_NOACTIVATE);
      }
      InvalidateRect(window, nullptr, FALSE);
      return 0;
    }
    if (msg == WM_MOUSEWHEEL) {
      const short delta = GET_WHEEL_DELTA_WPARAM(wp);
      EFF_UI_CommandV1(delta < 0 ? 15 : 16);
      InvalidateRect(window, nullptr, FALSE);
      return 0;
    }
    if (msg == WM_KEYDOWN) {
      if (wp == VK_ESCAPE) {
        self->ClosePick(true);
        if (self->hwnd) SetForegroundWindow(self->hwnd);
        return 0;
      }
      if (wp == VK_TAB || wp == VK_DOWN || wp == VK_RIGHT) {
        EFF_UI_CommandV1(15);
        InvalidateRect(window, nullptr, FALSE);
        return 0;
      }
      if (wp == VK_UP || wp == VK_LEFT) {
        EFF_UI_CommandV1(16);
        InvalidateRect(window, nullptr, FALSE);
        return 0;
      }
      if (wp == VK_RETURN || wp == VK_SPACE) {
        EFF_UI_CommandV1(12);
        self->ClosePick(false);
        if (self->hwnd) SetForegroundWindow(self->hwnd);
        return 0;
      }
      return 0;
    }
    if (msg == WM_LBUTTONDOWN || msg == WM_RBUTTONDOWN) return 0;
    if (msg == WM_LBUTTONUP || msg == WM_RBUTTONUP || msg == WM_CLOSE) {
      if (msg == WM_LBUTTONUP) EFF_UI_CommandV1(12);
      self->ClosePick(msg != WM_LBUTTONUP);
      if (self->hwnd) SetForegroundWindow(self->hwnd);
      return 0;
    }
    if (msg == WM_PAINT) {
      PAINTSTRUCT ps{};
      HDC dc = BeginPaint(window, &ps);
      RECT area{};
      GetClientRect(window, &area);
      const int w = area.right, h = area.bottom;
      POINT cursor{};
      GetCursorPos(&cursor);
      ScreenToClient(window, &cursor);
      float box[4]{};
      char detail[1024]{};
      const int hit = (w > 0 && h > 0)
                          ? EFF_UI_PickV1(float(cursor.x) / w, 1.f - float(cursor.y) / h, box, detail, sizeof(detail))
                          : -1;
      HDC mem = CreateCompatibleDC(dc);
      HBITMAP bmp = CreateCompatibleBitmap(dc, std::max(1, w), std::max(1, h));
      HGDIOBJ oldBmp = SelectObject(mem, bmp);

      HBRUSH scrim = CreateSolidBrush(RGB(11, 13, 19));
      FillRect(mem, &area, scrim);
      DeleteObject(scrim);

      if (cursor.x >= 0 && cursor.x <= w && cursor.y >= 0 && cursor.y <= h) {
        HPEN guidePen = CreatePen(PS_SOLID, 1, RGB(54, 62, 80));
        HGDIOBJ oldPen = SelectObject(mem, guidePen);
        MoveToEx(mem, 0, cursor.y, nullptr);
        LineTo(mem, w, cursor.y);
        MoveToEx(mem, cursor.x, 0, nullptr);
        LineTo(mem, cursor.x, h);
        SelectObject(mem, oldPen);
        DeleteObject(guidePen);
      }

      RECT target{};
      RECT clipped{};
      bool hasClipped = false;
      if (hit > 0) {
        target = {LONG(box[0] * w), LONG((1.f - box[3]) * h), LONG(box[2] * w), LONG((1.f - box[1]) * h)};
        hasClipped = IntersectRect(&clipped, &area, &target) != 0;
        HBRUSH frameBrush = CreateSolidBrush(RGB(242, 194, 0));
        FrameRect(mem, &target, frameBrush);
        RECT outer = target;
        InflateRect(&outer, 1, 1);
        FrameRect(mem, &outer, frameBrush);
        DeleteObject(frameBrush);

        const int bw = target.right - target.left;
        const int bh = target.bottom - target.top;
        const int arm = std::max(6, std::min(18, std::min(bw, bh) / 3));
        HPEN cornerPen = CreatePen(PS_SOLID, 3, RGB(255, 226, 92));
        HGDIOBJ oldPen = SelectObject(mem, cornerPen);
        MoveToEx(mem, target.left, target.top + arm, nullptr);
        LineTo(mem, target.left, target.top);
        LineTo(mem, target.left + arm, target.top);
        MoveToEx(mem, target.right - arm, target.top, nullptr);
        LineTo(mem, target.right, target.top);
        LineTo(mem, target.right, target.top + arm);
        MoveToEx(mem, target.left, target.bottom - arm, nullptr);
        LineTo(mem, target.left, target.bottom);
        LineTo(mem, target.left + arm, target.bottom);
        MoveToEx(mem, target.right - arm, target.bottom, nullptr);
        LineTo(mem, target.right, target.bottom);
        LineTo(mem, target.right, target.bottom - arm);
        SelectObject(mem, oldPen);
        DeleteObject(cornerPen);
      }

      const int cardW = std::min(480, std::max(320, w - 40));
      const int cardH = hit > 0 ? 186 : 74;
      const bool avoidLeft =
          (cursor.x < cardW + 48 && cursor.y < cardH + 48) ||
          (hit > 0 && target.left < cardW + 24 && target.top < cardH + 24);
      const int cardX = avoidLeft ? std::max(20, w - cardW - 20) : 20;
      const int cardY = 20;

      HBRUSH cardBrush = CreateSolidBrush(RGB(20, 23, 32));
      HPEN cardPen = CreatePen(PS_SOLID, 1, hit > 0 ? RGB(242, 194, 0) : RGB(84, 94, 114));
      HGDIOBJ oldBrush = SelectObject(mem, cardBrush);
      HGDIOBJ oldPen = SelectObject(mem, cardPen);
      RoundRect(mem, cardX, cardY, cardX + cardW, cardY + cardH, 12, 12);
      SelectObject(mem, oldPen);
      SelectObject(mem, oldBrush);
      DeleteObject(cardPen);
      DeleteObject(cardBrush);

      HFONT titleFont = CreateFontW(-16, 0, 0, 0, FW_SEMIBOLD, FALSE, FALSE, FALSE, DEFAULT_CHARSET, OUT_DEFAULT_PRECIS,
                                    CLIP_DEFAULT_PRECIS, CLEARTYPE_QUALITY, DEFAULT_PITCH | FF_SWISS,
                                    L"Microsoft YaHei UI");
      HFONT bodyFont = CreateFontW(-13, 0, 0, 0, FW_NORMAL, FALSE, FALSE, FALSE, DEFAULT_CHARSET, OUT_DEFAULT_PRECIS,
                                   CLIP_DEFAULT_PRECIS, CLEARTYPE_QUALITY, DEFAULT_PITCH | FF_SWISS,
                                   L"Microsoft YaHei UI");
      SetBkMode(mem, TRANSPARENT);
      HGDIOBJ oldFont = SelectObject(mem, bodyFont);

      const wchar_t* hintW = g_english.load(std::memory_order_relaxed)
                                 ? L"UI Pick · Click lock · Wheel cycles layers · Right-click / Esc cancels"
                                 : L"UI 拾取 · 左键锁定 · 滚轮切换重叠层 · 右键 / Esc 取消";
      SetTextColor(mem, RGB(158, 168, 188));
      RECT hintRc{cardX + 14, cardY + 10, cardX + cardW - 14, cardY + 30};
      DrawTextW(mem, hintW, -1, &hintRc, DT_LEFT | DT_SINGLELINE | DT_END_ELLIPSIS);

      if (hit > 0) {
        std::string rawDetail(detail);
        std::string line1, line2, line3;
        auto nl1 = rawDetail.find('\n');
        if (nl1 == std::string::npos) {
          line1 = rawDetail;
        } else {
          line1 = rawDetail.substr(0, nl1);
          auto nl2 = rawDetail.find('\n', nl1 + 1);
          if (nl2 == std::string::npos) {
            line2 = rawDetail.substr(nl1 + 1);
          } else {
            line2 = rawDetail.substr(nl1 + 1, nl2 - nl1 - 1);
            line3 = rawDetail.substr(nl2 + 1);
          }
        }
        auto drawUtf8 = [&](const std::string& utf8, RECT rc, COLORREF col, HFONT font) {
          if (utf8.empty()) return;
          wchar_t buf[512]{};
          MultiByteToWideChar(CP_UTF8, 0, utf8.c_str(), -1, buf, 512);
          SelectObject(mem, font);
          SetTextColor(mem, col);
          DrawTextW(mem, buf, -1, &rc, DT_LEFT | DT_SINGLELINE | DT_END_ELLIPSIS);
        };

        int textLeft = cardX + 14;
        if (hasClipped) {
          const int thumbBox = 112;
          const int tx = cardX + 14, ty = cardY + 42;
          RECT thumbBg{tx, ty, tx + thumbBox, ty + thumbBox};
          HBRUSH tbBrush = CreateSolidBrush(RGB(12, 14, 20));
          FillRect(mem, &thumbBg, tbBrush);
          DeleteObject(tbBrush);
          HWND game = FindGameWindow();
          HDC source = game ? GetDC(game) : nullptr;
          const int cw = clipped.right - clipped.left, ch = clipped.bottom - clipped.top;
          const int longest = std::max(1, std::max(cw, ch));
          const int dw = std::max(1, (thumbBox - 8) * cw / longest);
          const int dh = std::max(1, (thumbBox - 8) * ch / longest);
          if (source) {
            SetStretchBltMode(mem, HALFTONE);
            SetBrushOrgEx(mem, 0, 0, nullptr);
            StretchBlt(mem, tx + (thumbBox - dw) / 2, ty + (thumbBox - dh) / 2, dw, dh, source, clipped.left,
                       clipped.top, cw, ch, SRCCOPY);
            ReleaseDC(game, source);
          }
          HBRUSH tbFrame = CreateSolidBrush(RGB(68, 76, 94));
          FrameRect(mem, &thumbBg, tbFrame);
          DeleteObject(tbFrame);
          textLeft = tx + thumbBox + 12;
        }
        drawUtf8(line1, {textLeft, cardY + 44, cardX + cardW - 14, cardY + 68}, RGB(248, 212, 62), titleFont);
        drawUtf8(line2, {textLeft, cardY + 74, cardX + cardW - 14, cardY + 96}, RGB(112, 214, 255), bodyFont);
        if (!line3.empty()) {
          wchar_t pbuf[512]{};
          MultiByteToWideChar(CP_UTF8, 0, line3.c_str(), -1, pbuf, 512);
          SelectObject(mem, bodyFont);
          SetTextColor(mem, RGB(180, 190, 208));
          RECT prc{textLeft, cardY + 102, cardX + cardW - 14, cardY + cardH - 12};
          DrawTextW(mem, pbuf, -1, &prc, DT_LEFT | DT_WORDBREAK | DT_END_ELLIPSIS);
        }
      } else {
        const wchar_t* idleW = g_english.load(std::memory_order_relaxed)
                                   ? L"Hover the cursor over a game UI element to inspect..."
                                   : L"移动鼠标悬停在需要替换的游戏 UI 控件上…";
        SelectObject(mem, titleFont);
        SetTextColor(mem, RGB(230, 236, 246));
        RECT irc{cardX + 14, cardY + 36, cardX + cardW - 14, cardY + 62};
        DrawTextW(mem, idleW, -1, &irc, DT_LEFT | DT_SINGLELINE | DT_END_ELLIPSIS);
      }

      SelectObject(mem, oldFont);
      DeleteObject(titleFont);
      DeleteObject(bodyFont);
      BitBlt(dc, 0, 0, w, h, mem, 0, 0, SRCCOPY);
      SelectObject(mem, oldBmp);
      DeleteObject(bmp);
      DeleteDC(mem);
      EndPaint(window, &ps);
      if (hit < 0) self->ClosePick(true);
      return 0;
    }
    return DefWindowProcW(window, msg, wp, lp);
  }

  void BeginPick() {
    HWND game = FindGameWindow();
    if (!game || pickOverlay) return;
    RECT bounds{};
    POINT pos{};
    if (!GetClientRect(game, &bounds) || !ClientToScreen(game, &pos)) return;
    WNDCLASSW wc{};
    wc.hInstance = g_module ? g_module : GetModuleHandleW(nullptr);
    wc.lpfnWndProc = PickProc;
    wc.lpszClassName = L"EFF.TexturePick.V1";
    wc.hCursor = LoadCursorW(nullptr, MAKEINTRESOURCEW(32515));
    RegisterClassW(&wc);
    pickOverlay = CreateWindowExW(WS_EX_TOOLWINDOW | WS_EX_LAYERED | WS_EX_TOPMOST, wc.lpszClassName, L"", WS_POPUP,
                                  pos.x, pos.y, bounds.right, bounds.bottom, hwnd, nullptr, wc.hInstance, this);
    if (!pickOverlay) return;
    SetLayeredWindowAttributes(pickOverlay, 0, 178, LWA_ALPHA);
    EFF_UI_CommandV1(8);
    SetTimer(pickOverlay, 1, 50, nullptr);
    ShowWindow(pickOverlay, SW_SHOW);
    SetFocus(pickOverlay);
  }

  static LRESULT CALLBACK WndProc(HWND w, UINT msg, WPARAM wp, LPARAM lp) {
    if (msg == WM_NCCREATE) {
      SetWindowLongPtrW(w, GWLP_USERDATA,
                        reinterpret_cast<LONG_PTR>(reinterpret_cast<CREATESTRUCTW*>(lp)->lpCreateParams));
    }
    auto* self = reinterpret_cast<PanelWindow*>(GetWindowLongPtrW(w, GWLP_USERDATA));
    if (self && self->gui) {
      ImGui::SetCurrentContext(self->gui);
      if (ImGui_ImplWin32_WndProcHandler(w, msg, wp, lp)) return 1;
    }
    if (msg == WM_NCCALCSIZE && wp) return 0;
    if (msg == WM_GETMINMAXINFO && self) {
      auto* mmi = reinterpret_cast<MINMAXINFO*>(lp);
      mmi->ptMinTrackSize.x = kMinWidth;
      mmi->ptMinTrackSize.y = self->collapsed ? self->CollapsedHeight() : kMinHeight;
      return 0;
    }
    if (msg == WM_ENTERSIZEMOVE && self) {
      SetTimer(w, kSizeMoveTimer, 16, nullptr);
      return 0;
    }
    if (msg == WM_EXITSIZEMOVE && self) {
      KillTimer(w, kSizeMoveTimer);
      RECT rc{};
      if (GetWindowRect(w, &rc)) {
        self->posX = rc.left;
        self->posY = rc.top;
      }
      self->SaveSettings();
      return 0;
    }
    if (msg == WM_TIMER && wp == kSizeMoveTimer && self) {
      if (self->shown) self->RenderFrame();
      return 0;
    }
    if (msg == WM_SIZE && self && wp != SIZE_MINIMIZED) {
      self->width = std::max(kMinWidth, int(LOWORD(lp)));
      const int nh = int(HIWORD(lp));
      self->height = self->collapsed ? self->CollapsedHeight() : std::max(kMinHeight, nh);
      if (!self->collapsed && nh >= kMinHeight) self->expandedHeight = nh;
      return 0;
    }
    if (msg == WM_NCLBUTTONDBLCLK && wp == HTCAPTION && self) {
      self->SetCollapsed(!self->collapsed);
      return 0;
    }
    if (msg == WM_PAINT && self) {
      self->Paint();
      return 0;
    }
    if (msg == WM_NCHITTEST && self) {
      POINT pt{GET_X_LPARAM(lp), GET_Y_LPARAM(lp)};
      ScreenToClient(w, &pt);
      constexpr int border = 7;
      const bool left = pt.x < border;
      const bool right = pt.x >= self->width - border;
      const bool top = !self->collapsed && pt.y < border;
      const bool bottom = !self->collapsed && pt.y >= self->height - border;
      if (top && left) return HTTOPLEFT;
      if (top && right) return HTTOPRIGHT;
      if (bottom && left) return HTBOTTOMLEFT;
      if (bottom && right) return HTBOTTOMRIGHT;
      if (!self->collapsed && pt.x >= self->width - 16 && pt.y >= self->height - 16) return HTBOTTOMRIGHT;
      if (left) return HTLEFT;
      if (right) return HTRIGHT;
      if (top) return HTTOP;
      if (bottom) return HTBOTTOM;
      if (pt.y < self->HeaderDragHeight() && pt.x < self->width - self->headerButtonsWidth - 20) return HTCAPTION;
      return HTCLIENT;
    }
    if (msg == WM_KEYDOWN && wp == VK_ESCAPE && self) {
      self->Hide();
      return 0;
    }
    if (msg == WM_CLOSE && self) {
      self->Hide();
      return 0;
    }
    if (msg == WM_ERASEBKGND) return 1;
    return DefWindowProcW(w, msg, wp, lp);
  }

  bool EnsureSurface(UINT w, UINT h) {
    if (w == 0 || h == 0) return false;
    if (surface && surfaceW == w && surfaceH == h) return true;
    rtv.Reset();
    surface.Reset();
    readback.Reset();

    D3D11_TEXTURE2D_DESC desc{};
    desc.Width = w;
    desc.Height = h;
    desc.MipLevels = 1;
    desc.ArraySize = 1;
    desc.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
    desc.SampleDesc.Count = 1;
    desc.Usage = D3D11_USAGE_DEFAULT;
    desc.BindFlags = D3D11_BIND_RENDER_TARGET;
    if (FAILED(device->CreateTexture2D(&desc, nullptr, &surface))) return false;
    if (FAILED(device->CreateRenderTargetView(surface.Get(), nullptr, &rtv))) return false;

    desc.Usage = D3D11_USAGE_STAGING;
    desc.BindFlags = 0;
    desc.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
    if (FAILED(device->CreateTexture2D(&desc, nullptr, &readback))) return false;

    surfaceW = w;
    surfaceH = h;
    pixels.assign(size_t(w) * size_t(h), 0);
    return true;
  }

  bool Create() {
    if (hwnd) return true;
    LoadSettings();
    palette = MakeThemePalette(themeId);
    WNDCLASSEXW wc{};
    wc.cbSize = sizeof(wc);
    wc.style = CS_HREDRAW | CS_VREDRAW;
    wc.lpfnWndProc = WndProc;
    wc.hInstance = g_module ? g_module : GetModuleHandleW(nullptr);
    wc.hCursor = LoadCursorW(nullptr, MAKEINTRESOURCEW(32512));
    wc.lpszClassName = L"EFF.UiTexturesPanel.V1";
    RegisterClassExW(&wc);

    RECT wa = TargetWorkArea();
    const int maxW = std::max(kMinWidth, int(wa.right - wa.left) - 24);
    const int maxH = std::max(kMinHeight, int(wa.bottom - wa.top) - 24);
    width = std::clamp(width, kMinWidth, maxW);
    expandedHeight = height = std::clamp(expandedHeight, kMinHeight, maxH);
    int x = (posX == INT_MIN) ? (wa.left + std::max(24, int((wa.right - wa.left) - width) / 2)) : posX;
    int y = (posY == INT_MIN) ? (wa.top + std::max(24, int((wa.bottom - wa.top) - height) / 2)) : posY;
    x = std::clamp(x, int(wa.left) + 4, std::max(int(wa.left) + 4, int(wa.right) - width - 4));
    y = std::clamp(y, int(wa.top) + 4, std::max(int(wa.top) + 4, int(wa.bottom) - height - 4));
    posX = x;
    posY = y;

    hwnd = CreateWindowExW(WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_LAYERED, wc.lpszClassName, L"EFF UI Textures",
                           WS_POPUP | WS_THICKFRAME, x, y, width, height, nullptr, nullptr, wc.hInstance, this);
    if (!hwnd) {
      Log("[UI-TEX-PANEL] CreateWindowExW failed (err=%lu)", GetLastError());
      return false;
    }
    ApplyOpacity();
    if (HMODULE dwm = LoadLibraryW(L"dwmapi.dll")) {
      using DwmSetAttrFn = HRESULT(WINAPI*)(HWND, DWORD, LPCVOID, DWORD);
      if (auto setAttr = reinterpret_cast<DwmSetAttrFn>(GetProcAddress(dwm, "DwmSetWindowAttribute"))) {
        BOOL dark = palette.isLight ? FALSE : TRUE;
        setAttr(hwnd, 20 /* DWMWA_USE_IMMERSIVE_DARK_MODE */, &dark, sizeof(dark));
        DWORD cornerPref = 2 /* DWMWCP_ROUND */;
        setAttr(hwnd, 33 /* DWMWA_WINDOW_CORNER_PREFERENCE */, &cornerPref, sizeof(cornerPref));
      }
    }

    auto createDev = ResolveSystemD3D11CreateDevice();
    HRESULT hr = createDev(nullptr, D3D_DRIVER_TYPE_WARP, nullptr, D3D11_CREATE_DEVICE_BGRA_SUPPORT, nullptr, 0,
                           D3D11_SDK_VERSION, &device, nullptr, &context);
    if (FAILED(hr)) {
      Log("[UI-TEX-PANEL] D3D11CreateDevice(WARP) failed hr=0x%08lX, falling back to HARDWARE", (unsigned long)hr);
      hr = createDev(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr, D3D11_CREATE_DEVICE_BGRA_SUPPORT, nullptr, 0,
                     D3D11_SDK_VERSION, &device, nullptr, &context);
    }
    if (FAILED(hr)) {
      Log("[UI-TEX-PANEL] D3D11CreateDevice failed hr=0x%08lX", (unsigned long)hr);
      Destroy();
      return false;
    }

    IMGUI_CHECKVERSION();
    gui = ImGui::CreateContext();
    ImGui::SetCurrentContext(gui);
    ImGuiIO& io = ImGui::GetIO();
    io.IniFilename = nullptr;
    io.LogFilename = nullptr;
    io.ConfigFlags |= ImGuiConfigFlags_NavEnableKeyboard;
    ApplyTheme();

    // ImGui 1.92+ uses a dynamic glyph atlas — do NOT pass GetGlyphRangesChineseFull()
    // (which eagerly bakes 21k+ glyphs and can blow out WARP texture allocation).
    wchar_t winDir[MAX_PATH]{};
    if (GetWindowsDirectoryW(winDir, MAX_PATH) > 0) {
      std::wstring fontCandidates[] = {
          std::wstring(winDir) + L"\\Fonts\\msyh.ttc",
          std::wstring(winDir) + L"\\Fonts\\msyh.ttf",
          std::wstring(winDir) + L"\\Fonts\\simhei.ttf",
          std::wstring(winDir) + L"\\Fonts\\segoeui.ttf",
      };
      for (const auto& wf : fontCandidates) {
        if (GetFileAttributesW(wf.c_str()) != INVALID_FILE_ATTRIBUTES) {
          char utf8[MAX_PATH * 3]{};
          if (WideCharToMultiByte(CP_UTF8, 0, wf.c_str(), -1, utf8, sizeof(utf8), nullptr, nullptr) > 0) {
            if (io.Fonts->AddFontFromFileTTF(utf8, 16.0f)) {
              break;
            }
          }
        }
      }
    }

    win32Ready = ImGui_ImplWin32_Init(hwnd);
    if (!win32Ready) {
      Log("[UI-TEX-PANEL] ImGui_ImplWin32_Init failed");
      Destroy();
      return false;
    }
    if (!ImGui_ImplDX11_Init(device.Get(), context.Get()) || !ImGui_ImplDX11_CreateDeviceObjects()) {
      Log("[UI-TEX-PANEL] ImGui_ImplDX11_Init/CreateDeviceObjects failed");
      Destroy();
      return false;
    }
    dx11Ready = true;
    Log("[UI-TEX-PANEL] panel window created (%dx%d)", width, height);
    return true;
  }

  void Destroy() {
    ClosePick(true);
    if (gui) {
      ImGui::SetCurrentContext(gui);
      if (dx11Ready) {
        ImGui_ImplDX11_Shutdown();
        dx11Ready = false;
      }
      if (win32Ready) {
        ImGui_ImplWin32_Shutdown();
        win32Ready = false;
      }
      ImGui::DestroyContext(gui);
      gui = nullptr;
    }
    rtv.Reset();
    surface.Reset();
    readback.Reset();
    context.Reset();
    device.Reset();
    if (hwnd) {
      DestroyWindow(hwnd);
      hwnd = nullptr;
    }
    shown = false;
  }

  void Paint() {
    PAINTSTRUCT ps{};
    HDC dc = BeginPaint(hwnd, &ps);
    if (dc && !pixels.empty() && surfaceW > 0 && surfaceH > 0) {
      BITMAPINFO bi{};
      bi.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
      bi.bmiHeader.biWidth = LONG(surfaceW);
      bi.bmiHeader.biHeight = -LONG(surfaceH);
      bi.bmiHeader.biPlanes = 1;
      bi.bmiHeader.biBitCount = 32;
      bi.bmiHeader.biCompression = BI_RGB;
      StretchDIBits(dc, 0, 0, int(surfaceW), int(surfaceH), 0, 0, int(surfaceW), int(surfaceH), pixels.data(), &bi,
                    DIB_RGB_COLORS, SRCCOPY);
    }
    EndPaint(hwnd, &ps);
  }

  void Show() {
    if (!hwnd && !Create()) return;
    shown = true;
    ClipCursor(nullptr);
    while (ShowCursor(TRUE) < 0) {
    }
    RenderFrame();
    ShowWindow(hwnd, SW_SHOW);
    SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW);
    SetForegroundWindow(hwnd);
    Log("[UI-TEX-PANEL] panel shown");
  }

  void Hide() {
    ClosePick(true);
    SaveSettings();
    const bool hadFocus = hwnd && (GetForegroundWindow() == hwnd);
    shown = false;
    if (hwnd) ShowWindow(hwnd, SW_HIDE);
    if (hadFocus) {
      if (HWND game = FindGameWindow()) {
        if (IsWindow(game) && !IsIconic(game)) SetForegroundWindow(game);
      }
    }
  }

  void DrawContent() {
    const auto state = EFF_UI_CommandV1(0);
    const float s = std::clamp(uiScale, 0.75f, 1.50f);
    g_uiScale = s;

    auto beginCard = [&](const char* id) {
      ImGui::PushStyleColor(ImGuiCol_ChildBg, palette.cardBg);
      ImGui::PushStyleColor(ImGuiCol_Border, palette.borderSubtle);
      ImGui::PushStyleVar(ImGuiStyleVar_ChildRounding, 9.f * s);
      ImGui::PushStyleVar(ImGuiStyleVar_WindowPadding, {12.f * s, 10.f * s});
      return ImGui::BeginChild(id, {0.f, 0.f}, ImGuiChildFlags_Borders | ImGuiChildFlags_AutoResizeY);
    };
    auto endCard = [&]() {
      ImGui::EndChild();
      ImGui::PopStyleVar(2);
      ImGui::PopStyleColor(2);
    };

    // Custom frameless header bar (draggable via WM_NCHITTEST HTCAPTION, dbl-click folds)
    ImGui::AlignTextToFramePadding();
    ImGui::TextColored(palette.accent, "%s", Loc(u8"UI 贴图插件", "UI Textures"));
    if (float(width) >= 430.f * s) {
      ImGui::SameLine();
      DrawPillBadge("Home", palette.frameBg, palette.textSecondary);
    }
    if (float(width) >= 490.f * s) {
      ImGui::SameLine();
      DrawPillBadge(Loc(u8"独立模式", "Standalone"), palette.goodSoft, palette.good);
    }
    const char* dispLabel = Loc(u8"外观##ui_disp", "Look##ui_disp");
    const char* dispVis = Loc(u8"外观", "Look");
    const float wDisp = ImGui::CalcTextSize(dispVis).x + 18.f * s;
    const float wFold = ImGui::CalcTextSize("+").x + 20.f * s;
    const float wClose = ImGui::CalcTextSize("X").x + 20.f * s;
    const float actionsW = wDisp + wFold + wClose + 10.f * s;
    headerButtonsWidth = int(std::ceil(actionsW));
    const float rightEdge = ImGui::GetWindowContentRegionMax().x;
    if (rightEdge - actionsW > ImGui::GetCursorPosX()) ImGui::SameLine(rightEdge - actionsW);
    if (DrawNavPill(dispLabel, showAppearance, palette)) {
      if (collapsed) SetCollapsed(false);
      showAppearance = !showAppearance;
    }
    ImGui::SameLine(0.f, 5.f * s);
    if (DrawAccentButton(collapsed ? "+##ui_fold" : "-##ui_fold", palette, false)) {
      SetCollapsed(!collapsed);
    }
    ImGui::SameLine(0.f, 5.f * s);
    if (DrawAccentButton("X##ui_close", palette, false)) {
      Hide();
      return;
    }
    if (collapsed) return;

    ImGui::Separator();
    ImGui::Spacing();

    if (showAppearance) {
      if (beginCard("##ui_tex_appearance")) {
        ImGui::AlignTextToFramePadding();
        ImGui::TextColored(palette.accent, "%s", Loc(u8"面板外观与尺寸", "Panel Display & Size"));
        ImGui::SameLine();
        char dimBuf[64]{};
        snprintf(dimBuf, sizeof(dimBuf), "%d×%d · %d%%", width, height, int(std::lround(uiScale * 100.f)));
        DrawPillBadge(dimBuf, palette.frameBg, palette.textSecondary);
        ImGui::Spacing();

        const float fs = std::clamp(fontScale, 0.80f, 1.40f);
        const float sliderW = std::max(140.f * s, ImGui::GetContentRegionAvail().x - 96.f * s * fs);
        int opPct = int(std::lround(opacity * 100.f));
        ImGui::SetNextItemWidth(sliderW);
        if (ImGui::SliderInt(Loc(u8"透明度##ui_opacity", "Opacity##ui_opacity"), &opPct, 35, 100, "%d%%")) {
          opacity = float(opPct) / 100.f;
          ApplyOpacity();
          SaveSettings();
        }
        int uiPct = int(std::lround(uiScale * 100.f));
        ImGui::SetNextItemWidth(sliderW);
        if (ImGui::SliderInt(Loc(u8"UI 缩放##ui_scale", "UI Scale##ui_scale"), &uiPct, 75, 150, "%d%%")) {
          uiPct = std::clamp(int(std::lround(float(uiPct) / 5.f)) * 5, 75, 150);
          uiScale = float(uiPct) / 100.f;
          ApplyTheme();
          if (collapsed && hwnd) {
            height = CollapsedHeight();
            SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, width, height, SWP_NOMOVE | SWP_NOACTIVATE);
          }
          SaveSettings();
        }
        int fontPct = int(std::lround(fontScale * 100.f));
        ImGui::SetNextItemWidth(sliderW);
        if (ImGui::SliderInt(Loc(u8"字体大小##ui_font", "Font Size##ui_font"), &fontPct, 80, 140, "%d%%")) {
          fontPct = std::clamp(int(std::lround(float(fontPct) / 5.f)) * 5, 80, 140);
          fontScale = float(fontPct) / 100.f;
          ApplyTheme();
          SaveSettings();
        }
        ImGui::Spacing();

        ImGui::AlignTextToFramePadding();
        ImGui::TextColored(palette.textSecondary, "%s", Loc(u8"背景", "Theme"));
        ImGui::SameLine();
        const char* themeLabels[4] = {
            Loc(u8"暗夜##th0", "Dark##th0"),
            Loc(u8"通透##th1", "Glass##th1"),
            Loc(u8"纯黑##th2", "Black##th2"),
            Loc(u8"浅色##th3", "Light##th3"),
        };
        for (int i = 0; i < 4; ++i) {
          if (i > 0) ImGui::SameLine(0.f, 5.f * s);
          if (DrawNavPill(themeLabels[i], themeId == i, palette)) {
            themeId = i;
            if (i == 1 && opacity > 0.86f) {
              opacity = 0.78f;
              ApplyOpacity();
            } else if (i != 1 && opacity < 0.82f) {
              opacity = 0.94f;
              ApplyOpacity();
            }
            ApplyTheme();
            SaveSettings();
          }
        }
        ImGui::Spacing();

        ImGui::AlignTextToFramePadding();
        ImGui::TextColored(palette.textSecondary, "%s", Loc(u8"尺寸", "Size"));
        ImGui::SameLine();
        if (DrawNavPill(Loc(u8"紧凑##sz0", "Compact##sz0"), width <= 450, palette)) ApplyWindowSize(420, 420);
        ImGui::SameLine(0.f, 5.f * s);
        if (DrawNavPill(Loc(u8"标准##sz1", "Standard##sz1"), width > 450 && width <= 630, palette))
          ApplyWindowSize(560, 520);
        ImGui::SameLine(0.f, 5.f * s);
        if (DrawNavPill(Loc(u8"宽大##sz2", "Large##sz2"), width > 630, palette)) ApplyWindowSize(720, 640);
        ImGui::Spacing();

        ImGui::AlignTextToFramePadding();
        ImGui::TextColored(palette.textSecondary, "%s", Loc(u8"停靠", "Dock"));
        ImGui::SameLine();
        if (DrawNavPill(Loc(u8"靠左##dkL", "Left##dkL"), false, palette)) DockWindow(-1);
        ImGui::SameLine(0.f, 5.f * s);
        if (DrawNavPill(Loc(u8"居中##dkC", "Center##dkC"), false, palette)) DockWindow(0);
        ImGui::SameLine(0.f, 5.f * s);
        if (DrawNavPill(Loc(u8"靠右##dkR", "Right##dkR"), false, palette)) DockWindow(1);
        ImGui::SameLine(0.f, 10.f * s);
        if (DrawNavPill(Loc(u8"恢复默认##rst", "Reset##rst"), false, palette)) ResetAppearance();
        ImGui::Spacing();
        TextDisabledWrapped(Loc(u8"提示：可拖动四边/右下角自由缩放，双击顶栏快速折叠。",
                                "Tip: drag edges/corner to resize; double-click header to fold."),
                            palette);
      }
      endCard();
      ImGui::Spacing();
    }

    struct MasterRow {
      std::string key, pack, name, mode, file;
      int cur = 0, total = 0, valid = 0, hits = 0;
      bool loading = false, paused = false, restored = false;
    };
    struct CandRow {
      int idx = 0, w = 0, h = 0;
      bool raw = false, dynamic = false;
      std::string name, page, path, texture;
    };
    bool hasV2 = false;
    int sHits = 0, sRules = 0, sMasters = 0, sConflicts = 0, sErrors = 0;
    int sCandIdx = -1, sCandCount = 0;
    bool sVisLimited = false, sPicking = false, sLocked = false;
    std::string sFirstErr, sPickCode, sSelectedKey;
    std::vector<MasterRow> masters;
    std::vector<CandRow> cands;

    char buf[16384]{};
    EFF_UI_PanelStateV2(buf, sizeof(buf));
    if (buf[0] == 'S' && buf[1] == '\t') {
      hasV2 = true;
      auto splitTab = [](const std::string& line) {
        std::vector<std::string> cols;
        size_t start = 0;
        while (start <= line.size()) {
          auto tab = line.find('\t', start);
          if (tab == std::string::npos) {
            cols.push_back(line.substr(start));
            break;
          }
          cols.push_back(line.substr(start, tab - start));
          start = tab + 1;
        }
        return cols;
      };
      auto toInt = [](const std::string& s) {
        try {
          return s.empty() ? 0 : std::stoi(s);
        } catch (...) {
          return 0;
        }
      };
      std::string all(buf);
      size_t pos = 0;
      while (pos < all.size()) {
        auto nl = all.find('\n', pos);
        std::string line = nl == std::string::npos ? all.substr(pos) : all.substr(pos, nl - pos);
        pos = nl == std::string::npos ? all.size() : nl + 1;
        if (line.empty()) continue;
        auto cols = splitTab(line);
        if (cols[0] == "S" && cols.size() >= 14) {
          sHits = toInt(cols[1]);
          sRules = toInt(cols[2]);
          sMasters = toInt(cols[3]);
          sConflicts = toInt(cols[4]);
          sErrors = toInt(cols[5]);
          sVisLimited = toInt(cols[6]) != 0;
          sPicking = toInt(cols[7]) != 0;
          sLocked = toInt(cols[8]) != 0;
          sCandIdx = toInt(cols[9]);
          sCandCount = toInt(cols[10]);
          sFirstErr = cols[11];
          sPickCode = cols[12];
          sSelectedKey = cols[13];
        } else if (cols[0] == "M" && cols.size() >= 13) {
          MasterRow m;
          m.key = cols[1];
          m.pack = cols[2];
          m.name = cols[3];
          m.mode = cols[4];
          m.cur = toInt(cols[5]);
          m.total = toInt(cols[6]);
          m.valid = toInt(cols[7]);
          m.loading = toInt(cols[8]) != 0;
          m.paused = toInt(cols[9]) != 0;
          m.restored = toInt(cols[10]) != 0;
          m.file = cols[11];
          m.hits = toInt(cols[12]);
          masters.push_back(std::move(m));
        } else if (cols[0] == "C" && cols.size() >= 10) {
          CandRow c;
          c.idx = toInt(cols[1]);
          c.name = cols[2];
          c.w = toInt(cols[3]);
          c.h = toInt(cols[4]);
          c.raw = toInt(cols[5]) != 0;
          c.dynamic = toInt(cols[6]) != 0;
          c.page = cols[7];
          c.path = cols[8];
          c.texture = cols[9];
          cands.push_back(std::move(c));
        }
      }
    }

    // 1. Global Controls Card
    const char* hookName = Entry::StandaloneHook::ActiveHookName();
    const bool hookReady = hookName && *hookName;
    if (beginCard("##ui_tex_header")) {
      ImGui::AlignTextToFramePadding();
      ImGui::TextColored(palette.accent, "%s", Loc(u8"全局 UI 贴图", "Global UI Textures"));
      ImGui::SameLine();
      if (!hookReady && !hasV2) {
        DrawPillBadge(Loc(u8"等待游戏主线程…", "Waiting for Unity..."), palette.cyanSoft, palette.cyan);
      } else if (state == -2) {
        DrawPillBadge(Loc(u8"同步中…", "Syncing..."), palette.cyanSoft, palette.cyan);
      } else if (state == -1) {
        DrawPillBadge(Loc(u8"加载失败", "Load Failed"), palette.dangerSoft, palette.danger);
      } else if (state >= 0) {
        char hitBuf[64]{};
        snprintf(hitBuf, sizeof(hitBuf), Loc(u8"已替换 %d 处", "%d active"), hasV2 ? sHits : state);
        DrawPillBadge(hitBuf, (hasV2 ? sHits : state) > 0 ? palette.goodSoft : palette.frameBg,
                      (hasV2 ? sHits : state) > 0 ? palette.good : palette.textSecondary);
      }
      if (hasV2 && sRules > 0) {
        ImGui::SameLine();
        char ruleBuf[48]{};
        snprintf(ruleBuf, sizeof(ruleBuf), Loc(u8"%d 条规则", "%d rules"), sRules);
        DrawPillBadge(ruleBuf, palette.frameBg, palette.textSecondary);
      }
      if (hasV2 && sConflicts > 0) {
        ImGui::SameLine();
        char cBuf[48]{};
        snprintf(cBuf, sizeof(cBuf), Loc(u8"冲突 %d", "%d conflicts"), sConflicts);
        DrawPillBadge(cBuf, palette.warnSoft, palette.warn);
      }
      if (hasV2 && sErrors > 0) {
        ImGui::SameLine();
        char eBuf[48]{};
        snprintf(eBuf, sizeof(eBuf), Loc(u8"异常 %d", "%d errors"), sErrors);
        DrawPillBadge(eBuf, palette.dangerSoft, palette.danger);
      }
      if (hasV2 && sVisLimited) {
        ImGui::SameLine();
        DrawPillBadge(Loc(u8"可见性受限", "Visibility limited"), palette.warnSoft, palette.warn);
      }
      ImGui::Spacing();
      ImGui::BeginDisabled(state == -2);
      if (DrawAccentButton(Loc(u8"应用 / 刷新##ui_apply", "Apply / Refresh##ui_apply"), palette, true))
        EFF_UI_CommandV1(1);
      ImGui::SameLine();
      if (DrawAccentButton(Loc(u8"全部恢复原图##ui_restore_all", "Restore All##ui_restore_all"), palette, false))
        EFF_UI_CommandV1(2);
      ImGui::EndDisabled();
      if (state == -1) {
        ImGui::Spacing();
        TextColoredWrapped(palette.danger,
                           Loc(u8"加载失败，请检查 plugin/eff_ui_textures.log", "Load failed. See eff_ui_textures.log"));
      } else if (hasV2 && !sFirstErr.empty()) {
        ImGui::Spacing();
        TextColoredWrapped(palette.warn, sFirstErr.c_str());
      }
    }
    endCard();

    ImGui::Spacing();

    // 2. Interactive Picker Card
    if (beginCard("##ui_tex_picker")) {
      ImGui::AlignTextToFramePadding();
      ImGui::TextColored(palette.cyan, "%s", Loc(u8"游戏内控件拾取", "In-Game Control Picker"));
      if (hasV2 && sPicking && sLocked && sCandCount > 0) {
        ImGui::SameLine();
        char cb[48]{};
        snprintf(cb, sizeof(cb), Loc(u8"已锁定 %d / %d", "Locked %d / %d"), sCandIdx + 1, sCandCount);
        DrawPillBadge(cb, palette.accentSoft, palette.accent);
      } else if (pickOverlay) {
        ImGui::SameLine();
        DrawPillBadge(Loc(u8"拾取中…", "Picking..."), palette.cyanSoft, palette.cyan);
      }

      ImGui::Spacing();
      if (DrawAccentButton(Loc(u8"开始拾取控件##ui_pick", "Pick Control##ui_pick"), palette, true)) BeginPick();
      if (hasV2 && sPicking && sLocked) {
        ImGui::SameLine();
        if (DrawAccentButton(Loc(u8"取消拾取##ui_cancel_pick", "Cancel##ui_cancel_pick"), palette, false))
          EFF_UI_CommandV1(11);
      }
      ImGui::SameLine();
      TextDisabledWrapped(Loc(u8"左键锁定 · 滚轮切层 · 右键 / Esc 取消",
                              "Click lock · Wheel cycles layers · Right-click / Esc cancels"),
                          palette);

      if (hasV2 && !sPickCode.empty()) {
        ImGui::Spacing();
        if (sPickCode == "saved") {
          TextColoredWrapped(palette.good,
                             Loc(u8"已保存到 Studio「最近拾取」，请在桌面端绑定替换图。",
                                 "Saved to Studio > Recent Picks."));
        } else if (sPickCode == "export") {
          TextColoredWrapped(palette.good,
                             Loc(u8"已发送导出请求，请在 Studio「最近拾取」核对原图并导出。",
                                 "Export requested. Confirm source in Studio > Recent Picks."));
        } else if (sPickCode == "lost") {
          TextColoredWrapped(palette.warn,
                             Loc(u8"锁定的控件已变化或消失，请重新拾取。",
                                 "Locked control changed or disappeared. Pick again."));
        } else if (sPickCode == "no_proj") {
          TextColoredWrapped(palette.warn,
                             Loc(u8"当前无法获取屏幕投影接口，拾取暂不可用。",
                                 "Screen projection unavailable."));
        }
      }

      if (hasV2 && sPicking && sLocked && !cands.empty()) {
        ImGui::Spacing();
        ImGui::Separator();
        ImGui::Spacing();
        const float listH = std::min(156.f * s, float(cands.size()) * 42.f * s + 10.f * s);
        ImGui::PushStyleColor(ImGuiCol_ChildBg, palette.frameBg);
        if (ImGui::BeginChild("##ui_pick_cands", {0.f, listH}, ImGuiChildFlags_Borders)) {
          for (const auto& c : cands) {
            const bool sel = (c.idx == sCandIdx);
            ImGui::PushID(c.idx);
            char rowLbl[512]{};
            snprintf(rowLbl, sizeof(rowLbl), "#%d  %s  (%s %dx%d)%s", c.idx + 1, c.name.c_str(),
                     c.raw ? "RawImage" : "Sprite", c.w, c.h,
                     c.dynamic ? Loc(u8" [动态]", " [Dynamic]") : "");
            if (ImGui::Selectable(rowLbl, sel)) {
              EFF_UI_SelectCandidateV2(c.idx);
            }
            if (!c.path.empty()) {
              ImGui::PushStyleColor(ImGuiCol_Text, palette.textMuted);
              ImGui::TextWrapped("    %s", c.path.c_str());
              ImGui::PopStyleColor();
            }
            ImGui::PopID();
          }
        }
        ImGui::EndChild();
        ImGui::PopStyleColor();

        const CandRow* activeCand =
            (sCandIdx >= 0 && size_t(sCandIdx) < cands.size()) ? &cands[size_t(sCandIdx)] : nullptr;
        ImGui::Spacing();
        if (cands.size() > 1) {
          if (DrawAccentButton(Loc(u8"上一个##ui_cand_prev", "Prev##ui_cand_prev"), palette, false))
            EFF_UI_CommandV1(14);
          ImGui::SameLine();
          if (DrawAccentButton(Loc(u8"下一个##ui_cand_next", "Next##ui_cand_next"), palette, false))
            EFF_UI_CommandV1(9);
          ImGui::SameLine();
        }
        const bool canSend = activeCand && !activeCand->dynamic;
        ImGui::BeginDisabled(!canSend);
        if (DrawAccentButton(Loc(u8"发送到 Studio##ui_send", "Send to Studio##ui_send"), palette, true))
          EFF_UI_CommandV1(10);
        ImGui::SameLine();
        if (DrawAccentButton(Loc(u8"导出原图##ui_export_orig", "Export Original##ui_export_orig"), palette, false))
          EFF_UI_CommandV1(13);
        ImGui::EndDisabled();

        if (activeCand && !activeCand->name.empty()) {
          ImGui::SameLine();
          const bool copied = GetTickCount64() < copiedUntil;
          if (DrawAccentButton(copied ? Loc(u8"已复制##ui_copy", "Copied##ui_copy")
                                      : Loc(u8"复制名称##ui_copy", "Copy Name##ui_copy"),
                               palette, false)) {
            ImGui::SetClipboardText(activeCand->name.c_str());
            copiedUntil = GetTickCount64() + 1500;
          }
        }
      }
    }
    endCard();

    ImGui::Spacing();

    // 3. Active Targets & Playback Deck
    if (hasV2) {
      if (beginCard("##ui_tex_targets")) {
        ImGui::AlignTextToFramePadding();
        ImGui::TextColored(palette.accent, "%s", Loc(u8"当前目标与轮播控制", "Targets & Playback"));
        if (sMasters > 0) {
          ImGui::SameLine();
          char mb[48]{};
          snprintf(mb, sizeof(mb), Loc(u8"%d 个可切换目标", "%d targets"), sMasters);
          DrawPillBadge(mb, palette.frameBg, palette.textSecondary);
        }
        ImGui::Spacing();

        if (masters.empty()) {
          TextDisabledWrapped(Loc(u8"当前未启用任何 UI 贴图包。可在 Endfield Studio「贴图」页创建并发布。",
                                  "No active UI texture packs. Publish one from Endfield Studio > Textures."),
                              palette);
        } else {
          const MasterRow* cur = &masters.front();
          for (const auto& m : masters) {
            if (m.key == sSelectedKey) {
              cur = &m;
              break;
            }
          }
          char previewLbl[256]{};
          snprintf(previewLbl, sizeof(previewLbl), "%s · %s  [%d/%d]", cur->pack.c_str(), cur->name.c_str(),
                   cur->cur, cur->total);
          ImGui::SetNextItemWidth(-1.f);
          if (ImGui::BeginCombo("##ui_target_combo", previewLbl)) {
            for (const auto& m : masters) {
              const bool isSel = (m.key == cur->key);
              char itemLbl[256]{};
              snprintf(itemLbl, sizeof(itemLbl), "%s · %s  [%d/%d]%s", m.pack.c_str(), m.name.c_str(), m.cur,
                       m.total, m.hits > 0 ? Loc(u8"  ● 生效中", "  ● Live") : "");
              if (ImGui::Selectable(itemLbl, isSel) && !isSel) {
                EFF_UI_SelectTargetV2(m.key.c_str());
              }
            }
            ImGui::EndCombo();
          }

          ImGui::Spacing();
          const char* modeLbl = cur->mode == "interval"
                                    ? Loc(u8"定时轮播", "Interval")
                                    : cur->mode == "manual" ? Loc(u8"手动切换", "Manual")
                                                            : Loc(u8"进页切换", "On Enter");
          DrawPillBadge(modeLbl, palette.cyanSoft, palette.cyan);
          ImGui::SameLine();
          char progBuf[64]{};
          snprintf(progBuf, sizeof(progBuf), Loc(u8"第 %d / %d 张（有效 %d）", "#%d / %d (%d valid)"),
                   cur->cur, cur->total, cur->valid);
          DrawPillBadge(progBuf, palette.frameBg, palette.textPrimary);
          if (cur->loading) {
            ImGui::SameLine();
            DrawPillBadge(Loc(u8"加载中", "Loading"), palette.cyanSoft, palette.cyan);
          }
          if (cur->paused) {
            ImGui::SameLine();
            DrawPillBadge(Loc(u8"已暂停", "Paused"), palette.warnSoft, palette.warn);
          }
          if (cur->restored) {
            ImGui::SameLine();
            DrawPillBadge(Loc(u8"已恢复原图", "Restored"), palette.warnSoft, palette.warn);
          }
          if (cur->hits > 0 && !cur->restored) {
            ImGui::SameLine();
            char hb[48]{};
            snprintf(hb, sizeof(hb), Loc(u8"命中 %d 处", "%d hits"), cur->hits);
            DrawPillBadge(hb, palette.goodSoft, palette.good);
          }

          if (!cur->file.empty()) {
            ImGui::Spacing();
            ImGui::PushStyleColor(ImGuiCol_Text, palette.textMuted);
            ImGui::TextWrapped("%s: %s", Loc(u8"当前文件", "Current"), cur->file.c_str());
            ImGui::PopStyleColor();
          }

          ImGui::Spacing();
          const bool canStep = !cur->restored && cur->total > 1;
          ImGui::BeginDisabled(!canStep);
          if (DrawAccentButton(Loc(u8"上一张##ui_prev", "Previous##ui_prev"), palette, false)) EFF_UI_CommandV1(3);
          ImGui::SameLine();
          if (DrawAccentButton(Loc(u8"下一张##ui_next", "Next##ui_next"), palette, false)) EFF_UI_CommandV1(4);
          ImGui::EndDisabled();
          ImGui::SameLine();
          if (DrawNavPill(cur->paused ? Loc(u8"继续轮播##ui_pause", "Resume##ui_pause")
                                      : Loc(u8"暂停轮播##ui_pause", "Pause##ui_pause"),
                          cur->paused, palette)) {
            EFF_UI_CommandV1(5);
          }
          ImGui::SameLine();
          if (DrawNavPill(cur->restored ? Loc(u8"重新应用此目标##ui_rest_one", "Re-apply##ui_rest_one")
                                        : Loc(u8"恢复此目标原图##ui_rest_one", "Restore Target##ui_rest_one"),
                          cur->restored, palette)) {
            EFF_UI_CommandV1(6);
          }
        }
      }
      endCard();
    } else {
      if (beginCard("##ui_tex_v1_fallback")) {
        ImGui::TextColored(palette.accent, "%s", Loc(u8"当前目标与轮播控制", "Targets & Playback"));
        ImGui::Spacing();
        char text[4096]{};
        EFF_UI_StatusV1(text, sizeof(text));
        if (text[0] != '\0') {
          ImGui::TextWrapped("%s", text);
        } else if (hookReady) {
          char msgBuf[256]{};
          snprintf(msgBuf, sizeof(msgBuf),
                   Loc(u8"已挂接 %s，等待首个游戏画面帧同步状态…",
                       "Hooked %s, waiting for first gameplay frame..."),
                   hookName);
          TextDisabledWrapped(msgBuf, palette);
        } else {
          TextDisabledWrapped(Loc(u8"正在等待游戏 IL2CPP 与主线程初始化完成，进入游戏后将自动连接。",
                                  "Waiting for Unity IL2CPP main thread initialization..."),
                              palette);
        }
      }
      endCard();
    }
  }

  void RenderFrame() {
    if (!shown || !hwnd || !dx11Ready || !gui) return;
    RECT rc{};
    GetClientRect(hwnd, &rc);
    const UINT w = UINT(std::max(1L, rc.right - rc.left));
    const UINT h = UINT(std::max(1L, rc.bottom - rc.top));
    if (!EnsureSurface(w, h)) return;

    ImGui::SetCurrentContext(gui);
    ImGui_ImplDX11_NewFrame();
    ImGui_ImplWin32_NewFrame();
    ImGui::NewFrame();

    const float padS = std::clamp(uiScale, 0.75f, 1.50f);
    ImGui::SetNextWindowPos({0.f, 0.f});
    ImGui::SetNextWindowSize({float(w), float(h)});
    ImGui::PushStyleVar(ImGuiStyleVar_WindowPadding, {14.f * padS, 12.f * padS});
    if (ImGui::Begin("##eff_ui_textures_root", nullptr,
                     ImGuiWindowFlags_NoTitleBar | ImGuiWindowFlags_NoResize | ImGuiWindowFlags_NoMove |
                         ImGuiWindowFlags_NoCollapse | ImGuiWindowFlags_NoSavedSettings)) {
      DrawContent();
    }
    ImGui::End();
    if (!collapsed) {
      auto* fg = ImGui::GetForegroundDrawList();
      const ImU32 gripCol = ImGui::GetColorU32(palette.borderSubtle);
      for (float inset : {4.f, 8.f, 12.f}) {
        fg->AddLine({float(w) - 16.f + inset, float(h) - 3.f}, {float(w) - 3.f, float(h) - 16.f + inset}, gripCol,
                    1.2f);
      }
    }
    ImGui::PopStyleVar();
    ImGui::Render();

    const float clear[4] = {palette.windowBg.x, palette.windowBg.y, palette.windowBg.z, 1.0f};
    ID3D11RenderTargetView* views[] = {rtv.Get()};
    context->OMSetRenderTargets(1, views, nullptr);
    D3D11_VIEWPORT vp{0.f, 0.f, float(w), float(h), 0.f, 1.f};
    context->RSSetViewports(1, &vp);
    context->ClearRenderTargetView(rtv.Get(), clear);
    ImGui_ImplDX11_RenderDrawData(ImGui::GetDrawData());
    context->OMSetRenderTargets(0, nullptr, nullptr);
    context->CopyResource(readback.Get(), surface.Get());

    D3D11_MAPPED_SUBRESOURCE mapped{};
    if (SUCCEEDED(context->Map(readback.Get(), 0, D3D11_MAP_READ, 0, &mapped))) {
      if (mapped.pData && mapped.RowPitch >= w * 4) {
        const auto* src = static_cast<const unsigned char*>(mapped.pData);
        for (UINT y = 0; y < h; ++y) {
          std::memcpy(pixels.data() + size_t(y) * w, src + size_t(y) * mapped.RowPitch, size_t(w) * 4);
        }
      }
      context->Unmap(readback.Get(), 0);
      HDC dc = GetDC(hwnd);
      if (dc) {
        BITMAPINFO bi{};
        bi.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
        bi.bmiHeader.biWidth = LONG(w);
        bi.bmiHeader.biHeight = -LONG(h);
        bi.bmiHeader.biPlanes = 1;
        bi.bmiHeader.biBitCount = 32;
        bi.bmiHeader.biCompression = BI_RGB;
        SetDIBitsToDevice(dc, 0, 0, w, h, 0, 0, 0, h, pixels.data(), &bi, DIB_RGB_COLORS);
        ReleaseDC(hwnd, dc);
      }
    }
  }
};

void UiThreadMain() noexcept {
  Log("[UI-TEX-PANEL] UI thread started (hotkey=Home)");
  PanelWindow panel;
  bool homeDownPrev = false;
  MSG msg{};
  while (!g_stopping.load(std::memory_order_relaxed)) {
    if (g_requestHide.exchange(false)) {
      panel.Hide();
    }
    if (g_requestToggle.exchange(false)) {
      if (panel.shown) {
        panel.Hide();
      } else {
        panel.Show();
      }
    }
    const bool homeDown = (GetAsyncKeyState(VK_HOME) & 0x8000) != 0;
    const bool modsDown = ((GetAsyncKeyState(VK_CONTROL) | GetAsyncKeyState(VK_MENU) | GetAsyncKeyState(VK_SHIFT)) &
                           0x8000) != 0;
    if (homeDown && !homeDownPrev && !modsDown && IsGameOrSelfForeground(panel.hwnd, panel.pickOverlay)) {
      if (panel.shown) {
        panel.Hide();
      } else {
        panel.Show();
      }
    }
    homeDownPrev = homeDown;

    while (PeekMessageW(&msg, nullptr, 0, 0, PM_REMOVE)) {
      TranslateMessage(&msg);
      DispatchMessageW(&msg);
    }
    if (panel.shown) {
      panel.RenderFrame();
      Sleep(16);
    } else {
      Sleep(40);
    }
  }
  panel.Destroy();
}

DWORD WINAPI UiThreadProc(LPVOID) noexcept {
  UiThreadMain();
  return 0;
}

}  // namespace

inline void Start(HMODULE mod) {
  if (g_started.exchange(true)) return;
  g_module = mod;
  g_english.store(DetectDefaultEnglish(), std::memory_order_relaxed);
  g_stopping.store(false);
  HANDLE th = CreateThread(nullptr, 0, UiThreadProc, nullptr, 0, nullptr);
  if (th) {
    CloseHandle(th);
  } else {
    g_started.store(false);
    Log("[UI-TEX-PANEL] CreateThread failed (err=%lu)", GetLastError());
  }
}

inline void Toggle() noexcept { g_requestToggle.store(true, std::memory_order_relaxed); }

inline void Hide() noexcept { g_requestHide.store(true, std::memory_order_relaxed); }

inline void Stop() noexcept { g_stopping.store(true, std::memory_order_release); }

inline void SetLanguage(const char* lang) noexcept {
  if (!lang || !*lang) return;
  const bool en = (lang[0] == 'e' || lang[0] == 'E');
  g_english.store(en, std::memory_order_relaxed);
}

}  // namespace Entry::StandalonePanel
