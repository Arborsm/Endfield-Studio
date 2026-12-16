"""Pinned dependency versions and download metadata."""

BLENDER_VERSION = '5.2.5'
BLENDER_URL = f'https://download.blender.org/release/Blender5.2/blender-{BLENDER_VERSION}-windows-x64.zip'
BLENDER_SHA256 = '1fad54a676c3bb08fdcb5a2ae1eaaf02f8c492af02bd5ca292bcdbb28b6bb29a'
ANIMESTUDIO_VERSION = '1.9.9'
ANIMESTUDIO_URL = f'https://github.com/ssice-a/AnimeStudio/releases/download/v{ANIMESTUDIO_VERSION}/AnimeStudio_v{ANIMESTUDIO_VERSION}_net10.0-windows.zip'
ANIMESTUDIO_SHA256 = '38a9c6b39535cf4695e106a4819a230f77949a3e726aae2e34a0ddc1106e8a8d'
# EFF_Blender is pinned, not tracked. A continuous feed is only accepted when its
# revision and SHA256 equal these values, and EFF_ADDON_URL is the only archive
# this Studio downloads and installs.
EFF_ADDON_VERSION = '0.50.43'
EFF_ADDON_REVISION = '1497558c10edd9129f2acdf5c7b0efd75c88aea7'
EFF_ADDON_URL = f'https://github.com/ssice-a/EFF-blender/releases/download/continuous/EFF_Blender_main-{EFF_ADDON_REVISION}.zip'
EFF_ADDON_SHA256 = 'd5253b412eb0bc47529213379fb0ca31cad2d26dd862126c955be57330862d91'
#: Highest INI script version this pipeline can emit (per-package: packages
#: that only use v2 material bindings stay at ``script_version=2``; surface
#: rules, spring dissolve and extended renderer rules upgrade to 3).  The
#: pinned EFF_Blender still emits v2, but the shared native tools must support
#: the v3 syntax Studio can write.
EFF_ADDON_INI_SCRIPT_VERSION = 3
#: Minimum EFF runtime release.  v2.0.31 accepts ``script_version`` 1, 2 and 3
#: (``ReadScriptVersion`` in ``src/eiem_control_program.h``) and carries the
#: complete #19/#26 dash material-controller sync (sheer ``_BaseColor.a``
#: sliders & lazy color-variant persistence) plus the #24/#27 crash fixes.
EFF_MIN_RUNTIME_VERSION = 'v2.0.31'
BEM_TOOLS_REPO = 'Dr-hydra/Better-Endfield'
BEM_TOOLS_VERSION = '1.7.3'
BE_RUNTIME_REPO = 'Dr-hydra/Better-Endfield'
XXMI_REPO = 'SpectrumQT/XXMI-Launcher'
