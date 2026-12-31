param(
  [string]$Version = "",
  [string]$Output = "",
  [switch]$Zip,
  [switch]$SkipPluginBuild,
  [switch]$SkipFrontend,
  [switch]$SkipFreeze,
  [switch]$SkipSmokeTest,
  [string]$EffSource = "",
  [string]$AddonSource = ""
)
# Tauri-era portable release assembly.
#
# Produces a portable directory with three executables at the root:
#   Endfield-Studio.exe                            Tauri host (the shell)
#   studio_backend-x86_64-pc-windows-msvc.exe      frozen JSON-RPC sidecar
#   efmi2eff-cli.exe                               conversion CLI
# plus the resource tree (studio/, locales/, config/, assets/, plugins/,
# upstream/, docs). User data (dependencies/, inputs/, outputs/,
# work/) is NOT part of the package: fresh frozen backends store it under
# %APPDATA%/Endfield-Studio/data. Older portable directories are not adopted
# as whole data roots; large tools can be reused through per-dependency paths.
$ErrorActionPreference = 'Stop'
$root = Resolve-Path "$PSScriptRoot/.."
Push-Location $root
try {
  $py = "python"
  if (Test-Path ".venv/Scripts/python.exe") {
    $venvPy = (Resolve-Path ".venv/Scripts/python.exe").Path
    try {
      & $venvPy -c "import PyInstaller" *>$null
      if ($LASTEXITCODE -eq 0) { $py = $venvPy }
    } catch { }
  }
  if (-not $Version) {
    $Version = (& $py -c "from studio.version import APP_VERSION; print(APP_VERSION)").Trim()
  }
  $pkgName = (& $py -c "from studio.version import PACKAGE_NAME; print(PACKAGE_NAME)").Trim()
  if (-not $Output) {
    $Output = "artifacts/release/$pkgName-v$Version-win64-tauri"
  }
  # Development dependency caches live under the repository data root; explicit
  # -AddonSource and EFMI2EFF_DEPS_DIR still take precedence.
  $dataRoot = if ($env:ENDFIELD_STUDIO_DATA_ROOT) { $env:ENDFIELD_STUDIO_DATA_ROOT } elseif ($env:EFMI2EFF_DATA_ROOT) { $env:EFMI2EFF_DATA_ROOT } else { Join-Path $root "data" }
  $addonCandidates = @()
  if ($AddonSource) { $addonCandidates += $AddonSource }
  $depsDir = if ($env:ENDFIELD_STUDIO_DEPS_DIR) { $env:ENDFIELD_STUDIO_DEPS_DIR } else { $env:EFMI2EFF_DEPS_DIR }
  if ($depsDir) {
    $addonCandidates += Join-Path $depsDir "addon-scripts/addons/EFF_Blender"
  }
  $addonCandidates += Join-Path $dataRoot "dependencies/addon-scripts/addons/EFF_Blender"
  $addonCandidates += "$env:APPDATA\Blender Foundation\Blender\5.2\scripts\addons\EFF_Blender"
  foreach ($candidate in $addonCandidates) {
    if ($candidate -and (Test-Path $candidate)) { $AddonSource = $candidate; break }
  }

  if (-not $SkipPluginBuild) {
    & "./plugins/eff-ui-textures/build-bundle.ps1" -EffSource $EffSource
    Write-Host "=== Building eff_mod_switcher.dll ==="
    cmd /c "plugins\eff-mod-switcher\build.bat"
    if ($LASTEXITCODE -ne 0) { throw "plugins/eff-mod-switcher/build.bat failed ($LASTEXITCODE)" }
  }
  $textureBin = "plugins/eff-ui-textures/bin"
  $textureVersion = Get-Content -Raw "$textureBin/version.json" | ConvertFrom-Json
  if (!$textureVersion.version -or $textureVersion.host -ne '2.0.47') { throw 'Invalid texture bridge manifest' }
  foreach ($dll in 'eff.dll','eff_ui_textures.dll') {
    if ((Get-FileHash "$textureBin/$dll").Hash -ne $textureVersion.$dll) { throw "Invalid bundled $dll" }
  }
  $switcherDll = "plugins/eff-mod-switcher/bin/eff_mod_switcher.dll"
  if (-not (Test-Path $switcherDll)) {
    throw "Bundled plugin DLL not found: $switcherDll"
  }

  if (-not $SkipFreeze) {
    Write-Host "=== Freezing studio_backend.exe ==="
    & $py -m PyInstaller --noconfirm --clean --distpath artifacts/dist --workpath artifacts/build packaging/studio-backend.spec
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller backend build failed" }

    Write-Host "=== Freezing efmi2eff-cli.exe ==="
    & $py -m PyInstaller --noconfirm --clean --distpath artifacts/dist --workpath artifacts/build packaging/efmi2eff-cli.spec
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller CLI build failed" }
  }

  Write-Host "=== Building Tauri host (release, no bundle) ==="
  Push-Location apps/studio-desktop
  try {
    # Must go through the Tauri CLI: bare `cargo build --release` lacks the
    # TAURI_ENV_* setup, so the binary embeds devUrl instead of the dist assets.
    & pnpm exec tauri build --no-bundle
    if ($LASTEXITCODE -ne 0) { throw "tauri release build failed" }
  } finally { Pop-Location }
  $tauriExe = "apps/studio-desktop/src-tauri/target/release/studio-desktop.exe"
  if (-not (Test-Path $tauriExe)) { throw "Tauri host exe missing: $tauriExe" }

  Write-Host "=== Assembling portable layout at $Output ==="
  if (Test-Path $Output) { Remove-Item -Recurse -Force $Output }
  New-Item -ItemType Directory -Force $Output | Out-Null

  Copy-Item $tauriExe "$Output/$pkgName.exe"
  # sidecar.rs probes the target-triple-suffixed name first.
  Copy-Item "artifacts/dist/studio_backend.exe" "$Output/studio_backend-x86_64-pc-windows-msvc.exe"
  Copy-Item "artifacts/dist/efmi2eff-cli.exe" "$Output/"

  foreach($pair in @(
    @("studio", "studio"),
    @("locales", "locales")
  )) {
    if (Test-Path $pair[0]) {
      robocopy $pair[0] "$Output/$($pair[1])" /E /XD __pycache__ /XF *.pyc | Out-Host
      if ($LASTEXITCODE -ge 8) { throw "robocopy $($pair[0]) failed with exit code $LASTEXITCODE" }
      $global:LASTEXITCODE = 0
    }
  }
  if (Test-Path "plugins/blender-preview") {
    robocopy "plugins/blender-preview" "$Output/plugins/blender-preview" /E /XD __pycache__ /XF *.pyc *.zip | Out-Host
    if ($LASTEXITCODE -ge 8) { throw "robocopy plugins/blender-preview failed" }
    $global:LASTEXITCODE = 0
    $previewAddonSource = "plugins/blender-preview/eff_preview_materials.py"
    if (Test-Path $previewAddonSource) {
      $previewZip = "$Output/plugins/blender-preview/eff_preview_materials_addon.zip"
      if (Test-Path $previewZip) { Remove-Item -Force $previewZip }
      & $py scripts/build/make_zip.py $previewAddonSource $previewZip
      if ($LASTEXITCODE -ne 0) { throw "make_zip.py failed for $previewZip ($LASTEXITCODE)" }
    }
  }

  Copy-Item -Recurse config "$Output/config"
  New-Item -ItemType Directory -Force "$Output/assets" | Out-Null
  if (Test-Path "assets/app_icon.svg") { Copy-Item "assets/app_icon.svg" "$Output/assets/" }
  if (Test-Path "assets/app_icon.ico") { Copy-Item "assets/app_icon.ico" "$Output/assets/" }
  if (Test-Path "assets/character_icons") {
    Copy-Item -Recurse "assets/character_icons" "$Output/assets/character_icons"
  }

  New-Item -ItemType Directory -Force "$Output/plugins/eff-mod-switcher/bin" | Out-Null
  New-Item -ItemType Directory -Force "$Output/$textureBin" | Out-Null
  foreach ($file in 'version.json','eff.dll','eff_ui_textures.dll') {
    Copy-Item "$textureBin/$file" "$Output/$textureBin/"
  }
  Copy-Item $switcherDll "$Output/plugins/eff-mod-switcher/bin/eff_mod_switcher.dll"
  if (Test-Path "plugins/eff-mod-switcher/README.md") {
    Copy-Item "plugins/eff-mod-switcher/README.md" "$Output/plugins/eff-mod-switcher/README.md"
  }

  if (Test-Path "upstream/EFF-blender/eiem_format.py") {
    robocopy "upstream/EFF-blender" "$Output/upstream/EFF-blender" /E /XD .git __pycache__ /XF .git *.pyc | Out-Host
    if ($LASTEXITCODE -ge 8) { throw "robocopy EFF-blender failed with exit code $LASTEXITCODE" }
    $global:LASTEXITCODE = 0
  }

  if ($AddonSource -and (Test-Path $AddonSource)) {
    # The payload must carry the addon revision this Studio is pinned to, not
    # whatever build happens to be installed on the build machine.
    $addonPin = (& $py -c "import json; from studio.deps.constants import EFF_ADDON_REVISION, EFF_ADDON_VERSION; print(json.dumps([EFF_ADDON_VERSION, EFF_ADDON_REVISION]))" 2>&1) -join "`n"
    if ($LASTEXITCODE -ne 0) { throw "Cannot read the pinned EFF_Blender revision from studio/deps.constants: $addonPin" }
    $pinnedVersion, $pinnedRevision = (ConvertFrom-Json $addonPin)
    $foundRevision = $null
    $foundVersion = $null
    foreach ($metaName in @("eff-build.json", ".version.json")) {
      $metaFile = Join-Path $AddonSource $metaName
      if ((-not $foundRevision) -and (Test-Path $metaFile)) {
        try {
          $meta = Get-Content -Raw -Encoding UTF8 $metaFile | ConvertFrom-Json
          $foundRevision = [string]$meta.revision
        } catch { }
      }
    }
    $addonInit = Join-Path $AddonSource "__init__.py"
    if (Test-Path $addonInit) {
      $initText = Get-Content -Raw $addonInit
      $initMatch = [regex]::Match($initText, '"version"\s*:\s*\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)')
      if ($initMatch.Success) { $foundVersion = "$($initMatch.Groups[1].Value).$($initMatch.Groups[2].Value).$($initMatch.Groups[3].Value)" }
    }
    if (-not $foundVersion) {
      throw "EFF_Blender at $AddonSource has no readable version; expected v$pinnedVersion ($($pinnedRevision.Substring(0,8)))"
    }
    if ($foundVersion -ne $pinnedVersion -or $foundRevision -ne $pinnedRevision) {
      $foundLabel = if ($foundRevision) { "$foundVersion ($($foundRevision.Substring(0,8)))" } else { "$foundVersion (no revision recorded)" }
      throw ("EFF_Blender at {0} is v{1} but this Studio is pinned to v{2} ({3}). Update studio/deps/constants.py or install the pinned build before packaging." -f $AddonSource, $foundLabel, $pinnedVersion, $pinnedRevision.Substring(0,8))
    }
    New-Item -ItemType Directory -Force "$Output/addon-scripts/addons" | Out-Null
    robocopy $AddonSource "$Output/addon-scripts/addons/EFF_Blender" /E /XD __pycache__ /XF *.pyc | Out-Host
    if ($LASTEXITCODE -ge 8) { throw "robocopy addon failed" }
    $global:LASTEXITCODE = 0
  }

  Copy-Item README.md "$Output/README.md" -ErrorAction SilentlyContinue
  Copy-Item README.zh-CN.md "$Output/README.zh-CN.md" -ErrorAction SilentlyContinue
  Copy-Item CHANGELOG.md "$Output/CHANGELOG.md" -ErrorAction SilentlyContinue
  Copy-Item LICENSE "$Output/LICENSE" -ErrorAction SilentlyContinue
  if (Test-Path docs) {
    Copy-Item -Recurse docs "$Output/docs"
  }

  if (-not $SkipSmokeTest) {
    Write-Host "=== Running frozen backend smoke test ==="
    $smokeData = Join-Path ([System.IO.Path]::GetTempPath()) ("endfield-studio-smoke-" + [System.IO.Path]::GetRandomFileName())
    New-Item -ItemType Directory -Force $smokeData | Out-Null
    & $py scripts/check/smoke_frozen_backend.py --exe "$Output/studio_backend-x86_64-pc-windows-msvc.exe" --resource-root "$Output" --data-root "$smokeData"
    $smokeRc = $LASTEXITCODE
    Remove-Item -Recurse -Force $smokeData -ErrorAction SilentlyContinue
    if ($smokeRc -ne 0) { throw "Frozen backend smoke test failed ($smokeRc)" }
  }

  if ($Zip) {
    $zipPath = "$Output.zip"
    if (Test-Path $zipPath) { Remove-Item -Force $zipPath }
    & $py scripts/build/make_zip.py $Output $zipPath
    if ($LASTEXITCODE -ne 0) { throw "make_zip.py failed for $zipPath ($LASTEXITCODE)" }
    Write-Host "ZIP_WRITTEN $zipPath"
  }
  Write-Host "RELEASE_WRITTEN $Output"
} finally { Pop-Location }
