  bool showUiTextures = false;
  using UiCommand = int (*)(int);
  static UiCommand TextureCommand() {
    auto dll = GetModuleHandleW(L"eff_ui_textures.dll");
    return dll ? reinterpret_cast<UiCommand>(GetProcAddress(dll,"EFF_UI_CommandV1")) : nullptr;
  }
  HWND pickOverlay=nullptr;
  using PickQuery = int (*)(float,float,float*,char*,int);
  static PickQuery PickApi(){
    auto dll=GetModuleHandleW(L"eff_ui_textures.dll");
    return dll?reinterpret_cast<PickQuery>(GetProcAddress(dll,"EFF_UI_PickV1")):nullptr;
  }
  void ClosePick(bool cancel){
    if(pickOverlay){auto window=pickOverlay;pickOverlay=nullptr;DestroyWindow(window);}
    if(cancel){if(auto command=TextureCommand())command(11);}
  }
  static LRESULT CALLBACK PickProc(HWND window,UINT msg,WPARAM wp,LPARAM lp){
    if(msg==WM_NCCREATE){
      SetWindowLongPtrW(window,GWLP_USERDATA,reinterpret_cast<LONG_PTR>(reinterpret_cast<CREATESTRUCTW*>(lp)->lpCreateParams));
    }
    auto self=reinterpret_cast<Window*>(GetWindowLongPtrW(window,GWLP_USERDATA));
    if(!self)return DefWindowProcW(window,msg,wp,lp);
    if(msg==WM_TIMER){
      auto game=self->store.gameWindow.load();
      if(!self->shown||!self->showUiTextures||!IsWindow(game)||IsIconic(game)){
        self->ClosePick(true);return 0;
      }
      RECT bounds{};POINT origin{};
      if(GetClientRect(game,&bounds)&&ClientToScreen(game,&origin))
        SetWindowPos(window,HWND_TOPMOST,origin.x,origin.y,bounds.right,bounds.bottom,SWP_NOACTIVATE);
      InvalidateRect(window,nullptr,FALSE);return 0;
    }
    if(msg==WM_LBUTTONDOWN||msg==WM_RBUTTONDOWN)return 0;
    if(msg==WM_LBUTTONUP||msg==WM_RBUTTONUP||msg==WM_CLOSE){
      if(msg==WM_LBUTTONUP){if(auto command=TextureCommand())command(12);}
      self->ClosePick(msg!=WM_LBUTTONUP);SetForegroundWindow(self->hwnd);return 0;
    }
    if(msg==WM_PAINT){
      PAINTSTRUCT ps{};auto dc=BeginPaint(window,&ps);RECT area{};GetClientRect(window,&area);
      auto w=area.right,h=area.bottom;POINT cursor{};GetCursorPos(&cursor);ScreenToClient(window,&cursor);
      float box[4]{};char detail[1024]{};auto api=PickApi();
      int hit=(api&&w&&h)?api(float(cursor.x)/w,1.f-float(cursor.y)/h,box,detail,sizeof(detail)):-1;
      auto mem=CreateCompatibleDC(dc);auto bmp=CreateCompatibleBitmap(dc,w,h);auto old=SelectObject(mem,bmp);
      FillRect(mem,&area,static_cast<HBRUSH>(GetStockObject(BLACK_BRUSH)));
      if(hit>0){
        RECT target{LONG(box[0]*w),LONG((1.f-box[3])*h),LONG(box[2]*w),LONG((1.f-box[1])*h)};
        RECT clipped{};
        if(IntersectRect(&clipped,&area,&target)){
          auto game=self->store.gameWindow.load();auto source=GetDC(game);
          const int width=clipped.right-clipped.left,height=clipped.bottom-clipped.top;
          const int longest=width>height?width:height;
          if(source){
            SetStretchBltMode(mem,HALFTONE);SetBrushOrgEx(mem,0,0,nullptr);
            StretchBlt(mem,20,50,160*width/longest,160*height/longest,source,
                       clipped.left,clipped.top,width,height,SRCCOPY);
            ReleaseDC(game,source);
          }
        }
        auto brush=CreateSolidBrush(RGB(255,205,38));FrameRect(mem,&target,brush);InflateRect(&target,1,1);FrameRect(mem,&target,brush);DeleteObject(brush);
      }
      wchar_t label[1024]{};MultiByteToWideChar(CP_UTF8,0,detail,-1,label,1024);
      SetTextColor(mem,RGB(255,240,130));SetBkColor(mem,RGB(16,16,16));
      TextOutW(mem,20,20,label,int(wcslen(label)));
      BitBlt(dc,0,0,w,h,mem,0,0,SRCCOPY);SelectObject(mem,old);DeleteObject(bmp);DeleteDC(mem);EndPaint(window,&ps);
      if(hit<0)self->ClosePick(true);
      return 0;
    }
    return DefWindowProcW(window,msg,wp,lp);
  }
  void BeginPick(){
    auto game=store.gameWindow.load();if(!game||!PickApi()||pickOverlay)return;
    RECT bounds{};GetClientRect(game,&bounds);POINT pos{};ClientToScreen(game,&pos);
    WNDCLASSW wc{};wc.hInstance=GetModuleHandleW(nullptr);wc.lpfnWndProc=PickProc;
    wc.lpszClassName=L"EFF.TexturePick.V1";wc.hCursor=LoadCursorW(nullptr,MAKEINTRESOURCEW(32515));RegisterClassW(&wc);
    pickOverlay=CreateWindowExW(WS_EX_TOOLWINDOW|WS_EX_LAYERED|WS_EX_TOPMOST,wc.lpszClassName,L"",WS_POPUP,
      pos.x,pos.y,bounds.right,bounds.bottom,hwnd,nullptr,wc.hInstance,this);
    if(!pickOverlay)return;
    SetLayeredWindowAttributes(pickOverlay,0,105,LWA_ALPHA);
    TextureCommand()(8);SetTimer(pickOverlay,1,60,nullptr);ShowWindow(pickOverlay,SW_SHOW);
  }
  void DrawUiTexturesPage() {
    auto command = TextureCommand();
    if (!command) { showUiTextures = false; return; }
    ImGui::SeparatorText(Localized(u8"全局 UI 贴图","Global UI textures"));
    using Summary = void (*)(char*,int);
    auto summary=reinterpret_cast<Summary>(GetProcAddress(GetModuleHandleW(L"eff_ui_textures.dll"),"EFF_UI_StatusV1"));
    if(summary){
      char text[4096]{};summary(text,sizeof(text));ImGui::TextWrapped("%s",text);
      if(ImGui::Button(Localized(u8"切换目标","Select next target")))command(7);
      ImGui::SameLine();if(ImGui::Button(Localized(u8"上一张","Previous")))command(3);
      ImGui::SameLine();if(ImGui::Button(Localized(u8"下一张","Next")))command(4);
      if(ImGui::Button(Localized(u8"暂停 / 继续","Pause / Resume")))command(5);
      ImGui::SameLine();if(ImGui::Button(Localized(u8"恢复当前目标","Restore target")))command(6);
      ImGui::Separator();
      if(ImGui::Button(Localized(u8"拾取控件","Pick control")))BeginPick();
      ImGui::SameLine();if(ImGui::Button(Localized(u8"下个候选","Next candidate")))command(9);
      auto name=reinterpret_cast<Summary>(GetProcAddress(GetModuleHandleW(L"eff_ui_textures.dll"),"EFF_UI_SelectedV1"));
      char selectedName[1024]{};
      if(name)name(selectedName,sizeof(selectedName));
      ImGui::BeginDisabled(!selectedName[0]);
      if(ImGui::Button(Localized(u8"复制名称","Copy name")))ImGui::SetClipboardText(selectedName);
      ImGui::SameLine();
      if(ImGui::Button(Localized(u8"导出原图（在 Studio 确认）","Export original via Studio")))command(13);
      if(ImGui::Button(Localized(u8"发送到 Studio","Send to Studio")))command(10);
      ImGui::EndDisabled();
      ImGui::SameLine();if(ImGui::Button(Localized(u8"取消拾取","Cancel pick")))command(11);
      TextDisabledWrapped(Localized(u8"左键锁定候选，右键取消。返回面板切换候选并发送。","Click to lock candidates, right-click to cancel. Confirm in the panel."));
    }
    ImGui::Spacing();
    auto state = command(0);
    ImGui::BeginDisabled(state == -2);
    if (ImGui::Button(Localized(u8"应用 / 刷新","Apply / Refresh"))) command(1);
    ImGui::SameLine();
    if (ImGui::Button(Localized(u8"恢复原图","Restore originals"))) command(2);
    ImGui::EndDisabled();
    ImGui::Spacing();
    if (state >= 0) ImGui::Text(Localized(u8"已替换 %d 个控件","Overridden images: %d"),state);
    else if (state == -2) ImGui::TextUnformatted(Localized(u8"等待游戏主线程…","Waiting for game thread..."));
    else if (state == -3) TextDisabledWrapped(Localized(u8"未匹配到图片，请检查界面、文件名和尺寸。","No match. Check screen, name and dimensions."));
    else if (state == -1) TextDisabledWrapped(Localized(u8"加载失败，请查看 eff_ui_textures.log","Load failed. See eff_ui_textures.log"));
  }
