param([string]$EffSource)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path "$PSScriptRoot/../..").Path
$vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
$vs = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (!$vs) { throw 'MSVC x64 tools not found' }
$out = New-Item -ItemType Directory -Force -Path "$root/data/work/scratch/eff-ui-build/plugin"
$imguiOut = New-Item -ItemType Directory -Force -Path "$root/data/work/scratch/eff-ui-build/imgui"
$eff = if($EffSource){(Resolve-Path $EffSource).Path}else{Join-Path $root 'upstream/EFF'}
@"
@echo off
call "$vs\VC\Auxiliary\Build\vcvars64.bat" >nul
if not "%errorlevel%"=="0" exit /b 1
cl /nologo /std:c++17 /utf-8 /W4 /O2 /MT /EHsc "$PSScriptRoot/test_player.cpp" /Fetest_player.exe
if not "%errorlevel%"=="0" exit /b 1
test_player.exe
if not "%errorlevel%"=="0" exit /b 1
cl /nologo /std:c++17 /utf-8 /W4 /O2 /MT /EHsc /I"$PSScriptRoot" "$root/tests/textures/native_runtime.cpp" /Fenative_runtime.exe
if not "%errorlevel%"=="0" exit /b 1
native_runtime.exe
if not "%errorlevel%"=="0" exit /b 1
if not exist "$imguiOut\imgui.lib" (
  cl /nologo /MP /utf-8 /c /O1 /Oi /Gy /Gw /MT /EHsc /std:c++17 /bigobj /Fo"$imguiOut\\" "$eff/deps/imgui/imgui.cpp" "$eff/deps/imgui/imgui_draw.cpp" "$eff/deps/imgui/imgui_widgets.cpp" "$eff/deps/imgui/imgui_tables.cpp" "$eff/deps/imgui/imgui_impl_win32.cpp" "$eff/deps/imgui/imgui_impl_dx11.cpp"
  if not "%errorlevel%"=="0" exit /b 1
  lib /nologo /out:"$imguiOut\imgui.lib" "$imguiOut\imgui.obj" "$imguiOut\imgui_draw.obj" "$imguiOut\imgui_widgets.obj" "$imguiOut\imgui_tables.obj" "$imguiOut\imgui_impl_win32.obj" "$imguiOut\imgui_impl_dx11.obj"
  if not "%errorlevel%"=="0" exit /b 1
)
cl /nologo /std:c++17 /utf-8 /W4 /O2 /MT /EHsc /LD /bigobj /I"$eff/src" /I"$eff/deps/minhook_lib/include" /I"$eff/deps/imgui" "$PSScriptRoot/plugin.cpp" "$imguiOut\imgui.lib" "$eff/deps/minhook_lib/lib/libMinHook.x64.lib" /Feeff_ui_textures.dll /link /NODEFAULTLIB:MSVCRT user32.lib gdi32.lib d3d11.lib
"@ | Set-Content "$out/build.cmd" -Encoding Default
Push-Location $out
try {
    cmd /c build.cmd
    if ($LASTEXITCODE) { throw 'Plugin build failed' }
    Write-Host "$out/eff_ui_textures.dll"
} finally { Pop-Location }
