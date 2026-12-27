#!/usr/bin/env bash
# Convenience launcher for the portable Linux build.
#
# Reuses a migrated Windows toolchain and the game's Wine prefix when the
# corresponding variables are not already set, then starts the Tauri host.
# Everything it finds is optional: without results the host falls back to
# downloading its own toolchain and to automatic prefix discovery.
set -u

readonly APP_BINARY_NAME="Endfield-Studio"
readonly LEGACY_BINARY_NAME="Endfield-EFF-Studio"
readonly ARCHIVE_NAME="native-tools.zip"
readonly ARCHIVE_SHA256_NAME="native-tools.zip.sha256"

# Returns 0 when the given tool directory contains extracted nativepack DLLs.
have_nativepack() {
  local dir="${1}"
  [[ -f "${dir}/nativepack/eff_author_assets.dll" \
    && -f "${dir}/nativepack/eff_author_core.dll" ]]
}

# Resolves optional offline/Wine environment defaults and launches the host.
main() {
  local here
  here="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
  readonly here

  local app="${here}/${APP_BINARY_NAME}"
  if [[ ! -x "${app}" && -x "${here}/${LEGACY_BINARY_NAME}" ]]; then
    app="${here}/${LEGACY_BINARY_NAME}"
  fi
  readonly app

  if [[ ! -x "${app}" ]]; then
    echo "error: ${APP_BINARY_NAME} binary not found next to ${0}" >&2
    exit 1
  fi

  # Offline seed: a pre-downloaded shared-tools archive shipped next to the app.
  local archive_path="${here}/${ARCHIVE_NAME}"
  local sha256_path="${here}/${ARCHIVE_SHA256_NAME}"
  if [[ -z "${EFMI2EFF_NATIVE_TOOLS_ARCHIVE:-}" \
      && -f "${archive_path}" \
      && -f "${sha256_path}" ]]; then
    export EFMI2EFF_NATIVE_TOOLS_ARCHIVE="${archive_path}"
    local native_sha256
    native_sha256="$(tr -d '[:space:]' < "${sha256_path}")"
    export EFMI2EFF_NATIVE_TOOLS_SHA256="${native_sha256}"
    echo "[launcher] offline native tools: ${EFMI2EFF_NATIVE_TOOLS_ARCHIVE}"
  fi

  if [[ -z "${EFMI2EFF_DEPS_DIR:-}" ]]; then
    local root
    for root in "${HOME}"/Games/* "${HOME}"/games/* \
        "${HOME}/.local/share"/Endfield-*; do
      [[ -d "${root}" ]] || continue
      # Frozen data roots keep dependencies/ directly under the data root; the
      # bare dependencies/ form is the legacy portable layout.
      local deps_root
      for deps_root in "${root}/data/dependencies" "${root}/dependencies"; do
        local tools_root="${deps_root}/eff-resources/tools"
        [[ -d "${tools_root}" ]] || continue
        local tools
        for tools in "${tools_root}"/*; do
          if [[ -d "${tools}" ]] && have_nativepack "${tools}"; then
            export EFMI2EFF_DEPS_DIR="${deps_root}"
            echo "[launcher] EFMI2EFF_DEPS_DIR=${EFMI2EFF_DEPS_DIR}"
            break 3
          fi
        done
      done
    done
  fi

  if [[ -z "${WINEPREFIX:-}" && -z "${EFMI_WINE_PREFIX:-}" ]]; then
    local prefix
    for prefix in "${HOME}/.wine" "${HOME}"/Games/* "${HOME}"/games/*; do
      [[ -d "${prefix}/drive_c" ]] || continue
      local games_glob
      games_glob="$(compgen -G "${prefix}/drive_c/*/games/*" || true)"
      if [[ -d "${prefix}/drive_c/Program Files/Hypergryph Launcher/games" \
          || -d "${prefix}/drive_c/Program Files/GRYPHLINK/games" \
          || -n "${games_glob}" ]]; then
        export WINEPREFIX="${prefix}"
        echo "[launcher] WINEPREFIX=${WINEPREFIX}"
        break
      fi
    done
  fi

  exec "${app}" "$@"
}

main "$@"
