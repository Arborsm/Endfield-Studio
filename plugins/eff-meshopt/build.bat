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

set "OUT_DIR=%~dp0..\..\studio\native"
set "OBJ_DIR=%~dp0obj"
if not exist "%OUT_DIR%" mkdir "%OUT_DIR%"
if not exist "%OBJ_DIR%" mkdir "%OBJ_DIR%"

echo Building eff_meshopt.dll (meshoptimizer v1.3) ...
cl /nologo /std:c++17 /O2 /MT /utf-8 /EHsc /LD ^
   /I"%~dp0third_party\meshoptimizer" ^
   "%~dp0src\eff_meshopt.cpp" ^
   "%~dp0third_party\meshoptimizer\simplifier.cpp" ^
   "%~dp0third_party\meshoptimizer\indexgenerator.cpp" ^
   /Fe:"%OUT_DIR%\eff_meshopt.dll" ^
   /Fo:"%OBJ_DIR%\\"
if errorlevel 1 exit /b 1

del /q "%OUT_DIR%\eff_meshopt.lib" "%OUT_DIR%\eff_meshopt.exp" >nul 2>&1
echo Built %OUT_DIR%\eff_meshopt.dll successfully.
