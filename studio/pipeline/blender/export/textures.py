"""DDS support detection, texconv transcoding, emissive activation, and slot mapping."""
from __future__ import annotations

from collections import OrderedDict
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import threading
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio import platform_compat as pc  # noqa: E402
from studio.deps.resolver import DependencyResolver  # noqa: E402
from studio.paths import Work, data_root as _data_root  # noqa: E402
from studio.pipeline.efmi.material_slots import texture_slots  # noqa: E402
from studio.pipeline.efmi.dds_files import resolve_case_folded  # noqa: E402
from studio.pipeline.efmi.linear_dds import rgba8_dds_parts, rgba8_unorm_dds  # noqa: E402,F401
from studio.pipeline.efmi.texture_pixels import compose_untinted_rgba  # noqa: E402
from studio.pipeline.efmi.texture_pixels import load_rgba  # noqa: E402
from studio.pipeline.blender.export.bones import json_prop  # noqa: E402

_TEXCONV_PATH: Path | None = None
_TEXCONV_SEARCHED = False
_TRANSCODED_CACHE: dict[tuple[str, str], str] = {}
_TRANSCODED_REPORT: list[dict[str, str]] = []
_EMISSIVE_NONBLACK_CACHE: dict[str, bool] = {}
_CUTOUT_BAKE_CACHE: dict[tuple[Any, ...], Path] = {}
_FILE_SHA256_CACHE: dict[tuple[str, int, int], str] = {}
_TEXCONV_LOCK = threading.Lock()
_PUBLISH_LOCK = threading.Lock()
_TTL_SESSION_LOCK = threading.Lock()
_TTL_SESSION_DEPTH = 0
_TTL_DECODE_MAX_ITEMS = 4
_TTL_DECODE_CACHE: OrderedDict[tuple[str, int, int], np.ndarray] = OrderedDict()
_TTL_RESIZE_CACHE: OrderedDict[tuple[Any, ...], np.ndarray] = OrderedDict()
_TTL_TOOL_DIGEST_CACHE: dict[tuple[str, int, int], bytes] = {}


def _seed_file_sha256_cache(path: Path, digest_hex: str) -> None:
    """Record a freshly written or verified file's SHA-256 in ``_FILE_SHA256_CACHE``."""
    try:
        st = path.stat()
    except OSError:
        return
    _FILE_SHA256_CACHE[(str(path), st.st_size, st.st_mtime_ns)] = digest_hex


@contextmanager
def ttl_decode_session(max_items: int = 4):
    """Reuse decoded TTL RGBA buffers and tool digests within one export phase.

    All cached arrays are cleared as soon as the outermost session exits so 4K/8K
    working buffers do not linger into Blender export.
    """
    global _TTL_SESSION_DEPTH, _TTL_DECODE_MAX_ITEMS
    with _TTL_SESSION_LOCK:
        prev_max = _TTL_DECODE_MAX_ITEMS
        _TTL_DECODE_MAX_ITEMS = max(1, int(max_items))
        _TTL_SESSION_DEPTH += 1
    try:
        yield
    finally:
        with _TTL_SESSION_LOCK:
            _TTL_SESSION_DEPTH -= 1
            if _TTL_SESSION_DEPTH <= 0:
                _TTL_SESSION_DEPTH = 0
                _TTL_DECODE_CACHE.clear()
                _TTL_RESIZE_CACHE.clear()
                _TTL_TOOL_DIGEST_CACHE.clear()
            _TTL_DECODE_MAX_ITEMS = prev_max


def clear_ttl_decode_cache() -> None:
    """Drop all in-memory TTL decoded textures, resized mask planes, and tool digests."""
    with _TTL_SESSION_LOCK:
        _TTL_DECODE_CACHE.clear()
        _TTL_RESIZE_CACHE.clear()
        _TTL_TOOL_DIGEST_CACHE.clear()

#: Hex digits of the content digest in a generated texture's file name
#: (``Cutout_``, ``TTL_``, ``LayerMix_`` and transcoded DDS).  The EFF
#: exporter names the Texture after the file stem and strips a run of 12 or
#: more hex digits before numbering stems that collide in the order it meets
#: them (``author_format3._resource_stem`` / ``_readable_public_ini``); ten
#: digits stay in the name, so each generated texture keeps a name of its own.
BAKED_TEXTURE_DIGEST_LENGTH = 10


def baked_texture_digest(data: bytes) -> str:
    """Return the file-name digest of a generated texture made from ``data``."""
    return hashlib.sha256(data).hexdigest()[:BAKED_TEXTURE_DIGEST_LENGTH]


def file_sha256(path: Path) -> str:
    """Return the SHA-256 of the bytes of ``path``, read once per size and mtime."""
    st = path.stat()
    key = (str(path), st.st_size, st.st_mtime_ns)
    if key not in _FILE_SHA256_CACHE:
        with path.open('rb') as stream:
            _FILE_SHA256_CACHE[key] = hashlib.file_digest(stream, 'sha256').hexdigest()
    return _FILE_SHA256_CACHE[key]


_SRGB_DXGI_FORMATS = frozenset({29, 72, 75, 78, 91, 99})
_SRGB_SLOTS = frozenset({
    '_BaseMap',
    '_MainTex',
    '_EmissionMap',
    '_EmissiveTex',
    '_EmissionTex',
    '_EmotionMap',
})
_NON_DDS_IMAGE_EXTS = frozenset({'.png', '.jpg', '.jpeg', '.tga', '.bmp'})
_CUTOUT_ONLY_KINDS = frozenset({'FXMap', 'Cutout', 'CutoutMask'})


def _find_texconv() -> Path | None:
    global _TEXCONV_PATH, _TEXCONV_SEARCHED
    if not _TEXCONV_SEARCHED:
        with _TEXCONV_LOCK:
            if not _TEXCONV_SEARCHED:
                try:
                    tools_dir = DependencyResolver(
                        _data_root(),
                        interactive=False,
                        assume_yes=False,
                        allow_download=False,
                    ).find_eff_native_tools()
                    if tools_dir and (tools_dir / 'nativepack' / 'texconv.exe').is_file():
                        _TEXCONV_PATH = (
                            tools_dir / 'nativepack' / 'texconv.exe'
                        ).resolve()
                except (ImportError, OSError, RuntimeError, ValueError):
                    _TEXCONV_PATH = None
                _TEXCONV_SEARCHED = True
    return _TEXCONV_PATH


find_texconv_for_ttl = _find_texconv


def _dds_is_eff_supported(path: Path) -> tuple[bool, str]:
    """Return ``(supported, format_tag)`` matching EFF_Blender's DDS/image rules."""
    ext = path.suffix.lower()
    if ext in _NON_DDS_IMAGE_EXTS:
        return True, 'non-dds'
    if ext != '.dds':
        return True, 'non-dds'
    try:
        with path.open('rb') as stream:
            hdr = stream.read(148)
    except OSError:
        return True, 'unreadable'
    if len(hdr) < 128 or hdr[:4] != b'DDS ':
        return False, 'invalid_dds'
    height, width = struct.unpack_from('<II', hdr, 12)
    narrow = (0 < width < 4) or (0 < height < 4)
    pf_flags, fourcc, rgb_bits, r_mask, g_mask, b_mask, a_mask = (
        struct.unpack_from('<I4sIIIII', hdr, 80)
    )
    if fourcc == b'DX10' and len(hdr) >= 148:
        dxgi_fmt = struct.unpack_from('<I', hdr, 128)[0]
        if narrow and dxgi_fmt in (83, 84, 98, 99):
            # EFF v2.0.23+ falls back to the declared game texture for BC5/BC7
            # whose base side is below four pixels; RGBA8 is the accepted form.
            return False, 'narrow-bc-format'
        if dxgi_fmt in (28, 29, 83, 84, 98, 99):
            return True, f'DXGI_{dxgi_fmt}'
        return False, f'DXGI_{dxgi_fmt}'
    if fourcc in (b'ATI2', b'BC5U', b'BC5S'):
        if narrow:
            return False, 'narrow-bc-format'
        return True, fourcc.decode('ascii', 'replace')
    if (
        (pf_flags & 0x40)
        and (pf_flags & 0x1)
        and rgb_bits == 32
        and r_mask == 0x000000FF
        and g_mask == 0x0000FF00
        and b_mask == 0x00FF0000
        and a_mask == 0xFF000000
    ):
        return True, 'RGBA8'
    tag = (
        fourcc.decode('ascii', 'replace').strip('\x00')
        if (pf_flags & 0x4)
        else f'RGB{rgb_bits}'
    )
    return False, tag or 'legacy_dds'


def bake_untinted_diffuse(
    base: Path,
    layers: Any,
    cache_dir: Path,
    *,
    preserve_base_alpha: bool = False,
    opacity: float = 1.0,
) -> Path:
    """Bake equally encoded DDS inputs to a content-addressed linear RGBA8 target."""
    sources = [base, *(layer for layer in layers if layer is not None)]
    srgb: bool | None = None
    pixels = []
    for source in sources:
        supported, tag = _dds_is_eff_supported(source)
        if not supported or tag not in {
            'DXGI_28',
            'DXGI_29',
            'DXGI_98',
            'DXGI_99',
            'RGBA8',
        }:
            raise ValueError(f'unsupported diffuse input {source}: {tag}')
        encoded = tag in {'DXGI_29', 'DXGI_99'}
        if srgb is not None and srgb != encoded:
            raise ValueError('mixed diffuse input color spaces')
        srgb = encoded
        image = load_rgba(source)
        if image is None:
            raise ValueError(f'could not decode diffuse input {source}')
        pixels.append(image)
    composed = compose_untinted_rgba(
        pixels[0],
        pixels[1:],
        srgb_inputs=bool(srgb),
        preserve_base_alpha=preserve_base_alpha,
        opacity=opacity,
    )
    parts = rgba8_dds_parts(composed)
    cache_dir.mkdir(parents=True, exist_ok=True)
    digest = _parts_digest(parts).hex()
    target = cache_dir / f'LayerMix_{digest[:BAKED_TEXTURE_DIGEST_LENGTH]}.dds'
    if not target.is_file():
        _publish_parts(target, parts)
        _seed_file_sha256_cache(target, digest)
    return target


_DdsParts = tuple[bytes | memoryview, ...]


def _parts_digest(parts: _DdsParts) -> bytes:
    digest = hashlib.sha256()
    for part in parts:
        digest.update(part)
    return digest.digest()


def _publish_parts(path: Path, parts: _DdsParts) -> None:
    stream = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    tmp = Path(stream.name)
    try:
        with stream:
            stream.writelines(parts)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _baked_parts(pixels: np.ndarray, srgb: bool, texconv: Path | None, *, mips: int) -> tuple[_DdsParts, bool]:
    """Keep the raw surface as a view even when BC7 is unavailable or fails."""
    raw = rgba8_dds_parts(pixels, srgb=srgb)
    if texconv is None:
        return raw, False
    fmt = 'BC7_UNORM_SRGB' if srgb else 'BC7_UNORM'
    with tempfile.TemporaryDirectory(prefix='eff_bc7_') as tmp:
        source = Path(tmp) / 'src.dds'
        out = Path(tmp) / 'out'
        out.mkdir()
        with source.open('wb') as stream:
            stream.writelines(raw)
        cp = pc.run_tool(texconv, [
            '-f', fmt, '-bc', 'q', '-dx10', '-m', str(mips), '-y', '-nologo',
            '-o', str(out), str(source),
        ])
        produced = out / 'src.dds'
        if cp.returncode == 0 and produced.is_file():
            return (produced.read_bytes(),), True
    return raw, False


def _read_uncompressed_rgba8_dds(path: Path) -> np.ndarray | None:
    """Read an uncompressed RGBA8/DXGI_28/DXGI_29 DDS directly without PIL."""
    if path.suffix.lower() != '.dds':
        return None
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if len(raw) < 128 or raw[:4] != b'DDS ':
        return None
    height, width = struct.unpack_from('<II', raw, 12)
    pf_flags, fourcc, rgb_bits, r_mask, g_mask, b_mask, a_mask = (
        struct.unpack_from('<I4sIIIII', raw, 80)
    )
    offset = None
    if fourcc == b'DX10' and len(raw) >= 148:
        dxgi_fmt = struct.unpack_from('<I', raw, 128)[0]
        if dxgi_fmt in (28, 29):
            offset = 148
    elif (
        (pf_flags & 0x40)
        and (pf_flags & 0x1)
        and rgb_bits == 32
        and r_mask == 0x000000FF
        and g_mask == 0x0000FF00
        and b_mask == 0x00FF0000
        and a_mask == 0xFF000000
    ):
        offset = 128
    if offset is None or width <= 0 or height <= 0:
        return None
    needed = width * height * 4
    if len(raw) < offset + needed:
        return None
    return (
        np.frombuffer(raw, dtype=np.uint8, offset=offset, count=needed)
        .reshape(height, width, 4)
        .copy()
    )


def _dds_is_srgb(path: Path) -> bool:
    if path.suffix.lower() != '.dds':
        return False
    try:
        with path.open('rb') as stream:
            hdr = stream.read(148)
    except OSError:
        return False
    if len(hdr) < 148 or hdr[:4] != b'DDS ':
        return False
    fourcc = struct.unpack_from('<4s', hdr, 84)[0]
    if fourcc != b'DX10':
        return False
    return struct.unpack_from('<I', hdr, 128)[0] in _SRGB_DXGI_FORMATS


def _texture_dimensions(path: Path) -> tuple[int, int]:
    """Read ``(width, height)`` of a DDS, PNG, or JPEG file without PIL."""
    try:
        with path.open('rb') as stream:
            hdr = stream.read(64)
            if len(hdr) >= 20 and hdr[:4] == b'DDS ':
                h, w = struct.unpack_from('<II', hdr, 12)
                return int(w), int(h)
            if len(hdr) >= 24 and hdr[:8] == b'\x89PNG\r\n\x1a\n':
                w, h = struct.unpack_from('>II', hdr, 16)
                return int(w), int(h)
            if len(hdr) >= 2 and hdr[:2] == b'\xff\xd8':
                stream.seek(2)
                while True:
                    prefix = stream.read(1)
                    if not prefix:
                        break
                    if prefix != b'\xff':
                        continue
                    while True:
                        m_byte = stream.read(1)
                        if not m_byte or m_byte != b'\xff':
                            break
                    if not m_byte:
                        break
                    marker = m_byte[0]
                    if marker in (0xD9, 0xDA):
                        break
                    if (
                        marker in (0x00, 0x01, 0xD8)
                        or 0xD0 <= marker <= 0xD7
                    ):
                        continue
                    len_bytes = stream.read(2)
                    if len(len_bytes) < 2:
                        break
                    seg_len = struct.unpack('>H', len_bytes)[0]
                    if seg_len < 2:
                        break
                    if 0xC0 <= marker <= 0xCF and marker not in (
                        0xC4,
                        0xC8,
                        0xCC,
                    ):
                        sof = stream.read(5)
                        if len(sof) < 5:
                            break
                        h, w = struct.unpack('>HH', sof[1:5])
                        return int(w), int(h)
                    stream.seek(seg_len - 2, 1)
    except OSError:
        return 0, 0
    return 0, 0


def _decode_rgba(path: Path) -> np.ndarray | None:
    """Decode DDS/PNG/TGA to HxWx4 uint8 RGBA, working inside Blender without PIL."""
    path = Path(path)
    direct = _read_uncompressed_rgba8_dds(path)
    if direct is not None:
        return direct
    pixels = load_rgba(path)
    if pixels is not None:
        return pixels
    texconv = _find_texconv()
    if texconv is None:
        return None
    target_fmt = (
        'R8G8B8A8_UNORM_SRGB' if _dds_is_srgb(path) else 'R8G8B8A8_UNORM'
    )
    with tempfile.TemporaryDirectory(prefix='eff_ttl_dec_') as tmp:
        tmp_dir = Path(tmp)
        cmd = [
            '-f',
            target_fmt,
            '-dx10',
            '-m',
            '1',
            '-y',
            '-nologo',
            '-o',
            str(tmp_dir),
            str(path),
        ]
        cp = pc.run_tool(texconv, cmd)
        produced = tmp_dir / (path.stem + '.dds')
        if cp.returncode != 0 or not produced.is_file():
            return None
        return _read_uncompressed_rgba8_dds(produced)


def _resize_plane_bilinear(
    plane: np.ndarray, target_h: int, target_w: int, *,
    opacity: float = 1.0, invert: bool = False,
) -> np.ndarray:
    """Interpolate and quantize in strips, preserving the original rounding order."""
    src_h, src_w = plane.shape
    out = np.empty((target_h, target_w), dtype=np.uint8)

    def store(rows, values):
        if invert:
            values = 255.0 - values
        if opacity != 1.0:
            values = values * opacity
        out[rows] = np.rint(np.clip(values, 0.0, 255.0))

    step = max(1, 524288 // target_w)
    if (src_h, src_w) == (target_h, target_w):
        for start in range(0, target_h, step):
            rows = slice(start, start + step)
            store(rows, plane[rows].astype(np.float32))
        return out
    ys = np.clip(
        (np.arange(target_h, dtype=np.float32) + 0.5) * (src_h / target_h)
        - 0.5,
        0.0,
        src_h - 1.0,
    )
    xs = np.clip(
        (np.arange(target_w, dtype=np.float32) + 0.5) * (src_w / target_w)
        - 0.5,
        0.0,
        src_w - 1.0,
    )
    y0 = np.floor(ys).astype(np.int32)
    x0 = np.floor(xs).astype(np.int32)
    y1 = np.minimum(y0 + 1, src_h - 1)
    x1 = np.minimum(x0 + 1, src_w - 1)
    wy = (ys - y0)[:, None]
    wx = (xs - x0)[None, :]
    # Reuse horizontal interpolation across output rows when upscaling.
    # Bound source strips too, even for very large downsampling ratios.
    step = max(1, min(step, step * target_h // src_h))
    for start in range(0, target_h, step):
        rows = slice(start, start + step)
        first = y0[start]
        strip = plane[first:y1[rows][-1] + 1]
        horizontal = strip[:, x0] * (1.0 - wx) + strip[:, x1] * wx
        top = horizontal[y0[rows] - first]
        bot = horizontal[y1[rows] - first]
        store(rows, top * (1.0 - wy[rows]) + bot * wy[rows])
    return out


def _ttl_digest(path: Path) -> bytes:
    # Persistent entries must survive same-size edits with preserved timestamps.
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').digest()


def _ttl_tool_digest(tool: Path) -> bytes:
    """Cache tool executable digest only within an active ``ttl_decode_session``."""
    with _TTL_SESSION_LOCK:
        active = _TTL_SESSION_DEPTH > 0
    if not active:
        return _ttl_digest(tool)
    st = tool.stat()
    key = (str(tool), st.st_size, st.st_mtime_ns)
    with _TTL_SESSION_LOCK:
        cached = _TTL_TOOL_DIGEST_CACHE.get(key)
    if cached is not None:
        return cached
    digest = _ttl_digest(tool)
    with _TTL_SESSION_LOCK:
        if _TTL_SESSION_DEPTH > 0:
            _TTL_TOOL_DIGEST_CACHE[key] = digest
    return digest


def _ttl_decode_cached(path: Path) -> np.ndarray | None:
    """Decode ``path`` once per ``(path, size, mtime_ns)`` inside a ``ttl_decode_session``.

    Callers MUST treat the returned array as read-only and copy before mutating.
    """
    with _TTL_SESSION_LOCK:
        active = _TTL_SESSION_DEPTH > 0
    if not active:
        return _decode_rgba(path)
    try:
        st = path.stat()
    except OSError:
        return _decode_rgba(path)
    key = (str(path), st.st_size, st.st_mtime_ns)
    with _TTL_SESSION_LOCK:
        cached = _TTL_DECODE_CACHE.get(key)
        if cached is not None:
            _TTL_DECODE_CACHE.move_to_end(key)
            return cached
    decoded = _decode_rgba(path)
    if decoded is not None:
        with _TTL_SESSION_LOCK:
            if _TTL_SESSION_DEPTH > 0:
                _TTL_DECODE_CACHE[key] = decoded
                _TTL_DECODE_CACHE.move_to_end(key)
                while len(_TTL_DECODE_CACHE) > _TTL_DECODE_MAX_ITEMS:
                    _TTL_DECODE_CACHE.popitem(last=False)
    return decoded


def _ttl_resize_mask_cached(
    mask_path: Path, mask_rgba: np.ndarray, channel: int,
    target_h: int, target_w: int, *, opacity: float = 1.0, invert: bool = False,
) -> np.ndarray:
    """Reuse the bilinearly interpolated mask float32 plane across opacity variants."""
    plane = mask_rgba[..., channel]
    src_h, src_w = plane.shape
    with _TTL_SESSION_LOCK:
        active = _TTL_SESSION_DEPTH > 0
    if not active or (src_h, src_w) == (target_h, target_w):
        return _resize_plane_bilinear(plane, target_h, target_w, opacity=opacity, invert=invert)
    try:
        st = mask_path.stat()
    except OSError:
        return _resize_plane_bilinear(plane, target_h, target_w, opacity=opacity, invert=invert)
    key = (str(mask_path), st.st_size, st.st_mtime_ns, int(channel), int(target_h), int(target_w))
    with _TTL_SESSION_LOCK:
        interp = _TTL_RESIZE_CACHE.get(key)
        if interp is not None:
            _TTL_RESIZE_CACHE.move_to_end(key)
    if interp is None:
        ys = np.clip(
            (np.arange(target_h, dtype=np.float32) + 0.5) * (src_h / target_h) - 0.5,
            0.0, src_h - 1.0,
        )
        xs = np.clip(
            (np.arange(target_w, dtype=np.float32) + 0.5) * (src_w / target_w) - 0.5,
            0.0, src_w - 1.0,
        )
        y0 = np.floor(ys).astype(np.int32)
        x0 = np.floor(xs).astype(np.int32)
        y1 = np.minimum(y0 + 1, src_h - 1)
        x1 = np.minimum(x0 + 1, src_w - 1)
        wy = (ys - y0)[:, None]
        wx = (xs - x0)[None, :]
        interp = np.empty((target_h, target_w), dtype=np.float32)
        step = max(1, 524288 // target_w)
        step = max(1, min(step, step * target_h // src_h))
        for start in range(0, target_h, step):
            rows = slice(start, start + step)
            first = y0[start]
            strip = plane[first:y1[rows][-1] + 1]
            horizontal = strip[:, x0] * (1.0 - wx) + strip[:, x1] * wx
            top = horizontal[y0[rows] - first]
            bot = horizontal[y1[rows] - first]
            interp[rows] = top * (1.0 - wy[rows]) + bot * wy[rows]
        with _TTL_SESSION_LOCK:
            if _TTL_SESSION_DEPTH > 0:
                _TTL_RESIZE_CACHE[key] = interp
                _TTL_RESIZE_CACHE.move_to_end(key)
                while len(_TTL_RESIZE_CACHE) > 2:
                    _TTL_RESIZE_CACHE.popitem(last=False)
    out = np.empty((target_h, target_w), dtype=np.uint8)
    step = max(1, 524288 // target_w)
    for start in range(0, target_h, step):
        rows = slice(start, start + step)
        values = interp[rows]
        if invert:
            values = 255.0 - values
        if opacity != 1.0:
            values = values * opacity
        out[rows] = np.rint(np.clip(values, 0.0, 255.0))
    return out


def _ttl_index(cache_dir: Path, base: Path, mask: Path | None, channel: int,
               opacity: float, invert: bool, compress: bool, tool: Path | None) -> Path:
    try:
        from PIL import __version__ as pillow
    except ImportError:
        pillow = None
    base_digest = _ttl_digest(base)
    mask_digest = None if mask is None else base_digest if mask == base else _ttl_digest(mask)
    recipe = (
        base.suffix.lower(), base_digest, mask.suffix.lower() if mask else None, mask_digest,
        int(channel), float(opacity).hex(), bool(invert), bool(compress),
        pillow, _ttl_tool_digest(tool) if tool else None,
    )
    key = hashlib.sha256(repr(recipe).encode()).hexdigest()
    return cache_dir / '.ttl-v1' / key


def bake_lightmap_channel(base: Path, cache_dir: Path, *, channel: str, value: int) -> Path:
    """Override one packed attribute on a draw-local linear copy."""
    if channel not in ('R', 'G', 'B', 'A') or type(value) is not int or not 0 <= value <= 255:
        raise ValueError('Invalid LightMap channel or value')
    pixels = _decode_rgba(base)
    if pixels is None:
        raise ValueError(f'Cannot decode MOR: {base}')
    pixels[..., 'RGBA'.index(channel)] = value
    parts, _ = _baked_parts(pixels, False, _find_texconv(), mips=0)
    digest = _parts_digest(parts)
    cache_dir.mkdir(parents=True, exist_ok=True)
    target = cache_dir / f'MOR_{digest.hex()[:BAKED_TEXTURE_DIGEST_LENGTH]}.dds'
    if not target.is_file() or _ttl_digest(target) != digest:
        _publish_parts(target, parts)
    _seed_file_sha256_cache(target, digest.hex())
    return target


_TTL_CACHE_MAX_BYTES = 512 * 1024 * 1024
_TTL_CACHE_MAX_ENTRIES = 256


def default_ttl_cache_dir() -> Path:
    """Return the shared persistent content-addressed ``.ttl-v1`` cache directory."""
    return _data_root() / Work.CACHE / 'textures' / 'ttl-v1'


def _prune_ttl_cache(
    cache_dir: Path,
    *,
    max_bytes: int = _TTL_CACHE_MAX_BYTES,
    max_entries: int = _TTL_CACHE_MAX_ENTRIES,
) -> None:
    """Bound the shared TTL cache by entry count and total DDS bytes (LRU by mtime)."""
    try:
        dds_entries: list[tuple[int, int, Path]] = []
        for entry in cache_dir.iterdir():
            if not entry.is_file() or not entry.name.startswith('TTL_') or entry.suffix.lower() != '.dds':
                continue
            try:
                st = entry.stat()
            except OSError:
                continue
            dds_entries.append((st.st_mtime_ns, st.st_size, entry))
    except OSError:
        return
    total_bytes = sum(size for _, size, _ in dds_entries)
    if len(dds_entries) <= max_entries and total_bytes <= max_bytes:
        return
    dds_entries.sort(key=lambda item: item[0])
    removed_digests: set[str] = set()
    remaining = len(dds_entries)
    for _mtime, size, dds_path in dds_entries:
        if remaining <= max_entries and total_bytes <= max_bytes:
            break
        try:
            dds_path.unlink(missing_ok=True)
            total_bytes -= size
            remaining -= 1
            stem = dds_path.stem
            if stem.startswith('TTL_'):
                removed_digests.add(stem[4:].lower())
        except OSError:
            pass
    if removed_digests:
        idx_dir = cache_dir / '.ttl-v1'
        if idx_dir.is_dir():
            try:
                for idx_file in idx_dir.iterdir():
                    if not idx_file.is_file():
                        continue
                    try:
                        with idx_file.open('rb') as stream:
                            raw_digest = stream.read(33)
                        if len(raw_digest) != 32 or raw_digest.hex()[:BAKED_TEXTURE_DIGEST_LENGTH] in removed_digests:
                            idx_file.unlink(missing_ok=True)
                    except OSError:
                        pass
            except OSError:
                pass


def bake_ttl_diffuse(
    base: str | Path,
    mask: str | Path | None,
    channel: int,
    opacity: float,
    cache_dir: Path | None = None,
    *,
    invert: bool = False,
    compress_bc7: bool = True,
) -> Path:
    """Preserve diffuse RGB and store saturate(alpha * mask) in straight alpha."""
    base_path = Path(base)
    mask_path = Path(mask) if mask is not None else None
    if not 0 <= channel <= 3 or not np.isfinite(opacity):
        raise ValueError('invalid TTL diffuse, mask channel or opacity')
    use_default_cache = cache_dir is None
    resolved_cache_dir = default_ttl_cache_dir() if use_default_cache else Path(cache_dir)
    tool = _find_texconv()
    texconv = tool if compress_bc7 else None
    index = None
    try:
        index = _ttl_index(resolved_cache_dir, base_path, mask_path, channel, opacity, invert, compress_bc7, tool)
        with index.open('rb') as stream:
            digest = stream.read(33)
        if len(digest) == 32:
            target = resolved_cache_dir / f'TTL_{digest.hex()[:BAKED_TEXTURE_DIGEST_LENGTH]}.dds'
            if _ttl_digest(target) == digest:
                _seed_file_sha256_cache(target, digest.hex())
                if use_default_cache:
                    try:
                        os.utime(target, None)
                    except OSError:
                        pass
                return target
    except OSError:
        pass

    base_rgba = _ttl_decode_cached(base_path)
    if base_rgba is None:
        raise ValueError('invalid TTL diffuse, mask channel or opacity')
    pixels = base_rgba.copy()
    if mask_path is None:
        pixels[..., 3] = round(255 * max(0.0, min(1.0, float(opacity))))
    else:
        mask_rgba = base_rgba if mask_path == base_path else _ttl_decode_cached(mask_path)
        if mask_rgba is None:
            raise ValueError(f'could not decode TTL mask {mask}')
        pixels[..., 3] = _ttl_resize_mask_cached(
            mask_path, mask_rgba, channel, *pixels.shape[:2], opacity=opacity, invert=invert
        )
        del mask_rgba
    is_srgb = _dds_is_srgb(base_path) or base_path.suffix.lower() != '.dds'
    parts, compressed = _baked_parts(pixels, is_srgb, texconv, mips=0)
    if texconv is not None and not compressed:
        # Do not pin a temporary uncompressed fallback in the TTL cache.
        index = None
    resolved_cache_dir.mkdir(parents=True, exist_ok=True)
    digest = _parts_digest(parts)
    target = resolved_cache_dir / f'TTL_{digest.hex()[:BAKED_TEXTURE_DIGEST_LENGTH]}.dds'
    with _PUBLISH_LOCK:
        if not target.is_file() or _ttl_digest(target) != digest:
            _publish_parts(target, parts)
        _seed_file_sha256_cache(target, digest.hex())
        if index is not None:
            try:
                index.parent.mkdir(exist_ok=True)
                _publish_parts(index, (digest,))
            except OSError:
                pass  # The DDS is usable even when the optional index cannot be written.
        if use_default_cache:
            _prune_ttl_cache(resolved_cache_dir)
    return target


def _safe_float_prop(material: Any, key: str, default: float = 0.0) -> float:
    raw = material.get(key)
    if raw is None or raw == '':
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def material_supports_pixel_cutout(material: Any) -> bool:
    """Return True when ``material`` can execute pixel-level ``_EnableAlphaTest``.

    Endfield's ``HGRP/CharacterNPR`` cloth/hair shaders support native GPU
    alpha-test via ``_BaseMap.a`` + ``_EnableAlphaTest=1`` + ``_ALPHATEST_ON=1``.
    Skin/face/stocking materials repurpose ``_BaseMap.a`` for shading masks
    (``maskCoverage`` / stocking power / eye scattering) and must fall back to
    geometry-level cutout culling instead.
    """
    if material is None:
        return False
    if 'eiem_float._EnableAlphaTest' not in material:
        return False
    if not _has_tex_slot(material, '_BaseMap'):
        return False
    if (
        'eiem_float._SkinRimOff' in material
        or _has_tex_slot(material, '_SDFMask')
        or _has_tex_slot(material, '_EmotionMap')
    ):
        return False
    if (
        _safe_float_prop(material, 'eiem_float._SilkStockings', 0.0) != 0.0
        or _safe_float_prop(material, 'eiem_float._Pantyhose', 0.0) != 0.0
    ):
        return False
    return True


def resolve_material_base_texture_path(
    material: Any,
    official_eff_root: Path | None = None,
) -> Path | None:
    """Resolve ``material['eiem_texture._BaseMap']`` to a readable image file."""
    if material is None:
        return None
    raw = str(material.get('eiem_texture._BaseMap', '') or '').strip()
    if not raw:
        return None
    direct = Path(raw)
    if direct.is_file():
        return direct.resolve()
    if official_eff_root is not None:
        rel_cand = (official_eff_root / raw).resolve()
        if rel_cand.is_file():
            return rel_cand
        # Official EFFMAT references look like `TextureT_actor_liino_cloth_01_D_13`
        # -> `textures/T_actor_liino_cloth_01_D.png`.
        token = raw
        if token.startswith('Texture'):
            token = token[len('Texture'):]
        parts = token.rsplit('_', 1)
        stem_guess = parts[0] if len(parts) == 2 and parts[1].isdigit() else token
        tex_dir = official_eff_root / 'textures'
        if tex_dir.is_dir():
            target_cf = (stem_guess + '.png').casefold()
            for cand in tex_dir.iterdir():
                if cand.is_file() and cand.name.casefold() == target_cf:
                    return cand.resolve()
    return None


def _scaled_bc7_dims(src_h: int, src_w: int, max_dim: int) -> tuple[int, int]:
    """Compute aspect-preserving BC7-aligned ``(h, w)`` capped at ``max_dim``."""
    cap = int(max_dim)
    if cap <= 0 or max(src_h, src_w) <= cap:
        return src_h, src_w
    scale = cap / float(max(src_h, src_w))
    cap_aligned = max(4, (cap // 4) * 4)

    def _align(val: float) -> int:
        rounded = int(round(val / 4.0)) * 4
        return max(4, min(cap_aligned, rounded))

    return _align(src_h * scale), _align(src_w * scale)


def _resize_rgba_bilinear(
    pixels: np.ndarray, target_h: int, target_w: int
) -> np.ndarray:
    """Pure-numpy bilinear resize of an ``HxWx4`` uint8 RGBA image."""
    if pixels.shape[0] == target_h and pixels.shape[1] == target_w:
        return pixels
    out = np.empty((target_h, target_w, pixels.shape[2]), dtype=np.uint8)
    for ch in range(pixels.shape[2]):
        out[..., ch] = _resize_plane_bilinear(pixels[..., ch], target_h, target_w)
    return out


def bake_cutout_diffuse(
    base: str | Path,
    mask_plane: np.ndarray,
    cache_dir: Path,
    *,
    preserve_base_alpha: bool = False,
    compress_bc7: bool = True,
    max_dim: int = 0,
) -> Path:
    """Bake a cutout mask into ``base``'s alpha channel for pixel-level alpha-test.

    Preserves ``base`` RGB verbatim in its source sRGB/linear color space and
    writes a content-addressed DDS (BC7 when ``texconv.exe`` is available and
    ``compress_bc7=True``, else uncompressed RGBA8).  When ``max_dim > 0`` and
    the source exceeds ``max_dim``, both base RGB and mask are downscaled to a
    BC7-aligned resolution before compositing.  Non-DDS inputs (e.g. official
    Unity PNGs) are flipped vertically into native D3D11 row order before
    compositing with ``mask_plane``.
    """
    base_path = Path(base).resolve()
    st = base_path.stat()
    is_srgb = _dds_is_srgb(base_path) or base_path.suffix.lower() != '.dds'
    mask_u8 = np.ascontiguousarray(mask_plane, dtype=np.uint8)
    mask_digest = hashlib.sha1(
        f'{mask_u8.shape[0]}x{mask_u8.shape[1]}:'.encode('ascii')
        + mask_u8.tobytes()
    ).hexdigest()[:16]
    texconv = _find_texconv() if compress_bc7 else None
    use_bc7 = texconv is not None
    cap_dim = max(0, int(max_dim))
    cache_key = (
        str(base_path),
        int(st.st_mtime_ns),
        int(st.st_size),
        mask_digest,
        bool(preserve_base_alpha),
        bool(is_srgb),
        bool(use_bc7),
        cap_dim,
        str(Path(cache_dir).resolve()),
    )
    cached = _CUTOUT_BAKE_CACHE.get(cache_key)
    if cached is not None and cached.is_file():
        return cached

    # Named after what goes into the bake, not where the base lives or when
    # it was written: the file name is the exported Texture's name.
    sig_parts = [file_sha256(base_path), mask_digest, *map(str, cache_key[4:7])]
    if cap_dim > 0:
        sig_parts.append(f'max={cap_dim}')
    sig = baked_texture_digest('|'.join(sig_parts).encode('utf-8'))
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    target = cache_dir / f'Cutout_{sig}.dds'
    if target.is_file():
        _CUTOUT_BAKE_CACHE[cache_key] = target
        return target

    pixels = _decode_rgba(base_path)
    if pixels is None or pixels.ndim != 3 or pixels.shape[2] < 4:
        raise ValueError(f'could not decode cutout diffuse base {base_path}')
    pixels = pixels.copy()
    if base_path.suffix.lower() != '.dds':
        # Official/authored PNGs store top-down rows, whereas D3D11 DDS and
        # RabbitFX cutout masks store row 0 at v = 0.
        pixels = pixels[::-1].copy()

    if cap_dim > 0:
        dst_h, dst_w = _scaled_bc7_dims(pixels.shape[0], pixels.shape[1], cap_dim)
        if (dst_h, dst_w) != pixels.shape[:2]:
            pixels = _resize_rgba_bilinear(pixels, dst_h, dst_w)

    if mask_u8.shape != pixels.shape[:2]:
        mask_aligned = _resize_plane_bilinear(mask_u8, *pixels.shape[:2])
    else:
        mask_aligned = mask_u8

    if preserve_base_alpha:
        pixels[..., 3] = (
            (pixels[..., 3].astype(np.uint16) * mask_aligned.astype(np.uint16))
            // 255
        ).astype(np.uint8)
    else:
        pixels[..., 3] = mask_aligned

    parts, _ = _baked_parts(pixels, is_srgb, texconv, mips=1)
    _publish_parts(target, parts)
    _seed_file_sha256_cache(target, _parts_digest(parts).hex())
    _CUTOUT_BAKE_CACHE[cache_key] = target
    return target


def activate_material_alpha_cutout(
    material: Any,
    baked_base_path: str | Path,
    *,
    addon: Any = None,
) -> None:
    """Bind ``baked_base_path`` to ``_BaseMap`` and activate GPU alpha-test."""
    base_str = str(baked_base_path)
    material['eiem_texture._BaseMap'] = base_str

    is_transparent = (
        _safe_float_prop(material, 'eiem_float._SurfaceType', 0.0) != 0.0
        or _safe_float_prop(material, 'eiem_float._Surface', 0.0) != 0.0
        or _safe_float_prop(material, 'eiem_float._DstBlend', 0.0) > 0.5
    )
    already_cutout = (
        _safe_float_prop(material, 'eiem_float._EnableAlphaTest', 0.0) != 0.0
    )

    switched = False
    if addon is not None and not is_transparent:
        try:
            addon.material_editor.features.set_switch(
                material, '_EnableAlphaTest', True
            )
            switched = True
        except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
            switched = False

    if not switched:
        material['eiem_float._EnableAlphaTest'] = '1'
        material['eiem_keyword._ALPHATEST_ON'] = '1'

    if is_transparent:
        if not already_cutout:
            # Do not inherit an unused high official threshold (e.g. 0.423 on
            # zhuangfy_cloth_02) that would clip away valid sheer cloth alpha.
            material['eiem_float._AlphaClipThreshold'] = '0.1'
    else:
        if not already_cutout:
            material['eiem_float._AlphaClipThreshold'] = '0.5'
            # Only stamp cutout render_queue when flipping a non-cutout material;
            # preserve authored native queues (e.g. 2015/2460/2985) on already-cutout
            # baselines (aligned with EFF-blender commit 7a27cd4).
            material['eiem_render_queue'] = '2450'
            material['eiem_tag.RenderType'] = 'Opaque'


def _eff_transcode_target(prop: str, fmt_tag: str) -> str:
    """The DDS format texconv should write for an unsupported source."""
    is_srgb = prop in _SRGB_SLOTS
    if fmt_tag == 'narrow-bc-format':
        return 'R8G8B8A8_UNORM_SRGB' if is_srgb else 'R8G8B8A8_UNORM'
    return 'BC7_UNORM_SRGB' if is_srgb else 'BC7_UNORM'


def ensure_eff_supported_texture(
    path: Path, prop: str, out_dir: Path
) -> tuple[str, str | None]:
    """Transcode legacy DDS formats (BC1/BC3/etc.) to BC7 via texconv if needed."""
    supported, fmt_tag = _dds_is_eff_supported(path)
    if supported:
        return str(path), None
    target_fmt = _eff_transcode_target(prop, fmt_tag)
    cache_key = (str(path), target_fmt)
    if cache_key in _TRANSCODED_CACHE:
        return (
            _TRANSCODED_CACHE[cache_key],
            f'transcoded {path.name} ({fmt_tag} -> {target_fmt})',
        )
    texconv = _find_texconv()
    if texconv is None:
        return (
            str(path),
            f'unsupported DDS {fmt_tag} and texconv.exe not found',
        )
    cache_dir = (Path(out_dir).parent / '.eff_transcoded_dds').resolve()
    cache_dir.mkdir(parents=True, exist_ok=True)
    digest = baked_texture_digest(f'{file_sha256(path)}|{target_fmt}'.encode('utf-8'))
    tmp_dir = cache_dir / f'tmp_{digest}'
    tmp_dir.mkdir(parents=True, exist_ok=True)
    dest = cache_dir / f'{path.stem}_{digest}.dds'
    if not dest.is_file():
        cmd = [
            '-f',
            target_fmt,
            '-dx10',
            '-y',
            '-nologo',
            '-o',
            str(tmp_dir),
            str(path),
        ]
        cp = pc.run_tool(texconv, cmd)
        produced = tmp_dir / (path.stem + '.dds')
        if cp.returncode != 0 or not produced.is_file():
            shutil.rmtree(tmp_dir, ignore_errors=True)
            tail = (cp.stdout or '').strip()[-160:]
            return (
                str(path),
                f'texconv failed for {path.name} ({fmt_tag}): {tail}',
            )
        shutil.move(str(produced), str(dest))
    shutil.rmtree(tmp_dir, ignore_errors=True)
    _TRANSCODED_CACHE[cache_key] = str(dest)
    _TRANSCODED_REPORT.append({
        'source': str(path),
        'source_format': fmt_tag,
        'target_format': target_fmt,
        'output': str(dest),
    })
    print('TRANSCODED_DDS', path.name, fmt_tag, '->', target_fmt)
    return str(dest), f'transcoded {path.name} ({fmt_tag} -> {target_fmt})'


def _has_bound_tex_slot(source_mat: Any, slot: str) -> bool:
    """Return True when ``source_mat`` actually binds a non-empty texture on ``slot``."""
    key = 'eiem_texture.' + slot
    return key in source_mat and bool(str(source_mat.get(key) or '').strip())


def _pick_tex_slot(source_mat: Any, slots: Sequence[str]) -> str | None:
    """Prefer slots with a real ``eiem_texture.*`` binding over empty stubs."""
    for prop in slots:
        if _has_bound_tex_slot(source_mat, prop):
            return prop
    for prop in slots:
        if _has_tex_slot(source_mat, prop):
            return prop
    return None


def _has_tex_slot(source_mat: Any, slot: str) -> bool:
    """Return True when ``source_mat`` can supply ``slot`` texture metadata."""
    if 'eiem_texture.' + slot in source_mat:
        return True
    declares_shape = (
        'eiem_texture_scale.' + slot in source_mat
        or 'eiem_texture_offset.' + slot in source_mat
    )
    if not declares_shape:
        return False
    return any(str(key).startswith('eiem_texture.') for key in source_mat.keys())


_GLOW_ALPHA_MASK_CACHE: dict[tuple[str, str, bool], str] = {}


def bake_alpha_masked_emissive(
    path: str | Path,
    cache_dir: Path,
    *,
    compress_bc7: bool = True,
) -> tuple[str, str | None]:
    """Premultiply RGB by alpha for RabbitFX GlowMaps that store a mask in alpha.

    RabbitFX multiplies ``glow.rgb * glow.a * brightness``.  Some mods copy the
    full diffuse albedo into ``GlowMap`` RGB and mask it with alpha (97%+
    ``A == 0``).  Unity's ``_EmissionMap`` ignores alpha, so binding the raw
    file floods the entire surface with additive emission.  When ``A`` masks
    non-black RGB pixels, bake ``RGB *= A / 255`` with ``A = 255`` into a
    cached DDS and return its path.
    """
    src = Path(path).resolve()
    key = (str(src), str(cache_dir), compress_bc7)
    cached = _GLOW_ALPHA_MASK_CACHE.get(key)
    if cached is not None:
        return cached, None
    rgba = _decode_rgba(src)
    if rgba is None or rgba.size == 0 or rgba.shape[2] < 4:
        return '', f'GlowMap: cannot verify alpha coverage; skipped {src.name}'
    alpha = rgba[..., 3]
    if alpha.min() == 255:
        _GLOW_ALPHA_MASK_CACHE[key] = str(src)
        _EMISSIVE_NONBLACK_CACHE[str(src)] = int(rgba[..., :3].max()) > 2
        return str(src), None
    # The shader samples sRGB as linear before multiplication. Index a small
    # lookup table instead of allocating multiple full-size float images.
    is_srgb = _dds_is_srgb(src) or src.suffix.lower() != '.dds'
    values = np.arange(256, dtype=np.float32) / 255
    linear = values
    if is_srgb:
        linear = np.where(values <= 0.04045, values / 12.92, ((values + 0.055) / 1.055) ** 2.4)
    masked = values[:, None] * linear
    if is_srgb:
        masked = np.where(masked <= 0.0031308, 12.92 * masked, 1.055 * masked ** (1 / 2.4) - 0.055)
    lut = np.rint(masked * 255).astype(np.uint8)
    for channel in range(3):
        rgba[..., channel] = lut[alpha, rgba[..., channel]]
    rgba[..., 3] = 255
    texconv = _find_texconv() if compress_bc7 else None
    parts, _ = _baked_parts(rgba, is_srgb, texconv, mips=0)
    cache_dir.mkdir(parents=True, exist_ok=True)
    digest_hex = _parts_digest(parts).hex()
    target = cache_dir / f'GLOWMASK_{digest_hex[:BAKED_TEXTURE_DIGEST_LENGTH]}.dds'
    if not target.is_file():
        _publish_parts(target, parts)
        _seed_file_sha256_cache(target, digest_hex)
    result = str(target)
    _GLOW_ALPHA_MASK_CACHE[key] = result
    _EMISSIVE_NONBLACK_CACHE[result] = int(rgba[..., :3].max()) > 2
    return result, (
        f'premultiplied alpha mask into emissive RGB for {src.name} -> {target.name}'
    )


def emissive_texture_is_nonblack(path: str | Path) -> bool:
    """Return True unless ``path`` decodes to an all-black placeholder image."""
    resolved = str(Path(path).resolve())
    cached = _EMISSIVE_NONBLACK_CACHE.get(resolved)
    if cached is not None:
        return cached
    rgba = _decode_rgba(Path(resolved))
    if rgba is None or rgba.size == 0:
        _EMISSIVE_NONBLACK_CACHE[resolved] = True
        return True
    nonblack = int(rgba[..., :3].max()) > 2
    _EMISSIVE_NONBLACK_CACHE[resolved] = nonblack
    return nonblack


def activate_material_emission(material: Any, addon: Any = None) -> None:
    """Enable ``_UseEmission``, ``_EMISSION``, and non-black ``_EmissionColor``."""
    switched = False
    if addon is not None:
        try:
            addon.material_editor.features.set_switch(
                material, '_UseEmission', True
            )
            switched = True
        except (AttributeError, KeyError, RuntimeError, TypeError, ValueError):
            switched = False
    if not switched:
        if (
            'eiem_float._UseEmission' in material
            or _has_tex_slot(material, '_EmissionMap')
            or _has_tex_slot(material, '_EmissiveTex')
            or _has_tex_slot(material, '_EmissionTex')
        ):
            material['eiem_float._UseEmission'] = '1'
        if 'eiem_keyword._EMISSION' in material or any(
            str(k).startswith('eiem_keyword.') for k in material.keys()
        ):
            material['eiem_keyword._EMISSION'] = '1'
    # ``EFF_Blender``'s ``set_switch(..., '_UseEmission', True)`` falls back to
    # writing only ``eiem_float._UseEmission`` without ``eiem_keyword._EMISSION``
    # when a material profile is unrecognized (e.g. official ``body_01`` has no
    # ``_MetallicGlossMap``).  Ensure the keyword matches so downstream emission
    # checks treat it as enabled.
    use_em = str(material.get('eiem_float._UseEmission', '')).strip().casefold()
    if use_em in ('1', '1.0', 'true'):
        kw_em = str(material.get('eiem_keyword._EMISSION', '')).strip().casefold()
        if kw_em not in ('1', '1.0', 'true'):
            material['eiem_keyword._EMISSION'] = '1'

    for color_key in ('eiem_value4._EmissionColor', 'eiem_color._EmissionColor'):
        if color_key in material:
            raw = str(material.get(color_key, '')).strip()
            try:
                comps = [float(x) for x in raw.split(',')]
            except ValueError:
                comps = []
            if len(comps) < 3 or max(comps[:3]) <= 1e-4:
                alpha = comps[3] if len(comps) >= 4 else 1.0
                material[color_key] = f'1,1,1,{alpha:g}'
            break
    else:
        if _has_tex_slot(material, '_EmissionMap'):
            material['eiem_value4._EmissionColor'] = '1,1,1,1'

    if 'eiem_float._EmissionBrightness' in material:
        try:
            bright = float(material['eiem_float._EmissionBrightness'])
        except (TypeError, ValueError):
            bright = 0.0
        if bright <= 0.0:
            material['eiem_float._EmissionBrightness'] = '1'


def _missing_texture_slot(
    kind: str, source_mat: Any, path: Path, slots: str, detail: str = '',
) -> tuple[None, str]:
    name = getattr(source_mat, 'name', 'source material')
    if not any(str(key).startswith('eiem_texture.') for key in source_mat.keys()):
        detail += '; no texture bindings (scale/offset alone do not establish a slot)'
    return None, f'{kind}: {name} has no {slots} slot for this override{detail}; skipped {path.name}'


def resolve_material_slot_for_kind(
    kind: str,
    source_mat: Any,
    path: Path,
) -> tuple[str | None, str | None]:
    """Map an EFMI semantic texture ``kind`` onto an EFF material property."""
    if kind in _CUTOUT_ONLY_KINDS:
        # Handled via UV-sampled triangle culling in `export/cutouts.py`.
        return None, None
    if kind in ('HighLightMap', 'Highlight'):
        if _has_tex_slot(source_mat, '_HighlightMap'):
            return '_HighlightMap', None
        if _has_tex_slot(source_mat, '_LineMap'):
            return '_LineMap', None
        if not _has_tex_slot(source_mat, '_SpecRampMap'):
            return _missing_texture_slot(kind, source_mat, path, '_HighlightMap/_LineMap/_SpecRampMap')
        w, h = _texture_dimensions(path)
        if 0 < h <= 16 and w >= 64:
            return '_SpecRampMap', None
        size = f'{w}x{h}' if w and h else 'unknown dimensions'
        return _missing_texture_slot(
            kind, source_mat, path, '2D _HighlightMap/_LineMap',
            f'; _SpecRampMap requires a ramp strip (width >= 64, height 1-16; got {size})',
        )
    slots = texture_slots(kind)
    if slots:
        chosen = _pick_tex_slot(source_mat, slots)
        if chosen is not None:
            return chosen, None
        if kind == 'EmotionMap':
            # Shared emotion atlases also reach non-face passes.
            return None, None
        return _missing_texture_slot(kind, source_mat, path, '/'.join(slots))
    if kind in ('Mask', 'DecalOverlay'):
        return None, None
    return (
        None,
        f'{kind}: no proven EFF texture slot mapping; skipped {path.name}',
    )


#: ``source`` of an ``efmi_baked_diffuse_variants_json`` row the exporter
#: baked, one diffuse per state of a TTL opacity key.  A row without it is a
#: mod-original variant (``reconstruct.py``), which the colour-variant stage
#: bakes as every other TTL diffuse.
TTL_VARIANT_SOURCE = 'ttl_states'


def ttl_variants_are_stepped(variants: Any) -> bool:
    """Whether ``variants`` are the exporter's per-state TTL bakes.

    Only rows all marked ``source == TTL_VARIANT_SOURCE`` are; anything else
    (absent, unreadable, unmarked or mixed) is treated as mod originals, so
    properties written before the marker existed behave as they did.
    """
    return (
        isinstance(variants, list)
        and bool(variants)
        and all(
            isinstance(variant, dict)
            and variant.get('source') == TTL_VARIANT_SOURCE
            for variant in variants
        )
    )


def bake_ttl_colour_variants(
    obj: Any, textures: Sequence[str], mod_root: Path, cache_dir: Path,
    *, stepped: bool, compress_bc7: bool = True,
) -> list[str]:
    """Bake the TTL alpha into each ``textures`` a colour variant will bind.

    ``obj`` is the TTL draw the variants belong to; its ``Mask`` override,
    alpha and mask settings name the bake.  A ``stepped`` draw's textures are
    returned untouched: they were baked per opacity state and the bake would
    overwrite each state's alpha with the default one.
    """
    if stepped:
        return list(textures)
    overrides = json_prop(obj, 'efmi_texture_overrides_json', {})
    mask_rel = ((overrides or {}).get('Mask') or {}).get('path')
    mask = (mod_root / mask_rel).resolve() if mask_rel else None
    if mask is not None and not mask.is_file():
        mask = None
    alpha_raw = obj.get('efmi_ttl_alpha')
    alpha = float(alpha_raw) if alpha_raw is not None else 1.0
    channel = int(obj.get('efmi_ttl_mask_channel', 0) or 0)
    invert = bool(obj.get('efmi_ttl_mask_invert', False))
    tex_list = list(textures)
    unique_textures = list(dict.fromkeys(tex_list))
    if len(unique_textures) >= 2:
        _find_texconv()
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = {
                texture: pool.submit(
                    bake_ttl_diffuse,
                    texture,
                    mask,
                    channel,
                    alpha,
                    cache_dir,
                    invert=invert,
                    compress_bc7=compress_bc7,
                )
                for texture in unique_textures
            }
            resolved = {texture: str(fut.result().resolve()) for texture, fut in futures.items()}
        return [resolved[texture] for texture in tex_list]
    return [
        str(
            bake_ttl_diffuse(
                texture,
                mask,
                channel,
                alpha,
                cache_dir,
                invert=invert,
                compress_bc7=compress_bc7,
            ).resolve()
        )
        for texture in tex_list
    ]


@dataclass(frozen=True)
class TtlBakePlan:
    """What ``bake_ttl_diffuse`` is to be called with for one TTL draw.

    ``variants`` is empty for one bake at ``alpha``.  Otherwise it holds one
    ``(state index, alpha)`` per reachable step of the opacity key, in key
    order, and ``default_state`` is the step the base diffuse is baked at.
    """

    alpha: float
    mask_channel: int
    mask_invert: bool
    variants: tuple[tuple[int, float], ...] = ()
    default_state: int = 0
    #: The switch variable the ``conditions`` of each variant name.
    variable: str = ''


def decided_ttl_bake_plan(
    decision: Any,
    stepped_allowed: bool,
    float_domains: Mapping[str, Sequence[Any]],
    defaults_int: Mapping[str, int],
    box: Mapping[str, Any],
    expr: str | None,
    defaults: Mapping[str, Any],
) -> TtlBakePlan | None:
    """Return the bake plan the TTL adapter's decision settles for a draw.

    ``decision`` is a decoded ``MaterialDecision`` (``None`` when the draw has
    none or the payload cannot be read); ``None`` comes back unless it carries
    an opacity (a merged decision keeps the first adapter as its ``source``
    whichever one gave the opacity), and the caller then bakes by its
    fallback path.
    ``stepped_allowed`` is whether the exporter may write one diffuse per
    switch state (colour switches on, nothing pre-baked); without it every
    opacity is one bake, as on the fallback path.

    A stepped opacity keeps the steps the exporter can reach: the states the
    draw's own assignment box (``box``) rules out are not baked, exactly as
    the fallback path does.  Each step's alpha is read by the exporter's own
    expression reader (``eval_scalar_expression``), so a decided draw bakes
    the numbers the fallback path bakes; the decision's own value stands in
    only when that reader cannot evaluate the expression.
    """
    from studio.pipeline.blender.export.conditions import eval_scalar_expression

    opacity = getattr(decision, 'opacity', None)
    if opacity is None:
        return None
    channel = opacity.mask_channel if opacity.mask_channel in (0, 1, 2, 3) else 0
    invert = bool(opacity.mask_invert)
    single = TtlBakePlan(
        alpha=1.0 if opacity.alpha is None else max(0.0, float(opacity.alpha)),
        mask_channel=channel,
        mask_invert=invert,
    )
    if opacity.kind != 'cycle' or not stepped_allowed:
        return single
    states = float_domains.get(opacity.variable)
    if states is None or not opacity.levels:
        return single
    allowed_states: set[int] | None = None
    for box_var, box_vals in box.items():
        if box_var.casefold() == opacity.variable.casefold():
            allowed_states = set(box_vals)
            break
    by_state = {index: level for index, level in enumerate(opacity.levels)}
    reachable = [
        index for index in range(min(len(states), len(opacity.levels)))
        if allowed_states is None or index in allowed_states
    ]
    alphas = {
        index: _plan_alpha(expr, defaults, opacity.variable, states[index], by_state[index].alpha)
        for index in reachable
    }
    if len(reachable) >= 2:
        default_state = defaults_int.get(opacity.variable, 0)
        return TtlBakePlan(
            alpha=alphas.get(default_state, alphas[reachable[0]]),
            mask_channel=channel,
            mask_invert=invert,
            variants=tuple((index, alphas[index]) for index in reachable),
            default_state=default_state if default_state in alphas else reachable[0],
            variable=opacity.variable,
        )
    if reachable:
        return TtlBakePlan(
            alpha=alphas[reachable[0]], mask_channel=channel, mask_invert=invert
        )
    return single


def _plan_alpha(
    expr: str | None,
    defaults: Mapping[str, Any],
    variable: str,
    value: Any,
    decided: float | None,
) -> float:
    from studio.pipeline.blender.export.conditions import eval_scalar_expression

    alpha = eval_scalar_expression(expr, {**defaults, variable: value}) if expr else None
    if alpha is None:
        alpha = decided
    return max(0.0, float(alpha if alpha is not None else 1.0))


def decided_texture_overrides(
    draw_textures: dict[str, Any] | None,
    decision_raw: Any,
    resources: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, list[str]]:
    """Apply a draw's material decision to its texture table.

    ``draw_textures`` is the ``efmi_texture_overrides_json`` payload
    (``{kind: {resource, path}}``), ``decision_raw`` the
    ``efmi_material_decision_json`` property beside it.  A kind the decision
    settles takes the decided resource and the file that resource loads; a
    kind it does not settle is left exactly as the parser bound it.  With no
    usable decision (absent, unreadable, a newer payload) the table is
    returned as it is, which keeps the fallback path unchanged.

    Returns ``(table, warnings)``.  A decided resource whose file cannot be
    found is reported and left out: the exporter then warns about the missing
    kind exactly as it does for a parser binding without a file.  A decided
    resource that differs from the one the parser bound for that kind is
    reported too, and still exported: the two tables are filled by different
    rules, and the decision is the one that settles the kind.
    """
    from studio.pipeline.efmi.material_decisions import (
        decode_material_decision,
    )

    if not decision_raw:
        return draw_textures, []
    decision = decode_material_decision(decision_raw)
    if decision is None or not decision.textures:
        return draw_textures, []
    table = dict(draw_textures or {})
    warnings: list[str] = []
    for kind, resource in decision.textures.items():
        # ``resources`` is either the parsed ``{name: ResourceDef}`` table or
        # the ``{name: {filename, normalized_filename}}`` scene property.
        definition = (resources or {}).get(resource)
        if isinstance(definition, Mapping):
            path = definition.get('normalized_filename')
        else:
            path = getattr(definition, 'normalized_filename', None)
        if not path:
            warnings.append(
                f'{kind}: {decision.source} decided {resource}, '
                f'which has no texture file; kept the parser binding'
            )
            continue
        # The decision and the parser's table are filled by different rules
        # and may name different resources for one kind.  The decision is
        # what is exported; the disagreement is only reported.
        bound = (draw_textures or {}).get(kind)
        bound_resource = (
            str(bound.get('resource', '') or '') if isinstance(bound, Mapping) else ''
        )
        if bound_resource and bound_resource != resource:
            warnings.append(
                f'{kind}: {decision.source} decided {resource} where the parser '
                f'bound {bound_resource}; the decision is exported'
            )
        table[kind] = {'resource': resource, 'path': path}
    return table, warnings


def prepare_material_texture(
    path: Path, kind: str, prop: str, out_dir: Path, warnings: list[str],
    inputs: dict[str, str] | None = None,
) -> str:
    """Apply the same conversion and GlowMap masking to base and colour Parts."""
    prepared, note = ensure_eff_supported_texture(path, prop, out_dir)
    if note:
        warnings.append(note)
    if prop in ('_EmissionMap', '_EmissiveTex', '_EmissionTex') and (
        kind == 'GlowMap' or 'glow' in path.name.lower()
    ):
        masked, note = bake_alpha_masked_emissive(prepared, out_dir.parent / '.eff_glow_cache')
        if note:
            warnings.append(note)
        if inputs is not None and masked and masked != prepared:
            inputs[masked] = prepared
        return masked
    return prepared


def material_texture_overrides(
    entry: dict[str, Any],
    source_mat: Any,
    mod_root: Path,
    out_dir: Path,
    *,
    inputs: dict[str, str] | None = None,
    bound_resources: dict[str, str] | None = None,
) -> tuple[dict[str, str], list[str]]:
    """Map parsed EFMI texture resources onto cloned EFF material slots."""
    spec: dict[str, str] = {}
    warnings: list[str] = []
    textures = entry.get('textures') or {}
    for kind, info in textures.items():
        if kind in _CUTOUT_ONLY_KINDS or (
            kind == 'Mask' and entry.get('ttl_mask_used')
        ):
            continue
        rel = str((info or {}).get('path', ''))
        if not rel:
            warnings.append(f'{kind}: resource has no filename')
            continue
        path = (Path(mod_root) / rel).resolve()
        if not path.is_file():
            folded = resolve_case_folded(path)
            if folded is None:
                warnings.append(f'{kind}: missing texture file {path}')
                continue
            warnings.append(
                f'{kind}: no file named {path.name}; using {folded.name} '
                f'(differs only in letter case)'
            )
            path = folded
        prop, warn = resolve_material_slot_for_kind(kind, source_mat, path)
        if warn:
            warnings.append(warn)
        if prop is None:
            continue
        if (
            kind == 'SplitNormalMap'
            and prop == '_BumpMap'
            and 'NormalMap' in textures
        ):
            continue
        if prop in ('_EmissionMap', '_EmissiveTex', '_EmissionTex'):
            # Skip binding an unmodified vanilla black dump (`t=<hash>`) onto a
            # material that originally had `_UseEmission == 0`.
            is_hash_dump = 't=' in path.name.lower()
            orig_em = str(
                source_mat.get('eiem_float._UseEmission', '0')
            ).strip()
            if (
                is_hash_dump
                and orig_em in ('0', '0.0', 'false', '')
                and not emissive_texture_is_nonblack(path)
            ):
                continue
        if (kind == 'Emissive' and entry.get('glow_resource')
                and entry['glow_resource'] == info.get('resource')):
            kind = 'GlowMap'
        spec[prop] = prepare_material_texture(path, kind, prop, out_dir, warnings, inputs)
        if bound_resources is not None:
            bound_resources[prop] = str(info.get('resource') or '')
    return spec, warnings
