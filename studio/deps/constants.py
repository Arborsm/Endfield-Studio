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
EFF_ADDON_REVISION = '44973f793f2662b7eebe98e28076d7d0ffcd2c2d'
EFF_ADDON_CONTINUOUS_URL = f'https://github.com/{EFF_ADDON_REPO}/releases/download/continuous/EFF_Blender_main-{EFF_ADDON_REVISION}.zip'
EFF_ADDON_URL = EFF_ADDON_CONTINUOUS_URL
EFF_ADDON_SHA256 = 'a6207c2241e59771fd9d15cda86ca23bee97321ddb3320eda5176d87b7cde181'
#: Highest INI script version this pipeline can emit (per-package: packages
#: that only use v2 material bindings stay at ``script_version=2``; surface
#: rules, spring dissolve and extended renderer rules upgrade to 3).  The
#: shared native tools must support the v3 syntax Studio can write.
EFF_ADDON_INI_SCRIPT_VERSION = 3
#: Minimum EFF runtime release.  v2.0.41 carries EFFMESH v7, LZ4 128KiB,
#: ACL morph compression, v2.0.39 INI-driven 3D [Interact*] triggers & culling,
#: v2.0.40 combat micro-stutter fixes, and v2.0.41 WARP panel recovery + opt-in
#: top-level NTFS mod junction support.
EFF_MIN_RUNTIME_VERSION = 'v2.0.41'
#: Minimum EFF shared native tools framework release (v2.0.41 matches runtime
#: v2.0.41 and carries updated script_version=3 [Interact*] validation).
EFF_MIN_NATIVE_TOOLS_VERSION = 'v2.0.41'
BEM_TOOLS_REPO = 'Dr-hydra/Better-Endfield'
BEM_TOOLS_VERSION = '1.7.6'
#: Digest of the current upstream ``BEM-Tools-1.7.6-win-x64.zip`` asset. The
#: installer prefers the digest GitHub advertises per release asset, because
#: upstream rebuilds the same BEM-Tools version with different bytes; this
#: constant is only the fallback when asset metadata is unavailable.
BEM_TOOLS_WIN64_SHA256 = '2b5ccc17a034ae3540e4cca83fa38b9804dd323440f833f7a0dd526ed9882f9a'
BE_RUNTIME_REPO = 'Dr-hydra/Better-Endfield'
XXMI_REPO = 'SpectrumQT/XXMI-Launcher'
