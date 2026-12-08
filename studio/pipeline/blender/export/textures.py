"""DDS support detection, texconv transcoding, emissive activation, and slot mapping."""
from __future__ import annotations

import hashlib
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.deps.resolver import DependencyResolver  # noqa: E402
from studio.paths import data_root as _data_root  # noqa: E402
from studio.pipeline.efmi.linear_dds import rgba8_unorm_dds  # noqa: E402
from studio.pipeline.efmi.texture_pixels import compose_untinted_rgba  # noqa: E402
from studio.pipeline.efmi.texture_pixels import load_rgba  # noqa: E402

_TEXCONV_PATH: Path | None = None
_TEXCONV_SEARCHED = False
_TRANSCODED_CACHE: dict[tuple[str, str], str] = {}
_TRANSCODED_REPORT: list[dict[str, str]] = []
_EMISSIVE_NONBLACK_CACHE: dict[str, bool] = {}
_CUTOUT_BAKE_CACHE: dict[tuple[Any, ...], Path] = {}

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
        _TEXCONV_SEARCHED = True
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
    return _TEXCONV_PATH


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
    pf_flags, fourcc, rgb_bits, r_mask, g_mask, b_mask, a_mask = (
        struct.unpack_from('<I4sIIIII', hdr, 80)
    )
    if fourcc == b'DX10' and len(hdr) >= 148:
        dxgi_fmt = struct.unpack_from('<I', hdr, 128)[0]
        if dxgi_fmt in (28, 29, 83, 84, 98, 99):
            return True, f'DXGI_{dxgi_fmt}'
        return False, f'DXGI_{dxgi_fmt}'
    if fourcc in (b'ATI2', b'BC5U', b'BC5S'):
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
    payload = rgba8_unorm_dds(composed)
    cache_dir.mkdir(parents=True, exist_ok=True)
    target = cache_dir / (
        'LayerMix_' + hashlib.sha256(payload).hexdigest() + '.dds'
    )
    if not target.is_file():
        with tempfile.NamedTemporaryFile(dir=cache_dir, delete=False) as output:
            tmp = Path(output.name)
        try:
            tmp.write_bytes(payload)
            tmp.replace(target)
        finally:
            tmp.unlink(missing_ok=True)
    return target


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
            str(texconv),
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
        cp = subprocess.run(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
        )
        produced = tmp_dir / (path.stem + '.dds')
        if cp.returncode != 0 or not produced.is_file():
            return None
        return _read_uncompressed_rgba8_dds(produced)


def _resize_plane_bilinear(
    plane: np.ndarray, target_h: int, target_w: int
) -> np.ndarray:
    """Pure-numpy bilinear resize of a 2D float32 plane."""
    src_h, src_w = plane.shape
    if src_h == target_h and src_w == target_w:
        return plane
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
    top = (
        plane[y0[:, None], x0[None, :]] * (1.0 - wx)
        + plane[y0[:, None], x1[None, :]] * wx
    )
    bot = (
        plane[y1[:, None], x0[None, :]] * (1.0 - wx)
        + plane[y1[:, None], x1[None, :]] * wx
    )
    return top * (1.0 - wy) + bot * wy


def bake_ttl_diffuse(
    base: str | Path,
    mask: str | Path | None,
    channel: int,
    opacity: float,
    cache_dir: Path,
    *,
    invert: bool = False,
    compress_bc7: bool = True,
) -> Path:
    """Preserve diffuse RGB and store saturate(alpha * mask) in straight alpha."""
    base_path = Path(base)
    pixels = _decode_rgba(base_path)
    if pixels is None or not 0 <= channel <= 3 or not np.isfinite(opacity):
        raise ValueError('invalid TTL diffuse, mask channel or opacity')
    if mask is None:
        pixels[..., 3] = round(255 * max(0.0, min(1.0, float(opacity))))
    else:
        mask_rgba = _decode_rgba(Path(mask))
        if mask_rgba is None:
            raise ValueError(f'could not decode TTL mask {mask}')
        values = mask_rgba[..., channel].astype(np.float32)
        if values.shape != pixels.shape[:2]:
            values = _resize_plane_bilinear(
                values, pixels.shape[0], pixels.shape[1]
            )
        if invert:
            values = 255.0 - values
        pixels[..., 3] = np.rint(np.clip(values * opacity, 0, 255)).astype(
            np.uint8
        )
    is_srgb = _dds_is_srgb(base_path) or base_path.suffix.lower() != '.dds'
    payload = rgba8_unorm_dds(pixels, srgb=is_srgb)
    # Compress to BC7 when texconv is available: uncompressed RGBA8 at the
    # source resolution (these mod diffuse maps are routinely 8192²) costs
    # 256MB+ per baked texture, which is not shippable.  Fall back to the
    # raw payload when the compressor is missing or fails.
    texconv = _find_texconv() if compress_bc7 else None
    if texconv is not None:
        target_fmt = 'BC7_UNORM_SRGB' if is_srgb else 'BC7_UNORM'
        with tempfile.TemporaryDirectory(prefix='eff_ttl_bc7_') as tmpdir:
            tmp_dir = Path(tmpdir)
            src_raw = tmp_dir / 'src.dds'
            out_sub = tmp_dir / 'out'
            out_sub.mkdir()
            src_raw.write_bytes(payload)
            cmd = [
                str(texconv),
                '-f',
                target_fmt,
                '-bc',
                'q',
                '-dx10',
                '-m',
                '0',
                '-y',
                '-nologo',
                '-o',
                str(out_sub),
                str(src_raw),
            ]
            cp = subprocess.run(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
            )
            produced = out_sub / 'src.dds'
            if cp.returncode == 0 and produced.is_file():
                payload = produced.read_bytes()
    cache_dir.mkdir(parents=True, exist_ok=True)
    target = cache_dir / ('TTL_' + hashlib.sha256(payload).hexdigest() + '.dds')
    if not target.is_file():
        with tempfile.NamedTemporaryFile(dir=cache_dir, delete=False) as stream:
            tmp = Path(stream.name)
        try:
            tmp.write_bytes(payload)
            tmp.replace(target)
        finally:
            tmp.unlink(missing_ok=True)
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


def bake_cutout_diffuse(
    base: str | Path,
    mask_plane: np.ndarray,
    cache_dir: Path,
    *,
    preserve_base_alpha: bool = False,
    compress_bc7: bool = True,
) -> Path:
    """Bake a cutout mask into ``base``'s alpha channel for pixel-level alpha-test.

    Preserves ``base`` RGB verbatim in its source sRGB/linear color space and
    writes a content-addressed DDS (BC7 when ``texconv.exe`` is available and
    ``compress_bc7=True``, else uncompressed RGBA8).  Non-DDS inputs (e.g.
    official Unity PNGs) are flipped vertically into native D3D11 row order
    before compositing with ``mask_plane``.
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
    cache_key = (
        str(base_path),
        int(st.st_mtime_ns),
        int(st.st_size),
        mask_digest,
        bool(preserve_base_alpha),
        bool(is_srgb),
        bool(use_bc7),
        str(Path(cache_dir).resolve()),
    )
    cached = _CUTOUT_BAKE_CACHE.get(cache_key)
    if cached is not None and cached.is_file():
        return cached

    sig = hashlib.sha256(
        '|'.join(str(x) for x in cache_key[:-1]).encode('utf-8')
    ).hexdigest()[:32]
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

    if mask_u8.shape != pixels.shape[:2]:
        resized = _resize_plane_bilinear(
            mask_u8.astype(np.float32), pixels.shape[0], pixels.shape[1]
        )
        mask_aligned = np.rint(np.clip(resized, 0.0, 255.0)).astype(np.uint8)
    else:
        mask_aligned = mask_u8

    if preserve_base_alpha:
        pixels[..., 3] = (
            (pixels[..., 3].astype(np.uint16) * mask_aligned.astype(np.uint16))
            // 255
        ).astype(np.uint8)
    else:
        pixels[..., 3] = mask_aligned

    raw_payload = rgba8_unorm_dds(pixels, srgb=is_srgb)
    final_bytes = raw_payload
    if use_bc7 and texconv is not None:
        target_fmt = 'BC7_UNORM_SRGB' if is_srgb else 'BC7_UNORM'
        with tempfile.TemporaryDirectory(prefix='eff_cut_bc7_') as tmp:
            tmp_dir = Path(tmp)
            src_raw = tmp_dir / 'src.dds'
            out_sub = tmp_dir / 'out'
            out_sub.mkdir()
            src_raw.write_bytes(raw_payload)
            cmd = [
                str(texconv),
                '-f',
                target_fmt,
                '-bc',
                'q',
                '-dx10',
                '-m',
                '1',
                '-y',
                '-nologo',
                '-o',
                str(out_sub),
                str(src_raw),
            ]
            cp = subprocess.run(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
            )
            produced = out_sub / 'src.dds'
            if cp.returncode == 0 and produced.is_file():
                final_bytes = produced.read_bytes()

    with tempfile.NamedTemporaryFile(dir=cache_dir, delete=False) as stream:
        tmp_path = Path(stream.name)
    try:
        tmp_path.write_bytes(final_bytes)
        tmp_path.replace(target)
    finally:
        tmp_path.unlink(missing_ok=True)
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

    is_transparent = _safe_float_prop(material, 'eiem_float._SurfaceType', 0.0) != 0.0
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
        if 'eiem_float._AlphaClipThreshold' not in material:
            material['eiem_float._AlphaClipThreshold'] = '0.1'
    else:
        if not already_cutout:
            material['eiem_float._AlphaClipThreshold'] = '0.5'
        material['eiem_render_queue'] = '2450'
        material['eiem_tag.RenderType'] = 'Opaque'


def ensure_eff_supported_texture(
    path: Path, prop: str, out_dir: Path
) -> tuple[str, str | None]:
    """Transcode legacy DDS formats (BC1/BC3/etc.) to BC7 via texconv if needed."""
    supported, fmt_tag = _dds_is_eff_supported(path)
    if supported:
        return str(path), None
    is_srgb = prop in _SRGB_SLOTS
    target_fmt = 'BC7_UNORM_SRGB' if is_srgb else 'BC7_UNORM'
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
    digest = hashlib.sha1(
        f'{path}|{path.stat().st_size}|{path.stat().st_mtime_ns}|{target_fmt}'.encode(
            'utf-8'
        )
    ).hexdigest()[:10]
    tmp_dir = cache_dir / f'tmp_{digest}'
    tmp_dir.mkdir(parents=True, exist_ok=True)
    dest = cache_dir / f'{path.stem}_{digest}.dds'
    if not dest.is_file():
        cmd = [
            str(texconv),
            '-f',
            target_fmt,
            '-dx10',
            '-y',
            '-nologo',
            '-o',
            str(tmp_dir),
            str(path),
        ]
        cp = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding='utf-8',
            errors='replace',
        )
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


def resolve_material_slot_for_kind(
    kind: str,
    source_mat: Any,
    path: Path,
) -> tuple[str | None, str | None]:
    """Map an EFMI semantic texture ``kind`` onto an EFF material property."""
    if kind in _CUTOUT_ONLY_KINDS:
        # Handled via UV-sampled triangle culling in `export/cutouts.py`.
        return None, None
    if kind == 'Diffuse':
        if _has_tex_slot(source_mat, '_BaseMap'):
            return '_BaseMap', None
        if _has_tex_slot(source_mat, '_MainTex'):
            return '_MainTex', None
        return (
            None,
            f'{kind}: source material has no _BaseMap; skipped {path.name}',
        )
    if kind in ('Emissive', 'GlowMap'):
        for cand in ('_EmissionMap', '_EmissiveTex', '_EmissionTex'):
            if _has_tex_slot(source_mat, cand):
                return cand, None
        return (
            None,
            f'{kind}: source material has no _EmissionMap/_EmissiveTex; skipped {path.name}',
        )
    if kind == 'NormalMap':
        for cand in ('_BumpMap', '_SplitNormalMap', '_NormalMap'):
            if _has_tex_slot(source_mat, cand):
                return cand, None
        return (
            None,
            f'{kind}: source material has no normal texture slot; skipped {path.name}',
        )
    if kind == 'SplitNormalMap':
        if _has_tex_slot(source_mat, '_SplitNormalMap'):
            return '_SplitNormalMap', None
        if _has_tex_slot(source_mat, '_BumpMap'):
            return '_BumpMap', None
        return (
            None,
            f'{kind}: source material has no _SplitNormalMap; skipped {path.name}',
        )
    if kind == 'LightMap':
        if _has_tex_slot(source_mat, '_MetallicGlossMap'):
            return '_MetallicGlossMap', None
        return (
            None,
            f'{kind}: source material has no _MetallicGlossMap; skipped {path.name}',
        )
    if kind in ('HighLightMap', 'Highlight'):
        if _has_tex_slot(source_mat, '_HighlightMap'):
            return '_HighlightMap', None
        if _has_tex_slot(source_mat, '_LineMap'):
            return '_LineMap', None
        w, h = _texture_dimensions(path)
        if (
            _has_tex_slot(source_mat, '_SpecRampMap')
            and 0 < h <= 16
            and w >= 64
        ):
            return '_SpecRampMap', None
        return (
            None,
            f'{kind}: source material has no 2D _HighlightMap/_LineMap slot; skipped {path.name}',
        )
    if kind == 'SpecRamp':
        if _has_tex_slot(source_mat, '_SpecRampMap'):
            return '_SpecRampMap', None
        return (
            None,
            f'{kind}: source material has no _SpecRampMap; skipped {path.name}',
        )
    if kind in ('DiffRamp', 'Ramp'):
        if _has_tex_slot(source_mat, '_DiffRampMap'):
            return '_DiffRampMap', None
        return (
            None,
            f'{kind}: source material has no _DiffRampMap; skipped {path.name}',
        )
    if kind == 'OutlineMask':
        if _has_tex_slot(source_mat, '_OutlineMask'):
            return '_OutlineMask', None
        return (
            None,
            f'{kind}: source material has no _OutlineMask; skipped {path.name}',
        )
    if kind == 'HairBrowMask':
        if _has_tex_slot(source_mat, '_HairBrowMask'):
            return '_HairBrowMask', None
        return (
            None,
            f'{kind}: source material has no _HairBrowMask; skipped {path.name}',
        )
    if kind == 'EmotionMap':
        if _has_tex_slot(source_mat, '_EmotionMap'):
            return '_EmotionMap', None
        # Multi-component overrides (e.g. Components-6-9) bind the shared
        # emotion atlas during face/iris contexts, but only face materials
        # sample `_EmotionMap`.  Skip silently on materials without the slot.
        return None, None
    if kind in ('Mask', 'DecalOverlay'):
        return None, None
    return (
        None,
        f'{kind}: no proven EFF texture slot mapping; skipped {path.name}',
    )


def material_texture_overrides(
    entry: dict[str, Any],
    source_mat: Any,
    mod_root: Path,
    out_dir: Path,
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
            warnings.append(f'{kind}: missing texture file {path}')
            continue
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
        final_path, note = ensure_eff_supported_texture(path, prop, out_dir)
        if note:
            warnings.append(note)
        spec[prop] = final_path
    return spec, warnings
