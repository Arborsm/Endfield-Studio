# Running the EFMI → EFF export flow on Linux

[Documentation](README.md) · [Quick start](#quick-start) · [Desktop GUI](#desktop-gui-tauri) · [Troubleshooting](#troubleshooting)

The conversion pipeline is orchestrated by native Python, but three of its tools
are Windows programs:

| Tool | Why it must be Windows |
| --- | --- |
| Blender 5.2.x | the `EFF_Blender` author add-on loads `eff_author_assets.dll` / `eff_author_core.dll` through `ctypes.WinDLL` and calls `kernel32` |
| AnimeStudio | published as a `net10.0-windows` build only; generates the official `.eff` source packages |
| `texconv.exe` | part of the EFF shared native tools package (DDS transcode / VRAM optimizer) |

On Linux those three run under **Wine** while the Studio CLI itself, the
Blender-side Python that does not need `bpy` (for example `bone_slots.py`) and
all reports stay native. `studio/platform_compat.py` owns that boundary: it
detects PE binaries, finds Wine and the prefix, translates host paths to
`Z:\…`/drive-letter paths and back, builds the child environment, and writes
translated JSON job files for Blender.

Native Linux Blender builds are rejected on purpose — they validate fine but
cannot load the author DLLs, so the export stage would always fail.

## Prerequisites

```bash
sudo apt install wine wine64        # or your distro's equivalent; Wine >= 9
python3 --version                   # 3.12 or 3.13
pip install -r requirements.txt
```

You also need the Windows toolchain. Two options:

1. **Reuse an existing Windows Studio install** (recommended when migrating):

   ```bash
   export EFMI2EFF_DEPS_DIR="$HOME/Games/EFFStudio/dependencies"
   ```

   The directory is expected to contain `blender/blender.exe`,
   `animestudio/AnimeStudio.GUI.exe`, `addon-scripts/addons/EFF_Blender/` and
   `eff-resources/`. `EFMI2EFF_DEPS_DIR` is a non-persistent migration/reuse
   override for `<data-root>/dependencies`; user-facing persistent customization
   remains per dependency path rather than a whole dependencies directory.

2. **Let the resolver download it** — `--yes` downloads the Windows portable
   Blender 5.2.5, the EFF_Blender add-on and AnimeStudio into
   `<data-root>/dependencies`.

### Wine prefix

The tools run in a Wine prefix that must already work. In order of precedence:

1. `EFMI_WINE_PREFIX`
2. `WINEPREFIX`
3. `~/.wine`
4. an existing prefix detected under `~/Games/*` or Steam/Proton `compatdata`

Using the same prefix as the game is usually the least effort. Set it
explicitly to avoid surprises:

```bash
export WINEPREFIX="$HOME/Games/endfield"
```

## Quick start

Run it with the project's virtual environment, which has the dependencies the
CLI imports:

```bash
.venv/bin/python -m studio.cli.convert \
  --mod /path/to/EFMI/Mod \
  --non-interactive --yes \
  --audit \
  --official-blend-cache /path/to/empty-cache-dir
```

* `--mod` is a plain EFMI/XXMI directory (`mod.ini` + `Buffers/`/`Meshes/` + `Textures/`).
* `--character` is optional; the target character or `wpn_*` weapon is auto-detected offline from `config/character_fingerprints.json` mesh/IB fingerprints. Pass `--prefab` (or `--eff`) when detection cannot decide.
* Pure-Python BEM conversion (`python -m studio.cli.convert_bem --mod /path/to/EFMI/Mod`) runs 100% natively on Linux without Wine when packing via the built-in Python Zstd writer.
* `--game` is only needed when game auto-detection fails; on Linux the game is
  discovered inside Wine prefixes (`drive_c` layouts, `Player.log`, launcher
  registry keys are Windows-only and therefore skipped).
* `--blender`, `--eff-addon`, `--animestudio` accept either a directory or the
  executable, exactly as on Windows.

A full run on Linux, verified with a real mod:

```text
PROGRESS ... step=export
+ /usr/bin/wine-stable X:\…\blender.exe -b -noaudio --python X:\…\fast_pipeline.py -- Z:\…\fast-job.json
DONE /tmp/effout/tangtang-eff          # 128 parts, 85 materials, 25 switches
```

`--audit` runs the Blender audit trio through Wine (`bones_checked=2212`,
`0 mismatches`, `import=FINISHED`, `0 errors`) and `--max-texture-size` drives
`texconv.exe` through Wine (`optimized=7 saved=47.2MB`).

## What runs where

| Stage | Host | Notes |
| --- | --- | --- |
| `bone_slots.py` (host Python) | native | reads the INI and the official `.eff`; writes host paths |
| `fast_pipeline.py` / `reconstruct.py` / `bones` / `attach` / `export` / audits | Wine + Windows Blender | job files and `--` arguments are translated first |
| AnimeStudio `--update-eff-index`, `--import-eff-index`, `--export-eff-prefab` | Wine | workspace/index paths are translated |
| `prepare_shared_tools.py` (native pack: DLLs + texconv) | Wine + Windows Blender | produces `eff-resources/tools/<sha>/nativepack` |
| texture optimizer (`--max-texture-size`) | Wine | host-side `texconv.exe` runner |
| reports, previews, `--install` copies | native | output package is identical to a Windows run |

Environment variables exported for Blender (`EFF_ADDON_DIR`,
`BLENDER_USER_SCRIPTS`, `EFF_RESOURCE_ROOT`, `EFF_NATIVE_TOOLS_DIR`,
`EFMI2EFF_DATA_ROOT`) are converted to Windows paths for the child process only;
the host still sees the original values.

## Environment variables

| Variable | Meaning |
| --- | --- |
| `EFMI_WINE` | Wine binary to use instead of `wine`/`wine64` from `PATH` |
| `EFMI_WINE_PREFIX` | prefix for tool processes (falls back to `WINEPREFIX`, `~/.wine`) |
| `EFMI_WINEFSYNC=1` | keep Wine's fsync/ntsync primitives (they are disabled by default because some .NET/Unity tools deadlock) |
| `EFMI_WINE_XVFB=0` | disable the automatic `xvfb-run` wrapper on headless hosts |
| `EFMI2EFF_DEPS_DIR` | toolchain directory (see above) |
| `EFMI2EFF_DATA_ROOT` | writable data root (`work/`, `outputs/`, `inputs/`) |
| `EFMI_BLENDER`, `EFMI_ANIMESTUDIO`, `EFMI_EFF_ADDON` | explicit tool paths |

When `DISPLAY` and `WAYLAND_DISPLAY` are both unset and `xvfb-run` is installed,
GUI-subsystem Wine programs are wrapped in `xvfb-run -a`. `texconv` never needs
a display.

## Desktop GUI (Tauri)

The desktop app (`apps/studio-desktop`) is a Tauri 2 shell around the same
JSON-RPC backend (`studio/server`) the CLI drives, and it runs on Linux. The
platform-specific pieces are:

| Concern | Windows | Linux |
| --- | --- | --- |
| File/folder pickers | PowerShell WinForms dialogs in the backend (`app.pick*`) | Tauri dialog plugin (GTK3); backend falls back to `zenity`/`kdialog` when called directly |
| Reveal / open path | `explorer.exe /select` | `xdg-open` + freedesktop `FileManager1` D-Bus |
| `studiofs` URLs | `http://studiofs.localhost/...` (WebView2) | `studiofs://localhost/...` (WebKitGTK) |
| Backend launch | frozen `studio_backend.exe` beside the host | frozen `studio_backend-<target-triple>` beside the host |
| Dev Python | `.venv/Scripts/python.exe` | `.venv/bin/python` (override with `STUDIO_PYTHON`) |

### Build prerequisites

Debian/Ubuntu:

```bash
sudo apt install libwebkit2gtk-4.1-dev libgtk-3-dev libsoup-3.0-dev \
                 librsvg2-dev build-essential curl file zenity
curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal
pnpm install --dir apps/studio-desktop
```

### Run from source

Source runs use `<repo>/data/` for inputs, outputs, the work area and managed dependencies. To reuse an older checkout, move those four directories under `data/` or set `EFMI2EFF_DATA_ROOT` to the existing data root.

```bash
export EFMI2EFF_DEPS_DIR="$HOME/Games/EFFStudio/dependencies"
export WINEPREFIX="$HOME/Games/endfield"
pnpm --dir apps/studio-desktop tauri dev
```

The dev shell starts Vite on `:3100` and runs the backend from the checkout with
the host Python (`STUDIO_PYTHON=/path/to/python` overrides the interpreter).
A release binary embeds the frontend and starts the frozen backend next to
itself; `STUDIO_BACKEND_EXE` + `STUDIO_RESOURCE_ROOT` + `STUDIO_DATA_ROOT`
override that for testing.

### Build a portable release

```bash
packaging/build_tauri_release.sh --zip          # portable dir + zip
```

The default output is `artifacts/release/`. The script freezes the JSON-RPC backend (`studio_backend`) and the conversion
CLI (`efmi2eff-cli`) with PyInstaller, builds the Tauri host with the frontend
embedded, and assembles the resource tree (`studio/`, `locales/`, `config/`,
`assets/`, `plugins/`, `addon-scripts/`, docs). The result is a self-contained
portable program directory (~300 MB including the seeded native-tools archive);
a distro package (`.deb`) would have to bundle the portable tree. Writable data
for a fresh install lives in the per-user application-data root instead of the
program directory (`%APPDATA%/Endfield-Studio/data` on Windows, XDG data on
Linux), and can be redirected via `data-root.json` (in **Settings → Storage**
via `settings.setDataRoot`) with automatic non-destructive migration of existing
or legacy `Endfield-EFF-Studio` data. Rebuilding into an existing portable
directory still preserves legacy user data
(`dependencies/`, `inputs/`, `outputs/`, `work/`, caches) unless `--clean-data`
is passed; those old directories are no longer adopted as whole data roots.

The portable directory also ships `Endfield-Studio.sh`, a convenience
launcher (from `packaging/linux-launcher.sh`, which also falls back to legacy
`Endfield-EFF-Studio` binary/data layouts) that fills `EFMI2EFF_DEPS_DIR` and
`WINEPREFIX` from an existing migrated toolchain / game prefix when they are not
already set:

```bash
./Endfield-Studio.sh
```

### GUI notes

* The **Wine prefix** is configurable from **Settings → Ecosystems** (the card
  shows the effective prefix, whether it is valid and which .NET runtime it
  contains). It is stored as `wine_prefix` in `gui-settings.json` and exported
  as `EFMI_WINE_PREFIX`; jobs started afterwards (conversions, dependency
  installs) inherit it. `wine_binary` (env `EFMI_WINE`) can pin a specific Wine
  build. "自动检测" clears the setting and falls back to `WINEPREFIX` or the
  automatic prefix discovery.
#### Wine and host .NET runtimes

* **AnimeStudio needs the .NET 10 desktop runtime** (`net10.0-windows`). A prefix
  with only .NET Framework 4.x, Wine Mono or an older .NET (6/8) cannot run it,
  so the card marks such a prefix as "缺少 .NET 10" and reports the runtimes it
  found. The game prefix usually already carries it (this machine:
  `~/Games/endfield` → `.NET 10.0.15` under
  `drive_c/Program Files/dotnet/shared/Microsoft.WindowsDesktop.App`); otherwise
  click the one-click **Install .NET 10** button in **Settings → Ecosystems**
  (or run `python -m studio.deps.cli --action install-wine-dotnet`), which
  downloads Microsoft's official `.NET 10` Core + Desktop zips with SHA-512
  verification directly into the prefix.
* **Offline local ACL animation decoding on Linux** uses in-process host
  `.NET 10` CoreCLR (`pythonnet`) together with the native Linux shared library
  `studio/native/libAnimeStudio.ACL.DB.so`. Install the host `.NET 10` runtime
  from **Settings → Ecosystems** (`python -m studio.deps.cli --action
  install-host-dotnet`, unpacked into `<data-root>/dependencies/dotnet`) and
  build the native ACL library once from the `upstream/AnimeStudio`
  submodule:

  ```bash
  bash scripts/build/build_acl_db_linux.sh
  ```

  `packaging/build_tauri_release.sh` automatically builds
  `studio/native/libAnimeStudio.ACL.DB.so` if missing before freezing the
  backend. When either host `.NET 10` or `libAnimeStudio.ACL.DB.so` is absent,
  the 3D Viewer cleanly falls back to online Warfarin clips without failing.
#### Mesh and texture optimization

* **Auto-LOD generation** (the `Mods` library batch tool and the 3D Viewer LOD
  panel) needs the native meshoptimizer library
  `studio/native/libeff_meshopt.so`; without it the operation fails with
  `Native meshoptimizer ... is not available`. Build it once from the vendored
  sources (only `g++` required):

  ```bash
  bash plugins/eff-meshopt/build.sh
  ```

  `packaging/build_tauri_release.sh` builds it automatically if missing before
  freezing the backend.

  Simplification and the `mod.ini` rewrite run natively; the remaining steps
  need EFF's Windows-only author DLLs (`eff_author_core.dll`,
  `eff_author_assets.dll`) and run inside the Windows Blender through Wine
  (`studio/pipeline/blender/lod_native_pack.py`), so the Windows portable
  Blender and the shared native tools must be installed. Loading the PE DLLs
  in the host process instead fails with `invalid ELF header`.
* **UV atlas repacking** uses the same Windows Blender bridge for native mesh
  export, source texture streaming flags and manifest validation. It needs a
  matching official source and shared native tools. Keep the Smart or Strict
  preset to avoid automatic downscaling when a repack cannot be performed.
#### Native tools and offline packaging

* The shared native-tools install is handled **on the host** by
  `studio/deps/native_tools.py`: it fetches the release manifest, downloads the
  ~93 MB archive with HTTP Range resume, exponential-backoff retries, a
  percentage in the deps page, and size + SHA256 verification, extracts it with
  the addon's layout rules and writes `tools/current.json`. The EFF_Blender
  addon then considers the tools installed and never downloads again; its own
  installer remains the fallback when the host download fails.
* A `nativepack` that another Studio data root already has is reused without any
  download (`EFMI2EFF_DEPS_DIR`, or the automatic scan of `~/Games/*` /
  `~/.local/share/*`); `deps.list` reports it with `reused: true`.
* Offline / CI packaging can pre-seed the package with
  `EFMI2EFF_NATIVE_TOOLS_ARCHIVE` + `EFMI2EFF_NATIVE_TOOLS_SHA256`, or point
  `EFMI2EFF_NATIVE_TOOLS_MANIFEST` at a local manifest (or a mirror URL); a
  valid existing install is kept when the manifest cannot be fetched.
  `packaging/build_tauri_release.sh --seed-native-tools <zip>` bundles the
  archive next to the app and the launcher exports both variables, so a release
  can install the tools without any network access.

#### Overlay and desktop integration

* The in-game overlay `plugins/eff-mod-switcher/bin/eff_mod_switcher.dll` is a
  Windows binary loaded by the game process; it ships as-is and works under
  Wine. `build.bat` remains the MSVC reference build on Windows;
  `plugins/eff-mod-switcher/build_mingw.sh` can rebuild the same DLL with its
  version resource on Linux (`windres -O coff`).
* Facility (building) previews call Windows PowerShell and the Windows
  AnimeStudio assemblies, so they are unavailable on Linux; character prefabs
  are generated with AnimeStudio through Wine.
* The GUI inherits `WINEPREFIX` / `EFMI2EFF_DEPS_DIR` from whatever launched it.
  A desktop launcher should export them, or rely on the automatic prefix
  discovery described above.

## Verified on a Linux host (2026-12-12)

The following was measured on one machine (Wine prefix `~/.wine`); treat it as
an orientation, not a guarantee.

* **Blender runs through Wine** (`/usr/bin/wine` → `~/.wine`, `blender.exe` from
  `dependencies/blender`). On this machine the download was reused rather than
  repeated: the unpacked Blender takes **927 MB** under `dependencies/blender`,
  and `dependencies/_downloads` holds **392 MB**, including
  `blender-5.2.5-windows-x64.zip`. Budget about 1.3 GB for both.
* **Use an empty `--official-blend-cache` directory.** A cache written earlier
  by the Windows Studio may hold Windows paths, which the Linux host cannot
  resolve. With a fresh cache directory a full Moonlit export exited with code 0
  in about **68 s** (64 files, 124 MB); `studio.cli.analyze` still reports
  `fail 5 / ok 4 / warn 1` on that package, the same verdict as on the earlier
  export — the analyze result does not change with the cache directory.
* **`work/` and `reports/` contain Wine `Z:\…` paths.** Job files, logs and
  reports record the host filesystem the way Wine sees it (`Z:\run\media\…`).
  The output package (`out/`) and the cache directory contain no such paths.
  Copying `work/` or `reports/` to native Windows, or opening them under a
  different Wine prefix or drive mapping, may therefore break path references
  in them.

## Limitations

* `--backend bpy-module` needs `bpy` installed in the host Python environment;
  the export add-on itself cannot run there.
* Blender's per-user add-ons directory under Wine lives inside the prefix
  (`drive_c/users/<user>/AppData/Roaming/Blender Foundation/...`). The pipeline
  passes `BLENDER_USER_SCRIPTS` explicitly, so the bundled
  `addon-scripts/addons` directory is always visible.
* Each Blender launch pays ~2–3 s of Wine start-up; a conversion runs one
  Blender session in fast mode, so the overhead is small.
* If a run fails with `Renderer source Material slot is absent or ambiguous`
  or an all-vanilla package, that is a rule/parse issue, not a Linux one — see
  the `efmi-to-eff-troubleshooting` skill.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `cannot run the Windows tool …: Wine was not found` | install Wine or set `EFMI_WINE` |
| `… is a native host build; the EFF_Blender author addon loads Windows-only DLLs` | point `--blender` at the Windows portable `blender.exe` (it runs through Wine automatically) |
| `wine: could not open display` | run under `xvfb-run`, install `xvfb`, or run from a graphical session |
| tools hang or crash on start | try `EFMI_WINEFSYNC=1`, and confirm `WINEPREFIX` matches a working prefix |
| AnimeStudio cannot find the game | pass `--game` or export `EFMI_GAME` with the install directory |

Logs stay in `<work>/logs/` per stage; the dependency probe (`python -m
studio.deps.cli --action probe`) reports what each tool resolved to.
