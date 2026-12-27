# Endfield Studio 自定义安装器

[文档导航](README.md) · [用户向导](#用户向导流程5-步) · [构建与验证](#构建与验证) · [卸载协议](#卸载协议)

`apps/studio-installer` 是基于 Tauri 2 + React 19 的 Windows 独立自定义安装器（无边框 `860 × 600` 固定窗体）。视觉与主题系统与主程序 `apps/studio-desktop` 保持一致，内置完整 Studio 载荷，自主执行载荷校验、事务式安装/覆盖升级、首次运行预配置、按生态依赖探测安装与卸载。

## 版本自动同步与窗口能力

- **唯一版本真源**：`studio/version.py` 的 `APP_VERSION`。
  - Rust `apps/studio-installer/src-tauri/build.rs` 编译期读取 `studio/version.py` 注入 `STUDIO_APP_VERSION`（并声明 `cargo:rerun-if-changed`）；`get_launch_context` 优先返回内嵌载荷清单 `payload-manifest.json` 中的 `version`（兜底 `STUDIO_APP_VERSION`）。
  - Vite `apps/studio-installer/vite.config.ts` 编译期同步注入 `__APP_VERSION__`，前端标题栏实时展示 `v{version}`，不存在硬编码版本号。
  - 打包脚本 `apps/studio-installer/scripts/build-installer.cjs` 在构建前自动同步 `package.json`、`src-tauri/tauri.conf.json` 与 `src-tauri/Cargo.toml` 的版本号。
- **窗口拖动与控制**：`src-tauri/capabilities/default.json` 显式授予 `core:window:allow-start-dragging`、`core:window:allow-minimize`、`core:window:allow-close` 与 `dialog:default`，标题栏空白与品牌区域支持平滑拖动。

## 用户向导流程（5 步）

1. **外观（`LanguagePage`）**：
   - 支持实时预览并同步主程序全部外观配置：界面语言（简体中文 / English）、明暗模式（跟随系统 / 深色 / 浅色）、8 套四色条配色预设（`obsidian` 默认金、`tactical` 工业黄、`alpine` 青灰、`astral` 玫红、`cobalt` 钴蓝、`wasteland` 琥珀、`emerald` 翠绿、`mono` 黑白）、3 档边角风格（柔和 / 利落 / 切角）、2 档界面密度（舒适 / 紧凑）、4 套内置背景（无 / 青蓝 / 暖金 / 紫粉）与顶部三色条开关。
   - 切换至「工业黄（`tactical`）」时自动联动切角与顶部三色条，切回其他预设自动恢复柔和圆角，与主程序「设置 → 外观」完全一致。
2. **预配置（`OptionsPage`）**：
   - **程序安装目录**：可选择任意可写目录，实际安装到所选目录下的 `Endfield-Studio` 子目录，并实时检查目标卷可用空间；检测到既有安装时显示覆盖升级提示。
   - **用户数据目录与迁移**：默认 `%APPDATA%/Endfield-Studio/data`，支持自选目录（持久化至 `%APPDATA%/Endfield-Studio/data-root.json`）及一键恢复默认；勾选「自动迁移旧版数据」后，自动探测旧版 `%APPDATA%/Endfield-EFF-Studio/data` 或原数据目录并执行非破坏性合并复制（不覆盖目标已有文件）。
   - **快捷方式与 Studio 首次运行预配置**：桌面快捷方式、开始菜单、开机自启，以及「缺少工具时自动下载（`allow_download`）」、「模组库默认视图（网格 / 列表 `library_view_mode`）」、「转换贴图上限（原图 / 4K / 2K `max_texture_size`）」和「扩展生态（EFMI / BEM → `enabled_ecosystems`，EFF 核心常驻）」。
   - 所有预配置项仅合并写入 `<data_root>/work/config/gui-settings.json` 的对应字段，覆盖升级时自动回显既有用户设置且绝不清空其他配置。
3. **安装主程序（`ProgressPage`）**：
   - 先校验并解包内嵌载荷，再用事务式文件备份/回滚替换旧程序文件，随后写入卸载注册表项、快捷方式、`data-root.json` 与首启 `gui-settings.json` 偏好。此阶段只安装主程序，不下载外部工具链。
4. **依赖模块（`ModulesPage`）**：
   - EFF（核心默认开启）、EFMI/XXMI（实验可选）、BEM（实验可选）可按需组合；进入页面时自动调用已安装的 `efmi2eff-cli.exe --deps-action probe --yes` 探测游戏目录与全部依赖状态，已就绪组件直接标记跳过，仅安装缺失项。
   - 未选或跳过的模块之后仍可在 Studio「设置 → 生态」随时补装。
5. **完成（`FinishPage`）**：
   - 展示程序目录、数据目录与依赖执行摘要（已安装 / 已跳过 / 告警项）；依赖失败不回滚已安装的主程序。勾选「完成时立即启动 Endfield Studio」即可直接进入主程序。

## 模块与依赖映射

| 模块 | 自动执行 | 依赖游戏目录 | 交互 |
| --- | --- | --- | --- |
| EFF（核心） | Blender 5.2 portable、EFF_Blender、AnimeStudio、EFF shared native tools | EFF Runtime、EFF Mod Switcher、终末地资产索引 | 无 |
| EFMI / XXMI（实验可选） | XXMI Launcher | 无 | 无 |
| BEM（实验可选） | BEM-Tools | 无 | Better Endfield Next 官方安装器 |

手动填入且通过 `Endfield.exe` + `Endfield_Data` 校验的游戏目录会同步写入 `work/config/gui-settings.json` 的 `game_dir`；未提供游戏目录时，EFF Runtime / Switcher / 资产索引会明确跳过并提示后续补装。

## 数据保留与升级语义

迁移数据根时，模组回收站随工作目录保留；旧版 `trash/library/` 的条目迁入 `work/archive/trash/library/`，不覆盖目标中已有文件。

安装器优先读取 `work/config/gui-settings.json`。仅在新文件不存在时沿用旧的 `work/gui-settings.json`，首次保存时保留原有字段。其余工作数据由 Studio 启动时按[工作目录布局](conversion/setup.md#工作目录布局)迁移。

- 程序文件与用户数据严格分离：程序位于自选安装目录，用户数据位于 `%APPDATA%/Endfield-Studio/data` 或 `data-root.json` 指向的自定义目录。
- 覆盖升级只替换程序文件，绝不重写或清空用户数据。
- 替换文件前建立升级事务备份；失败时自动恢复旧文件并清理新写入文件。
- 安装成功后写入 `installed-payload-manifest.json`，下一次升级自动清理上一版本遗留的过期文件。
- 卸载默认保留用户数据；仅当用户明确勾选「同时删除用户数据」时才删除 `%APPDATA%/Endfield-Studio`，游戏目录与外部自定义依赖目录一律不碰。

## 构建与验证

在仓库根目录执行：

```powershell
pnpm --dir apps/studio-installer install
pnpm --dir apps/studio-installer run installer:build
```

构建脚本会：

1. 从 `studio/version.py` 读取 `APP_VERSION`，自动同步 `package.json`、`tauri.conf.json`、`Cargo.toml`。
2. 调用 `packaging/build_tauri_release.ps1` 生成与便携版一致的 Studio 载荷。
3. 将载荷复制到 `apps/studio-installer/src-tauri/payload` 并生成带逐文件 SHA-256 的 `payload-manifest.json`。
4. 通过 `pnpm exec tauri build --no-bundle` 编译单文件安装器。
5. 输出 `artifacts/release/Endfield-Studio-Installer-v<version>-win64.exe`。

如果便携载荷目录 `artifacts/release/Endfield-Studio-v<version>-win64-tauri` 已经存在，可跳过主程序编译：

```powershell
pnpm --dir apps/studio-installer run installer:build:only
```

### 前端与 Rust 校验

```powershell
pnpm --dir apps/studio-installer run typecheck
pnpm --dir apps/studio-installer test
pnpm --dir apps/studio-installer run build
cargo check --manifest-path apps/studio-installer/src-tauri/Cargo.toml
cargo test --manifest-path apps/studio-installer/src-tauri/Cargo.toml
cargo fmt --manifest-path apps/studio-installer/src-tauri/Cargo.toml --check
cargo clippy --manifest-path apps/studio-installer/src-tauri/Cargo.toml -- -D warnings
```

## 卸载协议

安装时当前安装器会复制为安装目录下的 `uninstall.exe`，Windows 卸载注册表项以 `--uninstall <installPath>` 启动它，保证卸载逻辑与当前安装载荷同版本。Windows 下运行中的 `uninstall.exe` 无法直接删除自身，卸载完成后由临时批处理脚本延时清理自身。
