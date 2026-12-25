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
  -std=c++17 -O2 -Ibin
)
LIBS=(
  -luser32 -lgdi32 -lgdiplus -lole32 -lbcrypt
)
SOURCES=(
  src/eff_control_api.cpp src/eff_hotkey_bridge.cpp
  src/switcher_manager_activation.cpp src/switcher_manager_control.cpp
  src/switcher_manager_files.cpp src/switcher_manager_ini.cpp
  src/switcher_manager_scan.cpp src/switcher_panel.cpp
)
mkdir -p bin
"$PYTHON" generate_version.py
"$WINDRES" -O coff -I bin -i bin/version.rc -o bin/version.o
UI=(src/switcher_ui_{drawing,render,panel,window}.cpp)
# Compile the common units once for all four targets. No libwinpthread DLL
# should be needed on a Windows installation without the cross toolchain.
compile() {
  "$CXX" "${COMMON[@]}" -c "$1" -o "bin/$(basename "${1%.cpp}").o"
}
objects=()
ui_objects=()
for file in "${SOURCES[@]}"; do
  compile "$file"
  objects+=("bin/$(basename "${file%.cpp}").o")
done
for file in "${UI[@]}"; do
  compile "$file"
  ui_objects+=("bin/$(basename "${file%.cpp}").o")
done
"$CXX" "${COMMON[@]}" -shared -static -o bin/eff_mod_switcher.dll src/eff_mod_switcher.cpp \
  "${ui_objects[@]}" "${objects[@]}" bin/version.o "${LIBS[@]}"
"$CXX" "${COMMON[@]}" -municode -static -o bin/preview.exe src/preview_main.cpp \
  "${ui_objects[@]}" "${objects[@]}" "${LIBS[@]}"
for test in test_core test_manifest; do
  "$CXX" "${COMMON[@]}" -municode -static -o "bin/$test.exe" "src/$test.cpp" "${objects[@]}" "${LIBS[@]}"
done
echo "built bin/{eff_mod_switcher.dll,preview.exe,test_core.exe,test_manifest.exe}"
