"""Optional VRAM / Texture Optimizer for EFF Format 3 Mod packages.

Downscales oversized 8K/4K DDS textures and compresses uncompressed RGBA8
textures to hardware-friendly BC formats using texconv.exe.  The planner is a
read-only pass shared by diagnostics and the writer. Estimates are conditional
on the source templates, verified UV layouts and available authoring tools.

Public quality tiers (``tier``):

``smart``     default: never downscales; may compress RGBA8 to BC7 and follows
              the mip policy.  No fidelity loss from resolution.
``strict``    bit-preserving: no re-encode, no resize, no added mips.
``4k``        balanced: caps the longest edge at 4096, never downscales
              graph-protected high-detail textures.
``2k``        VRAM: caps the longest edge at 2048.
``1k``        extreme: caps the longest edge at 1024.
``original``  no texture changes at all.

``lossless`` / ``tight4k`` remain accepted as aliases of ``strict`` / ``4k``.

Mip policies (``mip_policy``):

``auto``   full mip chain only when the actual official source template can
           stream mips (``m_StreamingMipmaps`` on, not readable, external
           pixels, full chain); otherwise keep the exact existing count.
``keep``   exactly the existing level count (nothing is invented).
``full``   full chain down to 1x1 (explicit quality request).
"""
from __future__ import annotations

import argparse
from collections.abc import Callable, Iterable, Mapping
import concurrent.futures
import json
import os
from pathlib import Path
import shutil
import struct
import sys
import tempfile
from typing import Any

from studio import platform_compat as pc
from studio.deps.native_tools import LOCAL_TOOLS_ONLY_ENV
from studio.deps.progress import ensure_utf8_stdio
from studio.deps.resolver import DependencyResolver
from studio.i18n import tr
from studio.paths import data_root as default_data_root, migrate_work_layout, resource_root

BACKUP_DIR_NAME = '.orig_textures_backup'

# DXGI format IDs
DXGI_R8G8B8A8_UNORM = 28
DXGI_R8G8B8A8_UNORM_SRGB = 29
DXGI_BC1_UNORM = 71
DXGI_BC1_UNORM_SRGB = 72
DXGI_BC3_UNORM = 77
DXGI_BC3_UNORM_SRGB = 78
DXGI_BC4_UNORM = 80
DXGI_BC5_SNORM = 84
DXGI_BC5_UNORM = 83
DXGI_BC7_UNORM = 98
DXGI_BC7_UNORM_SRGB = 99
DXGI_B8G8R8A8_UNORM_SRGB = 91
DXGI_B8G8R8X8_UNORM_SRGB = 93
_SRGB_DXGI_FORMATS = frozenset({
    DXGI_R8G8B8A8_UNORM_SRGB,
    DXGI_BC1_UNORM_SRGB,
    DXGI_BC3_UNORM_SRGB,
    DXGI_BC7_UNORM_SRGB,
    DXGI_B8G8R8A8_UNORM_SRGB,
    DXGI_B8G8R8X8_UNORM_SRGB,
})

# Texture quality tiers and their default longest-edge caps.  ``smart`` and
# ``strict`` are resolution-faithful, so they never downscale (cap 0).
TIER_IDS = ('smart', 'strict', '4k', '2k', '1k', 'original')
DEFAULT_TIER = 'smart'
TIER_MAX_DIM: dict[str, int] = {
    'smart': 0,
    'strict': 0,
    '4k': 4096,
    '2k': 2048,
    '1k': 1024,
    'original': 0,
}
LEGACY_TIER_ALIASES = {'lossless': 'strict', 'tight4k': '4k'}
DETAIL_PROTECTED_TIERS = frozenset({'smart', 'strict', '4k'})

MIP_POLICIES = ('auto', 'keep', 'full')
DEFAULT_MIP_POLICY = 'auto'

# Never resize a texture whose longest edge is smaller than this, and never
# produce a longest edge below ``_MIN_TARGET_DIM``.
_MIN_OPTIMIZE_DIM = 64
_MIN_TARGET_DIM = 32

# DDS codec names.  EFF's native loader accepts exactly RGBA8, BC1, BC3, BC4,
# BC5 and BC7 for mod DDS files (``EiemDdsTexture::SupportedFormat``).
_DXGI_CODECS: dict[int, str] = {
    28: 'rgba8',
    29: 'rgba8',
    71: 'bc1',
    72: 'bc1',
    74: 'bc2',
    75: 'bc2',
    77: 'bc3',
    78: 'bc3',
    80: 'bc4',
    81: 'bc4_snorm',
    83: 'bc5',
    84: 'bc5_snorm',
    95: 'bc6h',
    96: 'bc6h',
    98: 'bc7',
    99: 'bc7',
    91: 'bgra8',
    93: 'bgrx8',
}
_FOURCC_CODECS: dict[bytes, str] = {
    b'\x00\x00\x00\x00': '',
    b'DXT1': 'bc1',
    b'DXT2': 'bc2',
    b'DXT3': 'bc2',
    b'DXT4': 'bc3',
    b'DXT5': 'bc3',
    b'ATI1': 'bc4',
    b'BC4U': 'bc4',
    b'BC4S': 'bc4_snorm',
    b'ATI2': 'bc5',
    b'BC5U': 'bc5',
    b'BC5S': 'bc5_snorm',
}
_BC_BLOCK_BYTES: dict[str, int] = {
    'bc1': 8,
    'bc2': 16,
    'bc3': 16,
    'bc4': 8,
    'bc4_snorm': 8,
    'bc5': 16,
    'bc5_snorm': 16,
    'bc6h': 16,
    'bc7': 16,
}
_EFF_CODECS = frozenset({'rgba8', 'bc1', 'bc3', 'bc4', 'bc5', 'bc7'})

# Codecs we are willing to rewrite in place (same block family, no format churn).
_REENCODABLE_CODECS = frozenset({'rgba8', 'bc1', 'bc3', 'bc4', 'bc5', 'bc7'})

_TEMPLATE_MANIFEST_CACHE: dict[tuple[str, int, int], dict[tuple[str, str], dict[str, Any]]] = {}


def find_texconv(root: Path) -> Path | None:
    resolver = DependencyResolver(
        root,
        interactive=False,
        assume_yes=False,
        allow_download=False,
    )
    tools_dir = resolver.find_eff_native_tools()
    if tools_dir:
        cand = tools_dir / 'nativepack' / 'texconv.exe'
        if cand.is_file():
            return cand.resolve()
    if os.environ.get(LOCAL_TOOLS_ONLY_ENV) == '1':
        return None
    which = shutil.which('texconv')
    return Path(which).resolve() if which else None


def _mip_bytes(width: int, height: int, mips: int, codec: str) -> int:
    """Return the pixel payload size of ``mips`` levels for one DDS codec."""
    width, height = int(width), int(height)
    total = 0
    for _ in range(max(1, int(mips))):
        if codec == 'rgba8':
            total += width * height * 4
        else:
            block = _BC_BLOCK_BYTES.get(codec)
            if block is None:
                raise ValueError(f'unsupported codec: {codec}')
            total += max(1, (width + 3) // 4) * max(1, (height + 3) // 4) * block
        width = max(1, width // 2)
        height = max(1, height // 2)
    return total


def _full_mip_count(width: int, height: int) -> int:
    longest = max(int(width), int(height))
    return 1 if longest <= 1 else int(longest).bit_length()


def read_dds_info(path: Path) -> dict[str, Any] | None:
    """Parse a DDS header into dimensions, mip count, codec and payload validity.

    The returned mapping keeps the historical keys (``width``, ``height``,
    ``mips``, ``dxgi``, ``is_bc5``, ``is_bc7``, ``is_uncompressed``,
    ``is_srgb``, ``size``) and adds the codec-level fields the optimizer needs
    (``codec``, ``block_bytes``, ``eff_supported``, ``full_mips``, ``valid``).
    """
    try:
        with path.open('rb') as stream:
            hdr = stream.read(148)
            file_size = os.fstat(stream.fileno()).st_size
    except OSError:
        return None
    if len(hdr) < 128 or hdr[:4] != b'DDS ':
        return None
    header_ok = struct.unpack_from('<I', hdr, 4)[0] == 124
    flags = struct.unpack_from('<I', hdr, 8)[0]
    h, w, _pitch, depth, mips = struct.unpack_from('<IIIII', hdr, 12)
    caps2 = struct.unpack_from('<I', hdr, 112)[0]
    pf_flags, fourcc, rgb_bits = struct.unpack_from('<I4sI', hdr, 80)
    is_dx10 = fourcc == b'DX10' and len(hdr) >= 148
    dxgi = struct.unpack_from('<I', hdr, 128)[0] if is_dx10 else 0

    codec = 'unknown'
    if is_dx10:
        codec = _DXGI_CODECS.get(int(dxgi), 'unknown')
    elif fourcc in _FOURCC_CODECS and _FOURCC_CODECS[fourcc]:
        codec = _FOURCC_CODECS[fourcc]
    elif fourcc == b'\x00\x00\x00\x00' and pf_flags & 0x40:
        if int(rgb_bits) == 32:
            codec = 'rgba8'
        elif int(rgb_bits) == 24:
            codec = 'rgb8'

    mips = max(1, int(mips))
    full_mips = _full_mip_count(w, h) if w and h else 1
    structure_ok = (
        bool(header_ok)
        and bool(w)
        and bool(h)
        and w <= 16384
        and h <= 16384
        and not flags & 0x800000
        and not caps2
        and int(depth) <= 1
        and mips <= full_mips
        and (flags & 0x1007) == 0x1007
    )
    expected: int | None = None
    if codec in _BC_BLOCK_BYTES or codec == 'rgba8':
        try:
            expected = (148 if is_dx10 else 128) + _mip_bytes(w, h, mips, codec)
        except ValueError:
            expected = None
    if is_dx10:
        dimension, misc, layers, alpha = struct.unpack_from('<4I', hdr, 132)
        structure_ok = structure_ok and dimension == 3 and not misc and layers == 1 and alpha <= 4
    elif codec == 'rgba8':
        structure_ok = structure_ok and struct.unpack_from('<4I', hdr, 92) == (255, 65280, 16711680, 4278190080)
    valid = bool(structure_ok and expected is not None and expected == int(file_size))
    eff_supported = bool(valid and codec in _EFF_CODECS)
    return {
        'width': int(w),
        'height': int(h),
        'mips': mips,
        'dxgi': int(dxgi),
        'is_bc5': codec == 'bc5',
        'is_bc7': codec == 'bc7',
        'is_uncompressed': codec == 'rgba8',
        'is_srgb': int(dxgi) in _SRGB_DXGI_FORMATS,
        'size': int(file_size),
        'codec': codec,
        'block_bytes': _BC_BLOCK_BYTES.get(codec, 4 if codec == 'rgba8' else 0),
        'eff_supported': eff_supported,
        'full_mips': full_mips,
        'valid': valid,
    }


def texconv_png_decode_format(path: Path) -> str:
    """Return an explicit RGBA8 DXGI format for ``texconv -ft png``.

    WIC's PNG encoder rejects non-RGBA intermediate formats such as ``R8G8_UNORM``
    (produced when decompressing ``BC5_UNORM`` / ``BC5_SNORM`` normal maps) with
    ``0x80070032`` (``ERROR_NOT_SUPPORTED``). Passing ``-f R8G8B8A8_UNORM`` for
    linear inputs and ``-f R8G8B8A8_UNORM_SRGB`` for sRGB inputs guarantees WIC
    compatibility without unwanted gamma conversion.
    """
    info = read_dds_info(path)
    if info and info.get('is_srgb'):
        return 'R8G8B8A8_UNORM_SRGB'
    return 'R8G8B8A8_UNORM'


def _normalize_rel(rel: str | Path) -> str:
    return str(rel).replace('\\', '/').strip().lower()


def _package_ini_path(root: Path) -> Path | None:
    return next((p for name in ('mod.ini', 'mod.ini.off') if (p := Path(root) / name).is_file()), None)


def _section_fields(section: Any) -> dict[str, str]:
    fields: dict[str, str] = {}
    for line in section.lines:
        text = line.strip()
        if not text or text.startswith((';', '#')) or '=' not in text:
            continue
        key, _, value = text.partition('=')
        fields[key.strip()] = value.strip()
    return fields


def parse_ini_texture_linear_map(mod_dir: Path) -> dict[str, bool]:
    """Read `dds=textures/...` + `linear=true/false` from mod.ini / mod.ini.off."""
    return _texture_linear_settings(mod_dir)[0]


def _texture_linear_settings_from_sections(sections: list[Any]) -> tuple[dict[str, bool], set[str]]:
    by_path: dict[str, set[bool | None]] = {}
    for section in sections:
        if not section.name.startswith('Texture'):
            continue
        fields = _section_fields(section)
        if path := fields.get('dds'):
            rel = _normalize_rel(path)
            raw = fields.get('linear', '').lower()
            by_path.setdefault(rel, set()).add(None if not raw else raw in ('true', '1'))
    return (
        {rel: True in values for rel, values in by_path.items() if len(values) == 1 and None not in values},
        {rel for rel, values in by_path.items() if len(values) > 1},
    )


def _texture_linear_settings(mod_dir: Path) -> tuple[dict[str, bool], set[str]]:
    ini = _package_ini_path(Path(mod_dir))
    if ini is None:
        return {}, set()
    from studio.pipeline.efmi.vanilla_base import _read_ini

    _, sections, _ = _read_ini(ini)
    return _texture_linear_settings_from_sections(sections)


def _iter_package_dds(mod_dir: Path) -> list[Path]:
    tex_dir = mod_dir / 'textures'
    if not tex_dir.is_dir():
        return []
    return sorted(p for p in tex_dir.rglob('*.dds') if p.is_file())


def scan_dds_inventory(mod_dir: Path) -> list[dict[str, Any]]:
    """Return lightweight DDS-header inventory for one EFF package."""
    out: list[dict[str, Any]] = []
    for path in _iter_package_dds(Path(mod_dir)):
        info = read_dds_info(path)
        if not info:
            continue
        out.append({'path': path, **info})
    return out



def normalize_tier(tier: str | None) -> str:
    """Return the canonical tier id, accepting the legacy ``lossless``/``tight4k`` ids."""
    value = str(tier or DEFAULT_TIER).strip().lower()
    value = LEGACY_TIER_ALIASES.get(value, value)
    if value not in TIER_IDS:
        raise ValueError(f'unknown texture tier: {tier}')
    return value


def normalize_mip_policy(mip_policy: str | None) -> str:
    """Return the canonical mip policy id."""
    value = str(mip_policy or DEFAULT_MIP_POLICY).strip().lower()
    if value not in MIP_POLICIES:
        raise ValueError(f'unknown mip policy: {mip_policy}')
    return value


def resolve_mip_plan(
    *,
    width: int,
    height: int,
    existing_mips: int = 1,
    mip_policy: str = DEFAULT_MIP_POLICY,
    source_streams: bool | None = None,
) -> dict[str, Any]:
    """Resolve the number of DDS mip levels to encode for one target size.

    ``full``   always the complete chain down to 1x1.
    ``keep``   exactly ``existing_mips`` (clamped to a legal chain); nothing new.
    ``auto``   the full chain only when ``source_streams`` is ``True``, otherwise
               the exact existing count (conservative when unknown).
    """
    policy = normalize_mip_policy(mip_policy)
    width, height = int(width), int(height)
    if width <= 0 or height <= 0:
        raise ValueError('DDS dimensions must be positive')
    full = _full_mip_count(width, height)
    existing = max(1, min(int(existing_mips or 1), full))
    if policy == 'full':
        count, rationale = full, 'full-requested'
    elif policy == 'keep':
        count, rationale = existing, 'keep-existing'
    elif source_streams is True:
        count, rationale = full, 'auto-template-streams'
    elif source_streams is False:
        count, rationale = existing, 'auto-template-cannot-stream'
    else:
        count, rationale = existing, 'auto-template-unknown'
    return {
        'mipPolicy': policy,
        'mipCount': int(count),
        'fullChain': count == full,
        'fullMipCount': full,
        'rationale': rationale,
    }


def template_flag_key(source_path: str, source_asset: str) -> str:
    """Key for externally probed official Texture2D template flags."""
    return f'{_normalize_rel(source_path)}|{str(source_asset or "").strip().casefold()}'


def _load_template_manifest(official_source: Path) -> dict[tuple[str, str], dict[str, Any]]:
    """Index official ``source/manifest.json`` Texture2D rows by (path, asset)."""
    manifest = Path(official_source) / 'source' / 'manifest.json'
    try:
        stat = manifest.stat()
    except OSError:
        return {}
    key = (str(manifest.resolve()), int(stat.st_size), int(stat.st_mtime_ns))
    cached = _TEMPLATE_MANIFEST_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        doc = json.loads(manifest.read_text(encoding='utf-8-sig'))
    except (OSError, UnicodeError, ValueError):
        return {}
    index: dict[tuple[str, str], dict[str, Any]] = {}
    for row in doc.get('resources') or []:
        if not isinstance(row, dict) or row.get('type') != 'Texture2D':
            continue
        logical = _normalize_rel(str(row.get('logicalPath') or ''))
        asset = str(row.get('name') or '').strip().casefold()
        if not logical or not asset:
            continue
        index[(logical, asset)] = row
    _TEMPLATE_MANIFEST_CACHE[key] = index
    return index


def _official_source_for(
    root: Path,
    sections: list[Any],
    explicit_source: Path | str | None,
    data_root: Path | None,
    resource_root: Path | None,
) -> Path | None:
    if explicit_source:
        candidate = Path(explicit_source).resolve()
        if (candidate / 'source' / 'manifest.json').is_file():
            return candidate
    try:
        from studio.ecosystems.eff.lod_generator import resolve_official_source_for_package
    except ImportError:
        return None
    try:
        source, _reason = resolve_official_source_for_package(
            root,
            sections,
            explicit_source=explicit_source,
            data_root=data_root or default_data_root(),
            resource_root=resource_root,
        )
    except Exception:  # noqa: BLE001 - an unresolvable source only means "keep mips"
        return None
    return Path(source) if source is not None else None


def _template_streams(
    entries: list[tuple[str, str]],
    index: Mapping[tuple[str, str], Mapping[str, Any]] | None,
    template_flags: Mapping[str, Mapping[str, Any]] | None,
) -> bool:
    """Return True only when every declaration proves native mip streaming."""
    for source_path, source_asset in entries:
        if not source_path or not source_asset:
            return False
        key = template_flag_key(source_path, source_asset)
        flags = template_flags.get(key) if template_flags else None
        details: Mapping[str, Any] = {}
        if flags is None:
            if not index:
                return False
            row = index.get((_normalize_rel(source_path), str(source_asset).strip().casefold()))
            if not row:
                return False
            details = row.get('details') or {}
            details = {**details, 'streamPath': (details.get('stream') or {}).get('path'),
                       'streamSize': (details.get('stream') or {}).get('size')}
            flags = details
        if not _flag_true(flags, 'streamingMipmaps', 'm_StreamingMipmaps'):
            return False
        if not _flag_false(flags, 'isReadable', 'm_IsReadable'):
            return False
        stream_path = flags.get('streamPath', flags.get('m_StreamData'))
        if isinstance(stream_path, dict):
            stream_path = stream_path.get('path')
        if not isinstance(stream_path, str) or not stream_path.strip():
            return False
        stream_size = flags.get('streamSize')
        if not isinstance(stream_size, (int, float)) or int(stream_size) <= 0:
            return False
        width = flags.get('width', details.get('width'))
        height = flags.get('height', details.get('height'))
        mip_count = flags.get('mipCount', details.get('mipCount'))
        codec = _template_codec(flags.get('format', details.get('format')))
        if not all(isinstance(v, int) and v > 0 for v in (width, height, mip_count)):
            return False
        if codec is None:
            return False
        if max(int(width), int(height)).bit_length() != int(mip_count):
            return False
        if codec != 'rgba8' and (int(width) & 3 or int(height) & 3):
            return False
    return True


# Unity ``TextureFormat`` ids and manifest codec names -> our DDS codec ids.
_UNITY_TEXTURE_FORMATS: dict[int, str] = {
    4: 'rgba8',    # RGBA32
    10: 'bc1',     # DXT1/BC1
    12: 'bc3',     # DXT5/BC3
    25: 'bc7',
    26: 'bc4',
    27: 'bc5',
}
_TEMPLATE_STREAM_FORMATS: dict[str, str] = {
    'rgba8': 'rgba8', 'rgba32': 'rgba8',
    'bc1': 'bc1', 'dxt1': 'bc1', 'bc1u': 'bc1',
    'bc3': 'bc3', 'dxt5': 'bc3',
    'bc4': 'bc4', 'ati1': 'bc4', 'bc4u': 'bc4',
    'bc5': 'bc5', 'ati2': 'bc5', 'bc5u': 'bc5',
    'bc7': 'bc7',
}


def _template_codec(value: Any) -> str | None:
    """Map a manifest codec name or Unity ``TextureFormat`` id to a DDS codec."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return _UNITY_TEXTURE_FORMATS.get(value)
    text = str(value or '').strip().lower()
    return _TEMPLATE_STREAM_FORMATS.get(text) if text else None


def _flag_true(flags: Mapping[str, Any], *names: str) -> bool:
    for name in names:
        if name in flags:
            return bool(flags[name])
    return False


def _flag_false(flags: Mapping[str, Any], *names: str) -> bool:
    for name in names:
        if name in flags:
            return not bool(flags[name])
    return False


def source_template_streaming(
    root: Path | str,
    sections: list[Any],
    *,
    explicit_source: Path | str | None = None,
    template_flags: Mapping[str, Mapping[str, Any]] | None = None,
    data_root: Path | None = None,
    resource_root: Path | None = None,
) -> dict[str, bool]:
    """Map lowercase DDS rel paths to whether their official template can stream mips.

    ``template_flags`` (from the native probe) takes precedence.  The manifest's
    ``details.stream`` alone is *not* proof: a positive answer requires
    ``m_StreamingMipmaps`` on, ``m_IsReadable`` off, a real stream extent, a full
    mip chain and an EFF-supported, block-aligned format.  Unknown is reported as
    ``False`` (the conservative choice for ``mip_policy='auto'``).
    """
    root_path = Path(root).resolve()
    declarations: dict[str, list[tuple[str, str]]] = {}
    for section in sections:
        if not str(getattr(section, 'name', '')).startswith('Texture'):
            continue
        fields = _section_fields(section)
        rel = _normalize_rel(fields.get('dds') or '')
        if not rel:
            continue
        declarations.setdefault(rel, []).append(
            (fields.get('source.path') or '', fields.get('source.asset') or '')
        )
    if not declarations:
        return {}
    index: Mapping[tuple[str, str], Mapping[str, Any]] | None = None
    if template_flags is None:
        official = _official_source_for(root_path, sections, explicit_source, data_root, resource_root)
        index = _load_template_manifest(official) if official is not None else None
    return {
        rel: _template_streams(entries, index, template_flags)
        for rel, entries in declarations.items()
    }


def _analyze_texture_graph(root: Path, sections: list[Any]) -> dict[str, Any]:
    """Load the shared texture dependency graph (blocked + protected rel sets)."""
    try:
        from studio.ecosystems.eff.texture_graph import analyze_graph
    except ImportError as exc:  # pragma: no cover - deployment error, never a silent skip
        raise RuntimeError(
            'texture dependency graph is unavailable; refusing unsafe texture optimization'
        ) from exc
    result = analyze_graph(root, sections, detailed=False)
    if not isinstance(result, dict):
        raise RuntimeError('texture dependency graph returned an unsupported result')
    blocked = {
        _normalize_rel(rel): str(code)
        for rel, code in (result.get('blocked') or {}).items()
    }
    protected = {_normalize_rel(rel) for rel in (result.get('protected') or ())}
    return {'blocked': blocked, 'protected': protected}


def _stream_aligned(width: int, height: int, codec: str) -> bool:
    return codec == 'rgba8' or (width % 4 == 0 and height % 4 == 0)


def _target_codec(info: Mapping[str, Any], compress_rgba: bool) -> str:
    codec = str(info.get('codec') or 'unknown')
    if codec == 'rgba8' and compress_rgba:
        return 'bc7'
    return codec


def _encoded_srgb(
    rel: str,
    info: Mapping[str, Any],
    linear_map: Mapping[str, bool],
    codec: str,
) -> bool:
    if codec in ('bc4', 'bc5'):
        return False
    if codec == 'rgba8':
        return bool(info.get('is_srgb'))
    if rel in linear_map:
        return not linear_map[rel]
    return bool(info.get('is_srgb'))


def _texconv_format(codec: str, srgb: bool) -> tuple[str, int]:
    if codec == 'rgba8':
        return ('R8G8B8A8_UNORM_SRGB' if srgb else 'R8G8B8A8_UNORM',
                DXGI_R8G8B8A8_UNORM_SRGB if srgb else DXGI_R8G8B8A8_UNORM)
    if codec == 'bc1':
        return ('BC1_UNORM_SRGB' if srgb else 'BC1_UNORM',
                DXGI_BC1_UNORM_SRGB if srgb else DXGI_BC1_UNORM)
    if codec == 'bc3':
        return ('BC3_UNORM_SRGB' if srgb else 'BC3_UNORM',
                DXGI_BC3_UNORM_SRGB if srgb else DXGI_BC3_UNORM)
    if codec == 'bc4':
        return 'BC4_UNORM', DXGI_BC4_UNORM
    if codec == 'bc5':
        return 'BC5_UNORM', DXGI_BC5_UNORM
    if codec == 'bc7':
        return ('BC7_UNORM_SRGB' if srgb else 'BC7_UNORM',
                DXGI_BC7_UNORM_SRGB if srgb else DXGI_BC7_UNORM)
    raise ValueError(f'unsupported target codec: {codec}')


def _resize_target(
    width: int,
    height: int,
    *,
    cap: int,
    half_step: bool,
) -> tuple[int, int]:
    """Return the resized (width, height), or the original dims when unchanged."""
    longest = max(width, height)
    if half_step:
        if longest < 4096:
            return width, height
        target_long = max(2048, longest // 2)
    elif cap > 0 and longest > cap:
        target_long = int(cap)
    else:
        return width, height
    if target_long >= longest:
        return width, height
    scale = float(target_long) / float(longest)
    new_w = max(4, (int(round(width * scale)) // 4) * 4)
    new_h = max(4, (int(round(height * scale)) // 4) * 4)
    if max(new_w, new_h) < _MIN_TARGET_DIM:
        return width, height
    return new_w, new_h


def _candidate_plan(
    rel: str,
    source_path: Path,
    info: Mapping[str, Any],
    linear_map: Mapping[str, bool],
    *,
    cap: int,
    half_step: bool,
    compress_rgba: bool,
    protect_detail: bool,
    protected: set[str],
) -> dict[str, Any] | None:
    width, height = int(info['width']), int(info['height'])
    codec = str(info.get('codec') or 'unknown')
    target_w, target_h = _resize_target(width, height, cap=cap, half_step=half_step)
    resize = (target_w, target_h) != (width, height)
    protected_detail = bool(resize and protect_detail and rel in protected)
    if protected_detail:
        target_w, target_h, resize = width, height, False
    target_codec = _target_codec(info, compress_rgba)
    compress = target_codec != codec
    if not resize and not compress:
        return {
            'rel': rel,
            'source': str(source_path),
            'info': info,
            'targetWidth': target_w,
            'targetHeight': target_h,
            'targetCodec': target_codec,
            'resize': False,
            'compress': False,
            'protectedDetail': protected_detail,
            'srgb': _encoded_srgb(rel, info, linear_map, target_codec),
        }
    srgb = _encoded_srgb(rel, info, linear_map, target_codec)
    return {
        'rel': rel,
        'source': str(source_path),
        'info': info,
        'targetWidth': target_w,
        'targetHeight': target_h,
        'targetCodec': target_codec,
        'resize': resize,
        'compress': compress,
        'protectedDetail': protected_detail,
        'srgb': srgb,
    }


def plan_direct_textures(
    root: Path | str,
    *,
    tier: str | None = DEFAULT_TIER,
    max_dim: int | None = None,
    mip_policy: str | None = DEFAULT_MIP_POLICY,
    compress_rgba: bool = True,
    half_step: bool = False,
    skip_rel_paths: Iterable[str] | None = None,
    backup_source_dir: str | None = None,
    explicit_source: Path | str | None = None,
    template_flags: Mapping[str, Mapping[str, Any]] | None = None,
    graph: Mapping[str, Any] | None = None,
    data_root: Path | None = None,
    resource_root: Path | None = None,
    tool_root: Path | str | None = None,
    sections: list[Any] | None = None,
    linear_map: tuple[dict[str, bool], set[str]] | dict[str, bool] | None = None,
    dds_inventory: Mapping[str, dict[str, Any] | None] | None = None,
) -> dict[str, Any]:
    """Build the read-only direct optimization plan for one EFF package.

    Pass ``tier=None`` for the legacy direct mode (explicit ``max_dim`` /
    ``half_step``); tier ids otherwise select the shared quality presets.  The
    plan never invokes texconv, so previews and estimates use exactly the same
    decisions as the writer.
    """
    root = Path(root).resolve()
    tier_id = normalize_tier(tier) if tier not in (None, '') else None
    policy = normalize_mip_policy(mip_policy)
    if tier_id is None:
        cap = max(0, int(max_dim or 0))
        protect_detail = False
    elif tier_id in ('smart', 'strict', 'original'):
        # Fidelity tiers never downscale, regardless of an explicit max_dim.
        cap = 0
        protect_detail = tier_id != 'original'
    else:
        cap = max(0, int(max_dim) if max_dim is not None else TIER_MAX_DIM[tier_id])
        protect_detail = tier_id in DETAIL_PROTECTED_TIERS
    result: dict[str, Any] = {
        'packageDir': str(root),
        'toolRoot': str(Path(tool_root or resource_root or root).resolve()),
        'tier': tier_id or 'custom',
        'mipPolicy': policy,
        'maxDim': cap,
        'compressRgba': bool(compress_rgba),
        'textures': [],
        'skippedReasons': {},
        'blocked': {},
        'protected': [],
        'templateStreaming': {},
        'estimated': {'beforeMb': 0.0, 'afterMb': 0.0, 'savedMb': 0.0, 'candidates': 0},
    }
    if tier_id in ('strict', 'original'):
        # Bit-preserving / no-op tiers never rewrite DDS payloads directly.
        result['skippedReasons'] = {'*': f'{tier_id}-tier'}
        return result
    ini_path = _package_ini_path(root)
    if ini_path is None:
        result['skippedReasons'] = {'*': 'missing-ini'}
        return result
    from studio.pipeline.efmi.vanilla_base import _read_ini

    if sections is None:
        _, sections, _ = _read_ini(ini_path)
    if linear_map is None:
        resolved_linear_map, mixed_paths = _texture_linear_settings(root)
    elif isinstance(linear_map, tuple):
        resolved_linear_map, mixed_paths = linear_map
    else:
        resolved_linear_map, mixed_paths = dict(linear_map), set()
    graph_data = graph if isinstance(graph, dict) else _analyze_texture_graph(root, sections)
    result['blocked'] = dict(graph_data.get('blocked') or {})
    result['protected'] = sorted(graph_data.get('protected') or ())
    blocked = result['blocked']
    protected = set(result['protected'])

    skip_low = {_normalize_rel(s) for s in (skip_rel_paths or ())}
    declared = {_normalize_rel(fields['dds']) for s in sections if s.name.startswith('Texture')
                if (fields := _section_fields(s)).get('dds')}
    candidates: list[dict[str, Any]] = []
    for dds_path in _iter_package_dds(root):
        rel_path = dds_path.relative_to(root).as_posix()
        rel = _normalize_rel(rel_path)
        if rel in skip_low:
            result['skippedReasons'][rel] = 'skipped-by-caller'
            continue
        if rel not in declared:
            result['skippedReasons'][rel] = 'unknown_consumer'
            continue
        if rel in mixed_paths:
            result['skippedReasons'][rel] = 'mixed-linear'
            continue
        if rel in blocked:
            result['skippedReasons'][rel] = f"blocked:{blocked[rel]}"
            continue
        source_path = dds_path
        if backup_source_dir:
            backup_candidate = root / backup_source_dir / rel_path
            if backup_candidate.is_file():
                source_path = backup_candidate
        if dds_inventory is not None and source_path == dds_path:
            if rel in dds_inventory:
                info = dds_inventory[rel]
            elif rel_path in dds_inventory:
                info = dds_inventory[rel_path]
            else:
                info = read_dds_info(source_path)
        else:
            info = read_dds_info(source_path)
        if info is None:
            result['skippedReasons'][rel] = 'unreadable'
            continue
        if not info['valid']:
            result['skippedReasons'][rel] = 'invalid-dds'
            continue
        codec = str(info['codec'])
        if codec not in _REENCODABLE_CODECS or not info['eff_supported']:
            result['skippedReasons'][rel] = 'unsupported-format'
            continue
        if max(int(info['width']), int(info['height'])) < _MIN_OPTIMIZE_DIM:
            result['skippedReasons'][rel] = 'tiny'
            continue
        candidate = _candidate_plan(
            rel,
            source_path,
            info,
            resolved_linear_map,
            cap=cap,
            half_step=bool(half_step),
            compress_rgba=bool(compress_rgba),
            protect_detail=protect_detail,
            protected=protected,
        )
        if candidate is not None:
            candidate['relPath'] = rel_path
            candidates.append(candidate)

    streaming: dict[str, bool] = {}
    if policy == 'auto':
        needed = [
            item for item in candidates
            if (item['resize'] or item['compress'])
            and int(item['info']['mips']) < _full_mip_count(item['targetWidth'], item['targetHeight'])
        ]
        if needed:
            streaming = source_template_streaming(
                root,
                sections,
                explicit_source=explicit_source,
                template_flags=template_flags,
                data_root=data_root,
                resource_root=resource_root,
            )
            result['templateStreaming'] = dict(streaming)

    plans: list[dict[str, Any]] = []
    before_total = 0
    after_total = 0
    for item in candidates:
        rel = item['rel']
        info = item['info']
        target_w, target_h = item['targetWidth'], item['targetHeight']
        target_codec = item['targetCodec']
        existing_mips = int(info['mips'])
        streams: bool | None = None
        if policy == 'auto':
            streams = bool(streaming.get(rel)) and _stream_aligned(target_w, target_h, target_codec)
        mip = resolve_mip_plan(
            width=target_w,
            height=target_h,
            existing_mips=existing_mips,
            mip_policy=policy,
            source_streams=streams,
        )
        target_mips = int(mip['mipCount'])
        resize = bool(item['resize'])
        compress = bool(item['compress'])
        add_mips = target_mips > existing_mips
        if not resize and not compress:
            if not (policy == 'full' and add_mips):
                result['skippedReasons'][rel] = 'no-change'
                continue
            # A mip-only rewrite is a conversion that grows the file; only an
            # explicit full policy may do it.
        before_bytes = int(info['size'])
        try:
            # texconv always writes a DX10 header for the formats we target.
            after_bytes = 148 + _mip_bytes(target_w, target_h, target_mips, target_codec)
        except ValueError:
            result['skippedReasons'][rel] = 'unsupported-format'
            continue
        explicit_full = policy == 'full' and add_mips
        if after_bytes >= before_bytes and not explicit_full:
            result['skippedReasons'][rel] = 'no-saving'
            continue
        fmt, dxgi = _texconv_format(target_codec, bool(item['srgb']))
        # Only a complete matching tail can satisfy both dimensions and mip
        # policy without inventing levels or reinterpreting the source format.
        level = existing_mips - target_mips
        reuse_mip = (
            resize and not compress and level > 0 and info['dxgi'] == dxgi
            and (max(1, info['width'] >> level), max(1, info['height'] >> level)) == (target_w, target_h)
        )
        plans.append({
            'sourceMip': level if reuse_mip else 0,
            'rel': rel,
            'relPath': item.get('relPath') or rel,
            'path': str(root / (item.get('relPath') or rel)),
            'source': item['source'],
            'width': int(info['width']),
            'height': int(info['height']),
            'mips': existing_mips,
            'codec': str(info['codec']),
            'targetWidth': target_w,
            'targetHeight': target_h,
            'targetMips': target_mips,
            'targetCodec': target_codec,
            'format': fmt,
            'dxgi': dxgi,
            'resize': resize,
            'compress': compress,
            'addMips': add_mips,
            'protectedDetail': bool(item['protectedDetail']),
            'mipPolicy': policy,
            'mipRationale': str(mip['rationale']),
            'beforeBytes': before_bytes,
            'estAfterBytes': after_bytes,
        })
        before_total += before_bytes
        after_total += after_bytes

    result['textures'] = plans
    result['estimated'] = {
        'beforeMb': round(before_total / 1048576, 1),
        'afterMb': round(after_total / 1048576, 1),
        'savedMb': round(max(0, before_total - after_total) / 1048576, 1),
        'candidates': len(plans),
    }
    return result



def _atomic_replace(src: Path, dst: Path) -> None:
    fd, tmp_name = tempfile.mkstemp(dir=str(dst.parent), prefix='.txo-', suffix='.dds')
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        shutil.copyfile(src, tmp)
        os.replace(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)


def _texture_workers(tasks, maximum: int) -> int:
    """Leave half the currently available physical memory for the game/host."""
    available = 0
    if os.name == 'nt':
        import ctypes
        # MEMORYSTATUSEX: two DWORDs followed by eight-byte counters.
        status = (ctypes.c_uint64 * 8)()
        status[0] = ctypes.sizeof(status)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            available = status[2]
    elif hasattr(os, 'sysconf') and 'SC_AVPHYS_PAGES' in os.sysconf_names:
        available = os.sysconf('SC_AVPHYS_PAGES') * os.sysconf('SC_PAGE_SIZE')
    largest = max(item['width'] * item['height'] for item in tasks)
    # Source, destination, codec scratch and mip pyramid, plus process overhead.
    per_job = (128 << 20) + largest * 24
    return max(1, min(maximum, os.cpu_count() or 1, len(tasks), available // (2 * per_job)))


def apply_direct_textures(
    plan: Mapping[str, Any],
    *,
    backup: bool = False,
    progress_cb: Callable[[int, int, str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    max_workers: int = 4,
    resource_root: Path | None = None,
    validate_resize: Callable[[Mapping[str, Any], Path, Path, Path], dict | None] | None = None,
) -> dict[str, Any]:
    """Install verified direct encodes or byte-exact mip tails from a texture plan."""
    package_dir = Path(str(plan.get('packageDir') or '.')).resolve()
    if not package_dir.is_dir():
        raise ValueError(f'package directory not found: {package_dir}')
    textures = list(plan.get('textures') or ())
    skipped_reasons = dict(plan.get('skippedReasons') or {})
    result: dict[str, Any] = {
        'optimized': 0,
        'skipped': len(skipped_reasons),
        'failed': 0,
        'cancelled': 0,
        'before_mb': 0.0,
        'after_mb': 0.0,
        'saved_mb': 0.0,
        'errors': [],
        'changedPaths': [],
        'skippedReasons': skipped_reasons,
    }
    total = len(textures)
    if total == 0:
        return result
    tool_root = plan.get('toolRoot') or resource_root
    texconv = None
    if any(not item.get('sourceMip') for item in textures):
        texconv = find_texconv(Path(str(tool_root)) if tool_root else resource_root_for(package_dir))
        if texconv is None:
            raise RuntimeError(tr('texture_optimizer.errors.texconv_missing'))

    resize_checks = {}

    def _run_one(item: Mapping[str, Any]) -> tuple[str, int, int, str]:
        if cancel_check and cancel_check():
            return 'cancelled', 0, 0, ''
        dds_path = Path(str(item['path']))
        source_path = Path(str(item['source']))
        orig_size = source_path.stat().st_size if source_path.is_file() else dds_path.stat().st_size
        with tempfile.TemporaryDirectory(prefix='eff_texopt_') as td:
            out_file = Path(td) / 'image.dds'
            if item.get('sourceMip'):
                from studio.ecosystems.eff.atlas_pixels import copy_mip_tail
                copy_mip_tail(source_path, out_file, item['sourceMip'])
            else:
                local_source = Path(td) / 'input' / 'image.dds'
                local_source.parent.mkdir()
                shutil.copyfile(source_path, local_source)
                args = [
                    '-f', str(item['format']), '-dx10',
                    '-w', str(int(item['targetWidth'])), '-h', str(int(item['targetHeight'])),
                    '-m', str(int(item['targetMips'])), '-y', '-nologo', '-o', td, str(local_source),
                ]
                cp = pc.run_tool(texconv, args, capture=True)
                if cp.returncode != 0 or not out_file.is_file():
                    tail = (cp.stdout or '').strip()[-160:]
                    return 'failed', orig_size, orig_size, f"{item['rel']}: {tail}"
            encoded = read_dds_info(out_file)
            if not encoded or not encoded['eff_supported'] or any(
                encoded[field] != item[target] for field, target in (
                    ('width', 'targetWidth'), ('height', 'targetHeight'),
                    ('mips', 'targetMips'), ('dxgi', 'dxgi'),
                )
            ):
                return 'failed', orig_size, orig_size, f"{item['rel']}: unexpected DDS dimensions, mips or format"
            if validate_resize and item['resize'] and not item.get('sourceMip'):
                check = validate_resize(item, local_source, out_file, texconv)
                if check is not None:
                    resize_checks[item['relPath']] = check
                    if not check['ok']:
                        return 'skipped', orig_size, orig_size, item['relPath']
            if backup:
                backup_dir = package_dir / BACKUP_DIR_NAME
                rel_path = Path(str(item.get('relPath') or item['rel']))
                backup_path = backup_dir / rel_path
                if not backup_path.is_file():
                    backup_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(dds_path, backup_path)
            dds_path.parent.mkdir(parents=True, exist_ok=True)
            _atomic_replace(out_file, dds_path)
            return 'ok', orig_size, out_file.stat().st_size, str(item.get('relPath') or item['rel'])

    optimized = 0
    failed = 0
    cancelled = 0
    before_bytes = 0
    after_bytes = 0
    errors: list[str] = []
    changed: list[str] = []
    done = 0
    workers = _texture_workers(textures, max_workers)
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(_run_one, item) for item in textures]
        for fut in concurrent.futures.as_completed(futs):
            status, b_sz, a_sz, msg = fut.result()
            done += 1
            if status == 'ok':
                optimized += 1
                before_bytes += b_sz
                after_bytes += a_sz
                changed.append(msg)
            elif status == 'failed':
                failed += 1
                errors.append(msg)
            elif status == 'cancelled':
                cancelled += 1
            elif status == 'skipped':
                result['skipped'] += 1
                skipped_reasons[msg] = 'unsafe-sampling'
            if progress_cb:
                progress_cb(done, total, msg)
    result.update({
        'resizeChecks': resize_checks,
        'optimized': optimized,
        'failed': failed,
        'cancelled': cancelled,
        'before_mb': round(before_bytes / 1048576, 1),
        'after_mb': round(after_bytes / 1048576, 1),
        'saved_mb': round(max(0, before_bytes - after_bytes) / 1048576, 1),
        'errors': errors[:100],
        'changedPaths': changed,
    })
    return result


def resource_root_for(package_dir: Path) -> Path:
    """Resource root used to resolve bundled tools for a standalone package."""
    try:
        return Path(resource_root())
    except (OSError, RuntimeError):
        return package_dir


def optimize_eff_packages(
    root: Path,
    mod_dirs: list[Path],
    *,
    tier: str | None = DEFAULT_TIER,
    max_dim: int | None = None,
    mip_policy: str | None = None,
    compress_rgba: bool = True,
    half_step: bool = False,
    generate_mips: bool | None = None,
    backup: bool = False,
    progress_cb: Callable[[int, int, str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    max_workers: int = 4,
    skip_rel_paths: set[str] | None = None,
    backup_source_dir: str | None = None,
    explicit_source: Path | str | None = None,
    template_flags: Mapping[str, Mapping[str, Any]] | None = None,
    graph: Mapping[str, Any] | None = None,
    transaction: bool = True,
    data_root: Path | None = None,
    resource_root: Path | None = None,
) -> dict[str, Any]:
    """Optimize DDS textures across one or more EFF packages with one shared plan.

    ``mip_policy`` defaults to ``auto``; ``generate_mips`` is the legacy boolean
    alias (True -> ``full``, False -> ``keep``).  Per-file texconv failures are
    reported as errors and never abort the remaining files.

    By default each package is optimized through
    :class:`~studio.ecosystems.eff.texture_transaction.TextureTransaction`, so a
    failed write rolls the live package back and ``backup=True`` leaves a
    revertible manifest-backed backup.  Callers that already own a package stage
    must pass ``transaction=False`` and point the optimizer at their stage.
    """
    if mip_policy is None:
        if generate_mips is True:
            mip_policy = 'full'
        elif generate_mips is False:
            mip_policy = 'keep'
        else:
            mip_policy = DEFAULT_MIP_POLICY
    policy = normalize_mip_policy(mip_policy)
    stream_root = data_root or default_data_root()
    res_root = Path(resource_root).resolve() if resource_root else Path(root).resolve()
    skip_low = {_normalize_rel(s) for s in (skip_rel_paths or ())}

    plans: list[dict[str, Any]] = []
    aggregate_skipped: dict[str, str] = {}
    for md in mod_dirs:
        plan = plan_direct_textures(
            Path(md),
            tier=tier,
            max_dim=max_dim,
            mip_policy=policy,
            compress_rgba=compress_rgba,
            half_step=half_step,
            skip_rel_paths=skip_low,
            backup_source_dir=backup_source_dir,
            explicit_source=explicit_source,
            template_flags=template_flags,
            graph=graph,
            data_root=stream_root,
            resource_root=res_root,
            tool_root=root,
        )
        plans.append(plan)
        for rel, code in (plan.get('skippedReasons') or {}).items():
            aggregate_skipped[rel] = code

    total = sum(len(plan.get('textures') or ()) for plan in plans)
    result: dict[str, Any] = {
        'optimized': 0,
        'skipped': len([rel for rel in aggregate_skipped if rel != '*']),
        'failed': 0,
        'before_mb': 0.0,
        'after_mb': 0.0,
        'saved_mb': 0.0,
        'errors': [],
        'changedPaths': [],
        'skippedReasons': aggregate_skipped,
        'tier': tier_echo(tier),
        'mipPolicy': policy,
        'candidateTextures': total,
        'committedPackages': 0,
        'abortedPackages': 0,
    }
    if total == 0:
        return result

    transaction_cls = None
    if transaction:
        from studio.ecosystems.eff.texture_transaction import TextureTransaction

        transaction_cls = TextureTransaction

    done = 0
    for plan in plans:
        count = len(plan.get('textures') or ())
        if not count:
            continue
        start = done

        def _progress(_local_done: int, _local_total: int, msg: str, *, _start: int = start) -> None:
            if progress_cb:
                progress_cb(_start + _local_done, total, msg)

        if transaction_cls is not None:
            package_dir = Path(str(plan['packageDir']))
            with transaction_cls(package_dir, backup=backup, restore_original=False) as txn:
                staged_textures: list[dict[str, Any]] | None = None
                if not backup_source_dir:
                    rebound: list[dict[str, Any]] = []
                    for item in plan.get('textures') or ():
                        rel_path = str(item.get('relPath') or item['rel'])
                        src_live = Path(str(item['source']))
                        src_stage = txn.stage / rel_path
                        dst_stage = txn.stage / rel_path
                        try:
                            if (
                                src_stage.is_file()
                                and src_live.is_file()
                                and src_stage.stat().st_size == int(item['beforeBytes'])
                                and src_live.stat().st_size == int(item['beforeBytes'])
                            ):
                                rebound.append({
                                    **item,
                                    'path': str(dst_stage),
                                    'source': str(src_stage),
                                })
                                continue
                        except OSError:
                            pass
                        rebound = []
                        break
                    if rebound and len(rebound) == len(plan.get('textures') or ()):
                        staged_textures = rebound
                if staged_textures is not None:
                    staged = {**plan, 'packageDir': str(txn.stage), 'textures': staged_textures}
                else:
                    staged = plan_direct_textures(
                        txn.stage,
                        tier=tier,
                        max_dim=max_dim,
                        mip_policy=policy,
                        compress_rgba=compress_rgba,
                        half_step=half_step,
                        skip_rel_paths=skip_low,
                        backup_source_dir=backup_source_dir,
                        explicit_source=explicit_source,
                        template_flags=template_flags,
                        graph=graph,
                        data_root=stream_root,
                        resource_root=res_root,
                        tool_root=root,
                    )
                applied = apply_direct_textures(
                    staged,
                    backup=False,
                    progress_cb=_progress,
                    cancel_check=cancel_check,
                    max_workers=max_workers,
                    resource_root=res_root,
                )
                # All-or-nothing: a failed file or a cancellation leaves the
                # live package untouched; the staged copy is discarded on exit.
                if int(applied.get('failed') or 0) or int(applied.get('cancelled') or 0):
                    result['abortedPackages'] += 1
                    result['errors'].append(
                        f'{package_dir.name}: direct optimization aborted '
                        f'(failed={int(applied.get("failed") or 0)}, '
                        f'cancelled={int(applied.get("cancelled") or 0)})'
                    )
                else:
                    commit = txn.commit()
                    if commit.get('changed'):
                        result['committedPackages'] += 1
        else:
            applied = apply_direct_textures(
                plan,
                backup=backup,
                progress_cb=_progress,
                cancel_check=cancel_check,
                max_workers=max_workers,
                resource_root=res_root,
            )
        done += count
        result['optimized'] += int(applied['optimized'])
        result['failed'] += int(applied['failed'])
        result['before_mb'] = round(float(result['before_mb']) + float(applied['before_mb']), 1)
        result['after_mb'] = round(float(result['after_mb']) + float(applied['after_mb']), 1)
        result['saved_mb'] = round(float(result['saved_mb']) + float(applied['saved_mb']), 1)
        result['errors'].extend(applied.get('errors') or [])
        result['changedPaths'].extend(applied.get('changedPaths') or [])
    result['errors'] = result['errors'][:100]
    return result


def tier_echo(tier: str | None) -> str:
    """Echo the requested tier id without raising on the legacy alias spellings."""
    if tier in (None, ''):
        return 'custom'
    try:
        return normalize_tier(tier)
    except ValueError:
        return str(tier)


def analyze_packages(
    mod_dirs: list[Path],
    max_dim: int = 2048,
    compress_rgba: bool = True,
    half_step: bool = False,
    generate_mips: bool = False,
) -> dict[str, Any]:
    """Scan packages and estimate VRAM / disk savings before running texconv."""
    policy = 'full' if generate_mips else 'keep'
    total_dds = 0
    candidate_dds = 0
    before_bytes = 0
    est_after_bytes = 0
    backup_mods = 0

    for md in mod_dirs:
        md = Path(md)
        if (md / BACKUP_DIR_NAME).is_dir():
            backup_mods += 1
        plan = plan_direct_textures(
            md,
            tier=None,
            max_dim=max_dim,
            mip_policy=policy,
            compress_rgba=compress_rgba,
            half_step=half_step,
        )
        skipped = plan.get('skippedReasons') or {}
        total_dds += len(plan.get('textures') or ()) + len([rel for rel in skipped if rel != '*'])
        for item in plan.get('textures') or ():
            candidate_dds += 1
            before_bytes += int(item['beforeBytes'])
            est_after_bytes += int(item['estAfterBytes'])

    return {
        'mod_count': len(mod_dirs),
        'total_dds': total_dds,
        'candidate_dds': candidate_dds,
        'before_mb': round(before_bytes / 1048576, 1),
        'est_after_mb': round(est_after_bytes / 1048576, 1),
        'est_saved_mb': round(max(0, before_bytes - est_after_bytes) / 1048576, 1),
        'backup_mods': backup_mods,
    }


def restore_texture_backups(mod_dirs: list[Path]) -> dict[str, int]:
    """Restore original DDS textures saved in .orig_textures_backup and clean backup dirs."""
    restored_files = 0
    restored_mods = 0
    for md in mod_dirs:
        bdir = Path(md) / BACKUP_DIR_NAME
        if not bdir.is_dir():
            continue
        any_here = False
        for src in bdir.rglob('*.dds'):
            if not src.is_file():
                continue
            rel = src.relative_to(bdir)
            dst = Path(md) / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            restored_files += 1
            any_here = True
        shutil.rmtree(bdir, ignore_errors=True)
        if any_here:
            restored_mods += 1
    return {'restored_mods': restored_mods, 'restored_files': restored_files}


def emit_texopt_progress(done: int, total: int, name: str) -> None:
    """Emit a structured `[PROGRESS]` line for job-stream consumers."""
    percent = round(done / total * 100, 1) if total else 100.0
    payload = {
        'stage': 'texopt',
        'step': 'optimize',
        'name': name,
        'percent': percent,
        'done': done,
        'total': total,
    }
    print(f'[PROGRESS] {json.dumps(payload, ensure_ascii=True)}', flush=True)


def run_texopt_cli(argv: list[str] | None = None) -> int:
    """Execute texture optimization CLI arguments and stream progress."""
    ensure_utf8_stdio()
    ap = argparse.ArgumentParser()
    ap.add_argument('--mods', required=True, help='JSON file containing a list of mod directories')
    ap.add_argument('--max-dim', type=int, default=None)
    ap.add_argument('--no-compress', action='store_true')
    ap.add_argument('--half-step', action='store_true')
    ap.add_argument('--backup', action='store_true')
    ap.add_argument('--generate-mips', action='store_true')
    ap.add_argument('--no-texture-mips', action='store_true')
    ap.add_argument(
        '--mip-policy', choices=list(MIP_POLICIES), default=None,
        help='mip policy: auto (default), keep or full',
    )
    ap.add_argument(
        '--sampling-tier', '--texture-tier', dest='sampling_tier',
        choices=[*TIER_IDS, *LEGACY_TIER_ALIASES], default=None,
    )
    ap.add_argument('--skip-textures', action='store_true')
    ap.add_argument('--generate-lods', action='store_true')
    ap.add_argument('--lod-preset', choices=['quality', 'balanced', 'performance'], default='quality')
    ap.add_argument('--no-lod-protect-face', action='store_true')
    ap.add_argument('--no-lod-protect-hair', action='store_true')
    ap.add_argument('--data-root', default=None, help='Optional data root containing official .eff sources')
    ap.add_argument('--analyze-only', action='store_true')
    ap.add_argument('--delete-mods-file', action='store_true')
    args = ap.parse_args(argv)

    mods_file = Path(args.mods)
    try:
        mod_dirs = [Path(p) for p in json.loads(mods_file.read_text(encoding='utf-8'))]
    finally:
        if args.delete_mods_file:
            mods_file.unlink(missing_ok=True)
    root = resource_root()
    d_root = Path(args.data_root).resolve() if args.data_root else default_data_root()
    migrate_work_layout(d_root)

    policy = args.mip_policy
    if policy is None:
        policy = 'full' if args.generate_mips else ('keep' if args.no_texture_mips else 'auto')
    if args.max_dim is None and not args.half_step:
        args.sampling_tier = args.sampling_tier or DEFAULT_TIER
    if args.analyze_only:
        if args.sampling_tier:
            from studio.ecosystems.eff.atlas_repacker import estimate_package_plan, inspect_package_optimization
            tier = normalize_tier(args.sampling_tier)
            rows = []
            for md in mod_dirs:
                scan = inspect_package_optimization(md, data_root=d_root, mip_policy=policy,
                                                    compress_rgba=not args.no_compress)
                estimates = estimate_package_plan(md, scan, mip_policy=policy,
                                                 compress_rgba=not args.no_compress, data_root=d_root)
                rows.append({'packageDir': str(md), **estimates[tier]})
            result = {'mod_count': len(rows), 'tier': tier, 'plans': rows,
                      'candidate_dds': sum(r['candidates'] for r in rows),
                      'est_saved_mb': sum(r['savedMb'] for r in rows)}
        else:
            result = analyze_packages(mod_dirs, max_dim=args.max_dim or 0, compress_rgba=not args.no_compress,
                                      half_step=args.half_step, generate_mips=policy == 'full')
        print(f'ANALYSIS {json.dumps(result)}', flush=True)
        return 0

    if args.sampling_tier or args.generate_lods:
        tier = normalize_tier(args.sampling_tier or DEFAULT_TIER)
        total = len(mod_dirs)
        optimized_mods = 0
        failed_mods = 0
        repacked_textures = 0
        repacked_meshes = 0
        direct_optimized = 0
        lod_mods = 0
        lod_meshes = 0
        lod_skipped = 0
        saved_mb = 0.0
        errors: list[str] = []

        for index, md in enumerate(mod_dirs, 1):
            emit_texopt_progress(index - 1, total, f'{md.name} ({index}/{total})')
            mod_ok = True
            if not args.skip_textures and args.sampling_tier:
                try:
                    from studio.ecosystems.eff.atlas_repacker import optimize_package_textures

                    res = optimize_package_textures(
                        md,
                        mode=tier,
                        mip_policy=policy,
                        max_dim=TIER_MAX_DIM[tier],
                        compress_rgba=not args.no_compress,
                        backup=args.backup,
                        data_root=d_root,
                        resource_root=root,
                    )
                    for rejected in res.get('audit', {}).get('rejectedGroups', []):
                        print(f"[texopt] {md.name} {rejected['groupId']} kept original: {rejected['reason']}", flush=True)
                    repacked_textures += int(res.get('repackedTextures') or 0)
                    repacked_meshes += int(res.get('repackedMeshes') or 0)
                    direct_optimized += int(res.get('optimized') or 0)
                    saved_mb += float(res.get('savedMb') or 0.0)
                    if int(res.get('failed') or 0) > 0:
                        mod_ok = False
                        for err in (res.get('errors') or [])[:10]:
                            errors.append(f'{md.name}: {err}')
                    print(
                        f"[texopt] {md.name} tier={tier} optimized={int(res.get('optimized') or 0)} "
                        f"repacked={int(res.get('repackedTextures') or 0)} "
                        f"saved={float(res.get('savedMb') or 0.0):.1f}MB",
                        flush=True,
                    )
                except Exception as exc:  # noqa: BLE001 - batch must continue across mods
                    mod_ok = False
                    errors.append(f'{md.name}: texture optimization failed ({exc})')

            if args.generate_lods and mod_ok:
                try:
                    from studio.ecosystems.eff.lod_generator import (
                        generate_package_lods,
                        inspect_package_lods,
                    )

                    lod_info = inspect_package_lods(md, data_root=d_root, resource_root=root)
                    current_stats = lod_info.get('currentLodStats') or {}
                    has_real_lods = bool(lod_info.get('hasRealLods')) or any(
                        int(k) > 0 and not bool(v.get('sharedWithLod0'))
                        for k, v in current_stats.items()
                        if str(k).isdigit()
                    )
                    has_custom_lods = has_real_lods and not bool(lod_info.get('hasAutoLod'))
                    target_levels = [
                        int(lvl)
                        for lvl in (
                            lod_info.get('targetLodLevels')
                            or [
                                x
                                for x in (lod_info.get('availableLodLevels') or [])
                                if int(x) > 0
                            ]
                        )
                        if int(lvl) in (1, 2, 3)
                    ]
                    if has_custom_lods:
                        lod_skipped += 1
                        print(f'[lod] skip {md.name}: already has authored multi-LOD', flush=True)
                    elif not lod_info.get('hasOfficialSource'):
                        lod_skipped += 1
                        errors.append(f'{md.name}: LOD skipped (official .eff source not found)')
                    elif not target_levels:
                        lod_skipped += 1
                        print(f'[lod] skip {md.name}: no target LOD1~3 levels available', flush=True)
                    else:
                        emit_texopt_progress(
                            index - 1,
                            total,
                            f'{md.name} LOD ({args.lod_preset}) ({index}/{total})',
                        )
                        lod_res = generate_package_lods(
                            md,
                            levels=target_levels,
                            preset=args.lod_preset,
                            protect_face=not args.no_lod_protect_face,
                            protect_hair=not args.no_lod_protect_hair,
                            backup=args.backup,
                            data_root=d_root,
                            resource_root=root,
                        )
                        gen_cnt = int(lod_res.get('generatedMeshes') or 0)
                        if gen_cnt > 0:
                            lod_mods += 1
                            lod_meshes += gen_cnt
                            print(
                                f'[lod] ok {md.name}: generated {gen_cnt} LOD meshes ({args.lod_preset})',
                                flush=True,
                            )
                        else:
                            lod_skipped += 1
                except Exception as lod_exc:  # noqa: BLE001 - continue batch on per-mod LOD error
                    if args.skip_textures:
                        mod_ok = False
                    errors.append(f'{md.name}: LOD failed ({lod_exc})')

            if mod_ok:
                optimized_mods += 1
            else:
                failed_mods += 1
            emit_texopt_progress(index, total, f'{md.name} ({index}/{total})')

        print(
            f"RESULT mods={optimized_mods} failed={failed_mods} "
            f"repacked_textures={repacked_textures} repacked_meshes={repacked_meshes} "
            f"direct_optimized={direct_optimized} saved_mb={saved_mb:.1f} "
            f"lod_mods={lod_mods} lod_meshes={lod_meshes} lod_skipped={lod_skipped}",
            flush=True,
        )
        done_payload = {'stage': 'texopt', 'step': 'done', 'name': 'done', 'percent': 100}
        print(f'[PROGRESS] {json.dumps(done_payload, ensure_ascii=False)}', flush=True)
        for err in errors[:10]:
            print(f'[texopt] {err}', file=sys.stderr, flush=True)
        return 0 if failed_mods == 0 else 1

    result = optimize_eff_packages(
        d_root,
        mod_dirs,
        tier=None,
        max_dim=args.max_dim,
        mip_policy=policy,
        compress_rgba=not args.no_compress,
        half_step=args.half_step,
        backup=args.backup,
        progress_cb=emit_texopt_progress,
        data_root=d_root,
        resource_root=root,
    )
    skipped = result.get('skipped', 0)
    print(
        f"RESULT optimized={result['optimized']} skipped={skipped} "
        f"failed={result['failed']} saved_mb={result['saved_mb']:.1f}",
        flush=True,
    )
    done_payload = {'stage': 'texopt', 'step': 'done', 'name': 'done', 'percent': 100}
    print(f'[PROGRESS] {json.dumps(done_payload, ensure_ascii=False)}', flush=True)
    for err in (result.get('errors') or [])[:10]:
        print(f'[texopt] {err}', file=sys.stderr, flush=True)
    return 0 if result['failed'] == 0 else 1
