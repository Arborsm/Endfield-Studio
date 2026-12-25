@echo off
setlocal EnableDelayedExpansion

where cl.exe >nul 2>&1
if errorlevel 1 (
    set "VCVARS="
    set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
    if exist "!VSWHERE!" (
        for /f "usebackq tokens=*" %%i in (`"!VSWHERE!" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do (
            if exist "%%i\VC\Auxiliary\Build\vcvars64.bat" set "VCVARS=%%i\VC\Auxiliary\Build\vcvars64.bat"
        )
    )
    if not defined VCVARS (
        for %%p in (
            "C:\Program Files\Microsoft Visual Studio\18\Community\VC\Auxiliary\Build\vcvars64.bat"
            "C:\Program Files\Microsoft Visual Studio\2022\Enterprise\VC\Auxiliary\Build\vcvars64.bat"
            "C:\Program Files\Microsoft Visual Studio\2022\Professional\VC\Auxiliary\Build\vcvars64.bat"
            "C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat"
            "C:\Program Files\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat"
        ) do (
            if not defined VCVARS if exist %%~p set "VCVARS=%%~p"
        )
    )
    if not defined VCVARS (
        echo ERROR: Could not locate Visual Studio vcvars64.bat
        exit /b 1
    )
    call "!VCVARS!" >nul 2>&1
    if errorlevel 1 (
        echo ERROR: vcvars64.bat failed
        exit /b 1
    )
)

if not exist "%~dp0bin" mkdir "%~dp0bin"

echo Generating eff_mod_switcher version resource ...
python "%~dp0generate_version.py"
if errorlevel 1 exit /b 1
rc /nologo /i"%~dp0bin" /fo"%~dp0bin\version.res" "%~dp0bin\version.rc"
if errorlevel 1 exit /b 1

echo Building eff_mod_switcher.dll ...
cl /nologo /std:c++17 /O2 /MT /utf-8 /EHsc /LD /I"%~dp0bin" ^
   "%~dp0src\eff_mod_switcher.cpp" ^
   "%~dp0src\eff_control_api.cpp" ^
   "%~dp0src\eff_hotkey_bridge.cpp" ^
   "%~dp0src\switcher_manager_activation.cpp" ^
   "%~dp0src\switcher_manager_control.cpp" ^
   "%~dp0src\switcher_manager_files.cpp" ^
   "%~dp0src\switcher_manager_ini.cpp" ^
   "%~dp0src\switcher_manager_scan.cpp" ^
   "%~dp0src\switcher_panel.cpp" ^
   "%~dp0src\switcher_ui_drawing.cpp" ^
   "%~dp0src\switcher_ui_render.cpp" ^
   "%~dp0src\switcher_ui_panel.cpp" ^
   "%~dp0src\switcher_ui_window.cpp" ^
   /Fe:"%~dp0bin\eff_mod_switcher.dll" ^
   /Fo:"%~dp0bin\\" ^
   "%~dp0bin\version.res" ^
   user32.lib gdi32.lib gdiplus.lib ole32.lib bcrypt.lib
if errorlevel 1 exit /b 1

echo Building eff_mod_switcher_preview.exe ...
cl /nologo /std:c++17 /O2 /MT /utf-8 /EHsc ^
   "%~dp0src\preview_main.cpp" ^
   "%~dp0src\eff_control_api.cpp" ^
   "%~dp0src\eff_hotkey_bridge.cpp" ^
   "%~dp0src\switcher_manager_activation.cpp" ^
   "%~dp0src\switcher_manager_control.cpp" ^
   "%~dp0src\switcher_manager_files.cpp" ^
   "%~dp0src\switcher_manager_ini.cpp" ^
   "%~dp0src\switcher_manager_scan.cpp" ^
   "%~dp0src\switcher_panel.cpp" ^
   "%~dp0src\switcher_ui_drawing.cpp" ^
   "%~dp0src\switcher_ui_render.cpp" ^
   "%~dp0src\switcher_ui_panel.cpp" ^
   "%~dp0src\switcher_ui_window.cpp" ^
   /Fe:"%~dp0bin\eff_mod_switcher_preview.exe" ^
   /Fo:"%~dp0bin\\" ^
   user32.lib gdi32.lib gdiplus.lib ole32.lib bcrypt.lib
if errorlevel 1 exit /b 1

echo Building test_core.exe (offline regression harness) ...
cl /nologo /std:c++17 /O2 /MT /utf-8 /EHsc ^
   "%~dp0src\test_core.cpp" ^
   "%~dp0src\eff_control_api.cpp" ^
   "%~dp0src\eff_hotkey_bridge.cpp" ^
   "%~dp0src\switcher_manager_activation.cpp" ^
   "%~dp0src\switcher_manager_control.cpp" ^
   "%~dp0src\switcher_manager_files.cpp" ^
   "%~dp0src\switcher_manager_ini.cpp" ^
   "%~dp0src\switcher_manager_scan.cpp" ^
   "%~dp0src\switcher_panel.cpp" ^
   /Fe:"%~dp0bin\test_core.exe" ^
   /Fo:"%~dp0bin\\" ^
   user32.lib gdi32.lib gdiplus.lib ole32.lib bcrypt.lib
if errorlevel 1 exit /b 1

"%~dp0bin\test_core.exe"
if errorlevel 1 (
    echo TESTS_FAILED
    exit /b 1
)

echo BUILD_OK
