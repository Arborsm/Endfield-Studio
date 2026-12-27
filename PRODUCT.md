# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Endfield Studio 的主要用户是《明日方舟：终末地》Mod 作者与玩家。桌面工作台与 Windows 自定义安装器面向各层次用户：无需手动整理运行文件、注册表项、数据迁移或底层依赖目录，即可完成安装、覆盖升级、卸载、模组管理、双引擎转换、显存与 LOD 优化及离线 3D 预览。

## Product Purpose

Endfield Studio 是 EFMI/XXMI、EFF 与 BEM 三个生态的统一桌面工作台。安装器负责把 Studio 便携发布布局变成可维护的安装版，并在首次启动前同步完成外观主题、数据目录与常用偏好预配置。

## Positioning

安装器不是普通压缩包解压器：它内置事务式载荷校验、升级备份/回滚、Windows 卸载注册、自定义数据目录指针与旧版数据无损合并迁移，并复用已安装 CLI 的真实依赖探测与安装链路。

## Operating Context

- 主程序（`apps/studio-desktop`）与自定义安装器（`apps/studio-installer`）均为 Tauri 2 + React 19；后端为冻结的 Python JSON-RPC sidecar 与转换 CLI。
- 默认用户数据位于 `%APPDATA%/Endfield-Studio/data`，可通过 `%APPDATA%/Endfield-Studio/data-root.json` 重定向至任意自定义目录，程序安装目录始终只放程序文件。
- 源码工作区将运行数据保存在 `data/`，发行产物保存在 `artifacts/release/`。安装版的数据根与源码工作区互相独立。
- 依赖下载可能很大，安装器直接复用 `efmi2eff-cli --deps-action` 的现有探测与安装逻辑。
- Windows 是自定义安装器的首要目标；Linux 使用原生桌面便携包/启动脚本与 Wine 工具链桥接。

## Capabilities and Constraints

- 安装器版本号以 `studio/version.py` 的 `APP_VERSION` 为唯一真源，编译期自动同步至 Rust、Vite、Tauri 与打包脚本。
- 用户可选择程序安装目录（实际安装到所选目录下的 `Endfield-Studio` 子目录）与用户数据目录；支持非破坏性自动迁移旧版（`Endfield-EFF-Studio`）或既有数据。
- 更换数据目录并选择迁移时，保留原模组回收站及其恢复信息。
- 覆盖安装必须保留用户数据，并在失败时回滚程序文件。安装器与主程序共用 `work/config/gui-settings.json`；旧版偏好自动迁入，已有目标设置优先。
- 卸载默认保留用户数据，只有用户明确勾选才删除 `%APPDATA%/Endfield-Studio`。
- 安装前支持实时预览并预配置：语言、明暗模式、8 套主程序配色预设、边角风格、界面密度、内置背景、顶部三色条、自动下载开关、模组库默认视图、转换贴图上限与扩展生态（EFMI / BEM）。
- 模块依赖选择发生在主程序安装完成之后，只控制本次安装哪些缺失依赖，不裁剪主程序功能；安装前必须复用已安装 CLI 的 `probe` 探测并跳过已就绪依赖。

## Brand Commitments

桌面端与安装器共享同一套 Endfield Studio 原生设计系统（`--studio-*` 语义 token）：默认柔和圆角与低噪高可读层次、切角品牌标 `.studio-brand-mark`、分段控件 `.studio-seg-group`、8 套官方配色预设（`obsidian` 默认金、`tactical` 工业黄、`alpine` 青灰、`astral` 玫红、`cobalt` 钴蓝、`wasteland` 琥珀、`emerald` 翠绿、`mono` 黑白），其中切换至 `tactical` 时自动联动切角与顶部三色条；不得使用游戏官方素材。

## Evidence on Hand

- 便携发布组装：`packaging/build_tauri_release.ps1`、`packaging/build_tauri_release.sh`。
- 桌面端设计系统与主题引擎：`apps/studio-desktop/src/theme.ts`、`apps/studio-desktop/src/styles/studio.css`。
- 自定义安装器：`apps/studio-installer/`（含 `scripts/build-installer.cjs`）。
- 依赖安装 CLI：`studio/deps/cli.py`、`studio/deps/resolver.py`。

## Product Principles

1. 安装与优化过程必须可解释：每一步明确说明做了什么、变更前支持备份与回滚。
2. 程序文件和用户数据严格分离，升级绝不重写或丢失用户数据。
3. 模块依赖可以稍后补装，但用户选择后必须执行真实探测与安装路径，不做假成功。
4. 失败必须回滚或给出可恢复入口，不留半安装或半优化状态。
5. 视觉表达服从操作效率：简洁、原生、零多余装饰文字，桌面端与安装器风格高度统一。
