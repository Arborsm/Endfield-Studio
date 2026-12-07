#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="${SCRIPT_DIR}/../../studio/native"
mkdir -p "${OUT_DIR}"

CXX="${CXX:-g++}"
echo "Building libeff_meshopt.so (meshoptimizer v1.3) with ${CXX} ..."
"${CXX}" -std=c++17 -O2 -fPIC -shared \
  -I"${SCRIPT_DIR}/third_party/meshoptimizer" \
  "${SCRIPT_DIR}/src/eff_meshopt.cpp" \
  "${SCRIPT_DIR}/third_party/meshoptimizer/simplifier.cpp" \
  "${SCRIPT_DIR}/third_party/meshoptimizer/indexgenerator.cpp" \
  -o "${OUT_DIR}/libeff_meshopt.so"

echo "Built ${OUT_DIR}/libeff_meshopt.so successfully."
