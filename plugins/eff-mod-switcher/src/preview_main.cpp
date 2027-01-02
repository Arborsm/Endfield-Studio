#define NOMINMAX
#include <windows.h>

#include <algorithm>
#include <cstdio>
#include <cwchar>
#include <filesystem>
#include <string>

#include "switcher_core.h"
#include "switcher_ui.h"

namespace fs = std::filesystem;

int wmain(int argc, wchar_t** argv) {
  fs::path pluginDir = (argc >= 2) ? fs::path(argv[1]) : fs::current_path();
  bool autoTest = false;
  std::string language;
  bool panelShot = false;
  bool appearanceShot = false;
  int uiScaleArg = -1;
  int fontScaleArg = -1;
  int hover = -1;
  std::string panelTab;
  fs::path shotPath;
  fs::path shotLightbox;
  for (int i = 2; i < argc; ++i) {
    const std::wstring arg = argv[i];
    if (arg == L"--self-test") {
      autoTest = true;
    } else if (arg == L"--lang" && i + 1 < argc) {
      language = SwitcherCore::WideToUtf8(argv[++i]);
    } else if (arg == L"--panel") {
      panelShot = true;
      if (i + 1 < argc && std::wstring(argv[i + 1]).rfind(L"--", 0) != 0) {
        panelTab = SwitcherCore::WideToUtf8(argv[++i]);
      }
    } else if (arg == L"--hover") {
      const wchar_t* index = i + 1 < argc ? argv[++i] : L"";
      wchar_t* tail;
      const long parsed = std::wcstol(index, &tail, 10);
      if (index == tail || *tail || parsed < 0 || parsed >= 256) {
        std::fprintf(stderr, "SHOT: --hover requires a zero-based hotspot index (0..255)\n");
        return 6;
      }
      hover = static_cast<int>(parsed);
      panelShot = true;
    } else if (arg == L"--appearance") {
      appearanceShot = true;
    } else if (arg == L"--ui-scale" && i + 1 < argc) {
      uiScaleArg = std::wcstol(argv[++i], nullptr, 10);
    } else if (arg == L"--font-scale" && i + 1 < argc) {
      fontScaleArg = std::wcstol(argv[++i], nullptr, 10);
    } else if (arg == L"--screenshot" && i + 1 < argc) {
      shotPath = argv[++i];
    } else if (arg == L"--shot-lightbox" && i + 1 < argc) {
      shotLightbox = argv[++i];
    }
  }
  if (hover >= 0 && (shotPath.empty() || !panelTab.empty())) {
    std::fprintf(stderr, "SHOT: --hover requires --screenshot and the original panel\n");
    return 6;
  }
  if (!language.empty()) SwitcherI18n::SetConfiguredLanguage(language.c_str());

  SwitcherCore::Manager mgr;
  mgr.Init(pluginDir);

  if (autoTest) {
    std::printf("OVERLAY_TITLE=%s\n",
                SwitcherCore::WideToUtf8(SwitcherI18n::tr("overlay.title")).c_str());
    std::printf("GROUPS=%zu\n", mgr.groups.size());
    for (const auto& g : mgr.groups) {
      std::printf("  char=%s mods=%zu active=%d\n", g.charKey.c_str(), g.mods.size(),
                  g.activeCount);
    }
    // Exercise OverlayWindow Render + OpenLightboxForMod (verifies zero mutex deadlock on zoom).
    SwitcherUI::OverlayWindow ui;
    if (!ui.Create(&mgr, false)) {
      std::fprintf(stderr, "SELF_TEST: Create failed\n");
      return 3;
    }
    for (const auto& g : mgr.groups) {
      for (const auto& m : g.mods) {
        if (!m.previewPath.empty()) {
          ui.selectedCharKey = g.charKey;
          ui.Render();
          ui.OpenLightboxForMod(g.charKey, m.folderName);
          if (ui.lightboxPath.empty()) {
            std::fprintf(stderr, "SELF_TEST: Lightbox did not open\n");
            ui.Destroy();
            return 4;
          }
          std::printf("LIGHTBOX_OK path=%s\n",
                      SwitcherCore::WideToUtf8(ui.lightboxPath.filename().wstring()).c_str());
          ui.Destroy();
          return 0;
        }
      }
    }
    ui.Destroy();
    return mgr.groups.empty() ? 2 : 0;
  }

  if (!shotPath.empty()) {
    SwitcherUI::OverlayWindow ui;
    if (!ui.Create(&mgr, false)) {
      std::fprintf(stderr, "SHOT: Create failed\n");
      return 3;
    }
    if (uiScaleArg > 0) ui.uiScalePct = std::clamp(uiScaleArg, 75, 150);
    if (fontScaleArg > 0) ui.fontScalePct = std::clamp(fontScaleArg, 80, 140);
    if (appearanceShot) ui.appearanceOpen = true;
    // --panel [tab-id] uses the same drawer and binding validation as the game;
    // a package needs no preview.jpg or synthetic UI state for this capture.
    SwitcherUI::PanelView* chosenPanel = nullptr;
    std::string chosenChar;
    std::wstring chosenFolder;
    for (const auto& g : mgr.groups) {
      for (const auto& m : g.mods) {
        if (panelShot) {
          if (!m.active) continue;
          auto* view = ui.GetPanel(m);
          if (!view) continue;
          const auto& tabs = view->panel->tabs;
          size_t tab = 0;
          while (tab < tabs.size() && !panelTab.empty() && tabs[tab].id != panelTab) ++tab;
          if (tab == tabs.size()) continue;
          const bool original = panelTab.empty() && view->panel->canvas;
          if (hover >= 0 && (!original ||
              hover >= int(SelectPanelCanvas(*view->panel->canvas, m).hotspots.size()))) continue;
          chosenPanel = view;
          view->tab = static_cast<int>(tab);
          view->mode = original ? SwitcherUI::OriginalPanel : SwitcherUI::Appearance;
          view->focus = true;
          std::printf("SHOT_PANEL=%s tab=%s\n", SwitcherCore::WideToUtf8(m.folderName).c_str(),
                      original ? "canvas" : tabs[tab].id.c_str());
        } else if (m.previewPath.empty() || (!chosenChar.empty() && !m.active)) {
          continue;
        }
        chosenChar = g.charKey;
        chosenFolder = m.folderName;
        if (m.active) break;
      }
      if (!chosenChar.empty() && (panelShot || (chosenChar == g.charKey && g.activeCount))) break;
    }
    if (panelShot && chosenChar.empty()) {
      std::fprintf(stderr, "SHOT: No active panel matches the requested tab or hotspot\n");
      ui.Destroy();
      return 6;
    }
    if (!chosenChar.empty()) ui.selectedCharKey = chosenChar;
    if (hover >= 0) {
      ui.Render();  // Resolve through the actual clipped hit list, not desktop cursor coordinates.
      for (size_t i = 0; i < ui.hits.size(); ++i) {
        const auto& hit = ui.hits[i];
        if (hit.view == chosenPanel && hit.kind == SwitcherUI::Cycle && hit.index == hover) {
          ui.hoverHitIdx = static_cast<int>(i);
          break;
        }
      }
      if (ui.hoverHitIdx < 0) {
        std::fprintf(stderr, "SHOT: Hotspot %d is not visible\n", hover);
        ui.Destroy();
        return 6;
      }
    }
    SwitcherUI::DevScreenshotPath() = shotPath.wstring();
    ui.Render();
    bool ok = ui.screenshotSaved;
    std::printf("SHOT_MAIN=%d\n", ok ? 1 : 0);
    bool ok2 = true;
    if (!shotLightbox.empty() && !chosenFolder.empty()) {
      ui.OpenLightboxForMod(chosenChar, chosenFolder);
      SwitcherUI::DevScreenshotPath() = shotLightbox.wstring();
      ui.Render();
      ok2 = ui.screenshotSaved && !ui.lightboxPath.empty();
      std::printf("SHOT_LIGHTBOX=%d\n", ok2 ? 1 : 0);
    }
    ui.Destroy();
    return (ok && ok2) ? 0 : 5;
  }

  SwitcherUI::OverlayWindow ui;
  if (!ui.Create(&mgr, true)) {
    std::fprintf(stderr, "Failed to create overlay window\n");
    return 1;
  }

  MSG msg{};
  while (ui.visible && GetMessageW(&msg, nullptr, 0, 0) > 0) {
    TranslateMessage(&msg);
    DispatchMessageW(&msg);
  }
  ui.Destroy();
  return 0;
}
