# EFF Mod Switcher (`eff_mod_switcher.dll` v1.2.0)

《明日方舟：终末地》EFF 框架配套的游戏内角色换装与部件切换插件（ApplePie Plugin API）。按下 **`END`** 即可在游戏内呼出悬浮面板，支持 3 列大图卡片预览、同角色与多形态（本体/大招/首领）互斥换皮热重载、卡片内联部件开关与体型滑条，以及默认开启的防冲突键盘热键屏蔽。

> 推荐使用 **[Endfield Studio](https://github.com/Arborsm/Endfield-Studio)** 的「设置 → 生态」（EFF 分区）一键安装/更新，无需手动复制文件。

---

## 核心功能

1. **3 列视觉卡片网格 & 预览放大**：
   - 角色分组优先读取 Studio 导出清单 `.eff-studio-export.json` 的 `character`/`source_package`；大招等复用本体资产名的目标不会被错误并入本体；
- 左侧展示带官方角色头像的角色列表（自动读取 `plugin\eff_mod_switcher_icons\<char>.png`）及各角色已收录 Mod 数量；
   - 右侧以 3 列卡片展示当前角色的所有 Mod，自动读取包内 `preview.jpg` / `preview.png` / `1.png` / `cover.*`（采用内存流解码，**不占用磁盘文件句柄**，不影响目录切换）；
   - 点击卡片右上角「**放大**」弹出大图预览浮层，点击任意位置或按 `ESC` 关闭。
2. **同角色互斥换皮 & 自动热重载**：
   - 每个角色同时最多生效 1 套 Mod（生效目录 `plugin\mods\`，待命库 `plugin\mod_library\`）；
   - 点击任意卡片自动停用同角色旧 Mod、启用目标 Mod，并通过 EFF 导出的 `AP_ReloadConfig` 触发异步热重载（带自动重试与 `eff_log.txt` 结果回读）；
   - **零文件锁停用机制**：停用通过重命名 `mod.ini` → `mod.ini.off` 实现，即使游戏正在读取贴图/网格也能稳定停用，热重载释放句柄后再静默整理回 `plugin\mod_library\`；
   - 支持单角色「**恢复官方原皮**」及顶部栏「**临时关闭全部 / 恢复全部 Mod**」。
3. **生效卡片的外观面板与全部参数**：
   - 带有效布局的 `studio_panel.json` 默认打开「原版面板」。悬停查看名称和状态，左键正向、右键反向循环，双态两键均切换。可直接拖动原位滑条和色板。分页中保留完整参数、复位和独立颜色控制；同图多态只占一个格子，点下方分段直达某一档。全部控件列表仍显示 `[Key*]`、`[ShapeControl*]` 与公开 `[Parameter*]`，`[UI*]` 提供友好标签。
   - **需要 EFF v2.0.19 或更新版本**。公开参数走官方 `EFF_SetModControlValue`，RGB 分三次提交；旧版只读按键入口或拒绝直接设值的循环开关回退到 `EFF_InvokeModBinding`。游戏端由 EFF 写入偏好后异步回读，无需热重载，不使用 `legacy_lua_panels`。
4. **默认开启的全局热键屏蔽（避免多 Mod 按键冲突）**：
   - 顶部栏提供「**`● 热键已屏蔽 · 仅GUI`**」按钮（**默认开启**，持久化在 `eff_mod_switcher_state.ini` 的 `block_hotkeys=1/0`）；
   - 通过安全 Hook `eff.dll` 的 `user32.dll!GetAsyncKeyState` IAT 槽位拦截所有物理键盘触发的 Mod 开关（自动放行 `eff.ini` 中配置的全局热重载 `F10` 与 EFF 面板 `INSERT`）；
   - 仍习惯使用键盘快捷键的玩家可随时点按顶部按钮切换为「**`○ 原生热键已开启`**」，胶囊按钮也会同步显示快捷键提示。
5. **中英双语界面与角色显示名**：
   - 面板标题、按钮、状态、空列表提示、部件开关与角色名均由嵌入式 catalog 提供 `zh-CN` / `en-US` 文案；
   - 语言优先级为 `eff_mod_switcher.ini` 显式设置 > 宿主 `AP_SetLanguage()` > Windows UI 语言 > `zh-CN`。

---

## 包内外观面板 v1

`studio_panel.json` 与 `mod.ini` 同级，UTF-8、最多 512 KiB。顶层为 `version: 1`、`title`、`sourceKind: "efmi_ui_panel"`、可选 `background` 和 `tabs`。页和组用 `id`、`label` 标识，页包含 `groups`，组包含 `items`。每项有 `type`、`id`、`label`，支持：

| 类型 | 数据 |
| --- | --- |
| `choice` | `variable`、`keySection`、`default`、`options`；每个选项有 `value`、`label` 和可选 `icon`、`uv`（左上、右下归一化坐标） |
| `toggle` | `variable`、按键的 `keySection`、`default`、`onValue`、`offValue`、可选 `icon`；无按键的布尔参数省略 `keySection` |
| `slider` | `variable`、`min`、`max`、`default`、`step` |
| `color_rgb` | 同范围的三个浮点变量 `vars`、`defaults`（均按 RGB 顺序）、`min`、`max` |
| `reset` | `variables`，从原始声明恢复这些变量的默认值 |

最多 16 页、64 组、256 项、每项 128 个选项、128 张图片。背景和图标只能是包内 `ui/` 下的相对 PNG/JPEG；不允许绝对路径、`..`、重解析点或网络资源。图片在可见时加载，重载时释放。控件名、默认值或值域与 INI 不符、图片缺失、未知字段或非法 JSON 会回退到普通列表。Studio 3D 查看器使用同一份声明和包内 `state.ini`；在查看器中点「保存 state.ini」写入，另一端重新载入后读取。不要同时从两处改写同一个文件。

可选 `canvas` 由 `width`、`height`、`aspectRatio`、`layers`、`hotspots` 和可选 `widgets` 组成。`rect`、`iconRect`、`hueRect` 和画布 `uv` 一律为左上原点的 `[x,y,宽,高]`，不同于旧版选项 UV 的右下端点。图层按 `zOrder` 排序；热区的 `values` 为 EFF 实际值，可用 `stateIcons` 和 `valueLabels` 按值覆盖，`offValue` 对应暗态。若画布缺图、失效或没有可操作热区，仍保留流式页，不把背景铺到卡片下方。游戏确认 `state.ini` 已写入后更新 `studio_preferences.json` 快照；仅在缺少 INI 时按相同 Mod ID 回读。不要手工复制别的 Mod 的快照。

`canvas.variants` 可为同一服装开关提供不同页面。每项包含 `variable`、`value` 和一份不再嵌套变体的完整 `canvas`。当前值匹配时，绘制和点击均使用对应页面；未匹配时使用基础画布。

## 安装方式

### 方式一：通过 Endfield Studio 一键安装（推荐）

打开 **Endfield Studio** → 顶栏「**设置 → 生态**」（EFF 分区）→ 确认终末地游戏目录 → 点击 **EFF Mod Switcher** 卡片的「**安装 / 更新**」。Studio 会自动复制 `eff_mod_switcher.dll`、角色头像图标并初始化 `plugin\mod_library\` 与默认配置文件。

### 方式二：手动安装

关闭游戏，将以下文件放入 `<终末地游戏目录>\plugin\`：

```text
<Arknights Endfield>\plugin\
├─ eff.dll                      # EFF 运行时框架
├─ eff_mod_switcher.dll         # 本插件本体
├─ eff_mod_switcher.ini         # 配置文件（首次启动自动生成）
├─ eff_mod_switcher_icons\      # 角色头像 PNG（来自仓库 assets/character_icons/）
├─ mods\                        # 当前生效中的 EFF Mod（同角色最多 1 套）
└─ mod_library\                 # 待命库（已停用 Mod，含 mod.ini.off）
```

---

## 配置与状态文件

### `plugin\eff_mod_switcher.ini`

```ini
[gui]
; 游戏内呼出/收起面板热键（默认 END，支持 F1-F24 / HOME / END / PAGEUP / PAGEDOWN）
toggle_key=END
; 面板语言：auto 跟随宿主/系统，也可固定 zh-CN 或 en-US
language=auto
```

### 自动维护的状态与日志

- `plugin\eff_mod_switcher_state.ini`：保存全局临时关闭列表、`block_hotkeys=1/0`、以及每个角色最近一次选中的 Mod；
- `plugin\eff_mod_switcher_log.txt`：运行日志，用于排查文件占用、热重载结果与开关触发记录。

---

## 本地编译与离线测试

需要 Windows + Visual Studio 2022 / 2026（含 C++ 桌面开发工具链），运行：

```powershell
cmd /c plugins\eff-mod-switcher\build.bat
```

脚本会自动通过 `vswhere.exe` 定位 `vcvars64.bat`，编译：

- `bin\eff_mod_switcher.dll` — 游戏内插件 DLL
- `bin\eff_mod_switcher_preview.exe` — 桌面离线预览器（可传游戏 `plugin` 目录直接预览界面，加 `--self-test` 可执行自动化扫描与放大浮层自检，加 `--screenshot <png>` / `--lightbox` 可导出宣传截图，加 `--lang zh-CN|en-US` 可验证指定语言界面）
- `bin\test_core.exe` — 离线回归套件，覆盖互斥、文件锁、偏好回读、按键与参数、面板解析、直接设值、RGB、复位与旧版回退等。

构建版本号由 `studio/version.py` 的 `SWITCHER_VERSION` 统一生成：DLL 会带 Windows 文件版本资源、嵌入式 ASCII 版本标记以及 `EFFModSwitcher_GetVersion()` 导出，Studio 依赖管理据此按语义版本判断是否升级，不再比较文件哈希。

Linux 侧可用 MinGW-w64 生成同一份带版本资源的 DLL 与测试 harness（无需 Visual Studio）：

```bash
plugins/eff-mod-switcher/build_mingw.sh
wine plugins/eff-mod-switcher/bin/test_core.exe
wine plugins/eff-mod-switcher/bin/test_manifest.exe
# 测试目录下放置 mods/<包>/mod.ini、studio_panel.json 和 ui/。
# --panel 默认原版画布；--panel outfit 强制流式服装页；--hover 0 预览首个热区悬停。
wine plugins/eff-mod-switcher/bin/preview.exe "$(winepath -w /tmp/plugin)" --lang zh-CN --screenshot "$(winepath -w /tmp/panel.png)" --panel
```

脚本会调用 `generate_version.py` 生成 `version.rc`，经 `windres -O coff` 编译后链接进 `eff_mod_switcher.dll`，可用 `DependencyResolver.read_switcher_version()` 校验版本。MSVC 构建仍是正式发布参考。

### 源码结构

| 文件 | 职责 |
| :--- | :--- |
| `src/eff_mod_switcher.cpp` | ApplePie 插件入口、`END` 热键监听、UI 线程与 Hook 生命周期 |
| `src/switcher_core.h` | core 类型、helper 与 `Manager` 声明 |
| `src/switcher_manager_*.cpp` | `Manager` 实现，按 scan / ini / files / control / activation 分编译单元 |
| `src/switcher_panel.h/.cpp` | 声明式面板读取、路径和控件约束 |
| `src/switcher_ui.h` | overlay 类型声明、`NoDestructor<T>` 静态安全封装与轻量布局 helper |
| `src/switcher_ui_*.cpp` | overlay 图片/绘制、Render、窗口过程与输入命中 |
| `src/eff_control_api.h` | EFF v2.0.19+ 官方控制 API 客户端（`EFF_InvokeModBinding` / `EFF_SetModControlValue`）与包实例 ID 算法 |
| `src/eff_hotkey_bridge.h` | `GetAsyncKeyState` IAT Hook 与热键屏蔽 |
| `src/i18n/switcher_i18n.h` + `src/i18n/generated/` | 嵌入式中英 catalog、语言解析与运行时优先级；由 `scripts/generate/generate_switcher_i18n.py` 生成并校验 |
| `src/character_table.h` | 终末地角色 token 与中英显示名映射；表数据由 `config/characters.json` 生成 |
| `src/preview_main.cpp` | 离线桌面预览、`--screenshot` 与 `--self-test` 回归入口 |
| `src/test_core.cpp` | 沙箱化核心逻辑单元测试 |

## 扫描排除名单（`exclude=`）

`eff_mod_switcher.ini` 支持多行 `exclude=` 配置（逗号 / 分号 / 竖线分隔，大小写不敏感，支持 `*` 与 `?` 通配符）。命中的顶层文件夹不会出现在面板扫描结果里，也不会被激活、互斥停用、重命名 `mod.ini`、移动或写入 `.eff_managed`。

没有硬编码的第三方目录名；若使用外部工具，请在 ini 中自行配置，例如：

```ini
exclude=SomeExternalTool-Live,.SomeExternalTool-Live*
```
