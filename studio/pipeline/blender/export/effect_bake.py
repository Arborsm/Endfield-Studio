"""Pure-NumPy offline baking and geometry-equivalent primitives for EFMI -> EFF.

These helpers execute outside Blender (no top-level ``bpy`` import) so both
pipeline unit tests and exporter stages can call them directly:

* :func:`blend_normals_rnm` — Reoriented Normal Mapping (RNM) detail blend.
* :func:`bake_diffuse_with_mask` — diffuse alpha baking with optional mask
  clamp threshold, opacity scaling, and HSV RGB adjustment.
* :func:`apply_static_vertex_displacement` — static vertex delta bake with
  area-weighted smooth normal recomputation.
* :func:`build_shell_mesh_data` — tight physical outer shell geometry for
  dual-shell parallax / Fresnel-opacity equivalents.
* :func:`build_inverted_hull_mesh_data` — inverted-hull geometry for custom
  colored or dual-layer outline equivalents.
"""
from __future__ import annotations

import numpy as np

__all__ = [
    'apply_static_vertex_displacement',
    'bake_diffuse_with_mask',
    'blend_normals_rnm',
    'build_inverted_hull_mesh_data',
    'build_shell_mesh_data',
]


def _to_float01_rgba(arr: np.ndarray) -> np.ndarray:
    """Convert an ``HxWxC`` (3 or 4 channel) image array to ``HxWx4`` float32 in ``[0, 1]``."""
    data = np.asarray(arr)
    if data.ndim != 3 or data.shape[2] not in (3, 4):
        raise ValueError(f'expected HxWx3 or HxWx4 image, got shape {data.shape}')
    if np.issubdtype(data.dtype, np.integer):
        info = np.iinfo(data.dtype)
        scale = float(info.max) if info.max > 0 else 1.0
        f = data.astype(np.float32) / np.float32(scale)
    else:
        f = np.nan_to_num(data.astype(np.float32, copy=False), nan=0.0, posinf=1.0, neginf=0.0)
        if f.size and float(np.max(np.abs(f))) > 1.5:
            f = f / np.float32(255.0)
    f = np.clip(f, 0.0, 1.0)
    if f.shape[2] == 3:
        alpha = np.ones((f.shape[0], f.shape[1], 1), dtype=np.float32)
        return np.concatenate([f, alpha], axis=2)
    return f.astype(np.float32, copy=False)


def _to_float01_mask2d(mask: np.ndarray) -> np.ndarray:
    """Extract a 2D float32 mask in ``[0, 1]`` from 2D or ``HxWxC`` input."""
    data = np.asarray(mask)
    if np.issubdtype(data.dtype, np.integer):
        info = np.iinfo(data.dtype)
        scale = float(info.max) if info.max > 0 else 1.0
        f = data.astype(np.float32) / np.float32(scale)
    else:
        f = np.nan_to_num(data.astype(np.float32, copy=False), nan=0.0, posinf=1.0, neginf=0.0)
        if f.size and float(np.max(np.abs(f))) > 1.5:
            f = f / np.float32(255.0)
    if f.ndim == 3:
        if f.shape[2] == 1:
            f = f[..., 0]
        elif f.shape[2] >= 4:
            f = f[..., 3]
        else:
            f = f[..., 0]
    elif f.ndim != 2:
        raise ValueError(f'expected 2D or HxWxC mask, got shape {data.shape}')
    return np.clip(f, 0.0, 1.0).astype(np.float32, copy=False)


def _bilinear_resize(arr: np.ndarray, target_h: int, target_w: int) -> np.ndarray:
    """Resize a 2D ``(H, W)`` or 3D ``(H, W, C)`` float32 array via bilinear interpolation."""
    src_h, src_w = arr.shape[:2]
    if src_h == target_h and src_w == target_w:
        return arr
    if src_h <= 0 or src_w <= 0 or target_h <= 0 or target_w <= 0:
        raise ValueError(
            f'invalid bilinear resize dimensions: {(src_h, src_w)} -> {(target_h, target_w)}'
        )

    y_coords = (np.arange(target_h, dtype=np.float32) + 0.5) * (src_h / float(target_h)) - 0.5
    x_coords = (np.arange(target_w, dtype=np.float32) + 0.5) * (src_w / float(target_w)) - 0.5
    y_coords = np.clip(y_coords, 0.0, max(0.0, float(src_h - 1)))
    x_coords = np.clip(x_coords, 0.0, max(0.0, float(src_w - 1)))

    y0 = np.floor(y_coords).astype(np.int32)
    x0 = np.floor(x_coords).astype(np.int32)
    y1 = np.minimum(y0 + 1, src_h - 1)
    x1 = np.minimum(x0 + 1, src_w - 1)

    wy = (y_coords - y0).astype(np.float32)
    wx = (x_coords - x0).astype(np.float32)

    if arr.ndim == 3:
        wy = wy[:, None, None]
        wx = wx[None, :, None]
    else:
        wy = wy[:, None]
        wx = wx[None, :]

    top = arr[y0][:, x0] * (1.0 - wx) + arr[y0][:, x1] * wx
    bot = arr[y1][:, x0] * (1.0 - wx) + arr[y1][:, x1] * wx
    return (top * (1.0 - wy) + bot * wy).astype(np.float32, copy=False)


def _normalize_vectors(vecs: np.ndarray, *, fallback: tuple[float, float, float] | None = None) -> np.ndarray:
    """Normalize vectors along the last axis safely without producing NaNs."""
    v = vecs.astype(np.float32, copy=False)
    lengths = np.linalg.norm(v, axis=-1, keepdims=True)
    valid = lengths > 1e-6
    safe_len = np.where(valid, lengths, 1.0)
    out = v / safe_len
    if fallback is not None:
        fb = np.asarray(fallback, dtype=np.float32)
        out = np.where(valid, out, fb)
    else:
        out = np.where(valid, out, 0.0)
    return out.astype(np.float32, copy=False)


def _apply_hsv_adjust(
    rgb: np.ndarray,
    hue_shift_deg: float,
    sat_scale: float,
    val_scale: float,
) -> np.ndarray:
    """Apply additive hue shift (degrees) and multiplicative S/V scales to ``HxWx3`` float RGB."""
    r = rgb[..., 0]
    g = rgb[..., 1]
    b = rgb[..., 2]

    cmax = np.maximum(np.maximum(r, g), b)
    cmin = np.minimum(np.minimum(r, g), b)
    delta = cmax - cmin

    h = np.zeros_like(cmax, dtype=np.float32)
    nz = delta > 1e-6
    safe_delta = np.where(nz, delta, 1.0)

    mask_r = nz & (cmax == r)
    mask_g = nz & (cmax == g) & (~mask_r)
    mask_b = nz & (~mask_r) & (~mask_g)

    h = np.where(mask_r, ((g - b) / safe_delta) % 6.0, h)
    h = np.where(mask_g, ((b - r) / safe_delta) + 2.0, h)
    h = np.where(mask_b, ((r - g) / safe_delta) + 4.0, h)
    h = (h / 6.0 + np.float32(hue_shift_deg / 360.0)) % 1.0

    safe_cmax = np.where(cmax > 1e-6, cmax, 1.0)
    s = np.where(cmax > 1e-6, delta / safe_cmax, 0.0)
    s = np.clip(s * np.float32(sat_scale), 0.0, 1.0)
    v = np.clip(cmax * np.float32(val_scale), 0.0, 1.0)

    h6 = h * 6.0
    sector = np.floor(h6).astype(np.int32) % 6
    f = h6 - np.floor(h6)
    p = v * (1.0 - s)
    q = v * (1.0 - f * s)
    t = v * (1.0 - (1.0 - f) * s)

    out_r = np.choose(sector, [v, q, p, p, t, v])
    out_g = np.choose(sector, [t, v, v, q, p, p])
    out_b = np.choose(sector, [p, p, t, v, v, q])
    return np.clip(np.stack([out_r, out_g, out_b], axis=-1), 0.0, 1.0).astype(np.float32)


def blend_normals_rnm(
    base_rgba: np.ndarray,
    detail_rgba: np.ndarray,
    *,
    strength: float = 1.0,
    mask: np.ndarray | None = None,
) -> np.ndarray:
    """Blend a tangent-space detail normal map onto a base normal map via RNM.

    Unpacks ``base_rgba`` and ``detail_rgba`` from ``[0, 1]`` to ``[-1, 1]``,
    applies Reoriented Normal Mapping::

        t = base + (0, 0, 1)
        u = detail * (-1, -1, 1)
        r = normalize(t * dot(t, u) / t.z - u)

    blends between ``base`` and ``r`` by ``strength * mask``, and repacks RGB
    into ``[0, 255]`` uint8 while preserving ``base_rgba[..., 3]``.
    """
    base = _to_float01_rgba(base_rgba)
    target_h, target_w = base.shape[:2]
    detail = _bilinear_resize(_to_float01_rgba(detail_rgba), target_h, target_w)

    n_base = _normalize_vectors(base[..., :3] * 2.0 - 1.0, fallback=(0.0, 0.0, 1.0))
    n_detail = _normalize_vectors(detail[..., :3] * 2.0 - 1.0, fallback=(0.0, 0.0, 1.0))

    t = n_base.copy()
    t[..., 2] += 1.0
    u = n_detail * np.array([-1.0, -1.0, 1.0], dtype=np.float32)

    dot_tu = np.sum(t * u, axis=-1, keepdims=True)
    tz = np.where(np.abs(t[..., 2:3]) < 1e-6, np.float32(1e-6), t[..., 2:3])
    r = _normalize_vectors(t * (dot_tu / tz) - u, fallback=(0.0, 0.0, 1.0))

    if mask is not None:
        mask_2d = _bilinear_resize(_to_float01_mask2d(mask), target_h, target_w)
        weight = np.clip(np.float32(strength) * mask_2d[..., None], 0.0, 1.0)
    else:
        weight = np.float32(max(0.0, min(1.0, float(strength))))

    blended = _normalize_vectors(n_base * (1.0 - weight) + r * weight, fallback=(0.0, 0.0, 1.0))

    out = np.empty((target_h, target_w, 4), dtype=np.uint8)
    out[..., :3] = np.clip(np.round((blended * 0.5 + 0.5) * 255.0), 0.0, 255.0).astype(np.uint8)
    if np.issubdtype(np.asarray(base_rgba).dtype, np.uint8) and np.asarray(base_rgba).shape[2] == 4:
        out[..., 3] = np.asarray(base_rgba)[..., 3]
    else:
        out[..., 3] = np.clip(np.round(base[..., 3] * 255.0), 0.0, 255.0).astype(np.uint8)
    return out


def bake_diffuse_with_mask(
    base_rgba: np.ndarray,
    mask_plane: np.ndarray,
    *,
    clamp_threshold: float | None = None,
    opacity_scale: float = 1.0,
    hsv_adjust: tuple[float, float, float] | None = None,
) -> np.ndarray:
    """Bake a mask plane into ``base_rgba``'s alpha channel with optional HSV adjust.

    Resizes ``mask_plane`` via bilinear interpolation if its spatial size
    differs from ``base_rgba``. When ``clamp_threshold`` is set, mask values
    ``>= clamp_threshold`` are clamped to ``1.0`` (matching e.g. ``0.995 -> 1.0``).
    """
    base = _to_float01_rgba(base_rgba)
    target_h, target_w = base.shape[:2]
    mask = _bilinear_resize(_to_float01_mask2d(mask_plane), target_h, target_w)

    if clamp_threshold is not None:
        mask = np.where(mask >= np.float32(clamp_threshold), np.float32(1.0), mask)

    alpha = np.clip(mask * np.float32(opacity_scale), 0.0, 1.0)
    rgb = base[..., :3]
    if hsv_adjust is not None:
        hue_shift_deg, sat_scale, val_scale = hsv_adjust
        rgb = _apply_hsv_adjust(rgb, float(hue_shift_deg), float(sat_scale), float(val_scale))

    out = np.empty((target_h, target_w, 4), dtype=np.uint8)
    out[..., :3] = np.clip(np.round(rgb * 255.0), 0.0, 255.0).astype(np.uint8)
    out[..., 3] = np.clip(np.round(alpha * 255.0), 0.0, 255.0).astype(np.uint8)
    return out


def apply_static_vertex_displacement(
    positions: np.ndarray,
    triangles: np.ndarray,
    deltas: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Displace vertices by ``deltas`` and recompute area-weighted smooth normals."""
    pos = np.asarray(positions, dtype=np.float32)
    tri = np.asarray(triangles, dtype=np.int64)
    dlt = np.asarray(deltas, dtype=np.float32)
    if pos.ndim != 2 or pos.shape[1] != 3:
        raise ValueError(f'expected positions shape (V, 3), got {pos.shape}')
    if dlt.shape != pos.shape:
        raise ValueError(f'deltas shape {dlt.shape} must match positions shape {pos.shape}')
    if tri.ndim != 2 or tri.shape[1] != 3:
        raise ValueError(f'expected triangles shape (T, 3), got {tri.shape}')

    displaced = (pos + dlt).astype(np.float32)
    accum = np.zeros(pos.shape, dtype=np.float64)
    if tri.shape[0] > 0:
        v0 = displaced[tri[:, 0]].astype(np.float64)
        v1 = displaced[tri[:, 1]].astype(np.float64)
        v2 = displaced[tri[:, 2]].astype(np.float64)
        face_normals = np.cross(v1 - v0, v2 - v0)
        np.add.at(accum, tri[:, 0], face_normals)
        np.add.at(accum, tri[:, 1], face_normals)
        np.add.at(accum, tri[:, 2], face_normals)

    normals = _normalize_vectors(accum.astype(np.float32), fallback=None)
    return displaced, normals


def build_shell_mesh_data(
    positions: np.ndarray,
    normals: np.ndarray,
    triangles: np.ndarray,
    *,
    offset: float = 0.0005,
) -> tuple[np.ndarray, np.ndarray]:
    """Build a tight physical outer shell along vertex normals preserving winding."""
    pos = np.asarray(positions, dtype=np.float32)
    nrm = np.asarray(normals, dtype=np.float32)
    tri = np.asarray(triangles, dtype=np.int32)
    if pos.ndim != 2 or pos.shape[1] != 3:
        raise ValueError(f'expected positions shape (V, 3), got {pos.shape}')
    if nrm.shape != pos.shape:
        raise ValueError(f'normals shape {nrm.shape} must match positions shape {pos.shape}')
    if tri.ndim != 2 or tri.shape[1] != 3:
        raise ValueError(f'expected triangles shape (T, 3), got {tri.shape}')

    unit_nrm = _normalize_vectors(nrm, fallback=None)
    shell_positions = (pos + unit_nrm * np.float32(offset)).astype(np.float32)
    return shell_positions, tri.copy()


def _smooth_coincident_normals(positions: np.ndarray, normals: np.ndarray) -> np.ndarray:
    """Average normals across coincident vertex positions to prevent hull cracks."""
    unit_nrm = _normalize_vectors(normals, fallback=None)
    if positions.shape[0] == 0:
        return unit_nrm
    quantized = np.round(positions.astype(np.float64) * 1e6).astype(np.int64)
    _, inverse = np.unique(quantized, axis=0, return_inverse=True)
    accum = np.zeros((int(inverse.max()) + 1, 3), dtype=np.float64)
    np.add.at(accum, inverse, unit_nrm.astype(np.float64))
    smoothed = _normalize_vectors(accum.astype(np.float32), fallback=None)
    return smoothed[inverse]


def build_inverted_hull_mesh_data(
    positions: np.ndarray,
    normals: np.ndarray,
    triangles: np.ndarray,
    *,
    thickness: float = 0.002,
) -> tuple[np.ndarray, np.ndarray]:
    """Build an inverted-hull mesh pushed along smooth normals with flipped winding."""
    pos = np.asarray(positions, dtype=np.float32)
    nrm = np.asarray(normals, dtype=np.float32)
    tri = np.asarray(triangles, dtype=np.int32)
    if pos.ndim != 2 or pos.shape[1] != 3:
        raise ValueError(f'expected positions shape (V, 3), got {pos.shape}')
    if nrm.shape != pos.shape:
        raise ValueError(f'normals shape {nrm.shape} must match positions shape {pos.shape}')
    if tri.ndim != 2 or tri.shape[1] != 3:
        raise ValueError(f'expected triangles shape (T, 3), got {tri.shape}')

    smooth_nrm = _smooth_coincident_normals(pos, nrm)
    hull_positions = (pos + smooth_nrm * np.float32(thickness)).astype(np.float32)
    hull_triangles = tri[:, [0, 2, 1]].copy()
    return hull_positions, hull_triangles
