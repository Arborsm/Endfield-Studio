#!/usr/bin/env bash
# Build native Linux shared library for AnimeStudio.ACL.DB (used by
# studio/core/animestudio_runtime.py for offline local animation decoding).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
ACL_DIR="${ROOT_DIR}/reference/upstream/AnimeStudio/AnimeStudio.ACL/AnimeStudio.ACL.DB"
OUT_DIR="${ROOT_DIR}/studio/native"

if [[ ! -f "${ACL_DIR}/dllmain.cpp" ]]; then
  echo "error: AnimeStudio.ACL.DB sources not found at ${ACL_DIR}" >&2
  echo "hint: initialize git submodules (git submodule update --init reference/upstream/AnimeStudio)" >&2
  exit 1
fi

mkdir -p "${OUT_DIR}"

CXX="${CXX:-g++}"
EXTRA_FLAGS=()
# GCC 15+ turns uninstantiated template member checks into -Wtemplate-body errors
# inside upstream ACL headers; disable that warning when supported.
if "${CXX}" -Wno-template-body -x c++ -fsyntax-only /dev/null >/dev/null 2>&1; then
  EXTRA_FLAGS+=("-Wno-template-body")
fi

echo "Building libAnimeStudio.ACL.DB.so with ${CXX} ..."
"${CXX}" -std=c++17 -O2 -fPIC -shared \
  "${EXTRA_FLAGS[@]}" \
  -I"${ACL_DIR}" \
  -I"${ACL_DIR}/acl/includes" \
  -I"${ACL_DIR}/rtm/includes" \
  "${ACL_DIR}/dllmain.cpp" \
  -o "${OUT_DIR}/libAnimeStudio.ACL.DB.so"

echo "Built ${OUT_DIR}/libAnimeStudio.ACL.DB.so successfully."
