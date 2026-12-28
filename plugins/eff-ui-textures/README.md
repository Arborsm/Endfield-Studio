# EFF UI 贴图

在 EFF 面板右上角「性能」左侧打开「UI 贴图」，点「返回」回到角色页。先在游戏显示目标界面，再点「应用 / 刷新」，或用「恢复原图」撤销。对所有已加载的 Unity UI Image 生效，包括隐藏实例，无需选择角色。切换到新页面后需要重新应用。没有贴图快捷键。

将 PNG 放在 `plugin/ui_textures/`，文件名为运行时 Sprite 名称（区分大小写，扩展名 `.png`），尺寸按 Sprite.rect，不一定等于原始 Texture2D。单张不超过 32 MiB、每边不超过 8192，像素总数不超过 16777216。查看 `plugin/eff_ui_textures.log` 获取命中名称、预期尺寸和绑定错误。

同名同尺寸一起替换。仅用于普通平面图，不保留九宫格边框、自定义轴心或原网格，不覆盖 RawImage、已有其他覆盖图的控件或 3D 材质。每 250 ms 检查已覆盖控件，原图改变时撤销。

## 构建和部署

原版 EFF 2.0.43 不提供外部面板注册 API，需要配套宿主。仓库根目录执行：

```powershell
./plugins/eff-ui-textures/build.ps1
./plugins/eff-ui-textures/build-host.ps1 -EffSource <EFF-2.0.43源码目录>
```

第一条编译 `eff_ui_textures.dll`，第二条复制 EFF 源码到 `data/work/scratch/eff-ui-build/`，仅在副本加入 `panel.inc` 和 `frame.inc` 并构建 `eff.dll`。退出游戏，备份原 DLL，再将两份 DLL 放入游戏 `plugin/`。面板通过 `EFF_UI_CommandV1` 排队，主线程通过 `EFF_UI_FrameV1` 调用独立插件。关闭游戏后移出独立插件并恢复原 DLL 即可卸载。更新原版 EFF 会移除面板桥接。
