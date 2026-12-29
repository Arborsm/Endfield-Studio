"""Emission mask extraction & preview generator for the Glow Flow Studio."""
from __future__ import annotations

import base64
import io
import os
import tempfile
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from studio import platform_compat as pc
from studio.core.texture_optimizer import find_texconv, texconv_png_decode_format
from studio.paths import data_root as default_data_root

_TEXTURE_CACHE_MAX = 16
_DATA_URL_CACHE_MAX = 16
_CACHE_LOCK = threading.Lock()
_TEXTURE_CACHE: OrderedDict[tuple[str, int, int, int], Image.Image] = OrderedDict()
_SOURCE_DATA_URL_CACHE: OrderedDict[tuple[str, int, int, int], str] = OrderedDict()


def _cache_get(cache: OrderedDict, key: tuple[str, int, int, int]) -> Any:
    with _CACHE_LOCK:
        val = cache.get(key)
        if val is not None:
            cache.move_to_end(key)
        return val


def _cache_set(cache: OrderedDict, key: tuple[str, int, int, int], value: Any, max_entries: int) -> None:
    with _CACHE_LOCK:
        cache[key] = value
        cache.move_to_end(key)
        while len(cache) > max_entries:
            cache.popitem(last=False)


def clear_texture_cache() -> None:
    """Clear the bounded decoded texture and source preview caches."""
    with _CACHE_LOCK:
        _TEXTURE_CACHE.clear()
        _SOURCE_DATA_URL_CACHE.clear()


def _stat_cache_key(tex_path: Path, max_dim: int) -> tuple[str, int, int, int]:
    st = os.stat(tex_path)
    return (str(tex_path.resolve()), int(st.st_mtime_ns), int(st.st_size), int(max_dim))


def _decode_texture_rgba_uncached(
    tex_path: Path,
    *,
    max_dim: int = 0,
    data_root: Path | None = None,
) -> Image.Image:
    if tex_path.suffix.lower() != '.dds':
        with Image.open(tex_path) as loaded:
            im = loaded.convert('RGBA')
    else:
        im = None
        # Fast path: Pillow natively decodes BC7, RGBA8, BC1, BC3 (legacy), BC4, BC5
        # without spawning texconv.exe (0 diff on BC7/RGBA8, 3-45x faster).
        try:
            with Image.open(tex_path) as loaded:
                im = loaded.convert('RGBA')
        except (OSError, ValueError, NotImplementedError, SyntaxError):
            im = None

        if im is None:
            texconv = find_texconv(data_root or default_data_root())
            if texconv is not None:
                with tempfile.TemporaryDirectory(prefix='ws_dec_') as td:
                    dec_fmt = texconv_png_decode_format(tex_path)
                    # Decode to uncompressed TGA instead of slow zlib-compressed PNG
                    cp = pc.run_tool(
                        texconv,
                        ['-ft', 'tga', '-f', dec_fmt, '-m', '1', '-y', '-nologo', '-o', td, str(tex_path)],
                        capture=True,
                        timeout=90,
                    )
                    tga = Path(td) / (tex_path.stem + '.tga')
                    if cp.returncode == 0 and tga.is_file():
                        with Image.open(tga) as loaded:
                            im = loaded.convert('RGBA')
        if im is None:
            raise RuntimeError(f'Failed to decode DDS texture: {tex_path}')

    if max_dim > 0 and max(im.size) > max_dim:
        scale = max_dim / max(im.size)
        nw = max(1, int(round(im.width * scale)))
        nh = max(1, int(round(im.height * scale)))
        im = im.resize((nw, nh), Image.Resampling.BILINEAR)
    return im


def _load_texture_rgba_cached(
    tex_path: Path,
    *,
    max_dim: int = 0,
    data_root: Path | None = None,
) -> tuple[Image.Image, tuple[str, int, int, int]]:
    tex_path = Path(tex_path)
    if not tex_path.is_file():
        raise FileNotFoundError(f'Texture not found: {tex_path}')
    key = _stat_cache_key(tex_path, max_dim)
    cached = _cache_get(_TEXTURE_CACHE, key)
    if cached is not None:
        return cached, key
    im = _decode_texture_rgba_uncached(tex_path, max_dim=max_dim, data_root=data_root)
    _cache_set(_TEXTURE_CACHE, key, im, _TEXTURE_CACHE_MAX)
    return im, key


def load_texture_rgba(
    tex_path: Path,
    *,
    max_dim: int = 0,
    data_root: Path | None = None,
) -> Image.Image:
    """Load a DDS or standard image file into an RGBA ``PIL.Image`` (LRU cached)."""
    im, _ = _load_texture_rgba_cached(tex_path, max_dim=max_dim, data_root=data_root)
    return im.copy()


def compute_mask_array(
    rgba_im: Image.Image,
    *,
    mode: str = 'luma',
    threshold: float = 0.5,
    invert: bool = False,
    key_rgb: tuple[int, int, int] = (255, 255, 255),
    tolerance: float = 0.2,
    softness: float = 0.08,
) -> np.ndarray:
    """Compute a float32 mask in ``[0, 1]`` from an RGBA image."""
    src_im = rgba_im if rgba_im.mode == 'RGBA' else rgba_im.convert('RGBA')
    arr = np.asarray(src_im, dtype=np.float32) / 255.0
    r, g, b, a = arr[..., 0], arr[..., 1], arr[..., 2], arr[..., 3]
    mode = (mode or 'luma').strip().lower()
    thr = max(0.0, min(1.0, float(threshold)))
    soft = max(1e-4, float(softness))

    if mode == 'alpha':
        raw = a
        mask = np.clip((raw - (thr - soft)) / (2.0 * soft), 0.0, 1.0)
    elif mode == 'color_key':
        kr, kg, kb = (c / 255.0 for c in key_rgb)
        dist = np.sqrt((r - kr) ** 2 + (g - kg) ** 2 + (b - kb) ** 2) / 1.7320508
        tol = max(0.005, min(1.0, float(tolerance)))
        mask = 1.0 - np.clip((dist - (tol - soft)) / (2.0 * soft), 0.0, 1.0)
    elif mode == 'existing':
        mask = np.clip(np.maximum(np.maximum(r, g), b), 0.0, 1.0)
    else:  # 'luma'
        luma = 0.2126 * r + 0.7152 * g + 0.0722 * b
        mask = np.clip((luma - (thr - soft)) / (2.0 * soft), 0.0, 1.0)

    if invert:
        mask = 1.0 - mask
    return mask.astype(np.float32)


def extract_mask_preview(
    pkg_dir: str | Path,
    texture_rel: str,
    *,
    mode: str = 'luma',
    threshold: float = 0.5,
    invert: bool = False,
    key_rgb: tuple[int, int, int] = (255, 255, 255),
    tolerance: float = 0.2,
    softness: float = 0.08,
    preview_size: int = 512,
    data_root: Path | None = None,
) -> dict[str, Any]:
    """Extract an emission mask from a package texture and return base64 PNG previews."""
    root = Path(pkg_dir).resolve()
    tex_path = (root / texture_rel.replace('\\', '/').lstrip('/')).resolve()
    try:
        tex_path.relative_to(root)
    except ValueError as exc:
        raise ValueError('Texture path escapes package root') from exc

    im, cache_key = _load_texture_rgba_cached(tex_path, max_dim=preview_size, data_root=data_root)
    mask = compute_mask_array(
        im,
        mode=mode,
        threshold=threshold,
        invert=invert,
        key_rgb=key_rgb,
        tolerance=tolerance,
        softness=softness,
    )
    coverage_pct = round(float(np.mean(mask > 0.1) * 100.0), 2)

    mask_u8 = np.clip(np.round(mask * 255.0), 0, 255).astype(np.uint8)
    mask_img = Image.fromarray(mask_u8, mode='L')

    buf_mask = io.BytesIO()
    mask_img.save(buf_mask, format='PNG', compress_level=1)
    mask_b64 = 'data:image/png;base64,' + base64.b64encode(buf_mask.getvalue()).decode('ascii')

    src_b64 = _cache_get(_SOURCE_DATA_URL_CACHE, cache_key)
    if src_b64 is None:
        buf_src = io.BytesIO()
        im.save(buf_src, format='PNG', compress_level=1)
        src_b64 = 'data:image/png;base64,' + base64.b64encode(buf_src.getvalue()).decode('ascii')
        _cache_set(_SOURCE_DATA_URL_CACHE, cache_key, src_b64, _DATA_URL_CACHE_MAX)

    return {
        'width': im.width,
        'height': im.height,
        'coveragePct': coverage_pct,
        'maskDataUrl': mask_b64,
        'sourceDataUrl': src_b64,
    }
