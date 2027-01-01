# Endfield Studio

**English** | [简体中文](README.zh-CN.md)

[![Release](https://img.shields.io/github/v/release/Arborsm/Endfield-Studio?label=Release)](https://github.com/Arborsm/Endfield-Studio/releases/latest)
[![CI Check](https://img.shields.io/github/actions/workflow/status/Arborsm/Endfield-Studio/check.yml?label=CI)](https://github.com/Arborsm/Endfield-Studio/actions/workflows/check.yml)
[![Nightly](https://img.shields.io/github/actions/workflow/status/Arborsm/Endfield-Studio/nightly.yml?label=Nightly)](https://github.com/Arborsm/Endfield-Studio/releases/tag/nightly)
[![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL--3.0-blue.svg)](LICENSE)
[![Platform](https://img.shields.io/badge/Platform-Windows%20x64%20%7C%20Linux%20x64%20%2B%20Wine-informational)](docs/linux.md)

Desktop mod workbench for *Arknights: Endfield* covering **EFF**, **EFMI (XXMI)**, and **BEM (Better Endfield Next)** — manage loaders, convert mods, optimize VRAM & LODs, preview in 3D offline, browse GameBanana, and switch skins in-game.

<img src="docs/screenshots/01-home.png" width="860" alt="Endfield Studio overview">

## Quick Start

1. Download the latest Windows custom installer `Endfield-Studio-Installer-v*-win64.exe` from **[GitHub Releases](https://github.com/Arborsm/Endfield-Studio/releases/latest)**. It supports custom install & user-data folders, non-destructive legacy data migration, data-preserving transactional upgrades, live theme & startup pre-configuration, and optional per-module dependency setup. The portable `.zip` remains available too.
2. Run **`Endfield-Studio.exe`**.
3. Open **Settings → Ecosystems** to install or update your chosen mod loaders (`EFF` / `EFMI` / `BEM`), converter toolchains, and the in-game switcher in one click. Installer behavior is documented in **[docs/installer.md](docs/installer.md)**.

> **Linux (`x86_64` + Wine)**: the Tauri desktop app and JSON-RPC backend run natively while Windows-only converter tools run through Wine automatically. See **[docs/linux.md](docs/linux.md)**.

---

## Features

### Unified Mod Library, VRAM Diagnostics & Batch Optimization (`EFF` · `EFMI` · `BEM`)

- Manage loaders and mod folders across all three ecosystems in one top-tab workspace, with coexistence conflict detection, per-character exclusive mode, and one-click **Mod Profiles**.
- **VRAM Diagnostics & Batch Optimizer**: scan GPU texture/mesh memory budgets by target resolution (`1080P` / `2K` / `4K`), missing mipmaps, uncompressed DDS, renderer counts, and LOD status; batch-run UV atlas repacking (lossless / tight 4K / downscale), BC7/BC5 compression, mipmap repair, and **Auto-LOD1–3** generation (`quality` default) with optional backup & one-click restore.
- **Batch Cover Generation**: automatically render `4:3` `preview.jpg` covers for all coverless EFF/EFMI mods in one click via the 3D Viewer.
- Edit EFF switch hotkeys in place, edit BEM 1.0/1.1/1.5 presets directly, or send EFMI mods straight to conversion.

<img src="docs/screenshots/02-vram-optimizer.png" width="860" alt="VRAM Diagnostics and Auto-LOD Batch Optimizer">

### Dual-Engine Mod Conversion & Queue Workbench

- **EFMI → EFF**: drop folders or `.zip` / `.7z` / `.rar` archives (including nested archives) — auto-detects **46 character & alternate/boss targets** and all **87 catalog weapons**, preserving switches, color variants, translucency, UV cutouts, body sliders, and optional Format 3 **Auto-LOD1–3** (`meshoptimizer v1.3`).
- **EFMI → BEM (Fast, No Blender)**: pure-Python conversion to `.bem` (1.0 / 1.1 / 1.3) in seconds, preserving option groups and shape sliders.
- **3-Column Queue Workbench**: drag in multiple mods or scan directories with a unified EFF/BEM switcher, visual character avatar picker, 8-stage progress strip, and live streaming log terminal.

<img src="docs/screenshots/03-batch-queue.png" width="860" alt="Batch Conversion Queue Workbench">

### Offline 3D Viewer & LOD Studio

- Preview EFF, EFMI, and BEM mods alongside official operators, weapons, NPCs, and facilities with game-accurate toon shading.
- Plays ACL skeletal & Unity Humanoid animations, 94 bone-driven facial expressions, companions (e.g. Ardelia's pink sheep), and synced multilingual audio directly from local game files, falling back online only when local assets are absent.
- **LOD Studio**: inspect real on-disk **LOD0–3** meshes (authored or auto-generated) side by side with triangle comparisons, run live client-side WASM decimation previews with wireframe & face/hair protection, repack UV atlases, and check per-mod VRAM health.
- Toggle switches and sliders live, click **Compare Vanilla**, or capture the current camera view as a `4:3` mod cover.

<table>
<tr>
<td><img src="docs/screenshots/11-viewer.png" width="480" alt="3D Studio Viewer"></td>
<td><img src="docs/screenshots/04-viewer-lod.png" width="480" alt="3D Viewer LOD Studio"></td>
</tr>
<tr>
<td align="center"><sub>Offline 3D Viewer &amp; Companions</sub></td>
<td align="center"><sub>LOD Studio &amp; Live Decimation</sub></td>
</tr>
</table>

### GameBanana Browser & Unified Title-Bar Task Center

- Browse *Endfield* mods by category, sort order, or operator (matched against crisp local high-DPI portraits) with infinite streaming, full galleries, changelogs, and nested comments.
- Pick your target ecosystem (**EFF**, **EFMI**, or **BEM**) — downloads extract, import, or convert automatically, with one-click redeploy without re-downloading.
- **Unified Title-Bar Tasks & Downloads Center**: track GameBanana downloads, batch conversions, LOD/texture optimization, imports, and dependency installs from one anchored popover in the title bar.
- **Appearance & Wallpaper Studio**: customize 8 color presets, light/dark/system mode, accent colors, corner styles (`soft` / `crisp` / `sharp`), built-in or local wallpapers, and custom data root paths under **Settings**.

<table>
<tr>
<td><img src="docs/screenshots/07-gamebanana.png" width="480" alt="GameBanana mod feed"></td>
<td><img src="docs/screenshots/08-gb-detail.png" width="480" alt="GameBanana mod detail"></td>
</tr>
<tr>
<td align="center"><sub>GameBanana Feed</sub></td>
<td align="center"><sub>Mod Detail &amp; Target Ecosystem</sub></td>
</tr>
</table>

### In-Game Mod Switcher (`END`)

- Press **`END`** in-game (`eff_mod_switcher.dll` v1.3.2) to swap skins with hot reload or zoom covers full-screen. Each character or form uses one mod by default. Turn on **Multi-mod** to combine mods for that character or form.
- Toggle outfit switches and drag body sliders inside active cards via EFF v2.0.19+ control APIs. Native mod hotkeys work by default; use the top bar to block them.
- See **[plugins/eff-mod-switcher/README.md](plugins/eff-mod-switcher/README.md)** for full keybind and config options.

<table>
<tr>
<td><img src="docs/screenshots/12-switcher-overlay.png" width="590" alt="In-game Mod Switcher overlay"></td>
<td><img src="docs/screenshots/13-switcher-lightbox.png" width="370" alt="In-game cover lightbox"></td>
</tr>
<tr>
<td align="center"><sub>In-Game <code>END</code> Overlay</sub></td>
<td align="center"><sub>Full-Screen Cover Preview</sub></td>
</tr>
</table>

<details>
<summary>More Screenshots (Custom Installer, Appearance Studio, Dependencies, Comments &amp; Tasks)</summary>

<br>

<table>
<tr>
<td><img src="docs/screenshots/14-installer.png" width="480" alt="Windows Custom Installer"></td>
<td><img src="docs/screenshots/06-appearance.png" width="480" alt="Appearance and Wallpaper Studio"></td>
</tr>
<tr>
<td align="center"><sub>Windows Custom Installer (Live Themes &amp; Pre-Config)</sub></td>
<td align="center"><sub>Appearance &amp; Wallpaper Studio</sub></td>
</tr>
<tr>
<td><img src="docs/screenshots/05-dependencies.png" width="480" alt="Ecosystems and Dependencies"></td>
<td><img src="docs/screenshots/09-gb-comments.png" width="480" alt="GameBanana Comment Threads"></td>
</tr>
<tr>
<td align="center"><sub>Ecosystems, Dependencies &amp; Storage</sub></td>
<td align="center"><sub>GameBanana Comment Threads</sub></td>
</tr>
</table>

</details>

---

## CLI Usage

```powershell
# Convert an EFMI/XXMI character or weapon mod to EFF (with offline Blender audits + quality Auto-LOD)
python -m studio.cli.convert --mod <mod-folder> --install "<game>\plugin\mod_library" --auto-lod --audit --yes --non-interactive

# Convert an EFMI/XXMI mod to BEM in pure Python (no Blender)
python -m studio.cli.convert_bem --mod <mod-folder> --deploy --auto-enable
```

Run `python -m studio.cli.convert --help` or `python -m studio.cli.convert_bem --help` for all options.

## Development & Building

```powershell
git clone --recurse-submodules https://github.com/Arborsm/Endfield-Studio.git
cd Endfield-Studio
pip install -r requirements.txt
pnpm --dir apps/studio-desktop install
pnpm --dir apps/studio-desktop tauri dev
```

<details>
<summary>Repository layout &amp; release build commands</summary>

- `studio/` — Python backend, ecosystem adapters (`eff` / `efmi` / `bem`), dual converters, Auto-LOD & UV atlas optimizer, offline 3D viewer decoders, CLI, and JSON-RPC sidecar (108 registered methods, 96 of them typed in `RpcMethodMap`).
- `apps/studio-desktop/` — Tauri 2 + React 19 + Three.js desktop workbench.
- `apps/studio-installer/` — Tauri 2 + React 19 custom Windows installer (transactional upgrades, live theme preview, startup pre-configuration, dependency setup).
- `plugins/eff-mod-switcher/` — C++17 in-game overlay plugin (`eff_mod_switcher.dll`).
- `plugins/eff-meshopt/` — Native C/C++ wrapper around `zeux/meshoptimizer v1.3` (`eff_meshopt.dll`).
- `plugins/blender-preview/` — Blender material preview add-on.
- `data/` — local development data (`inputs/`, `outputs/`, `work/`, `dependencies/`). Set `EFMI2EFF_DATA_ROOT` to use another location.
- `artifacts/` — PyInstaller intermediates (`build/`), frozen executables (`dist/`) and deliverables (`release/`).
- `locales/` & `packaging/` — bilingual catalogs (`zh-CN` / `en-US`), PyInstaller specs, and Windows/Linux release scripts.

```powershell
# Build C++ in-game switcher + run offline core tests
cmd /c plugins\eff-mod-switcher\build.bat

# Build Windows portable release directory (+ optional ZIP)
powershell -ExecutionPolicy Bypass -File packaging/build_tauri_release.ps1 -Zip

# Build standalone Windows custom installer (syncs version from studio/version.py automatically)
pnpm --dir apps/studio-installer install
pnpm --dir apps/studio-installer run installer:build
```

</details>

## Technical Documentation

For topic-specific setup, conversion, input-format, platform, and acceptance guides, see the [documentation index](docs/README.md). Also: [Windows MCP guide](docs/mcp.md) · [In-Game Switcher](plugins/eff-mod-switcher/README.md) · [Changelog](CHANGELOG.md).

## License & Credits

Released under **[GNU AGPL-3.0](LICENSE)**. Built on [EFF](https://github.com/ssice-a/EFF), [EFF-blender](https://github.com/ssice-a/EFF-blender), [AnimeStudio](https://github.com/ssice-a/AnimeStudio), [meshoptimizer](https://github.com/zeux/meshoptimizer), [Better Endfield](https://github.com/Dr-hydra/Better-Endfield), [XXMI Launcher](https://github.com/SpectrumQT/XXMI-Launcher), [EFMI-Package](https://github.com/SpectrumQT/EFMI-Package), and [XXMITools](https://github.com/leotorrez/XXMITools). *Arknights: Endfield* assets belong to Hypergryph / GRYPHLINK; no game assets are distributed here.
