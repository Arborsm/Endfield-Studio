  bool showUiTextures = false;
  using UiCommand = int (*)(int);
  static UiCommand TextureCommand() {
    auto dll = GetModuleHandleW(L"eff_ui_textures.dll");
    return dll ? reinterpret_cast<UiCommand>(GetProcAddress(dll,"EFF_UI_CommandV1")) : nullptr;
  }
  void DrawUiTexturesPage() {
    auto command = TextureCommand();
    if (!command) { showUiTextures = false; return; }
    ImGui::SeparatorText(Localized(u8"全局 UI 贴图","Global UI textures"));
    TextDisabledWrapped(Localized(u8"打开目标界面后应用。图片按精灵名称和尺寸匹配。","Open the target screen first. PNG names and sizes must match the sprites."));
    ImGui::TextDisabled("plugin/ui_textures/*.png");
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
