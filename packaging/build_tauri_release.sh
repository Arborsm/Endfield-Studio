#!/usr/bin/env bash
# Portable Linux release assembly (the shell counterpart of
# build_tauri_release.ps1).
#
# Produces a portable directory with:
#   Endfield-Studio                                Tauri host (the shell)
#   studio_backend-<target-triple>                 frozen JSON-RPC sidecar
#   efmi2eff-cli                                   conversion CLI
# plus the resource tree (studio/, locales/, config/, assets/, plugins/,
# addon-scripts/, docs). User data (dependencies/, inputs/,
# outputs/, work/) is not part of the package.
#
# Requirements: python3 with requirements.txt installed, pnpm, rustup/cargo,
# and the Tauri Linux build dependencies (libwebkit2gtk-4.1-dev, libgtk-3-dev,
# libsoup-3.0-dev, librsvg2-dev). See docs/linux.md.
#
# Usage:
#   packaging/build_tauri_release.sh [--version X.Y.Z] [--output DIR] [--zip]
#                                    [--skip-freeze] [--skip-frontend]
#                                    [--skip-plugin] [--clean-data]
#                                    [--seed-native-tools ZIP]
#
# --seed-native-tools bundles a pre-downloaded EFF shared-tools archive and its
# SHA256 next to the launcher; Endfield-Studio.sh then exports
# EFMI2EFF_NATIVE_TOOLS_ARCHIVE/_SHA256 so the first dependency install works
# offline.
#
# Rebuilding into an existing portable directory keeps legacy user data
# (dependencies/, inputs/, outputs/, work/, cache/, reports/) unless
# --clean-data is given. Fresh installs use the fixed per-user application-data
# root instead; old directories are preserved only so individual dependencies
# can be reused or copied manually.
#
# The in-game overlay DLL (plugins/eff-mod-switcher/bin/eff_mod_switcher.dll)
# is a Windows binary loaded by the game process; it is shipped as-is and must
# be rebuilt on Windows (build.bat) when its sources change.
set -euo pipefail

readonly BACKEND_SPEC="packaging/studio-backend.spec"
readonly CLI_SPEC="packaging/efmi2eff-cli.spec"
readonly SWITCHER_DLL="plugins/eff-mod-switcher/bin/eff_mod_switcher.dll"
readonly HOST_BIN="apps/studio-desktop/src-tauri/target/release/studio-desktop"
readonly PREVIEW_ADDON="plugins/blender-preview/eff_preview_materials.py"
readonly LAUNCHER_SCRIPT="packaging/linux-launcher.sh"
readonly BUILD_DIR="artifacts/build"
readonly DIST_DIR="artifacts/dist"
readonly RELEASE_DIR="artifacts/release"
readonly -a DATA_DIRS=(
  dependencies
  inputs
  outputs
  work
  cache
  reports
)

# Prints the script header usage text and exits with the given code.
usage() {
  local exit_code="${1:-0}"
  sed -n '2,31p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  exit "${exit_code}"
}

# Copies a directory tree while excluding bytecode caches and zip archives.
copy_tree() {
  local src="${1}"
  local dst="${2}"
  mkdir -p "${dst}"
  tar -C "${src}" \
    --exclude '.git' \
    --exclude '__pycache__' \
    --exclude '*.pyc' \
    --exclude '*.zip' \
    -cf - . | tar -C "${dst}" -xf -
}

# Prints the Rust-style Linux target triple for the host architecture.
detect_target_triple() {
  local py_bin="${1}"
  "${py_bin}" - <<'PY'
import platform
machine = platform.machine().lower()
arch_map = {
    'x86_64': 'x86_64',
    'amd64': 'x86_64',
    'aarch64': 'aarch64',
    'arm64': 'aarch64',
}
arch = arch_map.get(machine, machine)
print(f'{arch}-unknown-linux-gnu')
PY
}

# Parses CLI flags, freezes sidecar/CLI binaries, and assembles the release.
main() {
  local version=""
  local output=""
  local zip_flag=0
  local skip_freeze=0
  local skip_frontend=0
  local skip_plugin=0
  local clean_data=0
  local seed_native_tools=""
  local addon_source="${EFF_ADDON_SOURCE:-}"

  while [[ $# -gt 0 ]]; do
    case "${1}" in
      --version)
        version="${2:?}"
        shift 2
        ;;
      --output)
        output="${2:?}"
        shift 2
        ;;
      --addon-source)
        addon_source="${2:?}"
        shift 2
        ;;
      --zip)
        zip_flag=1
        shift
        ;;
      --skip-freeze)
        skip_freeze=1
        shift
        ;;
      --skip-frontend)
        skip_frontend=1
        shift
        ;;
      --skip-plugin)
        skip_plugin=1
        shift
        ;;
      --clean-data)
        clean_data=1
        shift
        ;;
      --seed-native-tools)
        seed_native_tools="${2:?}"
        shift 2
        ;;
      -h|--help)
        usage 0
        ;;
      *)
        echo "unknown option: ${1}" >&2
        usage 2
        ;;
    esac
  done

  local root
  root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
  readonly root
  cd "${root}"

  local py="${PYTHON:-python3}"
  if [[ -x ".venv/bin/python" ]] \
      && .venv/bin/python -c 'import PyInstaller' >/dev/null 2>&1; then
    py=".venv/bin/python"
  fi
  readonly py

  if [[ -z "${version}" ]]; then
    version="$(
      "${py}" -c 'from studio.version import APP_VERSION; print(APP_VERSION)' \
        | tr -d '[:space:]'
    )"
  fi
  readonly version

  local pkg
  pkg="$(
    "${py}" -c 'from studio.version import PACKAGE_NAME; print(PACKAGE_NAME)' \
      | tr -d '[:space:]'
  )"
  readonly pkg

  local target_triple
  target_triple="$(detect_target_triple "${py}")"
  readonly target_triple

  if [[ -z "${output}" ]]; then
    output="${RELEASE_DIR}/${pkg}-v${version}-linux-x64-tauri"
  fi
  readonly output

  echo "=== Version ${version}, package ${pkg}, target ${target_triple} ==="

  if [[ "${skip_plugin}" -eq 0 && ! -f "${SWITCHER_DLL}" ]]; then
    echo "error: bundled plugin DLL not found: ${SWITCHER_DLL}" >&2
    exit 1
  fi

  if [[ ! -f "studio/native/libAnimeStudio.ACL.DB.so" \
      && -f "scripts/build/build_acl_db_linux.sh" ]]; then
    echo "=== Building native Linux libAnimeStudio.ACL.DB.so ==="
    bash scripts/build/build_acl_db_linux.sh
  fi

  # Auto-LOD simplifier; built from the vendored meshoptimizer sources (no
  # submodule needed). Shipped by the freeze specs via studio/native/.
  if [[ ! -f "studio/native/libeff_meshopt.so" && -x "plugins/eff-meshopt/build.sh" ]]; then
    echo "=== Building native Linux libeff_meshopt.so ==="
    bash plugins/eff-meshopt/build.sh
  fi

  if [[ "${skip_freeze}" -eq 0 ]]; then
    echo "=== Freezing studio_backend ==="
    "${py}" -m PyInstaller --noconfirm --clean \
      --distpath "${DIST_DIR}" --workpath "${BUILD_DIR}" "${BACKEND_SPEC}"
    echo "=== Freezing efmi2eff-cli ==="
    "${py}" -m PyInstaller --noconfirm --clean \
      --distpath "${DIST_DIR}" --workpath "${BUILD_DIR}" "${CLI_SPEC}"
  fi

  if [[ "${skip_frontend}" -eq 0 ]]; then
    echo "=== Building Tauri host (release, no bundle) ==="
    (cd apps/studio-desktop && pnpm exec tauri build --no-bundle)
  else
    echo "=== Skipping Tauri rebuild; reusing existing release binary ==="
  fi
  if [[ ! -f "${HOST_BIN}" ]]; then
    echo "error: Tauri host binary missing: ${HOST_BIN}" >&2
    exit 1
  fi

  echo "=== Assembling portable layout at ${output} ==="
  mkdir -p "${output}"
  # Older portable layouts may keep user data inside the output directory;
  # only the program files below are owned by this script.
  local dir
  if [[ "${clean_data}" -eq 1 ]]; then
    for dir in "${DATA_DIRS[@]}"; do
      rm -rf "${output:?}/${dir}"
    done
  else
    for dir in "${DATA_DIRS[@]}"; do
      if [[ -d "${output}/${dir}" ]]; then
        echo "    preserving user data: ${dir}/"
      fi
    done
  fi
  rm -f \
    "${output}/${pkg}" \
    "${output}/studio_backend" \
    "${output}/studio_backend-"* \
    "${output}/efmi2eff-cli"
  rm -rf \
    "${output}/studio" \
    "${output}/tools" \
    "${output}/locales" \
    "${output}/config" \
    "${output}/assets" \
    "${output}/blender_addons" \
    "${output}/plugins" \
    "${output}/reference" \
    "${output}/upstream/EFF-blender" \
    "${output}/docs"

  cp -f "${HOST_BIN}" "${output}/${pkg}"
  cp -f "${DIST_DIR}/studio_backend" "${output}/studio_backend-${target_triple}"
  cp -f "${DIST_DIR}/studio_backend" "${output}/studio_backend"
  cp -f "${DIST_DIR}/efmi2eff-cli" "${output}/efmi2eff-cli"
  chmod +x \
    "${output}/${pkg}" \
    "${output}/studio_backend-${target_triple}" \
    "${output}/studio_backend" \
    "${output}/efmi2eff-cli"

  if [[ -f "${LAUNCHER_SCRIPT}" ]]; then
    cp -f "${LAUNCHER_SCRIPT}" "${output}/${pkg}.sh"
    chmod +x "${output}/${pkg}.sh"
  fi

  if [[ -n "${seed_native_tools}" ]]; then
    if [[ ! -f "${seed_native_tools}" ]]; then
      echo "error: --seed-native-tools not found: ${seed_native_tools}" >&2
      exit 1
    fi
    local tools_zip="${output}/native-tools.zip"
    local tools_sha="${output}/native-tools.zip.sha256"
    cp -f "${seed_native_tools}" "${tools_zip}"
    if command -v sha256sum >/dev/null; then
      sha256sum "${tools_zip}" | awk '{print $1}' > "${tools_sha}"
    else
      shasum -a 256 "${tools_zip}" | awk '{print $1}' > "${tools_sha}"
    fi
    local digest
    digest="$(cat "${tools_sha}")"
    echo "    seeded native tools: native-tools.zip (${digest})"
  fi

  for dir in studio locales config; do
    if [[ -d "${dir}" ]]; then
      copy_tree "${dir}" "${output}/${dir}"
    fi
  done

  mkdir -p "${output}/assets"
  cp -f assets/app_icon.svg assets/app_icon.ico "${output}/assets/" \
    2>/dev/null || true
  if [[ -d assets/character_icons ]]; then
    copy_tree assets/character_icons "${output}/assets/character_icons"
  fi

  if [[ "${skip_plugin}" -eq 0 ]]; then
    mkdir -p "${output}/plugins/eff-mod-switcher/bin"
    cp -f "${SWITCHER_DLL}" "${output}/plugins/eff-mod-switcher/bin/"
    if [[ -f plugins/eff-mod-switcher/README.md ]]; then
      cp -f plugins/eff-mod-switcher/README.md \
        "${output}/plugins/eff-mod-switcher/"
    fi
  fi

  if [[ -d plugins/blender-preview ]]; then
    copy_tree plugins/blender-preview "${output}/plugins/blender-preview"
    if [[ -f "${PREVIEW_ADDON}" ]]; then
      local addon_zip="${output}/plugins/blender-preview/eff_preview_materials_addon.zip"
      rm -f "${addon_zip}"
      "${py}" scripts/build/make_zip.py "${PREVIEW_ADDON}" "${addon_zip}"
    fi
  fi

  if [[ -f upstream/EFF-blender/eiem_format.py ]]; then
    copy_tree upstream/EFF-blender "${output}/upstream/EFF-blender"
  fi

  if [[ -z "${addon_source}" ]]; then
    local data_root="${ENDFIELD_STUDIO_DATA_ROOT:-${EFMI2EFF_DATA_ROOT:-${root}/data}}"
    local deps_dir="${ENDFIELD_STUDIO_DEPS_DIR:-${EFMI2EFF_DEPS_DIR:-}}"
    local candidate
    for candidate in \
        "${deps_dir:+${deps_dir}/addon-scripts/addons/EFF_Blender}" \
        "${data_root}/dependencies/addon-scripts/addons/EFF_Blender"; do
      if [[ -n "${candidate}" && -d "${candidate}" ]]; then
        addon_source="${candidate}"
        break
      fi
    done
  fi
  if [[ -n "${addon_source}" && -d "${addon_source}" ]]; then
    copy_tree "${addon_source}" "${output}/addon-scripts/addons/EFF_Blender"
  fi

  local file
  for file in README.md README.zh-CN.md CHANGELOG.md LICENSE; do
    if [[ -f "${file}" ]]; then
      cp -f "${file}" "${output}/"
    fi
  done
  if [[ -d docs ]]; then
    copy_tree docs "${output}/docs"
  fi

  if [[ "${zip_flag}" -eq 1 ]]; then
    # Resolve to an absolute path first: zip runs after `cd` into the output's
    # parent, so a relative "${output}.zip" would be looked up twice.
    local output_dir
    output_dir="$(cd "$(dirname "${output}")" && pwd)"
    local output_base
    output_base="$(basename "${output}")"
    local zip_path="${output_dir}/${output_base}.zip"
    rm -f "${zip_path}"
    (
      cd "${output_dir}" \
        && zip -q -9 -r "${output_base}.zip" "${output_base}"
    )
    echo "ZIP_WRITTEN ${zip_path}"
  fi

  echo "RELEASE_WRITTEN ${output}"
}

main "$@"
