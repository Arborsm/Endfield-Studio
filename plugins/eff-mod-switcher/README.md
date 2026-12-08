# EFF Mod Switcher (`eff_mod_switcher.dll` v1.1.5)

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
3. **生效卡片内联部件开关与体型滑条（无需打开第二个 EFF 面板）**：
   - 当前生效中的 Mod 卡片行下方直接展开整宽抽屉，列出该 Mod 自身的全部 `[KeySwitchN]` 项及实时状态（`开`/`关` 或多档位 `2/4`，与 `<mod>/state.ini` 实时同步），以及 `[ShapeControlN]` 连续体型滑条（点击/拖动即时生效）；
   - 切换与滑条写入均通过 EFF v2.0.19+ 官方控制 API（`EFF_InvokeModBinding` / `EFF_SetModControlValue`）提交，线程安全、无需热重载。**需要 EFF v2.0.19 或更新版本**。
4. **默认开启的全局热键屏蔽（避免多 Mod 按键冲突）**：
   - 顶部栏提供「**`● 热键已屏蔽 · 仅GUI`**」按钮（**默认开启**，持久化在 `eff_mod_switcher_state.ini` 的 `block_hotkeys=1/0`）；
   - 通过安全 Hook `eff.dll` 的 `user32.dll!GetAsyncKeyState` IAT 槽位拦截所有物理键盘触发的 Mod 开关（自动放行 `eff.ini` 中配置的全局热重载 `F10` 与 EFF 面板 `INSERT`）；
   - 仍习惯使用键盘快捷键的玩家可随时点按顶部按钮切换为「**`○ 原生热键已开启`**」，胶囊按钮也会同步显示快捷键提示。
5. **中英双语界面与角色显示名**：
   - 面板标题、按钮、状态、空列表提示、部件开关与角色名均由嵌入式 catalog 提供 `zh-CN` / `en-US` 文案；
   - 语言优先级为 `eff_mod_switcher.ini` 显式设置 > 宿主 `AP_SetLanguage()` > Windows UI 语言 > `zh-CN`。

---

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
- `bin\test_core.exe` — 离线核心回归测试套件（64 项断言，覆盖互斥冲突、文件锁停用、状态持久化、`[KeySwitchN]`/`[ShapeControlN]` 解析、`state.ini` 同步、预览图检测、默认热键屏蔽、语言优先级与角色显示名）

构建版本号由 `studio/version.py` 的 `SWITCHER_VERSION` 统一生成：DLL 会带 Windows 文件版本资源、嵌入式 ASCII 版本标记以及 `EFFModSwitcher_GetVersion()` 导出，Studio 依赖管理据此按语义版本判断是否升级，不再比较文件哈希。

Linux 侧可用 MinGW-w64 生成同一份带版本资源的 DLL 与测试 harness（无需 Visual Studio）：

```bash
plugins/eff-mod-switcher/build_mingw.sh
```

脚本会调用 `generate_version.py` 生成 `version.rc`，经 `windres -O coff` 编译后链接进 `eff_mod_switcher.dll`，可用 `DependencyResolver.read_switcher_version()` 校验版本。MSVC 构建仍是正式发布参考。

### 源码结构

| 文件 | 职责 |
| :--- | :--- |
| `src/eff_mod_switcher.cpp` | ApplePie 插件入口、`END` 热键监听、UI 线程与 Hook 生命周期 |
| `src/switcher_core.h` | core 类型、helper 与 `Manager` 声明 |
| `src/switcher_manager_*.cpp` | `Manager` 实现，按 scan / ini / files / control / activation 分编译单元 |
| `src/switcher_ui.h` | overlay 类型声明、`NoDestructor<T>` 静态安全封装与轻量布局 helper |
| `src/switcher_ui_*.cpp` | overlay 图片/绘制、Render、窗口过程与输入命中 |
| `src/eff_control_api.h` | EFF v2.0.19+ 官方控制 API 客户端（`EFF_InvokeModBinding` / `EFF_SetModControlValue`）与包实例 ID 算法 |
| `src/eff_hotkey_bridge.h` | `GetAsyncKeyState` IAT Hook 与热键屏蔽 |
| `src/i18n/switcher_i18n.h` + `src/i18n/generated/` | 嵌入式中英 catalog、语言解析与运行时优先级；由 `scripts/generate_switcher_i18n.py` 生成并校验 |
| `src/character_table.h` | 终末地角色 token 与中英显示名映射；表数据由 `config/characters.json` 生成 |
| `src/preview_main.cpp` | 离线桌面预览、`--screenshot` 与 `--self-test` 回归入口 |
| `src/test_core.cpp` | 沙箱化核心逻辑单元测试 |
