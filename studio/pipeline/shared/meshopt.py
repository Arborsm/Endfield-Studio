"""Native meshoptimizer v1.3 bindings and EFFMESH v6 attribute-aware simplifier.

Loads ``studio/native/eff_meshopt.dll`` (Windows) or ``libeff_meshopt.so``
(Linux) compiled from MIT-licensed ``zeux/meshoptimizer`` v1.3. Because
``meshopt_simplifyWithAttributes`` reuses original vertices rather than
synthesizing new ones, surviving vertices retain their exact hand-authored
custom normals, octahedral tangents, UVs, and 4-bone skin weights.
"""
from __future__ import annotations

import copy
import ctypes
from dataclasses import dataclass
import os
import re
import sys
from pathlib import Path
from typing import Any

import numpy as np

MESHOPT_SIMPLIFY_LOCK_BORDER = 1 << 0
MESHOPT_SIMPLIFY_ERROR_ABSOLUTE = 1 << 2

LOD_PRESETS: dict[str, dict[str, Any]] = {
    'quality': {
        'ratios': {1: 0.75, 2: 0.50, 3: 0.28},
        'target_error': 0.015,
        'hair_boost': 1.15,
    },
    'balanced': {
        'ratios': {1: 0.55, 2: 0.30, 3: 0.15},
        'target_error': 0.025,
        'hair_boost': 1.20,
    },
    'performance': {
        'ratios': {1: 0.40, 2: 0.20, 3: 0.10},
        'target_error': 0.04,
        'hair_boost': 1.15,
    },
}

_FACE_RE = re.compile(
    r'(?:face|iris|eye(?:brow|lash|shadow|white|ball)?|brow|mouth|teeth|tongue|head_face)',
    re.I,
)
_HAIR_RE = re.compile(r'(?:hair|hs_\d|bangs|ponytail|braid)', re.I)
_BODY_RE = re.compile(r'(?:body|skin|hand|leg|foot|arm)', re.I)
_EFFECT_RE = re.compile(r'(?:vfx|effect|fx_|toppotential|_skill_)', re.I)
_WEAPON_RE = re.compile(r'(?:^s_wpn_|wpn_|weapon)', re.I)

_LIB_CACHE: ctypes.CDLL | None = None
_LIB_PATH_CACHE: Path | None = None


def find_meshopt_library() -> Path | None:
    """Locate the bundled native ``eff_meshopt`` shared library."""
    filename = 'eff_meshopt.dll' if os.name == 'nt' else 'libeff_meshopt.so'
    candidates: list[Path] = []
    env_override = os.environ.get('EFF_MESHOPT_LIB', '').strip()
    if env_override:
        candidates.append(Path(env_override))
    meipass = getattr(sys, '_MEIPASS', None)
    if meipass:
        candidates.append(Path(meipass) / 'studio' / 'native' / filename)
        candidates.append(Path(meipass) / filename)
    repo_root = Path(__file__).resolve().parents[3]
    candidates.append(repo_root / 'studio' / 'native' / filename)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _load_library() -> ctypes.CDLL:
    global _LIB_CACHE, _LIB_PATH_CACHE
    path = find_meshopt_library()
    if path is None:
        raise FileNotFoundError(
            'Native meshoptimizer library (eff_meshopt) not found in studio/native/. '
            'Run plugins/eff-meshopt/build.bat (Windows) or '
            'bash plugins/eff-meshopt/build.sh (Linux).'
        )
    if _LIB_CACHE is not None and _LIB_PATH_CACHE == path:
        return _LIB_CACHE
    lib = ctypes.CDLL(str(path.resolve()))
    lib.eff_meshopt_version.argtypes = []
    lib.eff_meshopt_version.restype = ctypes.c_int
    lib.eff_meshopt_simplify_with_attributes.argtypes = [
        ctypes.POINTER(ctypes.c_uint32),  # destination
        ctypes.POINTER(ctypes.c_uint32),  # indices
        ctypes.c_size_t,  # index_count
        ctypes.POINTER(ctypes.c_float),  # vertex_positions
        ctypes.c_size_t,  # vertex_count
        ctypes.c_size_t,  # vertex_positions_stride
        ctypes.POINTER(ctypes.c_float),  # vertex_attributes
        ctypes.c_size_t,  # vertex_attributes_stride
        ctypes.POINTER(ctypes.c_float),  # attribute_weights
        ctypes.c_size_t,  # attribute_count
        ctypes.POINTER(ctypes.c_uint8),  # vertex_lock
        ctypes.c_size_t,  # target_index_count
        ctypes.c_float,  # target_error
        ctypes.c_uint32,  # options
        ctypes.POINTER(ctypes.c_float),  # result_error
    ]
    lib.eff_meshopt_simplify_with_attributes.restype = ctypes.c_size_t
    _LIB_CACHE = lib
    _LIB_PATH_CACHE = path
    return lib


def meshopt_version() -> int:
    """Return the linked meshoptimizer version integer (e.g. 1030 for v1.3)."""
    return int(_load_library().eff_meshopt_version())


def is_meshopt_available() -> bool:
    """True when the native meshoptimizer library is present and loadable."""
    try:
        return meshopt_version() >= 1000
    except OSError:
        return False


def classify_part_category(target_asset: str, part_name: str = '') -> str:
    """Categorize an Endfield part for LOD protection heuristics."""
    combined = f'{target_asset or ""} {part_name or ""}'
    if _EFFECT_RE.search(combined):
        return 'effect'
    if _WEAPON_RE.search(target_asset or ''):
        return 'weapon'
    if _FACE_RE.search(combined):
        return 'face'
    if _HAIR_RE.search(combined):
        return 'hair'
    if _BODY_RE.search(combined):
        return 'body'
    if 'cloth' in combined.lower() or 'skirt' in combined.lower() or 'dress' in combined.lower():
        return 'cloth'
    return 'cloth'


def effective_part_ratio(
    category: str,
    level: int,
    base_ratio: float,
    *,
    protect_face: bool = True,
    protect_hair: bool = True,
    hair_boost: float = 1.20,
) -> float:
    """Return the target triangle ratio for one part category at a LOD level."""
    ratio = max(0.05, min(1.0, float(base_ratio)))
    if category == 'effect':
        return 1.0
    if protect_face and category == 'face':
        return 1.0
    if protect_hair and category == 'hair':
        return min(0.95, ratio * hair_boost)
    return ratio


def simplify_indexed_mesh(
    positions: np.ndarray,
    indices: np.ndarray,
    *,
    target_index_count: int,
    target_error: float = 0.025,
    attributes: np.ndarray | None = None,
    attribute_weights: np.ndarray | None = None,
    vertex_lock: np.ndarray | None = None,
    lock_border: bool = True,
) -> tuple[np.ndarray, float]:
    """Run ``meshopt_simplifyWithAttributes`` on contiguous numpy arrays."""
    lib = _load_library()
    pos = np.ascontiguousarray(positions, dtype=np.float32)
    idx = np.ascontiguousarray(indices, dtype=np.uint32).reshape(-1)
    if pos.ndim != 2 or pos.shape[1] != 3:
        raise ValueError(f'positions must have shape (N, 3), got {pos.shape}')
    if idx.size == 0 or idx.size % 3 != 0:
        raise ValueError(f'indices length must be a positive multiple of 3, got {idx.size}')
    vertex_count = int(pos.shape[0])
    index_count = int(idx.size)
    target_idx = max(3, min(index_count, int(target_index_count) // 3 * 3))

    attr_ptr = ctypes.POINTER(ctypes.c_float)()
    attr_stride = 0
    weights_ptr = ctypes.POINTER(ctypes.c_float)()
    attr_count = 0
    attr_arr = None
    weights_arr = None
    if attributes is not None and attribute_weights is not None:
        attr_arr = np.ascontiguousarray(attributes, dtype=np.float32)
        weights_arr = np.ascontiguousarray(attribute_weights, dtype=np.float32).reshape(-1)
        if attr_arr.ndim != 2 or attr_arr.shape[0] != vertex_count:
            raise ValueError('attributes shape mismatch')
        if attr_arr.shape[1] != weights_arr.size:
            raise ValueError('attribute_weights length mismatch')
        attr_count = int(weights_arr.size)
        if attr_count > 0:
            attr_ptr = attr_arr.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
            attr_stride = attr_count * 4
            weights_ptr = weights_arr.ctypes.data_as(ctypes.POINTER(ctypes.c_float))

    lock_ptr = ctypes.POINTER(ctypes.c_uint8)()
    lock_arr = None
    if vertex_lock is not None:
        lock_arr = np.ascontiguousarray(vertex_lock, dtype=np.uint8).reshape(-1)
        if lock_arr.size != vertex_count:
            raise ValueError('vertex_lock length mismatch')
        lock_ptr = lock_arr.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8))

    dest = np.empty(index_count, dtype=np.uint32)
    result_error = ctypes.c_float(0.0)
    options = MESHOPT_SIMPLIFY_LOCK_BORDER if lock_border else 0

    out_count = lib.eff_meshopt_simplify_with_attributes(
        dest.ctypes.data_as(ctypes.POINTER(ctypes.c_uint32)),
        idx.ctypes.data_as(ctypes.POINTER(ctypes.c_uint32)),
        index_count,
        pos.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        vertex_count,
        12,
        attr_ptr,
        attr_stride,
        weights_ptr,
        attr_count,
        lock_ptr,
        target_idx,
        float(target_error),
        options,
        ctypes.byref(result_error),
    )
    return dest[: int(out_count)].copy(), float(result_error.value)


def _sanitize_normals_and_tangents(
    normals: np.ndarray,
    tangents: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Ensure finite unit normals and orthogonal unit tangents for EFF pack_frames."""
    n = np.asarray(normals, dtype=np.float64).copy()
    if n.size == 0:
        return n.astype(np.float32), np.asarray(tangents, dtype=np.float32)
    bad_n = ~np.all(np.isfinite(n), axis=1)
    n[bad_n] = (0.0, 0.0, 1.0)
    n_len = np.linalg.norm(n, axis=1)
    zero_n = n_len < 1e-8
    n[zero_n] = (0.0, 0.0, 1.0)
    n_len[zero_n] = 1.0
    n /= n_len[:, None]

    t = np.asarray(tangents, dtype=np.float64).copy()
    if t.size == 0 or t.shape[0] != n.shape[0]:
        return n.astype(np.float32), t.astype(np.float32)
    t_xyz = t[:, :3]
    handed = t[:, 3]
    bad_t = ~np.all(np.isfinite(t_xyz), axis=1)
    t_xyz[bad_t] = (1.0, 0.0, 0.0)
    # Gram-Schmidt orthogonalize tangent against normal
    dot = np.sum(t_xyz * n, axis=1, keepdims=True)
    ortho = t_xyz - dot * n
    o_len = np.linalg.norm(ortho, axis=1)
    degenerate = o_len < 1e-6
    if np.any(degenerate):
        nd = n[degenerate]
        up = np.where(np.abs(nd[:, 2:3]) < 0.9, [0.0, 0.0, 1.0], [1.0, 0.0, 0.0])
        fallback = np.cross(up, nd)
        fb_len = np.linalg.norm(fallback, axis=1, keepdims=True)
        fb_len = np.where(fb_len < 1e-8, 1.0, fb_len)
        ortho[degenerate] = fallback / fb_len
        o_len[degenerate] = 1.0
    ortho /= o_len[:, None]
    handed = np.where(np.isfinite(handed) & (handed >= 0.0), 1.0, -1.0)
    out_t = np.empty((n.shape[0], 4), dtype=np.float32)
    out_t[:, :3] = ortho.astype(np.float32)
    out_t[:, 3] = handed.astype(np.float32)
    return n.astype(np.float32), out_t


def _has_data(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, np.ndarray):
        return bool(value.size)
    return bool(len(value))


def _build_vertex_attributes(
    vertex_count: int,
    normals: np.ndarray | None,
    uvs: Any,
    normal_weight: float,
    uv_weight: float,
) -> tuple[np.ndarray | None, np.ndarray | None]:
    cols: list[np.ndarray] = []
    weights: list[float] = []
    if normals is not None and normals.shape == (vertex_count, 3) and normal_weight > 0:
        n = normals.astype(np.float32, copy=True)
        bad = ~np.all(np.isfinite(n), axis=1)
        n[bad] = 0.0
        cols.append(n)
        weights.extend([float(normal_weight)] * 3)
    if uvs and _has_data(uvs[0]) and uv_weight > 0:
        uv0_raw = np.asarray(uvs[0], dtype=np.float32)
        if vertex_count > 0 and uv0_raw.size % vertex_count == 0:
            stride = uv0_raw.size // vertex_count
            if stride >= 2:
                uv0 = uv0_raw.reshape(vertex_count, stride)[:, :2].copy()
                bad_uv = ~np.all(np.isfinite(uv0), axis=1)
                uv0[bad_uv] = 0.0
                cols.append(uv0)
                weights.extend([float(uv_weight)] * 2)
    if not cols:
        return None, None
    return np.hstack(cols).astype(np.float32, copy=False), np.asarray(weights, dtype=np.float32)


@dataclass
class EffmeshLodContext:
    """Reusable immutable LOD0 NumPy arrays hoisted across LOD1..3 simplifications."""

    vertex_count: int
    raw_indices: np.ndarray
    orig_tris: int
    positions: np.ndarray
    normals: np.ndarray | None
    tangents: np.ndarray | None
    colors: np.ndarray | None
    color_stride: int
    uvs_arrays: list[np.ndarray | None]
    submeshes: list[Any]
    vertex_lock: np.ndarray | None
    skin_weights: np.ndarray | None
    skin_bones: np.ndarray | None
    palette: int
    attr_cache: dict[tuple[float, float], tuple[np.ndarray | None, np.ndarray | None]]
    raw_skin_fallback: bool


def _extract_skin_arrays(
    raw_skin: Any,
    vertex_count: int,
) -> tuple[np.ndarray | None, np.ndarray | None, bool]:
    if not _has_data(raw_skin) or len(raw_skin) != vertex_count:
        return None, None, False
    if (
        isinstance(raw_skin, np.ndarray)
        and raw_skin.dtype.names
        and 'w' in raw_skin.dtype.names
        and 'b' in raw_skin.dtype.names
    ):
        weights = raw_skin['w'].astype(np.float64, copy=False)
        bones = raw_skin['b'].astype(np.int64, copy=False)
        if (
            weights.ndim != 2
            or bones.ndim != 2
            or weights.shape[0] != vertex_count
            or bones.shape[0] != vertex_count
            or weights.shape[1] == 0
        ):
            return None, None, True
        return weights, bones, False
    try:
        weights = np.array([row[0] for row in raw_skin], dtype=np.float64)
        bones = np.array([row[1] for row in raw_skin], dtype=np.int64)
    except (TypeError, ValueError, IndexError):
        return None, None, True
    if (
        weights.ndim != 2
        or bones.ndim != 2
        or weights.shape[0] != vertex_count
        or bones.shape[0] != vertex_count
        or weights.shape[1] == 0
    ):
        return None, None, True
    return weights, bones, False


def _build_vertex_lock(
    vertex_count: int,
    raw_indices: np.ndarray,
    submeshes: list[Any],
) -> np.ndarray | None:
    if len(submeshes) <= 1 or vertex_count <= 0:
        return None
    vertex_lock = np.zeros(vertex_count, dtype=np.uint8)
    sub_owner = np.full(vertex_count, -1, dtype=np.int32)
    for slot, row in enumerate(submeshes):
        start = int(row[1])
        count = int(row[2])
        sub_idx = raw_indices[start : start + count]
        if sub_idx.size == 0:
            continue
        uniq = np.unique(sub_idx)
        shared = (sub_owner[uniq] >= 0) & (sub_owner[uniq] != slot)
        vertex_lock[uniq[shared]] = 1
        sub_owner[uniq[sub_owner[uniq] < 0]] = slot
    return vertex_lock if np.any(vertex_lock) else None


def prepare_effmesh_lod_context(
    author: dict[str, Any],
    *,
    normal_weight: float = 0.5,
    uv_weight: float = 1.0,
) -> EffmeshLodContext:
    """Hoist immutable LOD0 arrays, submesh seam locks, and attributes once per mesh."""
    vertex_count = int(author.get('vertex_count') or 0)
    raw_idx_src = author.get('indices')
    raw_indices = (
        np.asarray(raw_idx_src, dtype=np.uint32)
        if _has_data(raw_idx_src)
        else np.empty(0, dtype=np.uint32)
    )
    orig_tris = int(raw_indices.size // 3)
    if vertex_count > 0:
        positions = np.asarray(author['vertices'], dtype=np.float32).reshape(vertex_count, 3)
        raw_normals = author.get('normals')
        normals = (
            np.asarray(raw_normals, dtype=np.float32).reshape(vertex_count, 3)
            if _has_data(raw_normals)
            else None
        )
        raw_tangents = author.get('tangents')
        tangents = (
            np.asarray(raw_tangents, dtype=np.float32).reshape(vertex_count, 4)
            if _has_data(raw_tangents)
            else None
        )
        raw_colors = author.get('colors')
        if _has_data(raw_colors) and len(raw_colors) % vertex_count == 0:
            color_stride = len(raw_colors) // vertex_count
            colors = np.asarray(raw_colors, dtype=np.float32).reshape(vertex_count, color_stride)
        else:
            color_stride = 0
            colors = None
        uvs = author.get('uvs') or []
        uvs_arrays: list[np.ndarray | None] = []
        for channel in uvs:
            if _has_data(channel) and len(channel) % vertex_count == 0:
                uv_stride = len(channel) // vertex_count
                uvs_arrays.append(np.asarray(channel, dtype=np.float32).reshape(vertex_count, uv_stride))
            else:
                uvs_arrays.append(None)
    else:
        positions = np.empty((0, 3), dtype=np.float32)
        normals = None
        tangents = None
        colors = None
        color_stride = 0
        uvs = author.get('uvs') or []
        uvs_arrays = []

    submeshes = list(author.get('submeshes') or [])
    if not submeshes and vertex_count > 0 and orig_tris > 0:
        submeshes = [(0, 0, int(raw_indices.size), 0, 0, vertex_count)]

    vertex_lock = _build_vertex_lock(vertex_count, raw_indices, submeshes)
    raw_skin = author.get('skin')
    skin_weights, skin_bones, raw_skin_fallback = _extract_skin_arrays(
        raw_skin if raw_skin is not None else (), vertex_count
    )
    bp = author.get('bone_paths')
    palette = len(bp) if bp is not None else 0

    attr_cache: dict[tuple[float, float], tuple[np.ndarray | None, np.ndarray | None]] = {}
    if vertex_count > 0 and orig_tris > 0:
        attr_key = (float(normal_weight), float(uv_weight))
        attr_cache[attr_key] = _build_vertex_attributes(
            vertex_count, normals, uvs, normal_weight, uv_weight
        )

    return EffmeshLodContext(
        vertex_count=vertex_count,
        raw_indices=raw_indices,
        orig_tris=orig_tris,
        positions=positions,
        normals=normals,
        tangents=tangents,
        colors=colors,
        color_stride=color_stride,
        uvs_arrays=uvs_arrays,
        submeshes=submeshes,
        vertex_lock=vertex_lock,
        skin_weights=skin_weights,
        skin_bones=skin_bones,
        palette=palette,
        attr_cache=attr_cache,
        raw_skin_fallback=raw_skin_fallback,
    )


def simplify_effmesh_dict(
    author: dict[str, Any],
    target_ratio: float,
    *,
    target_error: float = 0.025,
    lock_border: bool = True,
    normal_weight: float = 0.5,
    uv_weight: float = 1.0,
    min_triangles: int = 400,
    strip_shapes: bool = True,
    copy_unchanged: bool = True,
    context: EffmeshLodContext | None = None,
    return_arrays: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Simplify an ``EFFMESH v6`` author dict while preserving normals, UVs and skinning.

    Returns ``(result_author, stats)``. If the mesh is below ``min_triangles`` or
    ``target_ratio >= 0.995``, returns a deep copy unchanged (or ``author``
    directly when ``copy_unchanged=False``) with ``stats['simplified'] = False``.
    When ``return_arrays=True``, geometry and skin outputs stay as contiguous
    NumPy arrays (avoiding expensive ``.tolist()`` round-trips).
    """
    if context is not None:
        vertex_count = context.vertex_count
        raw_indices = context.raw_indices
        orig_tris = context.orig_tris
    else:
        vertex_count = int(author.get('vertex_count') or 0)
        raw_idx_src = author.get('indices')
        raw_indices = (
            np.asarray(raw_idx_src, dtype=np.uint32)
            if _has_data(raw_idx_src)
            else np.empty(0, dtype=np.uint32)
        )
        orig_tris = int(raw_indices.size // 3)
    base_stats: dict[str, Any] = {
        'orig_verts': vertex_count,
        'orig_tris': orig_tris,
        'new_verts': vertex_count,
        'new_tris': orig_tris,
        'ratio': 1.0,
        'error': 0.0,
        'simplified': False,
        'skipped_reason': '',
    }
    if vertex_count <= 0 or orig_tris <= 0:
        base_stats['skipped_reason'] = 'empty'
        return (copy.deepcopy(author) if copy_unchanged else author), base_stats
    if target_ratio >= 0.995:
        base_stats['skipped_reason'] = 'protected'
        return (copy.deepcopy(author) if copy_unchanged else author), base_stats
    if orig_tris <= min_triangles:
        base_stats['skipped_reason'] = 'below_min_triangles'
        return (copy.deepcopy(author) if copy_unchanged else author), base_stats

    if context is not None:
        ctx = context
    else:
        ctx = prepare_effmesh_lod_context(
            author, normal_weight=normal_weight, uv_weight=uv_weight
        )

    attr_key = (float(normal_weight), float(uv_weight))
    if attr_key in ctx.attr_cache:
        attrs, attr_weights = ctx.attr_cache[attr_key]
    else:
        attrs, attr_weights = _build_vertex_attributes(
            vertex_count, ctx.normals, author.get('uvs') or [], normal_weight, uv_weight
        )
        ctx.attr_cache[attr_key] = (attrs, attr_weights)

    positions = ctx.positions
    normals = ctx.normals
    submeshes = ctx.submeshes
    vertex_lock = ctx.vertex_lock

    new_index_chunks: list[np.ndarray] = []
    new_submesh_specs: list[tuple[int, int, int]] = []  # (topology, start, count)
    max_error = 0.0
    cursor = 0

    for row in submeshes:
        topology = int(row[0])
        start = int(row[1])
        count = int(row[2])
        sub_idx = raw_indices[start : start + count]
        if topology != 0 or count < 3:
            new_index_chunks.append(sub_idx)
            new_submesh_specs.append((topology, cursor, int(sub_idx.size)))
            cursor += int(sub_idx.size)
            continue
        sub_tris = count // 3
        if sub_tris <= max(12, min_triangles // max(1, len(submeshes))):
            simplified_sub = sub_idx
            err = 0.0
        else:
            target_sub_tris = max(12, int(round(sub_tris * target_ratio)))
            simplified_sub, err = simplify_indexed_mesh(
                positions,
                sub_idx,
                target_index_count=target_sub_tris * 3,
                target_error=target_error,
                attributes=attrs,
                attribute_weights=attr_weights,
                vertex_lock=vertex_lock,
                lock_border=lock_border,
            )
            if simplified_sub.size < 3:
                simplified_sub = sub_idx
                err = 0.0
        max_error = max(max_error, err)
        new_index_chunks.append(simplified_sub)
        new_submesh_specs.append((topology, cursor, int(simplified_sub.size)))
        cursor += int(simplified_sub.size)

    combined_indices = (
        np.concatenate(new_index_chunks).astype(np.uint32, copy=False)
        if new_index_chunks
        else np.empty(0, dtype=np.uint32)
    )
    new_tris = int(combined_indices.size // 3)
    if new_tris <= 0 or new_tris >= orig_tris:
        base_stats['skipped_reason'] = 'no_reduction'
        return (copy.deepcopy(author) if copy_unchanged else author), base_stats

    # Compact surviving vertices while preserving strictly ascending original vertex order.
    used_mask = np.zeros(vertex_count, dtype=bool)
    used_mask[combined_indices] = True
    used_verts = np.flatnonzero(used_mask)
    remap = np.empty(vertex_count, dtype=np.uint32)
    remap[used_verts] = np.arange(used_verts.size, dtype=np.uint32)
    remapped_indices = remap[combined_indices]
    new_vcount = int(used_verts.size)

    new_positions = positions[used_verts]
    new_normals = (
        normals[used_verts] if normals is not None else np.empty((0, 3), dtype=np.float32)
    )
    new_tangents = (
        ctx.tangents[used_verts] if ctx.tangents is not None else np.empty((0, 4), dtype=np.float32)
    )
    if new_normals.size:
        new_normals, new_tangents = _sanitize_normals_and_tangents(new_normals, new_tangents)

    if return_arrays:
        new_colors_out: Any = (
            np.ascontiguousarray(ctx.colors[used_verts].reshape(-1), dtype='<f4')
            if ctx.colors is not None
            else np.empty(0, dtype='<f4')
        )
        new_uvs_out: Any = [
            np.ascontiguousarray(arr[used_verts].reshape(-1), dtype='<f4')
            if arr is not None
            else np.empty(0, dtype='<f4')
            for arr in ctx.uvs_arrays
        ]
    else:
        if ctx.colors is not None:
            new_colors_out = ctx.colors[used_verts].reshape(-1).tolist()
        else:
            new_colors_out = []
        new_uvs_out = [
            arr[used_verts].reshape(-1).tolist() if arr is not None else []
            for arr in ctx.uvs_arrays
        ]

    skin_dtype = np.dtype([('w', '<4f4'), ('b', '<4u4')])
    new_skin: Any = np.empty(0, dtype=skin_dtype) if return_arrays else []
    skin_w64_out: np.ndarray | None = None
    skin_b32_out: np.ndarray | None = None
    if ctx.skin_weights is not None and ctx.skin_bones is not None:
        sw = ctx.skin_weights[used_verts].copy()
        sw[~(np.isfinite(sw) & (sw > 0.0))] = 0.0
        if sw.shape[1] == 4:
            sums = sw[:, 0] + sw[:, 1] + sw[:, 2] + sw[:, 3]
        else:
            sums = sw.sum(axis=1)
        zero = sums <= 1e-8
        safe_sums = np.where(zero, 1.0, sums)
        sw /= safe_sums[:, None]
        if np.any(zero):
            fallback = np.zeros(sw.shape[1], dtype=np.float64)
            fallback[0] = 1.0
            sw[zero] = fallback
        sb = ctx.skin_bones[used_verts]
        if ctx.palette > 0:
            sb = np.where((sb >= 0) & (sb < ctx.palette), sb, 0)
        if return_arrays and sw.shape[1] == 4:
            skin_arr = np.empty(new_vcount, dtype=skin_dtype)
            skin_arr['w'] = sw
            skin_arr['b'] = sb
            new_skin = skin_arr
            skin_w64_out = sw
            skin_b32_out = np.ascontiguousarray(sb, dtype='<u4')
        else:
            new_skin = list(zip(sw.tolist(), sb.tolist()))
    elif ctx.raw_skin_fallback:
        raw_skin = author.get('skin') or []
        palette = ctx.palette
        tmp_skin: list[tuple[list[float], list[int]]] = []
        for old_vi in used_verts.tolist():
            w, b = raw_skin[old_vi]
            wf = [float(v) if np.isfinite(v) and v > 0.0 else 0.0 for v in w]
            s = sum(wf)
            if s <= 1e-8:
                wf = [1.0, 0.0, 0.0, 0.0]
            else:
                wf = [v / s for v in wf]
            bi = [
                int(idx_v) if (palette <= 0 or 0 <= int(idx_v) < palette) else 0
                for idx_v in b
            ]
            tmp_skin.append((wf, bi))
        new_skin = tmp_skin

    new_submeshes = []
    for topology, start, count in new_submesh_specs:
        if count > 0:
            seg = remapped_indices[start : start + count]
            fv = int(seg.min())
            vc = int(seg.max()) - fv + 1
        else:
            fv = 0
            vc = 0
        new_submeshes.append((topology, start, count, 0, fv, vc))

    out = dict(author)
    out['vertex_count'] = new_vcount
    if return_arrays:
        out['vertices'] = np.ascontiguousarray(new_positions.reshape(-1), dtype='<f4')
        out['normals'] = (
            np.ascontiguousarray(new_normals.reshape(-1), dtype='<f4')
            if new_normals.size
            else np.empty(0, dtype='<f4')
        )
        out['tangents'] = (
            np.ascontiguousarray(new_tangents.reshape(-1), dtype='<f4')
            if new_tangents.size
            else np.empty(0, dtype='<f4')
        )
        out['indices'] = np.ascontiguousarray(remapped_indices, dtype='<u4')
        out['_effmesh_arrays'] = True
        if skin_w64_out is not None and skin_b32_out is not None:
            out['_skin_w64'] = skin_w64_out
            out['_skin_b32'] = skin_b32_out
    else:
        out['vertices'] = new_positions.reshape(-1).tolist()
        out['normals'] = new_normals.reshape(-1).tolist() if new_normals.size else []
        out['tangents'] = new_tangents.reshape(-1).tolist() if new_tangents.size else []
        out['indices'] = remapped_indices.tolist()
        out.pop('_effmesh_arrays', None)
        out.pop('_skin_w64', None)
        out.pop('_skin_b32', None)
    out['colors'] = new_colors_out
    out['uvs'] = new_uvs_out
    out['submeshes'] = new_submeshes
    out['skin'] = new_skin
    if strip_shapes:
        out['blend_vertices'] = []
        out['blend_frames'] = []
        out['blend_channels'] = []
        out['blend_weights'] = []

    stats = {
        'orig_verts': vertex_count,
        'orig_tris': orig_tris,
        'new_verts': new_vcount,
        'new_tris': new_tris,
        'ratio': round(new_tris / orig_tris, 4),
        'error': round(max_error, 6),
        'simplified': True,
        'skipped_reason': '',
    }
    return out, stats
