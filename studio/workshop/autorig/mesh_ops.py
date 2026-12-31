"""Pure-NumPy EFFMESH loading, vertex welding, topology analysis, and projection helpers."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from studio.core.effmesh_io import decode_effmesh_fast
from studio.core.effres import EffresError, read_mesh_resource_meta
from studio.workshop.package_io import inspect_workshop_package
from studio.workshop.presets import detect_character_bones


@dataclass
class LoadedPartMesh:
    """Decoded EFFMESH arrays for one Workshop part in its native rest coordinate space."""

    part_id: str
    mesh_id: str
    mesh_rel_path: str
    lod_level: int
    replace_id: str
    target_asset: str
    coordinate: str
    vertices: np.ndarray        # (N, 3) float64
    normals: np.ndarray         # (N, 3) float64
    triangles: np.ndarray       # (M, 3) int32
    skin_weights: np.ndarray    # (N, 4) float32
    skin_indices: np.ndarray    # (N, 4) int32
    bone_paths: list[str]
    bindposes: np.ndarray       # (B, 4, 4) float64 (raw column-major layout)
    bone_positions: dict[str, np.ndarray]  # bone_path -> (3,) float64


@dataclass
class WeldedMesh:
    """Position-welded surface graph eliminating UV/hard-edge vertex splits."""

    positions: np.ndarray        # (W, 3) float64
    normals: np.ndarray          # (W, 3) float64
    triangles: np.ndarray        # (M, 3) int32 (filtered non-degenerate)
    orig_to_welded: np.ndarray   # (N,) int32
    welded_to_orig: list[np.ndarray]
    component_ids: np.ndarray    # (W,) int32
    component_count: int


def compute_vertex_normals(vertices: np.ndarray, triangles: np.ndarray) -> np.ndarray:
    """Compute area-weighted unit vertex normals."""
    n = len(vertices)
    out = np.zeros((n, 3), dtype=np.float64)
    if len(triangles) == 0 or n == 0:
        out[:, 2] = 1.0
        return out
    v0 = vertices[triangles[:, 0]]
    v1 = vertices[triangles[:, 1]]
    v2 = vertices[triangles[:, 2]]
    fn = np.cross(v1 - v0, v2 - v0)
    np.add.at(out, triangles[:, 0], fn)
    np.add.at(out, triangles[:, 1], fn)
    np.add.at(out, triangles[:, 2], fn)
    lens = np.linalg.norm(out, axis=1, keepdims=True)
    valid = lens[:, 0] > 1e-12
    out[valid] /= lens[valid]
    out[~valid] = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    return out


def extract_bone_world_positions(
    bone_paths: list[str],
    bindposes: np.ndarray,
) -> dict[str, np.ndarray]:
    """Invert EFFMESH column-major bindposes to obtain rest-pose bone positions."""
    positions: dict[str, np.ndarray] = {}
    if not bone_paths or bindposes.size == 0:
        return positions
    mats = np.asarray(bindposes, dtype=np.float64).reshape(-1, 4, 4)
    count = min(len(bone_paths), len(mats))
    for i in range(count):
        path = bone_paths[i]
        if not path:
            continue
        m = mats[i].T  # Unity/EFFMESH stores column-major 4x4 matrices
        try:
            inv = np.linalg.inv(m)
            pos = inv[:3, 3]
            if np.all(np.isfinite(pos)):
                positions[path] = pos.astype(np.float64)
        except np.linalg.LinAlgError:
            continue
    return positions


def load_part_mesh(pkg_dir: Path, part_entry: dict[str, Any]) -> LoadedPartMesh:
    """Load and decode a single part's EFFMESH snapshot from an EFF Format 3 package."""
    rel = str(part_entry.get('meshPath') or '').replace('\\', '/').strip()
    if not rel:
        raise ValueError(f"Part {part_entry.get('id')} has no meshPath")
    mesh_path = (Path(pkg_dir) / rel).resolve()
    if not mesh_path.is_file():
        raise FileNotFoundError(f'Mesh file not found: {mesh_path}')
    meta = read_mesh_resource_meta(mesh_path)
    with mesh_path.open('rb') as stream:
        stream.seek(meta.author_offset)
        raw = stream.read(meta.author_bytes)
    decoded = decode_effmesh_fast(raw)

    verts = np.asarray(decoded['vertices'], dtype=np.float64).reshape(-1, 3)
    n_verts = len(verts)
    raw_idx = np.asarray(decoded.get('indices', ()), dtype=np.int32).reshape(-1)
    tri_count = (len(raw_idx) // 3) * 3
    tris = raw_idx[:tri_count].reshape(-1, 3) if tri_count else np.empty((0, 3), dtype=np.int32)
    if len(tris):
        valid_t = (
            (tris[:, 0] >= 0) & (tris[:, 0] < n_verts)
            & (tris[:, 1] >= 0) & (tris[:, 1] < n_verts)
            & (tris[:, 2] >= 0) & (tris[:, 2] < n_verts)
        )
        tris = tris[valid_t]

    raw_normals = np.asarray(decoded.get('normals', ()), dtype=np.float64)
    if raw_normals.size == n_verts * 3:
        normals = raw_normals.reshape(n_verts, 3)
        nlen = np.linalg.norm(normals, axis=1, keepdims=True)
        bad = nlen[:, 0] < 1e-8
        if np.any(bad):
            fallback_n = compute_vertex_normals(verts, tris)
            normals = normals.copy()
            normals[bad] = fallback_n[bad]
            nlen = np.linalg.norm(normals, axis=1, keepdims=True)
        normals = normals / np.maximum(nlen, 1e-12)
    else:
        normals = compute_vertex_normals(verts, tris)

    skin = decoded.get('skin')
    if isinstance(skin, np.ndarray) and skin.dtype.names and len(skin) == n_verts:
        idx_field = 'b' if 'b' in skin.dtype.names else ('idx' if 'idx' in skin.dtype.names else skin.dtype.names[1])
        skin_w = np.asarray(skin['w'], dtype=np.float32).reshape(n_verts, 4).copy()
        skin_i = np.asarray(skin[idx_field], dtype=np.int32).reshape(n_verts, 4).copy()
    else:
        skin_w = np.zeros((n_verts, 4), dtype=np.float32)
        skin_i = np.zeros((n_verts, 4), dtype=np.int32)

    bone_paths = [str(b) for b in (decoded.get('bone_paths') or meta.bone_paths or [])]
    raw_bp = np.asarray(decoded.get('bindposes', ()), dtype=np.float64)
    bindposes = raw_bp.reshape(-1, 4, 4) if raw_bp.size >= 16 else np.empty((0, 4, 4), dtype=np.float64)
    bone_positions = extract_bone_world_positions(bone_paths, bindposes)

    return LoadedPartMesh(
        part_id=str(part_entry.get('id') or ''),
        mesh_id=str(part_entry.get('meshId') or ''),
        mesh_rel_path=rel,
        lod_level=int(part_entry.get('lodLevel') or 0),
        replace_id=str(part_entry.get('replaceId') or ''),
        target_asset=str(part_entry.get('targetAsset') or ''),
        coordinate=str(decoded.get('coordinate') or 'unity-y-up-left-handed'),
        vertices=verts,
        normals=normals,
        triangles=tris,
        skin_weights=skin_w,
        skin_indices=skin_i,
        bone_paths=bone_paths,
        bindposes=bindposes,
        bone_positions=bone_positions,
    )


def collect_package_bone_positions(
    pkg_dir: Path,
    info: dict[str, Any] | None = None,
    *,
    max_parts: int = 24,
) -> tuple[dict[str, np.ndarray], dict[str, Any], int]:
    """Collect bone world positions across LOD0 parts, landmark names, and detected up_axis."""
    if info is None:
        info = inspect_workshop_package(pkg_dir)
    parts = [p for p in (info.get('parts') or []) if p.get('meshPath')]
    # Prefer LOD0 parts first to harvest complete Pelvis/Thigh/Calf/Spine/Head positions
    parts.sort(key=lambda p: (int(p.get('lodLevel') or 0), -int(p.get('vertices') or 0)))

    all_positions: dict[str, np.ndarray] = {}
    all_bones: list[str] = list(info.get('bones') or [])
    seen_bones = set(all_bones)
    needed_keys = {
        'pelvis', 'thighL', 'thighR', 'calfL', 'calfR', 'footL', 'footR',
        'spine2', 'upperArmL', 'upperArmR', 'forearmL', 'forearmR', 'handL', 'handR', 'head',
    }

    for part in parts[:max_parts]:
        try:
            loaded = load_part_mesh(pkg_dir, part)
        except (OSError, ValueError, EffresError):
            continue
        for bpath, pos in loaded.bone_positions.items():
            if bpath not in all_positions:
                all_positions[bpath] = pos
            if bpath not in seen_bones:
                seen_bones.add(bpath)
                all_bones.append(bpath)
        lm = detect_character_bones(list(all_positions.keys()))
        if all(lm.get(k) for k in needed_keys):
            break

    landmarks = detect_character_bones(all_bones)
    up_axis = detect_up_axis(all_positions, landmarks)
    return all_positions, landmarks, up_axis


def detect_up_axis(
    bone_positions: dict[str, np.ndarray],
    landmarks: dict[str, Any],
    vertices: np.ndarray | None = None,
) -> int:
    """Detect vertical up axis (2 for Z-up, 1 for Y-up) from skeleton or mesh extents."""
    pairs = [
        (landmarks.get('head'), landmarks.get('pelvis')),
        (landmarks.get('spine2'), landmarks.get('pelvis')),
        (landmarks.get('pelvis'), landmarks.get('calfL')),
        (landmarks.get('pelvis'), landmarks.get('calfR')),
        (landmarks.get('thighL'), landmarks.get('calfL')),
    ]
    for hi_name, lo_name in pairs:
        if hi_name and lo_name and hi_name in bone_positions and lo_name in bone_positions:
            diff = np.abs(bone_positions[hi_name] - bone_positions[lo_name])
            if float(np.max(diff)) > 0.05:
                return 2 if diff[2] >= diff[1] else 1
    # Check absolute position of pelvis if single bone exists
    pelvis = landmarks.get('pelvis')
    if pelvis and pelvis in bone_positions:
        p = np.abs(bone_positions[pelvis])
        if max(p[1], p[2]) > 0.25:
            return 2 if p[2] >= p[1] else 1
    if vertices is not None and len(vertices) > 0:
        span = vertices.max(axis=0) - vertices.min(axis=0)
        return 2 if span[2] >= span[1] else 1
    return 2


def horizontal_axes(up_axis: int) -> tuple[int, int]:
    """Return the two horizontal axis indices (left-right, front-back) for an up_axis."""
    return (0, 1) if up_axis == 2 else (0, 2)


def weld_vertices(
    vertices: np.ndarray,
    triangles: np.ndarray,
    normals: np.ndarray | None = None,
    *,
    tol: float = 1e-4,
) -> WeldedMesh:
    """Weld coincident vertices within ``tol`` and decompose into surface connected components."""
    verts = np.asarray(vertices, dtype=np.float64).reshape(-1, 3)
    tris = np.asarray(triangles, dtype=np.int32).reshape(-1, 3) if len(triangles) else np.empty((0, 3), dtype=np.int32)
    n = len(verts)
    if n == 0:
        return WeldedMesh(
            positions=np.empty((0, 3), dtype=np.float64),
            normals=np.empty((0, 3), dtype=np.float64),
            triangles=np.empty((0, 3), dtype=np.int32),
            orig_to_welded=np.empty(0, dtype=np.int32),
            welded_to_orig=[],
            component_ids=np.empty(0, dtype=np.int32),
            component_count=0,
        )

    scale = 1.0 / max(tol, 1e-7)
    quant = np.rint(verts * scale).astype(np.int64)
    # Lexicographic unique rows
    order = np.lexsort((quant[:, 2], quant[:, 1], quant[:, 0]))
    q_sorted = quant[order]
    diff = np.empty(n, dtype=bool)
    diff[0] = True
    if n > 1:
        diff[1:] = np.any(q_sorted[1:] != q_sorted[:-1], axis=1)
    group_starts = np.flatnonzero(diff)
    w_count = len(group_starts)
    sorted_group_ids = np.cumsum(diff) - 1

    orig_to_welded = np.empty(n, dtype=np.int32)
    orig_to_welded[order] = sorted_group_ids.astype(np.int32)

    w_pos = np.zeros((w_count, 3), dtype=np.float64)
    w_counts = np.bincount(orig_to_welded, minlength=w_count).astype(np.float64)
    np.add.at(w_pos, orig_to_welded, verts)
    w_pos /= np.maximum(w_counts[:, None], 1.0)

    if len(tris):
        w_tris = orig_to_welded[tris]
        non_deg = (
            (w_tris[:, 0] != w_tris[:, 1])
            & (w_tris[:, 1] != w_tris[:, 2])
            & (w_tris[:, 2] != w_tris[:, 0])
        )
        w_tris = w_tris[non_deg]
    else:
        w_tris = np.empty((0, 3), dtype=np.int32)

    if normals is not None and len(normals) == n:
        w_norm = np.zeros((w_count, 3), dtype=np.float64)
        np.add.at(w_norm, orig_to_welded, np.asarray(normals, dtype=np.float64))
        nlen = np.linalg.norm(w_norm, axis=1, keepdims=True)
        bad = nlen[:, 0] < 1e-8
        if np.any(bad):
            fb = compute_vertex_normals(w_pos, w_tris)
            w_norm[bad] = fb[bad]
            nlen = np.linalg.norm(w_norm, axis=1, keepdims=True)
        w_norm /= np.maximum(nlen, 1e-12)
    else:
        w_norm = compute_vertex_normals(w_pos, w_tris)

    welded_to_orig: list[np.ndarray] = np.split(order.astype(np.int32), group_starts[1:])

    # Union-Find connected components on welded triangle edges
    parent = np.arange(w_count, dtype=np.int32)

    def _find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = int(parent[x])
        return x

    if len(w_tris):
        e0 = w_tris[:, 0]
        e1 = w_tris[:, 1]
        e2 = w_tris[:, 2]
        for a_arr, b_arr in ((e0, e1), (e1, e2), (e2, e0)):
            for a, b in zip(a_arr.tolist(), b_arr.tolist()):
                ra = _find(a)
                rb = _find(b)
                if ra != rb:
                    if ra < rb:
                        parent[rb] = ra
                    else:
                        parent[ra] = rb

    roots = np.array([_find(i) for i in range(w_count)], dtype=np.int32)
    uniq_roots, inv = np.unique(roots, return_inverse=True)
    # Sort component IDs largest-first for deterministic human-friendly IDs
    sizes = np.bincount(inv, minlength=len(uniq_roots))
    rank_order = np.argsort(-sizes, kind='stable')
    remap = np.empty(len(uniq_roots), dtype=np.int32)
    remap[rank_order] = np.arange(len(uniq_roots), dtype=np.int32)
    comp_ids = remap[inv]

    return WeldedMesh(
        positions=w_pos,
        normals=w_norm,
        triangles=w_tris,
        orig_to_welded=orig_to_welded,
        welded_to_orig=welded_to_orig,
        component_ids=comp_ids,
        component_count=len(uniq_roots),
    )


def aggregate_welded_skin_weights(
    welded: WeldedMesh,
    orig_weights: np.ndarray,
    orig_indices: np.ndarray,
    bone_count: int,
) -> np.ndarray:
    """Average original split-vertex skin weights into a dense (W, bone_count) float32 matrix."""
    w_count = len(welded.positions)
    dense = np.zeros((w_count, max(1, bone_count)), dtype=np.float32)
    if len(orig_weights) == 0 or bone_count <= 0:
        return dense
    counts = np.bincount(welded.orig_to_welded, minlength=w_count).astype(np.float32)
    for k in range(4):
        idx = orig_indices[:, k]
        wt = orig_weights[:, k]
        valid = (wt > 0.0) & (idx >= 0) & (idx < bone_count)
        if np.any(valid):
            np.add.at(dense, (welded.orig_to_welded[valid], idx[valid]), wt[valid])
    dense /= np.maximum(counts[:, None], 1.0)
    row_sums = dense.sum(axis=1, keepdims=True)
    nz = row_sums[:, 0] > 1e-8
    dense[nz] /= row_sums[nz]
    return dense


def project_weights_nearest_vertices(
    src_positions: np.ndarray,
    src_weights: np.ndarray,
    dst_positions: np.ndarray,
    *,
    k_neighbors: int = 3,
    batch_size: int = 512,
) -> np.ndarray:
    """Inverse-distance weighted transfer from source points to destination points (pure NumPy)."""
    n_dst = len(dst_positions)
    n_src = len(src_positions)
    n_cols = src_weights.shape[1]
    if n_dst == 0 or n_src == 0:
        return np.zeros((n_dst, n_cols), dtype=np.float32)

    k = max(1, min(int(k_neighbors), n_src))
    out = np.zeros((n_dst, n_cols), dtype=np.float32)
    src = np.asarray(src_positions, dtype=np.float32)
    dst = np.asarray(dst_positions, dtype=np.float32)
    sw = np.asarray(src_weights, dtype=np.float32)
    src_sq = np.sum(src * src, axis=1)

    for start in range(0, n_dst, batch_size):
        end = min(n_dst, start + batch_size)
        q = dst[start:end]
        q_sq = np.sum(q * q, axis=1, keepdims=True)
        d2 = np.maximum(q_sq + src_sq[None, :] - 2.0 * (q @ src.T), 0.0)
        if k == 1:
            nn = np.argmin(d2, axis=1)
            out[start:end] = sw[nn]
        else:
            part = np.argpartition(d2, k - 1, axis=1)[:, :k]
            rows = np.arange(end - start)[:, None]
            kd2 = d2[rows, part]
            inv_w = 1.0 / (kd2 + 1e-8)
            inv_w /= np.sum(inv_w, axis=1, keepdims=True)
            gathered = sw[part]  # (B, k, C)
            out[start:end] = np.einsum('bk,bkc->bc', inv_w, gathered)
    return out


def find_lod_sibling_parts(
    info: dict[str, Any],
    primary_part_id: str,
) -> list[dict[str, Any]]:
    """Find all LOD sibling parts (including LOD0..LOD3) sharing the same asset family."""
    parts = [p for p in (info.get('parts') or []) if p.get('meshPath')]
    primary = next((p for p in parts if p.get('id') == primary_part_id), None)
    if primary is None:
        return []

    def _stem(part: dict[str, Any]) -> str:
        # Strip _lodN suffix from targetAsset and part id
        import re

        pid = str(part.get('id') or '')
        ta = str(part.get('targetAsset') or '')
        key = re.sub(r'(?i)_lod\d+', '', ta)
        p_norm = re.sub(r'(?i)_lod\d+', '', pid)
        return f'{key.lower()}::{p_norm.lower()}'

    target_key = _stem(primary)
    siblings = [p for p in parts if _stem(p) == target_key]
    if primary not in siblings:
        siblings.insert(0, primary)
    siblings.sort(key=lambda p: int(p.get('lodLevel') or 0))
    return siblings
