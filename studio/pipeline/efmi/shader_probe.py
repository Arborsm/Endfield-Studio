"""Offline mask histogram analysis, analytical bake helpers, and D3D11 UV-shader evaluator/probe.

Provides cross-platform utilities for:
- ``analyze_mask_histogram``: pure-NumPy analysis of transparent / intermediate /
  opaque pixel distributions across a mask plane or triangle-UV coverage region
  to distinguish binary cutout masks from continuous gradient alpha masks.
- ``bake_matcap_from_eval`` / ``bake_ramp_1d_from_eval``: analytical math
  helpers that evaluate a Python/NumPy function over a hemisphere normal grid
  or 1D parameter strip (not shader execution).
- ``d3d11_offscreen_available`` / ``evaluate_uv_shader_d3d11`` /
  ``probe_shader_d3d11``: **non-circular standalone UV/mask shader evaluation**
  and probing via an offscreen D3D11 worker (``_d3d11_eval_worker.py``).
  Uses ``D3D_DRIVER_TYPE_HARDWARE`` first (Windows GPUs AND Linux Wine via
  WineD3D / DXVK, never blocked by missing ``d3d10warp.dll``), falling back to
  ``D3D_DRIVER_TYPE_WARP`` on headless Windows.  This executes standalone
  UV/mask shaders only — it is NOT full-game SSIM comparison.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
import ctypes
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any

import numpy as np

from studio import platform_compat
from studio.pipeline.efmi.shader_ir import hlsl_compiler

__all__ = [
    'D3D11EvalResult',
    'D3D11ProbeResult',
    'MaskHistogramResult',
    'analyze_mask_histogram',
    'bake_matcap_from_eval',
    'bake_ramp_1d_from_eval',
    'd3d11_offscreen_available',
    'evaluate_uv_shader_d3d11',
    'probe_shader_d3d11',
]

_WORKER_SCRIPT = Path(__file__).resolve().with_name('_d3d11_eval_worker.py')

_WINE_D3D11_REL_PATHS = (
    'drive_c/windows/system32/d3d11.dll',
    'drive_c/windows/syswow64/d3d11.dll',
)
_WINE_BUILTIN_D3D11_PATHS = (
    '/usr/lib/wine/x86_64-windows/d3d11.dll',
    '/usr/lib64/wine/x86_64-windows/d3d11.dll',
    '/usr/lib/x86_64-linux-gnu/wine/x86_64-windows/d3d11.dll',
    '/usr/lib/wine/i386-windows/d3d11.dll',
    '/usr/lib/i386-linux-gnu/wine/i386-windows/d3d11.dll',
)


@dataclass(frozen=True)
class D3D11EvalResult:
    """Result of an offscreen standalone D3D11 UV-shader evaluation."""

    rgba: np.ndarray | None
    driver_type: str
    backend: str
    error: str = ''
    cached: bool = False


@dataclass(frozen=True)
class D3D11ProbeResult:
    """Result of a non-circular standalone D3D11 UV/mask shader probe.

    Not a full-game rendering or SSIM comparison: executes the shader on a
    standalone full-screen triangle against synthetic identity-UV and 256-step
    ramp textures.
    """

    coord_space: str | None
    discard_threshold: float | None
    alpha_is_continuous: bool | None
    driver_type: str
    backend: str
    error: str = ''
    cached: bool = False


@dataclass(frozen=True)
class MaskHistogramResult:
    """Summary of opacity distribution across a mask plane or UV-covered region."""

    total_pixels: int
    opaque_ratio: float
    transparent_ratio: float
    intermediate_ratio: float
    is_binary: bool
    effective_min: float
    effective_max: float
    #: Share of the intermediate texels whose 8-neighbourhood contains neither
    #: a transparent (``< low_band``) nor an opaque (``> high_band``) texel: an
    #: interior ramp or plateau (stocking translucency, painted soft edges), as
    #: opposed to a 1-texel anti-aliasing fringe or BC7 quantisation ringing
    #: hugging a binary edge.
    interior_ratio: float = 0.0
    #: Sparse edge fringe on a mask with both endpoints, not a binary shader verdict.
    is_edge_antialiased: bool = False


def _extract_mask_2d(mask_plane: np.ndarray) -> np.ndarray:
    arr = np.asarray(mask_plane)
    if arr.ndim == 3:
        arr = arr[..., 3 if arr.shape[2] >= 4 else 0]
    elif arr.ndim != 2:
        raise ValueError(f'Expected 2D mask plane (or HxWxC), got shape {arr.shape}')
    return arr


def _sample_triangle_uv_flat_indices(
    mask_2d: np.ndarray,
    tri_uv: np.ndarray,
) -> np.ndarray:
    """Collect unique flat indices of texels covered by ``tri_uv`` ``(T, 3, 2)``."""
    h, w = mask_2d.shape
    uvs = np.asarray(tri_uv, dtype=np.float64)
    if uvs.ndim != 3 or uvs.shape[1:] != (3, 2):
        raise ValueError(f'Expected tri_uv shape (T, 3, 2), got {uvs.shape}')
    if uvs.shape[0] == 0:
        return np.empty(0, dtype=np.int64)

    wrapped = np.mod(uvs, 1.0)
    px = np.floor(wrapped[:, :, 0] * w).astype(np.int64) % w
    py = np.floor(wrapped[:, :, 1] * h).astype(np.int64) % h

    # Exact bounding-box rasterization when triangle count and bbox area are modest.
    t_count = uvs.shape[0]
    if t_count <= 512:
        min_x = np.min(px, axis=1)
        max_x = np.max(px, axis=1)
        min_y = np.min(py, axis=1)
        max_y = np.max(py, axis=1)
        total_bbox = int(np.sum((max_x - min_x + 1) * (max_y - min_y + 1)))
        if total_bbox <= 2_000_000:
            chunks: list[np.ndarray] = []
            for idx in range(t_count):
                x0, y0 = float(wrapped[idx, 0, 0] * w), float(wrapped[idx, 0, 1] * h)
                x1, y1 = float(wrapped[idx, 1, 0] * w), float(wrapped[idx, 1, 1] * h)
                x2, y2 = float(wrapped[idx, 2, 0] * w), float(wrapped[idx, 2, 1] * h)
                bx0, bx1 = int(min_x[idx]), int(max_x[idx])
                by0, by1 = int(min_y[idx]), int(max_y[idx])
                xs = np.arange(bx0, bx1 + 1, dtype=np.float64) + 0.5
                ys = np.arange(by0, by1 + 1, dtype=np.float64) + 0.5
                gx, gy = np.meshgrid(xs, ys)
                denom = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
                if abs(denom) < 1e-12:
                    chunks.append(py[idx] * w + px[idx])
                    continue
                b0 = ((y1 - y2) * (gx - x2) + (x2 - x1) * (gy - y2)) / denom
                b1 = ((y2 - y0) * (gx - x2) + (x0 - x2) * (gy - y2)) / denom
                b2 = 1.0 - b0 - b1
                inside = (b0 >= -1e-6) & (b1 >= -1e-6) & (b2 >= -1e-6)
                if np.any(inside):
                    iy = np.floor(gy[inside]).astype(np.int64) % h
                    ix = np.floor(gx[inside]).astype(np.int64) % w
                    chunks.append(iy * w + ix)
                else:
                    cx = int(np.floor((x0 + x1 + x2) / 3.0)) % w
                    cy = int(np.floor((y0 + y1 + y2) / 3.0)) % h
                    chunks.append(np.concatenate([py[idx] * w + px[idx], np.array([cy * w + cx])]))
            if not chunks:
                return np.empty(0, dtype=np.int64)
            return np.unique(np.concatenate(chunks))

    # Fast vectorized barycentric lattice for dense meshes.
    n = 4 if t_count <= 16_384 else 3
    bary_list: list[tuple[float, float, float]] = []
    for i in range(n + 1):
        for j in range(n + 1 - i):
            bary_list.append((i / n, j / n, (n - i - j) / n))
    bary = np.asarray(bary_list, dtype=np.float64)
    sample_uv = np.einsum('sc,tcd->tsd', bary, wrapped)
    sx = np.floor(np.mod(sample_uv[:, :, 0], 1.0) * w).astype(np.int64) % w
    sy = np.floor(np.mod(sample_uv[:, :, 1], 1.0) * h).astype(np.int64) % h
    return np.unique((sy * w + sx).ravel())


def _interior_intermediate_count(
    plane: np.ndarray,
    flat: np.ndarray | None,
    intermediate: np.ndarray,
    low: float,
    high: float,
) -> int:
    """Count intermediate centres whose in-bounds 8-neighbours are all intermediate."""
    if flat is None:
        # Erode in two 1D passes; missing neighbours at a texture border do
        # not constitute evidence of a binary edge. Reuse the centre map.
        horizontal = intermediate.copy()
        horizontal[:, 1:] &= intermediate[:, :-1]
        horizontal[:, :-1] &= intermediate[:, 1:]
        intermediate[:] = horizontal
        intermediate[1:] &= horizontal[:-1]
        intermediate[:-1] &= horizontal[1:]
        return int(np.count_nonzero(intermediate))

    # Dense meshes still sample very few centres compared to an 8K texture.
    # Gather only their neighbours, not a plane-sized coverage or edge map.
    height, width = plane.shape
    y, x = np.divmod(flat[intermediate], width)
    interior = np.ones(y.size, dtype=bool)
    for dy in (-1, 0, 1):
        rows = np.clip(y + dy, 0, height - 1) if dy else y
        for dx in (-1, 0, 1):
            if not (dy or dx):
                continue
            cols = np.clip(x + dx, 0, width - 1) if dx else x
            neighbour = plane[rows, cols]
            interior &= (neighbour >= low) & (neighbour <= high)
    return int(np.count_nonzero(interior))


def analyze_mask_histogram(
    mask_plane: np.ndarray,
    tri_uv: np.ndarray | None = None,
    *,
    low_band: float = 0.05,
    high_band: float = 0.95,
    binary_tolerance: float = 0.002,
) -> MaskHistogramResult:
    """Compute transparent / intermediate / opaque ratios for a mask plane.

    When ``tri_uv`` ``(T, 3, 2)`` is given, evaluates only texels covered by
    those UV triangles (exact bbox rasterization for modest meshes, vectorized
    barycentric lattice for dense meshes).  Neighbourhoods are always read from
    the full plane, so a fringe passing through texels no triangle covers is
    still recognised as a fringe.
    """
    plane = _extract_mask_2d(mask_plane)
    # Keep strided DDS channels in native units. Normalizing a whole 8K plane
    # to float64 for every draw would cost 512 MiB even for a tiny UV island.
    scale = float(np.iinfo(plane.dtype).max) if np.issubdtype(plane.dtype, np.integer) else 1.0
    low, high = low_band * scale, high_band * scale
    flat = _sample_triangle_uv_flat_indices(plane, tri_uv) if tri_uv is not None and plane.size else None
    values = plane if flat is None else plane.flat[flat]
    total = int(values.size)
    if not total:
        return MaskHistogramResult(0, 0.0, 0.0, 0.0, True, 0.0, 0.0)
    if np.issubdtype(values.dtype, np.floating):
        values = np.nan_to_num(values, nan=0.0, posinf=1.0, neginf=0.0)

    intermediate = values < low
    transparent = int(np.count_nonzero(intermediate))
    opaque = int(np.count_nonzero(values > high))
    count = total - transparent - opaque
    ratio = count / total
    interior_ratio = 0.0
    if count:
        np.logical_not(intermediate, out=intermediate)
        intermediate &= values <= high
        interior_ratio = _interior_intermediate_count(plane, flat, intermediate, low, high) / count
    # Only relax the cutout gate for a sparse fringe on a two-ended mask.
    # A dense dither pattern can lack interior texels too, as can a thin
    # translucent stripe painted on an otherwise uniformly opaque surface.
    return MaskHistogramResult(
        total_pixels=total,
        opaque_ratio=opaque / total,
        transparent_ratio=transparent / total,
        intermediate_ratio=ratio,
        is_binary=bool(ratio < binary_tolerance),
        effective_min=min(1.0, max(0.0, float(values.min()) / scale)),
        effective_max=min(1.0, max(0.0, float(values.max()) / scale)),
        interior_ratio=interior_ratio,
        is_edge_antialiased=(
            transparent > 0 and opaque > 0 and 0.0 < ratio <= 0.02 and interior_ratio <= 0.05
        ),
    )


def bake_matcap_from_eval(
    eval_fn: Callable[[np.ndarray], np.ndarray],
    size: int = 256,
) -> np.ndarray:
    """Analytical math helper: evaluate ``eval_fn`` on a hemisphere normal grid.

    Does not execute any shader code. ``eval_fn`` receives an ``(size, size, 3)``
    float32 array of unit view-space normals ``(nx, ny, nz)`` and returns values
    mapped to an ``(size, size, 4)`` float32 RGBA image in ``[0.0, 1.0]``.
    """
    if size <= 0:
        raise ValueError(f'size must be positive, got {size}')
    coords = (np.arange(size, dtype=np.float32) + 0.5) / float(size) * 2.0 - 1.0
    gx, gy = np.meshgrid(coords, -coords)
    r2 = gx * gx + gy * gy
    inside = r2 <= 1.0
    r = np.sqrt(np.maximum(r2, 1e-12))
    nx = np.where(inside, gx, gx / r)
    ny = np.where(inside, gy, gy / r)
    nz = np.where(inside, np.sqrt(np.maximum(0.0, 1.0 - r2)), 0.0)
    normals = np.stack([nx, ny, nz], axis=-1).astype(np.float32)

    raw = np.clip(np.nan_to_num(np.asarray(eval_fn(normals), dtype=np.float32), nan=0.0, posinf=1.0, neginf=0.0), 0.0, 1.0)
    if raw.ndim == 2:
        return np.concatenate([np.repeat(raw[:, :, None], 3, axis=2), np.ones((size, size, 1), dtype=np.float32)], axis=2)
    if raw.ndim == 3 and raw.shape[2] == 3:
        return np.concatenate([raw, np.ones((size, size, 1), dtype=np.float32)], axis=2)
    if raw.ndim == 3 and raw.shape[2] == 4:
        return raw
    raise ValueError(f'Unexpected eval_fn output shape for matcap bake: {raw.shape}')


def bake_ramp_1d_from_eval(
    eval_fn: Callable[[np.ndarray], np.ndarray],
    width: int = 256,
) -> np.ndarray:
    """Analytical math helper: evaluate ``eval_fn`` on ``t`` in ``[0.0, 1.0]``.

    Does not execute any shader code. Returns a ``(width, 4)`` float32 RGBA
    array clipped to ``[0.0, 1.0]``.
    """
    if width <= 0:
        raise ValueError(f'width must be positive, got {width}')
    t = np.linspace(0.0, 1.0, width, dtype=np.float32)
    raw = np.clip(np.nan_to_num(np.asarray(eval_fn(t), dtype=np.float32), nan=0.0, posinf=1.0, neginf=0.0), 0.0, 1.0)
    if raw.ndim == 1:
        return np.concatenate([np.repeat(raw[:, None], 3, axis=1), np.ones((width, 1), dtype=np.float32)], axis=1)
    if raw.ndim == 2 and raw.shape[1] == 3:
        return np.concatenate([raw, np.ones((width, 1), dtype=np.float32)], axis=1)
    if raw.ndim == 2 and raw.shape[1] == 4:
        return raw
    raise ValueError(f'Unexpected eval_fn output shape for 1D ramp bake: {raw.shape}')


# ---------------------------------------------------------------------------
# Offscreen D3D11 standalone UV-shader evaluator & non-circular probe backend
# ---------------------------------------------------------------------------

def _native_d3d11_available() -> bool:
    if not platform_compat.NATIVE_WINDOWS:
        return False
    try:
        dll = ctypes.WinDLL('d3d11.dll')  # type: ignore[attr-defined]
        return hasattr(dll, 'D3D11CreateDevice')
    except Exception:
        return False


def _wine_has_d3d11() -> bool:
    prefix = platform_compat.wine_prefix()
    if not (prefix / 'drive_c').is_dir():
        return False
    for rel in _WINE_D3D11_REL_PATHS:
        if (prefix / rel).is_file():
            return True
    wine = platform_compat.find_wine()
    extra_candidates: list[Path] = []
    if wine is not None:
        base = wine.parent.parent
        for lib_name in ('lib', 'lib64'):
            for arch in ('x86_64-windows', 'i386-windows'):
                extra_candidates.append(base / lib_name / 'wine' / arch / 'd3d11.dll')
    for path_str in _WINE_BUILTIN_D3D11_PATHS:
        extra_candidates.append(Path(path_str))
    return any(cand.is_file() for cand in extra_candidates)


def d3d11_offscreen_available() -> bool:
    """Return ``True`` when the offscreen D3D11 worker backend is reachable.

    True on Windows when ``d3d11.dll`` is loadable, or on Linux when Wine +
    a Windows Python executable (via :mod:`hlsl_compiler`) + ``d3d11.dll`` are
    discoverable.
    """
    if not _WORKER_SCRIPT.is_file():
        return False
    if platform_compat.NATIVE_WINDOWS:
        return _native_d3d11_available()
    return (
        platform_compat.find_wine() is not None
        and hlsl_compiler._find_wine_python() is not None
        and _wine_has_d3d11()
    )


def _normalize_texture_rgba32f(arr: np.ndarray) -> np.ndarray:
    raw = np.asarray(arr)
    if np.issubdtype(raw.dtype, np.integer):
        info = np.iinfo(raw.dtype)
        scale = float(info.max) if info.max > 0 else 1.0
        f = (raw.astype(np.float32) / np.float32(scale))
    else:
        f = np.nan_to_num(raw.astype(np.float32, copy=False), nan=0.0, posinf=1.0, neginf=0.0)
    if f.ndim == 2:
        f = np.concatenate(
            [np.repeat(f[:, :, None], 3, axis=2), np.ones((*f.shape, 1), dtype=np.float32)],
            axis=2,
        )
    elif f.ndim == 3 and f.shape[2] == 1:
        f = np.concatenate(
            [np.repeat(f, 3, axis=2), np.ones((f.shape[0], f.shape[1], 1), dtype=np.float32)],
            axis=2,
        )
    elif f.ndim == 3 and f.shape[2] == 3:
        f = np.concatenate([f, np.ones((f.shape[0], f.shape[1], 1), dtype=np.float32)], axis=2)
    elif f.ndim == 3 and f.shape[2] >= 4:
        f = f[:, :, :4]
    else:
        raise ValueError(f'Expected 2D or HxWxC texture array, got shape {raw.shape}')
    return np.ascontiguousarray(f, dtype=np.float32)


def _normalize_ini_params(
    ini_params: Mapping[int, tuple[float, float, float, float]] | None,
) -> dict[str, list[float]]:
    if not ini_params:
        return {}
    out: dict[str, list[float]] = {}
    for slot, vec in sorted(ini_params.items(), key=lambda kv: int(kv[0])):
        vals = [float(x) for x in vec]
        if len(vals) < 4:
            vals.extend([0.0] * (4 - len(vals)))
        out[str(int(slot))] = vals[:4]
    return out


def _shader_bytes_and_is_dxbc(shader_source_or_dxbc: str | bytes) -> tuple[bytes, bool]:
    if isinstance(shader_source_or_dxbc, (bytes, bytearray, memoryview)):
        raw = bytes(shader_source_or_dxbc)
        return raw, raw[:4] == b'DXBC'
    text = str(shader_source_or_dxbc)
    return text.encode('utf-8'), False


def _eval_cache_key(
    shader_bytes: bytes,
    *,
    is_dxbc: bool,
    mode: str,
    width: int,
    height: int,
    entry: str,
    target: str,
    thread_group_size: tuple[int, int],
    mask_slot: int,
    tex_digests: list[tuple[int, int, int, str]],
    ini_params: dict[str, list[float]],
) -> str:
    payload = json.dumps(
        {
            'v': 1,
            'mode': mode,
            'is_dxbc': is_dxbc,
            'shader_sha256': hashlib.sha256(shader_bytes).hexdigest(),
            'width': int(width),
            'height': int(height),
            'entry': entry,
            'target': target,
            'tg': [int(thread_group_size[0]), int(thread_group_size[1])],
            'mask_slot': int(mask_slot),
            'textures': tex_digests,
            'ini_params': sorted(ini_params.items(), key=lambda kv: int(kv[0])),
        },
        ensure_ascii=False,
        separators=(',', ':'),
    ).encode('utf-8')
    return hashlib.sha256(payload).hexdigest()


def _atomic_write_bytes(dest: Path, data: bytes) -> None:
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=str(dest.parent), prefix=f'.{dest.stem[:12]}.', suffix='.tmp')
        try:
            with os.fdopen(fd, 'wb') as fh:
                fh.write(data)
            os.replace(tmp_name, dest)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
    except OSError:
        pass


def _write_npy_cache(cache_dir: Path | None, digest: str, rgba: np.ndarray) -> None:
    if cache_dir is None:
        return
    try:
        cdir = Path(cache_dir)
        cdir.mkdir(parents=True, exist_ok=True)
        dest = cdir / f'{digest}.npy'
        fd, tmp_name = tempfile.mkstemp(dir=str(cdir), prefix=f'.{digest[:12]}.', suffix='.tmp')
        try:
            with os.fdopen(fd, 'wb') as fh:
                np.save(fh, rgba, allow_pickle=False)
            os.replace(tmp_name, dest)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
    except OSError:
        pass


def _read_npy_cache(cache_dir: Path | None, digest: str, expected_shape: tuple[int, int, int]) -> np.ndarray | None:
    if cache_dir is None:
        return None
    path = Path(cache_dir) / f'{digest}.npy'
    if not path.is_file():
        return None
    try:
        arr = np.load(path, allow_pickle=False)
        if arr.shape == expected_shape and arr.dtype == np.float32:
            return np.ascontiguousarray(arr, dtype=np.float32)
    except Exception:
        return None
    return None


def _write_json_cache(cache_dir: Path | None, digest: str, payload: dict[str, Any]) -> None:
    if cache_dir is None:
        return
    data = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    _atomic_write_bytes(Path(cache_dir) / f'{digest}.json', data)


def _read_json_cache(cache_dir: Path | None, digest: str) -> dict[str, Any] | None:
    if cache_dir is None:
        return None
    path = Path(cache_dir) / f'{digest}.json'
    if not path.is_file():
        return None
    try:
        obj = json.loads(path.read_text(encoding='utf-8'))
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _translate_job_paths_for_wine(job: dict[str, Any]) -> dict[str, Any]:
    out = dict(job)
    for key in ('shader_hlsl_path', 'shader_dxbc_path', 'output_raw_path', 'result_path'):
        val = out.get(key)
        if val:
            out[key] = platform_compat.to_windows_path(val) or str(val)
    textures = out.get('textures')
    if textures:
        translated_textures: list[dict[str, Any]] = []
        for tex in textures:
            item = dict(tex)
            if item.get('raw_path'):
                item['raw_path'] = platform_compat.to_windows_path(item['raw_path']) or str(item['raw_path'])
            translated_textures.append(item)
        out['textures'] = translated_textures
    return out


def _invoke_d3d11_worker(
    job: dict[str, Any],
    *,
    tmp_dir: Path,
    result_path: Path,
    timeout_seconds: float,
) -> tuple[dict[str, Any] | None, str, str]:
    """Run ``_d3d11_eval_worker.py`` natively (Windows) or via Wine (Linux).

    Returns ``(payload_or_none, backend_label, error_message)``.
    """
    if not _WORKER_SCRIPT.is_file():
        return None, 'unavailable', f'D3D11 worker script missing: {_WORKER_SCRIPT}'

    job_path = tmp_dir / 'job.json'
    try:
        if platform_compat.NATIVE_WINDOWS:
            if not _native_d3d11_available():
                return None, 'unavailable', 'd3d11.dll not available'
            job_path.write_text(json.dumps(job, ensure_ascii=False), encoding='utf-8')
            kwargs: dict[str, Any] = {
                'stdout': subprocess.PIPE,
                'stderr': subprocess.STDOUT,
                'text': True,
                'encoding': 'utf-8',
                'errors': 'replace',
                'timeout': timeout_seconds,
                'creationflags': getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            }
            proc = subprocess.run([sys.executable, str(_WORKER_SCRIPT), str(job_path)], **kwargs)
            backend = 'd3d11_native'
        else:
            wine = platform_compat.find_wine()
            win_python = hlsl_compiler._find_wine_python() if wine is not None else None
            if wine is None or win_python is None or not _wine_has_d3d11():
                return (
                    None,
                    'unavailable',
                    'no offscreen D3D11 backend available (requires Wine + Windows Python + d3d11.dll)',
                )
            wine_job = _translate_job_paths_for_wine(job)
            job_path.write_text(json.dumps(wine_job, ensure_ascii=False), encoding='utf-8')
            proc = platform_compat.run_tool(
                win_python,
                [_WORKER_SCRIPT, job_path],
                timeout=timeout_seconds,
                capture=True,
            )
            backend = 'd3d11_wine'

        if result_path.is_file():
            payload = json.loads(result_path.read_text(encoding='utf-8'))
            if isinstance(payload, dict):
                return payload, backend, ''
        err = (proc.stdout or '').strip() if hasattr(proc, 'stdout') else ''
        return None, 'failed', err or f'D3D11 worker exited with code {proc.returncode} without result JSON'
    except subprocess.TimeoutExpired:
        return None, 'failed', f'D3D11 worker timed out after {timeout_seconds}s'
    except Exception as exc:
        return None, 'failed', str(exc)


def _resolve_shader_entry_target(
    shader_bytes: bytes,
    *,
    is_dxbc: bool,
    stage: str,
    entry: str | None,
) -> tuple[str, str]:
    eff_stage = stage.lower().strip()
    target = 'cs_5_0' if eff_stage == 'cs' else 'ps_5_0'
    if entry and entry.strip():
        return entry.strip(), target
    if not is_dxbc:
        try:
            text = shader_bytes.decode('utf-8', errors='replace')
            det_target, det_entry = hlsl_compiler.detect_target_and_entry(text)
            if det_target.startswith(('ps_', 'cs_')) and not entry:
                # Honor caller's stage explicitly for bake_uv_ps / bake_uv_cs.
                return det_entry, target
            return det_entry, target
        except Exception:
            pass
    return 'main', target


def evaluate_uv_shader_d3d11(
    shader_source_or_dxbc: str | bytes,
    *,
    width: int,
    height: int,
    textures: Mapping[int, np.ndarray] | None = None,
    ini_params: Mapping[int, tuple[float, float, float, float]] | None = None,
    stage: str = 'ps',
    entry: str | None = None,
    thread_group_size: tuple[int, int] = (8, 8),
    cache_dir: Path | None = None,
    timeout_seconds: float = 20.0,
) -> D3D11EvalResult:
    """Evaluate a standalone UV pixel or compute shader via offscreen D3D11.

    Uses ``D3D_DRIVER_TYPE_HARDWARE`` first (Windows GPUs and Linux Wine via
    WineD3D/DXVK) and falls back to ``D3D_DRIVER_TYPE_WARP`` on headless Windows.
    Never raises on unavailable or failed devices — returns
    ``D3D11EvalResult(rgba=None, driver_type='none', backend='unavailable'|'failed', error=...)``.

    This evaluates standalone UV/mask shaders only (NOT full-game SSIM comparison).
    """
    if width <= 0 or height <= 0:
        raise ValueError(f'width and height must be positive, got {width}x{height}')
    eff_stage = stage.lower().strip()
    if eff_stage not in ('ps', 'cs'):
        raise ValueError(f"stage must be 'ps' or 'cs', got {stage!r}")
    mode = 'bake_uv_cs' if eff_stage == 'cs' else 'bake_uv_ps'

    shader_bytes, is_dxbc = _shader_bytes_and_is_dxbc(shader_source_or_dxbc)
    eff_entry, eff_target = _resolve_shader_entry_target(
        shader_bytes, is_dxbc=is_dxbc, stage=eff_stage, entry=entry
    )
    norm_ini = _normalize_ini_params(ini_params)

    norm_textures: list[tuple[int, np.ndarray, str]] = []
    tex_digests: list[tuple[int, int, int, str]] = []
    if textures:
        for slot in sorted(textures.keys(), key=lambda s: int(s)):
            arr = _normalize_texture_rgba32f(textures[slot])
            raw_hash = hashlib.sha256(arr.tobytes()).hexdigest()
            norm_textures.append((int(slot), arr, raw_hash))
            tex_digests.append((int(slot), int(arr.shape[1]), int(arr.shape[0]), raw_hash))

    digest = _eval_cache_key(
        shader_bytes,
        is_dxbc=is_dxbc,
        mode=mode,
        width=width,
        height=height,
        entry=eff_entry,
        target=eff_target,
        thread_group_size=thread_group_size,
        mask_slot=0,
        tex_digests=tex_digests,
        ini_params=norm_ini,
    )
    cached = _read_npy_cache(cache_dir, digest, (height, width, 4))
    if cached is not None:
        return D3D11EvalResult(
            rgba=cached,
            driver_type='cache',
            backend='cache',
            cached=True,
        )

    with tempfile.TemporaryDirectory(prefix='efmi_d3d11_eval_') as tmpdir:
        tmp = Path(tmpdir)
        shader_path = tmp / ('shader.dxbc' if is_dxbc else 'shader.hlsl')
        shader_path.write_bytes(shader_bytes)
        out_raw_path = tmp / 'output.rgba32f'
        result_path = tmp / 'result.json'

        tex_specs: list[dict[str, Any]] = []
        for slot, arr, _digest in norm_textures:
            tpath = tmp / f'tex_t{slot}.rgba32f'
            tpath.write_bytes(arr.tobytes())
            tex_specs.append({
                'slot': slot,
                'width': int(arr.shape[1]),
                'height': int(arr.shape[0]),
                'raw_path': str(tpath),
            })

        job: dict[str, Any] = {
            'mode': mode,
            'width': int(width),
            'height': int(height),
            'entry': eff_entry,
            'target': eff_target,
            'thread_group_x': max(1, int(thread_group_size[0])),
            'thread_group_y': max(1, int(thread_group_size[1])),
            'textures': tex_specs,
            'ini_params': norm_ini,
            'output_raw_path': str(out_raw_path),
            'result_path': str(result_path),
        }
        job['shader_dxbc_path' if is_dxbc else 'shader_hlsl_path'] = str(shader_path)

        payload, backend, err = _invoke_d3d11_worker(
            job,
            tmp_dir=tmp,
            result_path=result_path,
            timeout_seconds=timeout_seconds,
        )
        if payload is None:
            return D3D11EvalResult(
                rgba=None,
                driver_type='none',
                backend=backend,
                error=err,
            )
        if not payload.get('ok'):
            return D3D11EvalResult(
                rgba=None,
                driver_type=str(payload.get('driver_type') or 'none'),
                backend='failed',
                error=str(payload.get('error') or 'D3D11 shader evaluation failed'),
            )
        expected_bytes = int(width) * int(height) * 4 * 4
        if not out_raw_path.is_file():
            return D3D11EvalResult(
                rgba=None,
                driver_type=str(payload.get('driver_type') or 'none'),
                backend='failed',
                error='D3D11 worker reported ok but output raw buffer is missing',
            )
        raw = out_raw_path.read_bytes()
        if len(raw) != expected_bytes:
            return D3D11EvalResult(
                rgba=None,
                driver_type=str(payload.get('driver_type') or 'none'),
                backend='failed',
                error=f'Expected {expected_bytes} output bytes, got {len(raw)}',
            )
        rgba = np.frombuffer(raw, dtype='<f4').reshape((int(height), int(width), 4)).copy()
        _write_npy_cache(cache_dir, digest, rgba)
        return D3D11EvalResult(
            rgba=rgba,
            driver_type=str(payload.get('driver_type') or 'unknown'),
            backend=backend,
        )


def probe_shader_d3d11(
    shader_source_or_dxbc: str | bytes,
    *,
    mask_slot: int = 0,
    ini_params: Mapping[int, tuple[float, float, float, float]] | None = None,
    entry: str | None = None,
    cache_dir: Path | None = None,
    timeout_seconds: float = 20.0,
) -> D3D11ProbeResult:
    """Run a **non-circular standalone UV/mask shader probe** via offscreen D3D11.

    Executes the shader on a standalone full-screen triangle against:
    1. A 32x32 identity ``(u, v, 0, 1)`` texture with constant vs linear
       ``TEXCOORD0`` to classify ``coord_space`` (``'screen'`` / ``'uv'`` /
       ``'constant'``).
    2. A 256x1 linear alpha ramp ``[0..1]`` on ``mask_slot`` (with sentinel clear
       color ``(-1, -1, -1, -1)``) to measure ``discard_threshold`` and
       ``alpha_is_continuous``.

    This is NOT full-game SSIM comparison. Never raises on unavailable or
    failed devices.
    """
    shader_bytes, is_dxbc = _shader_bytes_and_is_dxbc(shader_source_or_dxbc)
    eff_entry, eff_target = _resolve_shader_entry_target(
        shader_bytes, is_dxbc=is_dxbc, stage='ps', entry=entry
    )
    norm_ini = _normalize_ini_params(ini_params)
    digest = _eval_cache_key(
        shader_bytes,
        is_dxbc=is_dxbc,
        mode='probe_uv_and_alpha',
        width=256,
        height=1,
        entry=eff_entry,
        target=eff_target,
        thread_group_size=(1, 1),
        mask_slot=int(mask_slot),
        tex_digests=[],
        ini_params=norm_ini,
    )
    cached = _read_json_cache(cache_dir, digest)
    if cached is not None:
        return D3D11ProbeResult(
            coord_space=cached.get('coord_space'),
            discard_threshold=cached.get('discard_threshold'),
            alpha_is_continuous=cached.get('alpha_is_continuous'),
            driver_type=str(cached.get('driver_type') or 'cache'),
            backend='cache',
            cached=True,
        )

    with tempfile.TemporaryDirectory(prefix='efmi_d3d11_probe_') as tmpdir:
        tmp = Path(tmpdir)
        shader_path = tmp / ('shader.dxbc' if is_dxbc else 'shader.hlsl')
        shader_path.write_bytes(shader_bytes)
        result_path = tmp / 'result.json'

        job: dict[str, Any] = {
            'mode': 'probe_uv_and_alpha',
            'mask_slot': int(mask_slot),
            'active_slots': sorted({0, int(mask_slot)}),
            'entry': eff_entry,
            'target': eff_target,
            'ini_params': norm_ini,
            'result_path': str(result_path),
        }
        job['shader_dxbc_path' if is_dxbc else 'shader_hlsl_path'] = str(shader_path)

        payload, backend, err = _invoke_d3d11_worker(
            job,
            tmp_dir=tmp,
            result_path=result_path,
            timeout_seconds=timeout_seconds,
        )
        if payload is None:
            return D3D11ProbeResult(
                coord_space=None,
                discard_threshold=None,
                alpha_is_continuous=None,
                driver_type='none',
                backend=backend,
                error=err,
            )
        if not payload.get('ok'):
            return D3D11ProbeResult(
                coord_space=None,
                discard_threshold=None,
                alpha_is_continuous=None,
                driver_type=str(payload.get('driver_type') or 'none'),
                backend='failed',
                error=str(payload.get('error') or 'D3D11 shader probe failed'),
            )
        coord_space = payload.get('coord_space')
        discard_threshold = payload.get('discard_threshold')
        alpha_is_continuous = payload.get('alpha_is_continuous')
        driver_type = str(payload.get('driver_type') or 'unknown')
        _write_json_cache(cache_dir, digest, {
            'coord_space': coord_space,
            'discard_threshold': discard_threshold,
            'alpha_is_continuous': alpha_is_continuous,
            'driver_type': driver_type,
        })
        return D3D11ProbeResult(
            coord_space=str(coord_space) if coord_space is not None else None,
            discard_threshold=float(discard_threshold) if discard_threshold is not None else None,
            alpha_is_continuous=bool(alpha_is_continuous) if alpha_is_continuous is not None else None,
            driver_type=driver_type,
            backend=backend,
        )
