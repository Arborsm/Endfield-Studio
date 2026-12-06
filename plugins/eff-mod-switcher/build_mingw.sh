#!/usr/bin/env bash
# Build the Windows plugin DLL/test harness from Linux with MinGW-w64.
# MSVC remains the reference build; this path lets Linux checkouts produce and
# regression-test the plugin without a Visual Studio installation.
set -euo pipefail
cd "$(dirname "$0")"
CXX="${CXX:-x86_64-w64-mingw32-g++}"
WINDRES="${WINDRES:-x86_64-w64-mingw32-windres}"
PYTHON="${PYTHON:-python3}"
COMMON=(
  -std=c++17 -O2 -municode -static -static-libgcc -static-libstdc++
)
LIBS=(
  -luser32 -lgdi32 -lgdiplus -lole32 -lbcrypt
)
SOURCES=(
  src/eff_control_api.cpp src/eff_hotkey_bridge.cpp
  src/switcher_manager_activation.cpp src/switcher_manager_control.cpp
  src/switcher_manager_files.cpp src/switcher_manager_ini.cpp
  src/switcher_manager_scan.cpp
)
mkdir -p bin
"$PYTHON" generate_version.py
"$WINDRES" -O coff -I bin -i bin/version.rc -o bin/version.o
"$CXX" -std=c++17 -O2 -shared -static-libgcc -static-libstdc++ \
  -Ibin -o bin/eff_mod_switcher.dll \
  src/eff_mod_switcher.cpp src/switcher_ui_drawing.cpp \
  src/switcher_ui_render.cpp src/switcher_ui_window.cpp \
  "${SOURCES[@]}" bin/version.o "${LIBS[@]}"
"$CXX" "${COMMON[@]}" -o /tmp/test_manifest.exe \
  src/test_manifest.cpp "${SOURCES[@]}" "${LIBS[@]}"
echo "built bin/eff_mod_switcher.dll and /tmp/test_manifest.exe"
