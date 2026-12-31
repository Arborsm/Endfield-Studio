"""Pure-NumPy cotangent Laplacian surface diffusion solver for automatic cloth skinning weights."""
from __future__ import annotations

import numpy as np

from studio.workshop.autorig.rig_gen import GeneratedBone


def _build_cotangent_edges(
    positions: np.ndarray,
    triangles: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Build symmetric sparse edge list (u, v, weight) and vertex mass diagonal (pure NumPy).

    Falls back to positive uniform weights on degenerate/obtuse triangles so the
    Laplacian stays M-matrix stable and never produces negative weights or NaNs.
    """
    n_verts = len(positions)
    if len(triangles) == 0 or n_verts == 0:
        return (
            np.empty(0, dtype=np.int32),
            np.empty(0, dtype=np.int32),
            np.empty(0, dtype=np.float64),
            np.ones(n_verts, dtype=np.float64),
        )

    i0 = triangles[:, 0]
    i1 = triangles[:, 1]
    i2 = triangles[:, 2]
    p0 = positions[i0]
    p1 = positions[i1]
    p2 = positions[i2]

    e01 = p1 - p0
    e02 = p2 - p0
    e12 = p2 - p1

    # Triangle areas for barycentric mass matrix
    cross = np.cross(e01, e02)
    tri_area = 0.5 * np.linalg.norm(cross, axis=1)
    mass = np.zeros(n_verts, dtype=np.float64)
    third_area = np.maximum(tri_area / 3.0, 1e-10)
    np.add.at(mass, i0, third_area)
    np.add.at(mass, i1, third_area)
    np.add.at(mass, i2, third_area)
    mean_mass = float(np.mean(mass[mass > 0])) if np.any(mass > 0) else 1.0
    mass = np.where(mass > 1e-12, mass, mean_mass)

    def _cot(va: np.ndarray, vb: np.ndarray) -> np.ndarray:
        dot = np.sum(va * vb, axis=1)
        cr = np.linalg.norm(np.cross(va, vb), axis=1)
        # Clamp cotangent to positive range [0.05, 20.0] to preserve discrete maximum principle
        # (guarantees weights strictly remain in [0, 1] with zero overshoot/oscillation!)
        raw = np.where(cr > 1e-10, dot / np.maximum(cr, 1e-10), 0.25)
        return np.clip(raw, 0.05, 20.0)

    c0 = _cot(e01, e02)       # opposite edge (i1, i2)
    c1 = _cot(-e01, e12)      # opposite edge (i2, i0)
    c2 = _cot(-e02, -e12)     # opposite edge (i0, i1)

    u = np.concatenate([i1, i2, i2, i0, i0, i1]).astype(np.int32)
    v = np.concatenate([i2, i1, i0, i2, i1, i0]).astype(np.int32)
    w = 0.5 * np.concatenate([c0, c0, c1, c1, c2, c2])
    return u, v, w, mass


def _point_to_bone_segment_dist2(
    points: np.ndarray,
    head: np.ndarray,
    tail: np.ndarray,
) -> np.ndarray:
    ab = tail - head
    denom = float(np.dot(ab, ab))
    if denom < 1e-12:
        diff = points - head[None, :]
        return np.sum(diff * diff, axis=1)
    t = np.clip(((points - head[None, :]) @ ab) / denom, 0.0, 1.0)
    proj = head[None, :] + t[:, None] * ab[None, :]
    diff = points - proj
    return np.sum(diff * diff, axis=1)


def solve_geometric_cloth_weights(
    positions: np.ndarray,
    triangles: np.ndarray,
    active_mask: np.ndarray,
    bones: list[GeneratedBone],
    *,
    smoothness: float = 0.55,
    iterations: int = 45,
) -> np.ndarray:
    """Compute topology-aware cloth weights on ``active_mask`` vertices via damped cotangent diffusion.

    Returns a dense ``(len(positions), len(bones))`` float32 array where active rows sum to 1.0
    and inactive rows are 0.0. Because diffusion propagates strictly along mesh edges inside
    ``active_mask``, weights never bleed across open skirt slits or detached components.
    """
    n_verts = len(positions)
    n_bones = len(bones)
    out = np.zeros((n_verts, n_bones), dtype=np.float32)
    if n_verts == 0 or n_bones == 0:
        return out

    active_idx = np.flatnonzero(active_mask)
    n_act = len(active_idx)
    if n_act == 0:
        return out

    # Extract sub-mesh restricted strictly to active_mask vertices
    global_to_local = np.full(n_verts, -1, dtype=np.int32)
    global_to_local[active_idx] = np.arange(n_act, dtype=np.int32)
    sub_pos = np.asarray(positions[active_idx], dtype=np.float64)

    if len(triangles):
        t_local = global_to_local[triangles]
        tri_ok = np.all(t_local >= 0, axis=1)
        sub_tris = t_local[tri_ok]
    else:
        sub_tris = np.empty((0, 3), dtype=np.int32)

    # 1. Compute sharp Bone-Heat (Baran & Popović) nearest-bone seed per vertex.
    #    Using a tight nearest-bone seed ensures zero Euclidean weight bleed across
    #    narrow open skirt slits or close folds; all spatial smoothing comes strictly
    #    from topological cotangent Laplacian diffusion along connected mesh edges!
    d2 = np.empty((n_act, n_bones), dtype=np.float64)
    seg_lens = []
    for bi, bone in enumerate(bones):
        d2[:, bi] = _point_to_bone_segment_dist2(sub_pos, bone.head, bone.tail)
        seg_lens.append(float(np.linalg.norm(bone.tail - bone.head)))

    char_len = max(float(np.median(seg_lens)) if seg_lens else 0.08, 0.025)
    min_d2 = np.min(d2, axis=1, keepdims=True)
    if len(sub_tris) == 0:
        sigma = char_len * (0.42 + 0.50 * float(np.clip(smoothness, 0.0, 1.0)))
        inv_2s2 = 1.0 / (2.0 * sigma * sigma)
        seed = np.exp(-np.minimum((d2 - min_d2) * inv_2s2, 60.0))
        seed /= np.maximum(np.sum(seed, axis=1, keepdims=True), 1e-12)
        out[active_idx] = seed.astype(np.float32)
        return out

    # Hard nearest-bone Voronoi seed (handles ties cleanly when a vertex sits equidistant)
    tol = (0.04 * char_len) ** 2
    seed = (d2 <= min_d2 + tol).astype(np.float64)
    seed /= np.maximum(np.sum(seed, axis=1, keepdims=True), 1e-12)

    # 2. Vectorized edge-length-adaptive manifold heat-kernel diffusion along connected edges.
    #    Starting from the sharp Voronoi seed and applying cotangent-weighted random-walk
    #    diffusion `W <- (1 - alpha) W + alpha (D^-1 A W)` strictly preserves:
    #      - [0, 1] bounds & exact partition of unity (no overshoot / NaN)
    #      - Zero Euclidean weight bleed across open skirt slits or detached components
    #      - Mesh-density-independent smooth blending across pleats regardless of vertex count!
    u, v, ew, _mass = _build_cotangent_edges(sub_pos, sub_tris)
    deg = np.zeros(n_act, dtype=np.float64)
    np.add.at(deg, u, ew)
    inv_deg = np.where(deg > 1e-12, 1.0 / np.maximum(deg, 1e-12), 0.0)
    has_edges = deg > 1e-12

    edge_lens = np.linalg.norm(sub_pos[u] - sub_pos[v], axis=1) if len(u) else np.array([char_len])
    pos_edges = edge_lens[edge_lens > 1e-6]
    mean_edge = float(np.median(pos_edges)) if len(pos_edges) else max(char_len * 0.25, 1e-3)

    smooth_clamped = float(np.clip(smoothness, 0.0, 1.0))
    # Target geodesic blend radius sigma stays localized to the nearest 2-4 bones (matching
    # Unity/EFF's 4-bone skinning cap) while adapting cleanly to dense vs coarse meshes.
    sigma = char_len * (0.18 + 0.28 * smooth_clamped)
    n_iters = int(np.clip(round(1.4 * (sigma / max(mean_edge, 1e-4)) ** 2), 8, 160))

    W = seed.copy()
    alpha = 0.5
    for _ in range(n_iters):
        neigh = np.zeros_like(W)
        np.add.at(neigh, u, ew[:, None] * W[v])
        avg = neigh * inv_deg[:, None]
        W = np.where(has_edges[:, None], (1.0 - alpha) * W + alpha * avg, W)

    W = np.maximum(W, 0.0)
    W_sum = np.sum(W, axis=1, keepdims=True)
    W /= np.maximum(W_sum, 1e-12)
    out[active_idx] = W.astype(np.float32)
    return out
