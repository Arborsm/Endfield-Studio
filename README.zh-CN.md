# Endfield Studio

**简体中文** | [English](README.md)

[![Release](https://img.shields.io/github/v/release/Arborsm/Endfield-Studio?label=Release)](https://github.com/Arborsm/Endfield-Studio/releases/latest)
[![CI Check](https://img.shields.io/github/actions/workflow/status/Arborsm/Endfield-Studio/check.yml?label=CI)](https://github.com/Arborsm/Endfield-Studio/actions/workflows/check.yml)
[![Nightly](https://img.shields.io/github/actions/workflow/status/Arborsm/Endfield-Studio/nightly.yml?label=Nightly)](https://github.com/Arborsm/Endfield-Studio/releases/tag/nightly)
[![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL--3.0-blue.svg)](LICENSE)
[![Platform](https://img.shields.io/badge/Platform-Windows%20x64%20%7C%20Linux%20x64%20%2B%20Wine-informational)](docs/linux.md)

面向《明日方舟：终末地》的三生态模组桌面工作台，一站打通 **EFF**、**EFMI（XXMI）** 与 **BEM（Better Endfield Next）** —— 统一管理加载器与模组库、双引擎一键转换、显存诊断与自动 LOD 优化、离线 3D 预览、内置浏览 GameBanana 与游戏内即时换装。

<img src="docs/screenshots/zh/01-home.png" width="860" alt="Endfield Studio 总览">

## 快速开始

1. 前往 **[GitHub Releases](https://github.com/Arborsm/Endfield-Studio/releases/latest)** 下载最新的 Windows **自定义安装器** `Endfield-Studio-Installer-v*-win64.exe`；支持自选程序与用户数据目录、旧版数据无损自动迁移、覆盖升级保留数据、8 套主程序主题实时预览与首次启动预配置，并可在安装向导中按生态预装缺失依赖。也可以继续下载便携版 `.zip`。
2. 双击启动 **`Endfield-Studio.exe`**。
3. 打开顶栏「**设置 → 生态**」，按需一键安装或更新对应生态加载器（`EFF` / `EFMI` / `BEM`）、转换工具链与游戏内切换器。安装器架构与预配置行为详见 **[docs/installer.md](docs/installer.md)**。

> **Linux（`x86_64` + Wine）**：Tauri 桌面端与 JSON-RPC 后端原生运行，Windows 侧转换工具通过 Wine 自动桥接。详见 **[docs/linux.md](docs/linux.md)**。

---

## 核心功能

### 三生态统一模组库、显存诊断与批量优化（`EFF` · `EFMI` · `BEM`）

- 顶栏五分栏工作台统一管理三套生态加载器与模组目录，支持共存冲突检测、干员筛选、**同角色互斥**模式与一键保存/切换 **启用方案（Profiles）**。
- **显存优化工作台**：按目标分辨率（`1080P` / `2K` / `4K`）与显存上限实时评估场景显存占用，逐包扫描高分贴图、缺失 Mipmap、未压缩贴图、渲染器数量与 LOD 状态；支持一键批量执行 **UV 图集重排**（原图无损 / 上限 4K / 直接缩放）、BC7/BC5 压缩、补全 Mipmap 以及 **自动生成 LOD1–3**（默认「质量」档），支持优化前备份与一键还原。
- **批量生成封面**：模组库一键「生成封面 (N)」，调用 3D 查看器自动对无封面模组执行 4:3 全身取景并写入 `preview.jpg`。
- 内置各生态实用工具：EFF 免重转改开关热键、BEM 1.0/1.1/1.5 预设直编、EFMI 一键送去转换。

<img src="docs/screenshots/zh/02-vram-optimizer.png" width="860" alt="显存诊断与批量 LOD 优化工作台">

### 双引擎模组转换与三栏队列工作台

- **EFMI → EFF**：拖入文件夹或 `.zip` / `.7z` / `.rar`（支持嵌套压缩包）即可自动识别 **46 个角色/特殊与首领形态条目** 及全部 **87 把图鉴武器**，完整保留换装开关、配色变体、半透材质、动态 UV 裁切、体型滑条，并支持导出时可选生成 Format 3 **自动 LOD1–3**（`meshoptimizer v1.3`）。
- **EFMI → BEM（免 Blender 秒转）**：纯 Python 数秒输出 BEM 1.0 / 1.1 / 1.3 模组包，保留组合选项与体型滑条。
- **三栏批量队列工作台**：支持多目录扫描、EFF/BEM 统一引擎切换、干员头像选择器、8 阶段进度条与常驻实时流式日志终端。

<img src="docs/screenshots/zh/03-batch-queue.png" width="860" alt="三栏批量转换队列工作台">

### 离线 3D 查看器与 LOD 工作室

- 直接预览 EFF、EFMI、BEM 模组以及官方干员、武器、NPC 与基建设施，还原游戏卡通渲染。
- 直接读取本地游戏文件，全离线播放 ACL 骨骼动画、Unity Humanoid 战斗/移动动作、94 组骨骼面部表情、伴生宠物（如艾尔黛拉粉羊）与多语种动作音效；缺少本地资产时自动回退在线源。
- **LOD 工作室**：支持切换查看模组磁盘内真实的 **LOD0–3** 网格与逐级面数对比，同时提供客户端 WASM 实时模拟减面预览（含线框叠加、视距模拟与脸/发/边界保护）、UV 图集重排与显存健康体检。
- 支持实时切开关/拉滑条、一键「**对比原版**」，或将当前镜头直接存为模组 `4:3` 封面图。

<table>
<tr>
<td><img src="docs/screenshots/zh/11-viewer.png" width="480" alt="3D 摄影棚查看器"></td>
<td><img src="docs/screenshots/zh/04-viewer-lod.png" width="480" alt="3D 查看器 LOD 工作室"></td>
</tr>
<tr>
<td align="center"><sub>离线 3D 查看器与伴生实体</sub></td>
<td align="center"><sub>LOD 工作室与实时减面预览</sub></td>
</tr>
</table>

### 内置 GameBanana、标题栏任务中心与外观工作室

- 按分类、排序或干员（自动匹配本地高分辨率干员头像）无限流式浏览终末地模组，支持高清图集、更新日志与嵌套评论。
- 下载时选定目标生态（**EFF** / **EFMI** / **BEM**），后台自动解压导入或送入转换；改主意可免重下一键改部署。
- **标题栏统一任务与下载中心**：将 GameBanana 下载、批量转换、LOD/贴图优化、拖放导入与依赖任务收拢至右上角单一浮层，实时展示进度、速率、历史记录并支持取消与一键清理。
- **外观与壁纸工作室**：在「设置 → 外观」中提供 8 套配色预设、浅色/深色/跟随系统、自定义强调色、三档边角（柔和 / 利落 / 切角）、内置渐变与本地自定义壁纸，以及「设置 → 存储」中的自定义数据目录与缓存一键清理。

<table>
<tr>
<td><img src="docs/screenshots/zh/07-gamebanana.png" width="480" alt="GameBanana 模组站"></td>
<td><img src="docs/screenshots/zh/08-gb-detail.png" width="480" alt="GameBanana 模组详情"></td>
</tr>
<tr>
<td align="center"><sub>模组站目录</sub></td>
<td align="center"><sub>模组详情与目标生态选择</sub></td>
</tr>
</table>

### 游戏内换装面板（`END`）

- 游戏内按 **`END`**（`eff_mod_switcher.dll` v1.1.5）呼出悬浮面板，支持同角色与多形态（本体/大招/首领）互斥即时热重载换装及点击封面全屏放大。
- 生效卡片内直接切换部件开关与体型滑条（基于 EFF v2.0.19+ 官方控制 API），默认屏蔽零散 Mod 物理热键防误触。
- 完整配置说明见 **[plugins/eff-mod-switcher/README.md](plugins/eff-mod-switcher/README.md)**。

<table>
<tr>
<td><img src="docs/screenshots/12-switcher-overlay.png" width="590" alt="游戏内换装悬浮面板"></td>
<td><img src="docs/screenshots/13-switcher-lightbox.png" width="370" alt="游戏内全屏封面预览"></td>
</tr>
<tr>
<td align="center"><sub>游戏内 <code>END</code> 悬浮面板</sub></td>
<td align="center"><sub>全屏封面预览</sub></td>
</tr>
</table>

<details>
<summary>更多界面截图（自定义安装器、外观工作室、生态与依赖、楼中楼评论区）</summary>

<br>

<table>
<tr>
<td><img src="docs/screenshots/zh/14-installer.png" width="480" alt="Windows 自定义安装器"></td>
<td><img src="docs/screenshots/zh/06-appearance.png" width="480" alt="外观与壁纸工作室"></td>
</tr>
<tr>
<td align="center"><sub>Windows 自定义安装器（实时主题与首次预配置）</sub></td>
<td align="center"><sub>外观与壁纸工作室</sub></td>
</tr>
<tr>
<td><img src="docs/screenshots/zh/05-dependencies.png" width="480" alt="生态与依赖管理"></td>
<td><img src="docs/screenshots/zh/09-gb-comments.png" width="480" alt="GameBanana 评论区"></td>
</tr>
<tr>
<td align="center"><sub>生态加载器、依赖管理与存储</sub></td>
<td align="center"><sub>GameBanana 楼中楼评论区</sub></td>
</tr>
</table>

</details>

---

## 命令行（CLI）

```powershell
# EFMI/XXMI 角色或武器 Mod 转 EFF（附带自动质量 LOD 与 Blender 离线审计）
python -m studio.cli.convert --mod <mod目录> --install "<游戏目录>\plugin\mod_library" --auto-lod --audit --yes --non-interactive

# 纯 Python 秒转 BEM（免 Blender）
python -m studio.cli.convert_bem --mod <mod目录> --deploy --auto-enable
```

完整参数请运行 `python -m studio.cli.convert --help` 或 `python -m studio.cli.convert_bem --help` 查看。

## 源码运行与构建

```powershell
git clone --recurse-submodules https://github.com/Arborsm/Endfield-Studio.git
cd Endfield-Studio
pip install -r requirements.txt
pnpm --dir apps/studio-desktop install
pnpm --dir apps/studio-desktop tauri dev
```

<details>
<summary>仓库结构与打包命令</summary>

- `studio/` — Python 后端、三生态适配（`eff` / `efmi` / `bem`）、双转换管线、Auto-LOD 与 UV 贴图优化、离线 3D 查看器解码、CLI 与 JSON-RPC sidecar（后端注册 108 个方法，其中 96 个在 `RpcMethodMap` 里有类型）。
- `apps/studio-desktop/` — Tauri 2 + React 19 + Three.js 桌面端。
- `apps/studio-installer/` — Tauri 2 + React 19 Windows 自定义安装器（事务式升级、实时主题预览、首次运行预配置、按模块依赖安装）。
- `plugins/eff-mod-switcher/` — C++17 游戏内换装面板插件（`eff_mod_switcher.dll`）。
- `plugins/eff-meshopt/` — `zeux/meshoptimizer v1.3` 原生动态库封装（`eff_meshopt.dll`）。
- `locales/` & `packaging/` — 中英双语词表、PyInstaller 冻结规格与 Windows/Linux 构建脚本。

```powershell
# 编译 C++ 游戏内切换器并运行核心测试
cmd /c plugins\eff-mod-switcher\build.bat

# 打包 Windows 便携发行版目录（加 -Zip 同时生成压缩包）
powershell -ExecutionPolicy Bypass -File packaging/build_tauri_release.ps1 -Zip

# 构建 Windows 单文件自定义安装器（版本号自动从 studio/version.py 同步）
pnpm --dir apps/studio-installer install
pnpm --dir apps/studio-installer run installer:build
```

</details>

## 技术文档

- **架构与安装器**：[多生态架构说明](docs/ecosystem-architecture.md) · [Windows 自定义安装器](docs/installer.md) · [三模组生态调查报告](docs/endfield-studio-ecosystem-survey.md)
- **转换管线**：[EFMI → EFF 转换流程](docs/conversion-pipeline.md) · [EFMI 输入格式说明](docs/efmi-input-format.md) · [BEM 纯 Python 管线](docs/bem-pipeline.md)
- **查看器与平台**：[3D 查看器说明](docs/ardelia-viewer.md) · [Linux 与 Wine 指南](docs/linux.md) · [样例验证状态](docs/sample-status.md)
- **其他**：[游戏内换装插件说明](plugins/eff-mod-switcher/README.md) · [更新日志（CHANGELOG）](CHANGELOG.md)

## 许可与致谢

本项目基于 **[GNU AGPL-3.0](LICENSE)** 开源，基于 [EFF](https://github.com/ssice-a/EFF)、[EFF-blender](https://github.com/ssice-a/EFF-blender)、[AnimeStudio](https://github.com/ssice-a/AnimeStudio)、[meshoptimizer](https://github.com/zeux/meshoptimizer)、[Better Endfield](https://github.com/Dr-hydra/Better-Endfield)、[XXMI Launcher](https://github.com/SpectrumQT/XXMI-Launcher)、[EFMI-Package](https://github.com/SpectrumQT/EFMI-Package) 与 [XXMITools](https://github.com/leotorrez/XXMITools) 构建。《明日方舟：终末地》游戏资产版权归鹰角网络（Hypergryph / GRYPHLINK）所有，本仓库不包含任何游戏资产。
