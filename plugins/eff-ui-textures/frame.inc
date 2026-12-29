  if (!RuntimeControls::nativeSceneLoading && !RuntimeStage::IsInLoadingOrTransition() && UnityApi::OnMainThreadFast()) {
    using UiFrame = void (*)();
    static UiFrame uiFrame = nullptr;
    static ULONGLONG uiRetry = 0;
    if (!uiFrame && GetTickCount64() >= uiRetry) {
      uiRetry = GetTickCount64() + 1000;
      if (auto uiModule = GetModuleHandleW(L"eff_ui_textures.dll")) {
        auto fn = GetProcAddress(uiModule,"EFF_UI_FrameV1");
        HMODULE retained = nullptr;
        if (fn && GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS,reinterpret_cast<LPCWSTR>(fn),&retained))
          uiFrame = reinterpret_cast<UiFrame>(fn);
      }
    }
    if (uiFrame) uiFrame();
  } else if(RuntimeControls::nativeSceneLoading || RuntimeStage::IsInLoadingOrTransition()) {
    if(auto module=GetModuleHandleW(L"eff_ui_textures.dll")){
      using Cancel=void (*)();
      auto cancel=reinterpret_cast<Cancel>(GetProcAddress(module,"EFF_UI_SceneChangeV1"));
      if(cancel)cancel();
    }
  }
