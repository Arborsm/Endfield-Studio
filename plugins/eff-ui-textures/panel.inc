  bool showUiTextures = false;
  ULONGLONG uiCopiedUntil = 0;
  using UiCommand = int (*)(int);
  static UiCommand TextureCommand() {
    auto dll = GetModuleHandleW(L"eff_ui_textures.dll");
    return dll ? reinterpret_cast<UiCommand>(GetProcAddress(dll, "EFF_UI_CommandV1")) : nullptr;
  }
  HWND pickOverlay = nullptr;
  using PickQuery = int (*)(float, float, float*, char*, int);
  static PickQuery PickApi() {
    auto dll = GetModuleHandleW(L"eff_ui_textures.dll");
    return dll ? reinterpret_cast<PickQuery>(GetProcAddress(dll, "EFF_UI_PickV1")) : nullptr;
  }
  using UiTextQuery = void (*)(char*, int);
  using UiSelectTargetApi = void (*)(const char*);
  using UiSelectCandApi = void (*)(int);
  static UiTextQuery TexturePanelStateV2() {
    auto dll = GetModuleHandleW(L"eff_ui_textures.dll");
    return dll ? reinterpret_cast<UiTextQuery>(GetProcAddress(dll, "EFF_UI_PanelStateV2")) : nullptr;
  }
  static UiSelectTargetApi TextureSelectTargetV2() {
    auto dll = GetModuleHandleW(L"eff_ui_textures.dll");
    return dll ? reinterpret_cast<UiSelectTargetApi>(GetProcAddress(dll, "EFF_UI_SelectTargetV2")) : nullptr;
  }
  static UiSelectCandApi TextureSelectCandV2() {
    auto dll = GetModuleHandleW(L"eff_ui_textures.dll");
    return dll ? reinterpret_cast<UiSelectCandApi>(GetProcAddress(dll, "EFF_UI_SelectCandidateV2")) : nullptr;
  }
  void ClosePick(bool cancel) {
    if (pickOverlay) {
      auto window = pickOverlay;
      pickOverlay = nullptr;
      DestroyWindow(window);
    }
    if (cancel) {
      if (auto command = TextureCommand()) command(11);
    }
  }
  static LRESULT CALLBACK PickProc(HWND window, UINT msg, WPARAM wp, LPARAM lp) {
    if (msg == WM_NCCREATE) {
      SetWindowLongPtrW(window, GWLP_USERDATA,
                        reinterpret_cast<LONG_PTR>(reinterpret_cast<CREATESTRUCTW*>(lp)->lpCreateParams));
    }
    auto self = reinterpret_cast<Window*>(GetWindowLongPtrW(window, GWLP_USERDATA));
    if (!self) return DefWindowProcW(window, msg, wp, lp);
    if (msg == WM_TIMER) {
      auto game = self->store.gameWindow.load();
      if (!self->shown || !self->showUiTextures || !IsWindow(game) || IsIconic(game)) {
        self->ClosePick(true);
        return 0;
      }
      RECT bounds{};
      POINT origin{};
      if (GetClientRect(game, &bounds) && ClientToScreen(game, &origin))
        SetWindowPos(window, HWND_TOPMOST, origin.x, origin.y, bounds.right, bounds.bottom, SWP_NOACTIVATE);
      InvalidateRect(window, nullptr, FALSE);
      return 0;
    }
    if (msg == WM_MOUSEWHEEL) {
      if (auto command = TextureCommand()) {
        const short delta = GET_WHEEL_DELTA_WPARAM(wp);
        command(delta < 0 ? 15 : 16);
      }
      InvalidateRect(window, nullptr, FALSE);
      return 0;
    }
    if (msg == WM_KEYDOWN) {
      if (wp == VK_ESCAPE) {
        self->ClosePick(true);
        SetForegroundWindow(self->hwnd);
        return 0;
      }
      if (wp == VK_TAB || wp == VK_DOWN || wp == VK_RIGHT) {
        if (auto command = TextureCommand()) command(15);
        InvalidateRect(window, nullptr, FALSE);
        return 0;
      }
      if (wp == VK_UP || wp == VK_LEFT) {
        if (auto command = TextureCommand()) command(16);
        InvalidateRect(window, nullptr, FALSE);
        return 0;
      }
      if (wp == VK_RETURN || wp == VK_SPACE) {
        if (auto command = TextureCommand()) command(12);
        self->ClosePick(false);
        SetForegroundWindow(self->hwnd);
        return 0;
      }
      return 0;
    }
    if (msg == WM_LBUTTONDOWN || msg == WM_RBUTTONDOWN) return 0;
    if (msg == WM_LBUTTONUP || msg == WM_RBUTTONUP || msg == WM_CLOSE) {
      if (msg == WM_LBUTTONUP) {
        if (auto command = TextureCommand()) command(12);
      }
      self->ClosePick(msg != WM_LBUTTONUP);
      SetForegroundWindow(self->hwnd);
      return 0;
    }
    if (msg == WM_PAINT) {
      PAINTSTRUCT ps{};
      auto dc = BeginPaint(window, &ps);
      RECT area{};
      GetClientRect(window, &area);
      const int w = area.right, h = area.bottom;
      POINT cursor{};
      GetCursorPos(&cursor);
      ScreenToClient(window, &cursor);
      float box[4]{};
      char detail[1024]{};
      auto api = PickApi();
      const int hit = (api && w && h) ? api(float(cursor.x) / w, 1.f - float(cursor.y) / h, box, detail, sizeof(detail))
                                      : -1;
      auto mem = CreateCompatibleDC(dc);
      auto bmp = CreateCompatibleBitmap(dc, w, h);
      auto oldBmp = SelectObject(mem, bmp);

      // Subtle dark slate scrim (captures input while preserving game visibility via LWA_ALPHA)
      auto scrim = CreateSolidBrush(RGB(11, 13, 19));
      FillRect(mem, &area, scrim);
      DeleteObject(scrim);

      // Subtle crosshair guides at cursor
      if (cursor.x >= 0 && cursor.x <= w && cursor.y >= 0 && cursor.y <= h) {
        auto guidePen = CreatePen(PS_SOLID, 1, RGB(54, 62, 80));
        auto oldPen = SelectObject(mem, guidePen);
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
        // 2px Endfield amber-gold frame + crisp 3px corner brackets
        auto frameBrush = CreateSolidBrush(RGB(242, 194, 0));
        FrameRect(mem, &target, frameBrush);
        RECT outer = target;
        InflateRect(&outer, 1, 1);
        FrameRect(mem, &outer, frameBrush);
        DeleteObject(frameBrush);

        const int bw = target.right - target.left;
        const int bh = target.bottom - target.top;
        const int arm = std::max(6, std::min(18, std::min(bw, bh) / 3));
        auto cornerPen = CreatePen(PS_SOLID, 3, RGB(255, 226, 92));
        auto oldPen = SelectObject(mem, cornerPen);
        // Top-left
        MoveToEx(mem, target.left, target.top + arm, nullptr);
        LineTo(mem, target.left, target.top);
        LineTo(mem, target.left + arm, target.top);
        // Top-right
        MoveToEx(mem, target.right - arm, target.top, nullptr);
        LineTo(mem, target.right, target.top);
        LineTo(mem, target.right, target.top + arm);
        // Bottom-left
        MoveToEx(mem, target.left, target.bottom - arm, nullptr);
        LineTo(mem, target.left, target.bottom);
        LineTo(mem, target.left + arm, target.bottom);
        // Bottom-right
        MoveToEx(mem, target.right - arm, target.bottom, nullptr);
        LineTo(mem, target.right, target.bottom);
        LineTo(mem, target.right, target.bottom - arm);
        SelectObject(mem, oldPen);
        DeleteObject(cornerPen);
      }

      // Smart corner HUD placement: flip to top-right if cursor or target overlaps top-left zone
      const int cardW = std::min(480, std::max(320, w - 40));
      const int cardH = hit > 0 ? 186 : 74;
      const bool avoidLeft =
          (cursor.x < cardW + 48 && cursor.y < cardH + 48) ||
          (hit > 0 && target.left < cardW + 24 && target.top < cardH + 24);
      const int cardX = avoidLeft ? std::max(20, w - cardW - 20) : 20;
      const int cardY = 20;

      auto cardBrush = CreateSolidBrush(RGB(20, 23, 32));
      auto cardPen = CreatePen(PS_SOLID, 1, hit > 0 ? RGB(242, 194, 0) : RGB(84, 94, 114));
      auto oldBrush = SelectObject(mem, cardBrush);
      auto oldPen = SelectObject(mem, cardPen);
      RoundRect(mem, cardX, cardY, cardX + cardW, cardY + cardH, 12, 12);
      SelectObject(mem, oldPen);
      SelectObject(mem, oldBrush);
      DeleteObject(cardPen);
      DeleteObject(cardBrush);

      auto titleFont = CreateFontW(-16, 0, 0, 0, FW_SEMIBOLD, FALSE, FALSE, FALSE, DEFAULT_CHARSET, OUT_DEFAULT_PRECIS,
                                   CLIP_DEFAULT_PRECIS, CLEARTYPE_QUALITY, DEFAULT_PITCH | FF_SWISS,
                                   L"Microsoft YaHei UI");
      auto bodyFont = CreateFontW(-13, 0, 0, 0, FW_NORMAL, FALSE, FALSE, FALSE, DEFAULT_CHARSET, OUT_DEFAULT_PRECIS,
                                  CLIP_DEFAULT_PRECIS, CLEARTYPE_QUALITY, DEFAULT_PITCH | FF_SWISS,
                                  L"Microsoft YaHei UI");
      SetBkMode(mem, TRANSPARENT);
      auto oldFont = SelectObject(mem, bodyFont);

      // Hint header inside card
      const wchar_t* hintW = L"UI 拾取 · 左键锁定 · 滚轮切换重叠层 · 右键 / Esc 取消";
      SetTextColor(mem, RGB(158, 168, 188));
      RECT hintRc{cardX + 14, cardY + 10, cardX + cardW - 14, cardY + 30};
      DrawTextW(mem, hintW, -1, &hintRc, DT_LEFT | DT_SINGLELINE | DT_END_ELLIPSIS);

      if (hit > 0) {
        // Parse 3-line structured detail (title \n meta \n path)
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

        // Optional live thumbnail box on left of card body
        int textLeft = cardX + 14;
        if (hasClipped) {
          const int thumbBox = 112;
          const int tx = cardX + 14, ty = cardY + 42;
          RECT thumbBg{tx, ty, tx + thumbBox, ty + thumbBox};
          auto tbBrush = CreateSolidBrush(RGB(12, 14, 20));
          FillRect(mem, &thumbBg, tbBrush);
          DeleteObject(tbBrush);
          auto game = self->store.gameWindow.load();
          auto source = GetDC(game);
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
          auto tbFrame = CreateSolidBrush(RGB(68, 76, 94));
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
        const wchar_t* idleW = L"移动鼠标悬停在需要替换的游戏 UI 控件上…";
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
    auto game = store.gameWindow.load();
    if (!game || !PickApi() || pickOverlay) return;
    RECT bounds{};
    GetClientRect(game, &bounds);
    POINT pos{};
    ClientToScreen(game, &pos);
    WNDCLASSW wc{};
    wc.hInstance = GetModuleHandleW(nullptr);
    wc.lpfnWndProc = PickProc;
    wc.lpszClassName = L"EFF.TexturePick.V1";
    wc.hCursor = LoadCursorW(nullptr, MAKEINTRESOURCEW(32515));
    RegisterClassW(&wc);
    pickOverlay = CreateWindowExW(WS_EX_TOOLWINDOW | WS_EX_LAYERED | WS_EX_TOPMOST, wc.lpszClassName, L"", WS_POPUP,
                                  pos.x, pos.y, bounds.right, bounds.bottom, hwnd, nullptr, wc.hInstance, this);
    if (!pickOverlay) return;
    SetLayeredWindowAttributes(pickOverlay, 0, 178, LWA_ALPHA);
    TextureCommand()(8);
    SetTimer(pickOverlay, 1, 50, nullptr);
    ShowWindow(pickOverlay, SW_SHOW);
    SetFocus(pickOverlay);
  }
  void DrawUiTexturesPage() {
    using namespace EiemPanelWidgets;
    auto command = TextureCommand();
    if (!command) {
      showUiTextures = false;
      return;
    }
    const auto state = command(0);

    auto beginCard = [&](const char* id) {
      ImGui::PushStyleColor(ImGuiCol_ChildBg, palette.cardBg);
      ImGui::PushStyleColor(ImGuiCol_Border, palette.borderSubtle);
      ImGui::PushStyleVar(ImGuiStyleVar_ChildRounding, 9.f);
      ImGui::PushStyleVar(ImGuiStyleVar_WindowPadding, {12.f, 10.f});
      return ImGui::BeginChild(id, {0.f, 0.f}, ImGuiChildFlags_Borders | ImGuiChildFlags_AutoResizeY);
    };
    auto endCard = [&]() {
      ImGui::EndChild();
      ImGui::PopStyleVar(2);
      ImGui::PopStyleColor(2);
    };

    // Parse structured V2 snapshot when available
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

    if (auto stateApi = TexturePanelStateV2()) {
      char buf[16384]{};
      stateApi(buf, sizeof(buf));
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
    }

    // 1. Header & Global Controls Card
    if (beginCard("##ui_tex_header")) {
      ImGui::AlignTextToFramePadding();
      ImGui::TextColored(palette.accent, "%s", Localized(u8"全局 UI 贴图", "Global UI Textures"));
      ImGui::SameLine();
      DrawPillBadge(Localized(u8"测试中", "Beta"), palette.warnSoft, palette.warn);
      ImGui::SameLine();
      if (state == -2) {
        DrawPillBadge(Localized(u8"等待主线程…", "Syncing..."), palette.cyanSoft, palette.cyan);
      } else if (state == -1) {
        DrawPillBadge(Localized(u8"加载失败", "Load Failed"), palette.dangerSoft, palette.danger);
      } else if (state >= 0) {
        char hitBuf[64]{};
        snprintf(hitBuf, sizeof(hitBuf), Localized(u8"已替换 %d 处", "%d active"), hasV2 ? sHits : state);
        DrawPillBadge(hitBuf, (hasV2 ? sHits : state) > 0 ? palette.goodSoft : palette.frameBg,
                      (hasV2 ? sHits : state) > 0 ? palette.good : palette.textSecondary);
      }
      if (hasV2 && sRules > 0) {
        ImGui::SameLine();
        char ruleBuf[48]{};
        snprintf(ruleBuf, sizeof(ruleBuf), Localized(u8"%d 条规则", "%d rules"), sRules);
        DrawPillBadge(ruleBuf, palette.frameBg, palette.textSecondary);
      }
      if (hasV2 && sConflicts > 0) {
        ImGui::SameLine();
        char cBuf[48]{};
        snprintf(cBuf, sizeof(cBuf), Localized(u8"冲突 %d", "%d conflicts"), sConflicts);
        DrawPillBadge(cBuf, palette.warnSoft, palette.warn);
      }
      if (hasV2 && sErrors > 0) {
        ImGui::SameLine();
        char eBuf[48]{};
        snprintf(eBuf, sizeof(eBuf), Localized(u8"异常 %d", "%d errors"), sErrors);
        DrawPillBadge(eBuf, palette.dangerSoft, palette.danger);
      }
      if (hasV2 && sVisLimited) {
        ImGui::SameLine();
        DrawPillBadge(Localized(u8"可见性受限", "Visibility limited"), palette.warnSoft, palette.warn);
      }

      ImGui::Spacing();
      ImGui::BeginDisabled(state == -2);
      if (DrawAccentButton(Localized(u8"应用 / 刷新##ui_apply", "Apply / Refresh##ui_apply"), palette, true))
        command(1);
      ImGui::SameLine();
      if (DrawAccentButton(Localized(u8"全部恢复原图##ui_restore_all", "Restore All##ui_restore_all"), palette, false))
        command(2);
      ImGui::EndDisabled();
      if (state == -1) {
        ImGui::Spacing();
        TextColoredWrapped(palette.danger,
                           Localized(u8"加载失败，请检查 plugin/eff_ui_textures.log", "Load failed. See eff_ui_textures.log"));
      } else if (hasV2 && !sFirstErr.empty()) {
        ImGui::Spacing();
        TextColoredWrapped(palette.warn, sFirstErr.c_str());
      }
    }
    endCard();

    ImGui::Spacing();

    // 2. Interactive In-Game Control Picker Card
    if (beginCard("##ui_tex_picker")) {
      ImGui::AlignTextToFramePadding();
      ImGui::TextColored(palette.cyan, "%s", Localized(u8"游戏内控件拾取", "In-Game Control Picker"));
      if (hasV2 && sPicking && sLocked && sCandCount > 0) {
        ImGui::SameLine();
        char cb[48]{};
        snprintf(cb, sizeof(cb), Localized(u8"已锁定 %d / %d", "Locked %d / %d"), sCandIdx + 1, sCandCount);
        DrawPillBadge(cb, palette.accentSoft, palette.accent);
      } else if (pickOverlay) {
        ImGui::SameLine();
        DrawPillBadge(Localized(u8"拾取中…", "Picking..."), palette.cyanSoft, palette.cyan);
      }

      ImGui::Spacing();
      if (DrawAccentButton(Localized(u8"开始拾取控件##ui_pick", "Pick Control##ui_pick"), palette, true)) BeginPick();
      if (hasV2 && sPicking && sLocked) {
        ImGui::SameLine();
        if (DrawAccentButton(Localized(u8"取消拾取##ui_cancel_pick", "Cancel##ui_cancel_pick"), palette, false))
          command(11);
      }
      ImGui::SameLine();
      TextDisabledWrapped(Localized(u8"左键锁定 · 滚轮切换重叠层 · 右键 / Esc 取消",
                                    "Click to lock · Wheel cycles layers · Right-click / Esc cancels"));

      if (hasV2 && !sPickCode.empty()) {
        ImGui::Spacing();
        if (sPickCode == "saved") {
          TextColoredWrapped(palette.good,
                             Localized(u8"已保存到 Studio「最近拾取」，请在桌面端绑定替换图。",
                                       "Saved to Studio > Recent Picks."));
        } else if (sPickCode == "export") {
          TextColoredWrapped(palette.good,
                             Localized(u8"已发送导出请求，请在 Studio「最近拾取」核对原图并导出。",
                                       "Export requested. Confirm source in Studio > Recent Picks."));
        } else if (sPickCode == "lost") {
          TextColoredWrapped(palette.warn,
                             Localized(u8"锁定的控件已变化或消失，请重新拾取。",
                                       "Locked control changed or disappeared. Pick again."));
        } else if (sPickCode == "no_proj") {
          TextColoredWrapped(palette.warn,
                             Localized(u8"当前无法获取屏幕投影接口，拾取暂不可用。",
                                       "Screen projection unavailable."));
        }
      }

      if (hasV2 && sPicking && sLocked && !cands.empty()) {
        ImGui::Spacing();
        ImGui::Separator();
        ImGui::Spacing();
        // Clickable candidate list
        const float listH = std::min(156.f, float(cands.size()) * 42.f + 10.f);
        ImGui::PushStyleColor(ImGuiCol_ChildBg, palette.frameBg);
        if (ImGui::BeginChild("##ui_pick_cands", {0.f, listH}, ImGuiChildFlags_Borders)) {
          auto selectCand = TextureSelectCandV2();
          for (const auto& c : cands) {
            const bool sel = (c.idx == sCandIdx);
            ImGui::PushID(c.idx);
            char rowLbl[512]{};
            snprintf(rowLbl, sizeof(rowLbl), "#%d  %s  (%s %dx%d)%s", c.idx + 1, c.name.c_str(),
                     c.raw ? "RawImage" : "Sprite", c.w, c.h,
                     c.dynamic ? Localized(u8" [动态]", " [Dynamic]") : "");
            if (ImGui::Selectable(rowLbl, sel)) {
              if (selectCand) selectCand(c.idx);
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
          if (DrawAccentButton(Localized(u8"上一个##ui_cand_prev", "Prev##ui_cand_prev"), palette, false))
            command(14);
          ImGui::SameLine();
          if (DrawAccentButton(Localized(u8"下一个##ui_cand_next", "Next##ui_cand_next"), palette, false))
            command(9);
          ImGui::SameLine();
        }
        const bool canSend = activeCand && !activeCand->dynamic;
        ImGui::BeginDisabled(!canSend);
        if (DrawAccentButton(Localized(u8"发送到 Studio##ui_send", "Send to Studio##ui_send"), palette, true))
          command(10);
        ImGui::SameLine();
        if (DrawAccentButton(Localized(u8"导出原图##ui_export_orig", "Export Original##ui_export_orig"), palette, false))
          command(13);
        ImGui::EndDisabled();

        if (activeCand && !activeCand->name.empty()) {
          ImGui::SameLine();
          const bool copied = GetTickCount64() < uiCopiedUntil;
          if (DrawAccentButton(copied ? Localized(u8"已复制##ui_copy", "Copied##ui_copy")
                                      : Localized(u8"复制名称##ui_copy", "Copy Name##ui_copy"),
                               palette, false)) {
            ImGui::SetClipboardText(activeCand->name.c_str());
            uiCopiedUntil = GetTickCount64() + 1500;
          }
        }
      }
    }
    endCard();

    ImGui::Spacing();

    // 3. Active Targets & Playback Deck Card (V2) or Fallback (V1)
    if (hasV2) {
      if (beginCard("##ui_tex_targets")) {
        ImGui::AlignTextToFramePadding();
        ImGui::TextColored(palette.accent, "%s", Localized(u8"当前目标与轮播控制", "Targets & Playback"));
        if (sMasters > 0) {
          ImGui::SameLine();
          char mb[48]{};
          snprintf(mb, sizeof(mb), Localized(u8"%d 个可切换目标", "%d targets"), sMasters);
          DrawPillBadge(mb, palette.frameBg, palette.textSecondary);
        }
        ImGui::Spacing();

        if (masters.empty()) {
          TextDisabledWrapped(Localized(u8"当前未启用任何 UI 贴图包。可在 Endfield Studio「贴图」页创建并发布。",
                                        "No active UI texture packs. Publish one from Endfield Studio > Textures."));
        } else {
          const MasterRow* cur = &masters.front();
          for (const auto& m : masters) {
            if (m.key == sSelectedKey) {
              cur = &m;
              break;
            }
          }
          // Direct Target Selector Combo
          char previewLbl[256]{};
          snprintf(previewLbl, sizeof(previewLbl), "%s · %s  [%d/%d]", cur->pack.c_str(), cur->name.c_str(),
                   cur->cur, cur->total);
          ImGui::SetNextItemWidth(-1.f);
          if (ImGui::BeginCombo("##ui_target_combo", previewLbl)) {
            auto selectTgt = TextureSelectTargetV2();
            for (const auto& m : masters) {
              const bool isSel = (m.key == cur->key);
              char itemLbl[256]{};
              snprintf(itemLbl, sizeof(itemLbl), "%s · %s  [%d/%d]%s", m.pack.c_str(), m.name.c_str(), m.cur,
                       m.total, m.hits > 0 ? Localized(u8"  ● 生效中", "  ● Live") : "");
              if (ImGui::Selectable(itemLbl, isSel) && !isSel) {
                if (selectTgt) selectTgt(m.key.c_str());
                else command(7);
              }
            }
            ImGui::EndCombo();
          }

          ImGui::Spacing();
          // Target status badges
          const char* modeLbl = cur->mode == "interval"
                                    ? Localized(u8"定时轮播", "Interval")
                                    : cur->mode == "manual" ? Localized(u8"手动切换", "Manual")
                                                            : Localized(u8"进页切换", "On Enter");
          DrawPillBadge(modeLbl, palette.cyanSoft, palette.cyan);
          ImGui::SameLine();
          char progBuf[64]{};
          snprintf(progBuf, sizeof(progBuf), Localized(u8"第 %d / %d 张（有效 %d）", "#%d / %d (%d valid)"),
                   cur->cur, cur->total, cur->valid);
          DrawPillBadge(progBuf, palette.frameBg, palette.textPrimary);
          if (cur->loading) {
            ImGui::SameLine();
            DrawPillBadge(Localized(u8"加载中", "Loading"), palette.cyanSoft, palette.cyan);
          }
          if (cur->paused) {
            ImGui::SameLine();
            DrawPillBadge(Localized(u8"已暂停", "Paused"), palette.warnSoft, palette.warn);
          }
          if (cur->restored) {
            ImGui::SameLine();
            DrawPillBadge(Localized(u8"已恢复原图", "Restored"), palette.warnSoft, palette.warn);
          }
          if (cur->hits > 0 && !cur->restored) {
            ImGui::SameLine();
            char hb[48]{};
            snprintf(hb, sizeof(hb), Localized(u8"命中 %d 处", "%d hits"), cur->hits);
            DrawPillBadge(hb, palette.goodSoft, palette.good);
          }

          if (!cur->file.empty()) {
            ImGui::Spacing();
            ImGui::PushStyleColor(ImGuiCol_Text, palette.textMuted);
            ImGui::TextWrapped("%s: %s", Localized(u8"当前文件", "Current"), cur->file.c_str());
            ImGui::PopStyleColor();
          }

          ImGui::Spacing();
          const bool canStep = !cur->restored && cur->total > 1;
          ImGui::BeginDisabled(!canStep);
          if (DrawAccentButton(Localized(u8"上一张##ui_prev", "Previous##ui_prev"), palette, false)) command(3);
          ImGui::SameLine();
          if (DrawAccentButton(Localized(u8"下一张##ui_next", "Next##ui_next"), palette, false)) command(4);
          ImGui::EndDisabled();
          ImGui::SameLine();
          if (DrawNavPill(cur->paused ? Localized(u8"继续轮播##ui_pause", "Resume##ui_pause")
                                      : Localized(u8"暂停轮播##ui_pause", "Pause##ui_pause"),
                          cur->paused, palette)) {
            command(5);
          }
          ImGui::SameLine();
          if (DrawNavPill(cur->restored ? Localized(u8"重新应用此目标##ui_rest_one", "Re-apply##ui_rest_one")
                                        : Localized(u8"恢复此目标原图##ui_rest_one", "Restore Target##ui_rest_one"),
                          cur->restored, palette)) {
            command(6);
          }
        }
      }
      endCard();
    } else {
      // Legacy V1 fallback if an older eff_ui_textures.dll is loaded
      auto summary =
          reinterpret_cast<UiTextQuery>(GetProcAddress(GetModuleHandleW(L"eff_ui_textures.dll"), "EFF_UI_StatusV1"));
      if (summary && beginCard("##ui_tex_v1_fallback")) {
        char text[4096]{};
        summary(text, sizeof(text));
        ImGui::TextWrapped("%s", text);
        if (ImGui::Button(Localized(u8"切换目标", "Select next target"))) command(7);
        ImGui::SameLine();
        if (ImGui::Button(Localized(u8"上一张", "Previous"))) command(3);
        ImGui::SameLine();
        if (ImGui::Button(Localized(u8"下一张", "Next"))) command(4);
        if (ImGui::Button(Localized(u8"暂停 / 继续", "Pause / Resume"))) command(5);
        ImGui::SameLine();
        if (ImGui::Button(Localized(u8"恢复当前目标", "Restore target"))) command(6);
      }
      if (summary) endCard();
    }
  }
