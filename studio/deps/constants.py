"""Pinned dependency versions and download metadata."""

BLENDER_VERSION = '5.2.5'
BLENDER_URL = f'https://download.blender.org/release/Blender5.2/blender-{BLENDER_VERSION}-windows-x64.zip'
BLENDER_SHA256 = '1fad54a676c3bb08fdcb5a2ae1eaaf02f8c492af02bd5ca292bcdbb28b6bb29a'
ANIMESTUDIO_REPO = 'ssice-a/AnimeStudio'
ANIMESTUDIO_VERSION = '1.9.10'
ANIMESTUDIO_URL = f'https://github.com/{ANIMESTUDIO_REPO}/releases/download/v{ANIMESTUDIO_VERSION}/AnimeStudio_v{ANIMESTUDIO_VERSION}_net10.0-windows.zip'
ANIMESTUDIO_SHA256 = 'e2e80dc1a9f7cb88c558b3d0e8abd95762c370ea52a7da4b054352e27d668c89'
#: Minimum AnimeStudio version whose character ``.eff`` source packages remain
#: compatible without regeneration (1.9.10 only pruned unused TypeTree entries
#: in effect packages + Naraka fixes).
MIN_CHARACTER_SOURCE_ANIMESTUDIO_VERSION = '1.9.9'
# EFF_Blender is pinned to an immutable release archive (falling back to the
# matching pinned continuous archive), strictly verified by EFF_ADDON_SHA256.
EFF_REPO = 'ssice-a/EFF'
EFF_ADDON_REPO = 'ssice-a/EFF-blender'
EFF_ADDON_VERSION = '0.50.44'
EFF_ADDON_REVISION = '30ca8c492620a019e3eb09f03677ac089fe294c8'
EFF_ADDON_URL = f'https://github.com/{EFF_ADDON_REPO}/releases/download/v{EFF_ADDON_VERSION}/EFF_Blender_v{EFF_ADDON_VERSION}.zip'
EFF_ADDON_CONTINUOUS_URL = f'https://github.com/{EFF_ADDON_REPO}/releases/download/continuous/EFF_Blender_main-{EFF_ADDON_REVISION}.zip'
EFF_ADDON_SHA256 = '85c9bb12213adce2b3021385ce3efd438339898bad4c3186b93fc85ca76fb628'
#: Highest INI script version this pipeline can emit (per-package: packages
#: that only use v2 material bindings stay at ``script_version=2``; surface
#: rules, spring dissolve and extended renderer rules upgrade to 3).  The
#: shared native tools must support the v3 syntax Studio can write.
EFF_ADDON_INI_SCRIPT_VERSION = 3
#: Minimum EFF runtime release.  v2.0.37 carries EFFMESH v7, LZ4 128KiB,
#: ACL morph compression, binary ``controls.effres`` wire-value fixes, and
#: ``script_version`` 1/2/3 support.
EFF_MIN_RUNTIME_VERSION = 'v2.0.37'
#: Minimum EFF shared native tools framework release (v2.0.33+ adds EFFMESH v7,
#: LZ4 128KiB, ACL morph compression & binary ``controls.effres`` wire-value
#: fix; v2.0.37 is the current target).
EFF_MIN_NATIVE_TOOLS_VERSION = 'v2.0.37'
BEM_TOOLS_REPO = 'Dr-hydra/Better-Endfield'
BEM_TOOLS_VERSION = '1.7.5'
BEM_TOOLS_WIN64_SHA256 = '523a5a36aaf8b58b770cd3e548fe73be2054bb2b6bad13881559f462a9e6c41c'
BE_RUNTIME_REPO = 'Dr-hydra/Better-Endfield'
XXMI_REPO = 'SpectrumQT/XXMI-Launcher'
