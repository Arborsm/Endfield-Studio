"""Unified weight post-processing shared by both geometric and AI skinning engines.

Handles:
1. Dual-shell outer-to-inner lining synchronization (prevents inner skirt poking through outer shell).
2. Smoothstep waist transition + stripping residual leg weights (Thigh/Calf) to Pelvis.
3. Strict Top-4 bone clamping + pruning (<1e-4) + exact normalization (Unity/EFF 4-bone contract).
4. Unwelding back to original split vertices (preserving UV seams & hard-edge splits identically).
5. Multi-LOD weight projection from LOD0 to LOD1..LOD3.
"""
from __future__ import annotations

import re
from typing import Any

import numpy as np

from studio.workshop.autorig.mesh_ops import (
    LoadedPartMesh,
    WeldedMesh,
    aggregate_welded_skin_weights,
    project_weights_nearest_vertices,
    weld_vertices,
)

_LEG_BONE_RE = re.compile(r'(?:thigh|calf|knee|leg|foot|toe|shin|hip_twist)', re.IGNORECASE)
_EXISTING_CLOTH_RE = re.compile(r'(?:skirt|cloth|dress|cape|coat|ribbon|qun|hem|xiabanshen|bowknot|spring_base)', re.IGNORECASE)
_EXISTING_SLEEVE_RE = re.compile(r'(?:sleeve|xiuzi|cuff|ribbon|cloth|cape|coat)', re.IGNORECASE)


def _smoothstep(edge0: float, edge1: float, x: np.ndarray) -> np.ndarray:
    if abs(edge1 - edge0) < 1e-8:
        return (x >= edge1).astype(np.float32)
    t = np.clip((x - edge0) / (edge1 - edge0), 0.0, 1.0)
    return (t * t * (3.0 - 2.0 * t)).astype(np.float32)


def clamp_top4_and_normalize(
    dense_weights: np.ndarray,
    *,
    prune_threshold: float = 1e-4,
) -> tuple[np.ndarray, np.ndarray]:
    """Convert dense ``(N, B)`` weights into Unity/EFF ``(N, 4)`` indices and normalized weights."""
    n, b = dense_weights.shape
    out_w = np.zeros((n, 4), dtype=np.float32)
    out_i = np.zeros((n, 4), dtype=np.int32)
    if n == 0 or b == 0:
        return out_w, out_i

    k = min(4, b)
    clean = np.where(np.isfinite(dense_weights) & (dense_weights > prune_threshold), dense_weights, 0.0).astype(np.float32)
    if b <= 4:
        order = np.argsort(-clean, axis=1)
        rows = np.arange(n)[:, None]
        top_i = order[:, :k]
        top_w = clean[rows, top_i]
    else:
        part = np.argpartition(-clean, k - 1, axis=1)[:, :k]
        rows = np.arange(n)[:, None]
        part_w = clean[rows, part]
        sub_order = np.argsort(-part_w, axis=1)
        top_i = part[rows, sub_order]
        top_w = part_w[rows, sub_order]

    w_sum = np.sum(top_w, axis=1, keepdims=True)
    valid = w_sum[:, 0] > 1e-8
    top_w[valid] /= w_sum[valid]
    top_w[~valid] = 0.0
    top_w[~valid, 0] = 1.0
    top_i[~valid] = 0

    out_w[:, :k] = top_w
    out_i[:, :k] = top_i.astype(np.int32)
    return out_w, out_i


def combine_and_postprocess_weights(
    loaded: LoadedPartMesh,
    welded: WeldedMesh,
    selected_mask: np.ndarray,
    outer_mask: np.ndarray,
    new_bone_paths: list[str],
    cloth_weights_welded: np.ndarray,
    *,
    up_axis: int,
    waist_height: float,
    free_height: float,
    anchor_bone_path: str,
    strip_leg_weights: bool = True,
    sync_inner_lining: bool = True,
    fixed_mask: np.ndarray | None = None,
    repair_strength: float = 1.0,
    garment_type: str = 'skirt',
    custom_alpha_welded: np.ndarray | None = None,
) -> dict[str, Any]:
    """Merge new cloth bone weights with original mesh weights under full EFF constraints.

    Unselected vertices keep their exact original ``skin_weights`` and ``skin_indices`` untouched.
    """
    n_orig = len(loaded.vertices)
    n_welded = len(welded.positions)
    orig_bones = list(loaded.bone_paths)

    # Extend bone table with any newly added cloth bones (deduplicated)
    combined_bones = list(orig_bones)
    bone_to_idx = {b: i for i, b in enumerate(combined_bones)}
    new_bone_indices: list[int] = []
    for bp in new_bone_paths:
        if bp not in bone_to_idx:
            bone_to_idx[bp] = len(combined_bones)
            combined_bones.append(bp)
        new_bone_indices.append(bone_to_idx[bp])
    n_total_bones = len(combined_bones)

    # Locate anchor bone index (e.g. Pelvis) for redirecting stripped leg weights in waist transition
    anchor_idx = bone_to_idx.get(anchor_bone_path)
    if anchor_idx is None:
        anchor_leaf = anchor_bone_path.rsplit('/', 1)[-1].lower()
        anchor_idx = next(
            (i for i, b in enumerate(combined_bones) if b.rsplit('/', 1)[-1].lower() == anchor_leaf),
            None,
        )
    if anchor_idx is None:
        # Fallback to first bone with pelvis/spine in name, else 0
        anchor_idx = next(
            (i for i, b in enumerate(combined_bones) if 'pelvis' in b.lower() or 'spine' in b.lower()),
            0,
        )

    # 1. Dual-shell outer -> inner lining synchronization + small decorative trim/clasp lockstep projection
    synced_cloth = np.asarray(cloth_weights_welded, dtype=np.float32).copy()
    outer_sel = selected_mask & outer_mask
    inner_mask = selected_mask & (~outer_mask)
    inner_synced_count = 0

    # Identify primary outer cloth shell(s) vs small disconnected trim/clasp/button islands sitting on top.
    primary_outer_mask = outer_sel.copy()
    trim_islands_mask = np.zeros(n_welded, dtype=bool)
    if np.any(outer_sel) and welded.component_count > 1:
        outer_cids = welded.component_ids[outer_sel]
        uniq_cids, counts = np.unique(outer_cids, return_counts=True)
        if len(uniq_cids) > 1:
            max_cnt = int(np.max(counts))
            # Keep large fabric panels as primary shells; project tiny accessory islands (<15% of largest and <250 verts)
            # from the nearest primary shell surface so clasps/trims never separate or spike during motion.
            small_cids = {
                int(cid)
                for cid, cnt in zip(uniq_cids.tolist(), counts.tolist())
                if cnt < 250 and cnt < max_cnt * 0.15
            }
            if small_cids:
                is_small = np.isin(welded.component_ids, list(small_cids)) & outer_sel
                cand_primary = outer_sel & (~is_small)
                if np.any(cand_primary):
                    primary_outer_mask = cand_primary
                    trim_islands_mask = is_small

    if np.any(trim_islands_mask) and np.any(primary_outer_mask):
        prim_pos = welded.positions[primary_outer_mask]
        prim_w = synced_cloth[primary_outer_mask]
        tri = welded.triangles
        for cid in np.unique(welded.component_ids[trim_islands_mask]).tolist():
            isl_mask = (welded.component_ids == cid) & trim_islands_mask
            isl_idx = np.flatnonzero(isl_mask)
            if not len(isl_idx):
                continue
            isl_pts = welded.positions[isl_idx]
            diag = float(np.linalg.norm(isl_pts.max(axis=0) - isl_pts.min(axis=0)))
            if diag < 0.045:
                # Rigid small stud / button / charm: sample once at centroid so it never squashes or tears.
                centroid = np.mean(isl_pts, axis=0, keepdims=True)
                cw = project_weights_nearest_vertices(prim_pos, prim_w, centroid, k_neighbors=6)
                synced_cloth[isl_idx] = cw[0]
            else:
                # Elongated clasp / strap bridging across pleats or a slit: smooth wide projection
                # followed by manifold smoothing along the island's own edges to prevent V-spike kinks.
                proj_w = project_weights_nearest_vertices(prim_pos, prim_w, isl_pts, k_neighbors=8)
                if len(tri):
                    src_e, dst_e = tri.ravel(), np.roll(tri, 1, axis=1).ravel()
                    src_e, dst_e = np.r_[src_e, dst_e], np.r_[dst_e, src_e]
                    in_isl = isl_mask[src_e] & isl_mask[dst_e]
                    if np.any(in_isl):
                        g2l = np.full(n_welded, -1, dtype=np.int32)
                        g2l[isl_idx] = np.arange(len(isl_idx), dtype=np.int32)
                        ls, ld = g2l[src_e[in_isl]], g2l[dst_e[in_isl]]
                        deg = np.bincount(ls, minlength=len(isl_idx))
                        ok = deg > 0
                        for _ in range(16):
                            acc = np.zeros_like(proj_w)
                            np.add.at(acc, ls, proj_w[ld])
                            proj_w[ok] = 0.5 * (proj_w[ok] + acc[ok] / deg[ok, None])
                synced_cloth[isl_idx] = proj_w

    if sync_inner_lining and np.any(inner_mask) and np.any(primary_outer_mask):
        projected = project_weights_nearest_vertices(
            welded.positions[primary_outer_mask],
            synced_cloth[primary_outer_mask],
            welded.positions[inner_mask],
            k_neighbors=3,
        )
        synced_cloth[inner_mask] = projected
        inner_synced_count = int(np.sum(inner_mask))

    # 2. Compute smoothstep blend alpha(v) in [0, 1] for selected vertices
    #    - For skirts/coats: height >= waist_height -> alpha = 0; height <= free_height -> alpha = 1
    #    - For sleeves: custom_alpha_welded ramps smoothly with downward drop below the arm axis
    if custom_alpha_welded is not None and len(custom_alpha_welded) == n_welded:
        alpha = np.where(selected_mask, np.clip(custom_alpha_welded, 0.0, 1.0), 0.0).astype(np.float32)
    else:
        up_vals = welded.positions[:, up_axis]
        alpha = 1.0 - _smoothstep(free_height, waist_height, up_vals)
        alpha = np.where(selected_mask, alpha, 0.0).astype(np.float32)
    if fixed_mask is not None and len(fixed_mask) == n_welded:
        alpha = np.where(fixed_mask, 0.0, alpha)

    # 3. Build original dense weights on welded vertices and strip conflicting limb/old-cloth weights
    orig_dense = aggregate_welded_skin_weights(
        welded, loaded.skin_weights, loaded.skin_indices, len(orig_bones)
    )
    leg_cols = np.array(
        [bool(_LEG_BONE_RE.search(b.rsplit('/', 1)[-1])) for b in orig_bones],
        dtype=bool,
    )
    cloth_rx = _EXISTING_SLEEVE_RE if garment_type == 'sleeve' else _EXISTING_CLOTH_RE
    old_cloth_cols = np.array(
        [
            bool(cloth_rx.search(b.rsplit('/', 1)[-1])) and not b.rsplit('/', 1)[-1].lower().startswith('eff_autocloth')
            for b in orig_bones
        ],
        dtype=bool,
    )
    alpha *= float(np.clip(repair_strength, 0, 1))
    editable = selected_mask & (alpha > 1e-5)
    if garment_type == 'sleeve':
        # Sleeves keep native UpperArm/Forearm anchoring in the top cap (1 - alpha) and only strip
        # old conflicting sleeve/cloth physics bones inside the dangling drape.
        strip_cols = old_cloth_cols
    else:
        strip_cols = (leg_cols | old_cloth_cols) if strip_leg_weights else old_cloth_cols
    orig_clean = orig_dense.copy()
    if np.any(strip_cols) and np.any(editable):
        sel_idx = np.flatnonzero(editable)
        stripped_mass = orig_clean[sel_idx][:, strip_cols].sum(axis=1)
        orig_clean[np.ix_(sel_idx, np.flatnonzero(strip_cols))] = 0.0
        if garment_type == 'sleeve':
            # Redirect stripped sleeve-cloth mass to each vertex's own strongest remaining arm bone
            # (keeps Left sleeve anchored to Left arm and Right sleeve anchored to Right arm!)
            rem_sum = orig_clean[sel_idx].sum(axis=1)
            has_rem = rem_sum > 1e-4
            if np.any(has_rem):
                best_col = np.argmax(orig_clean[sel_idx[has_rem]], axis=1)
                orig_clean[sel_idx[has_rem], best_col] += stripped_mass[has_rem]
            if np.any(~has_rem) and anchor_idx < orig_clean.shape[1]:
                orig_clean[sel_idx[~has_rem], anchor_idx] += stripped_mass[~has_rem]
        elif anchor_idx < orig_clean.shape[1]:
            orig_clean[sel_idx, anchor_idx] += stripped_mass

    # 4. Combine into (W, n_total_bones) for selected vertices
    final_dense = np.zeros((n_welded, n_total_bones), dtype=np.float32)
    final_dense[:, : len(orig_bones)] = orig_clean * (1.0 - alpha[:, None])
    for local_bi, global_bi in enumerate(new_bone_indices):
        final_dense[:, global_bi] += synced_cloth[:, local_bi] * alpha

    # Gently diffuse combined weights across the waist/arm transition for low edge strain
    tri = welded.triangles
    if len(tri) and np.any(editable):
        src, dst = tri.ravel(), np.roll(tri, 1, axis=1).ravel()
        src, dst = np.r_[src, dst], np.r_[dst, src]
        valid = selected_mask[src] & selected_mask[dst] & (~trim_islands_mask[src]) & (~trim_islands_mask[dst])
        src, dst = src[valid], dst[valid]
        count = np.bincount(src, minlength=n_welded)
        smooth = editable & (~trim_islands_mask) & (count > 0)
        for _ in range(4):
            sums = np.zeros_like(final_dense)
            np.add.at(sums, src, final_dense[dst])
            final_dense[smooth] = 0.5 * (final_dense[smooth] + sums[smooth] / count[smooth, None])
    if strip_leg_weights and garment_type != 'sleeve':
        for col in np.flatnonzero(leg_cols | old_cloth_cols):
            final_dense[editable, anchor_idx] += final_dense[editable, col]
            final_dense[editable, col] = 0
    elif garment_type == 'sleeve' and np.any(old_cloth_cols):
        for col in np.flatnonzero(old_cloth_cols):
            final_dense[editable, col] = 0
    w_top4, i_top4 = clamp_top4_and_normalize(final_dense)
    final_dense.fill(0)
    np.add.at(final_dense, (np.arange(n_welded)[:, None], i_top4), w_top4)

    # 5. Unweld back to original split vertices — untouched vertices remain byte-exact!
    out_w = loaded.skin_weights.copy()
    out_i = loaded.skin_indices.copy()
    sel_orig = editable[welded.orig_to_welded]
    if np.any(sel_orig):
        w_idx = welded.orig_to_welded[sel_orig]
        out_w[sel_orig] = w_top4[w_idx]
        out_i[sel_orig] = i_top4[w_idx]

    # Compute compact heatmap scalar per original vertex for 3D viewer visualization:
    # 0.0 = untouched, 0.0..1.0 = cloth weight share, -1.0 = residual leg weight warning inside selection
    cloth_set = set(new_bone_indices)
    leg_set = {i for i, b in enumerate(combined_bones) if _LEG_BONE_RE.search(b.rsplit('/', 1)[-1])}
    cloth_share_orig = np.zeros(n_orig, dtype=np.float32)
    leg_share_orig = np.zeros(n_orig, dtype=np.float32)
    for k in range(4):
        idx_k = out_i[:, k]
        wt_k = out_w[:, k]
        for bi in cloth_set:
            m = idx_k == bi
            if np.any(m):
                cloth_share_orig[m] += wt_k[m]
        for bi in leg_set:
            m = idx_k == bi
            if np.any(m):
                leg_share_orig[m] += wt_k[m]

    return {
        'bonePaths': combined_bones,
        'newBoneIndices': new_bone_indices,
        'skinWeights': out_w,
        'skinIndices': out_i,
        'selectedOrigMask': sel_orig,
        'weldedFinalDense': final_dense,
        'weldedAlpha': alpha,
        'clothShareOrig': cloth_share_orig,
        'legShareOrig': leg_share_orig,
        'innerSyncedCount': inner_synced_count,
    }


def preserve_native_panel(loaded, welded, post, selected, fixed, up_axis, free_height):
    """Keep native skirt movement when a generated driver is better used on the coat.

    Near short pleat edges use inverse squared length diffusion to avoid creating
    sharp bends. Do not switch palettes on the waistband or brush-pinned seams.
    """
    dense = aggregate_welded_skin_weights(welded, loaded.skin_weights, loaded.skin_indices, len(loaded.bone_paths))
    legs = np.array([bool(_LEG_BONE_RE.search(p.split('/')[-1])) for p in loaded.bone_paths])
    cloth = np.array([bool(_EXISTING_CLOTH_RE.search(p.split('/')[-1])) for p in loaded.bone_paths])
    movable = selected & ~fixed & (welded.positions[:, up_axis] < free_height - .02)
    editable = movable & (dense[:, legs].sum(axis=1) > .001)
    if not editable.any() or not dense[editable][:, cloth].any():
        raise ValueError('No shared native cloth motion to preserve')
    tri = welded.triangles
    i, j = tri.ravel(), np.roll(tri, 1, axis=1).ravel()
    i, j = np.r_[i,j], np.r_[j,i]
    weights = 1 / np.maximum(np.linalg.norm(welded.positions[i]-welded.positions[j], axis=1), .003)**2
    degree = np.bincount(i, weights=weights, minlength=len(dense))
    active = selected & ~fixed & (degree > 0)
    smooth = dense.copy()
    for _ in range(24):
        sums = np.zeros_like(smooth)
        np.add.at(sums, i, smooth[j] * weights[:, None])
        smooth[active] = .5 * (smooth[active] + sums[active] / degree[active, None])
    w, idx = clamp_top4_and_normalize(smooth)
    mask = editable[welded.orig_to_welded]
    ids = welded.orig_to_welded[mask]
    out_w, out_i = loaded.skin_weights.copy(), loaded.skin_indices.copy()
    out_w[mask], out_i[mask] = w[ids], idx[ids]
    actual = aggregate_welded_skin_weights(welded, out_w, out_i, len(loaded.bone_paths))
    post.update(bonePaths=loaded.bone_paths, newBoneIndices=[],
                skinWeights=out_w, skinIndices=out_i, selectedOrigMask=mask,
                weldedFinalDense=actual, weldedAlpha=editable.astype(np.float32),
                clothShareOrig=(out_w * cloth[out_i]).sum(axis=1),
                legShareOrig=(out_w * legs[out_i]).sum(axis=1))


def transfer_weights_to_lod_mesh(
    lod0_positions: np.ndarray,
    lod0_selected_mask: np.ndarray,
    lod0_bone_paths: list[str],
    lod0_skin_weights: np.ndarray,
    lod0_skin_indices: np.ndarray,
    lod_mesh: LoadedPartMesh,
) -> dict[str, Any]:
    """Transfer newly authored cloth weights from LOD0 onto a lower-LOD sibling mesh."""
    lod_bones = list(lod_mesh.bone_paths)
    bone_to_idx = {b: i for i, b in enumerate(lod_bones)}
    for bp in lod0_bone_paths:
        if bp not in bone_to_idx:
            bone_to_idx[bp] = len(lod_bones)
            lod_bones.append(bp)

    n_lod0 = len(lod0_positions)
    n_bones = len(lod_bones)
    lod0_dense = np.zeros((n_lod0, n_bones), dtype=np.float32)
    map_idx = np.array([bone_to_idx[b] for b in lod0_bone_paths], dtype=np.int32)
    for k in range(4):
        idx = lod0_skin_indices[:, k]
        wt = lod0_skin_weights[:, k]
        valid = (wt > 0.0) & (idx >= 0) & (idx < len(map_idx))
        if np.any(valid):
            np.add.at(lod0_dense, (np.flatnonzero(valid), map_idx[idx[valid]]), wt[valid])

    # Determine which LOD vertices fall near selected LOD0 vertices (within 2.5cm)
    sel_pts = lod0_positions[lod0_selected_mask]
    if len(sel_pts) == 0 or len(lod_mesh.vertices) == 0:
        return {
            'partId': lod_mesh.part_id,
            'lodLevel': lod_mesh.lod_level,
            'bonePaths': lod_bones,
            'skinWeights': lod_mesh.skin_weights.copy(),
            'skinIndices': lod_mesh.skin_indices.copy(),
            'affectedVertices': 0,
            'selectedOrigMask': np.zeros(len(lod_mesh.vertices), dtype=bool),
        }

    # Distance from each LOD vertex to nearest selected LOD0 vertex
    lod_w = weld_vertices(lod_mesh.vertices, lod_mesh.triangles, lod_mesh.normals)
    n_w = len(lod_w.positions)
    sel_f32 = np.asarray(sel_pts, dtype=np.float32)
    sel_sq = np.sum(sel_f32 * sel_f32, axis=1)
    min_dist = np.full(n_w, 1e9, dtype=np.float32)
    for start in range(0, n_w, 512):
        end = min(n_w, start + 512)
        q = np.asarray(lod_w.positions[start:end], dtype=np.float32)
        q_sq = np.sum(q * q, axis=1, keepdims=True)
        d2 = np.maximum(q_sq + sel_sq[None, :] - 2.0 * (q @ sel_f32.T), 0.0)
        min_dist[start:end] = np.sqrt(np.min(d2, axis=1))

    lod_sel_w = min_dist <= 0.028
    # Never bleed transferred motion across the selection/pinned waist.
    if not np.all(lod0_selected_mask):
        nearest = project_weights_nearest_vertices(
            lod0_positions, lod0_selected_mask.astype(np.float32)[:, None], lod_w.positions, k_neighbors=1,
        )
        lod_sel_w &= nearest[:, 0] > 0.5
    sel_orig = lod_sel_w[lod_w.orig_to_welded]
    out_w = lod_mesh.skin_weights.copy()
    out_i = lod_mesh.skin_indices.copy()
    affected = 0
    if np.any(lod_sel_w):
        proj = project_weights_nearest_vertices(
            lod0_positions[lod0_selected_mask],
            lod0_dense[lod0_selected_mask],
            lod_w.positions[lod_sel_w],
            k_neighbors=3,
        )
        tw, ti = clamp_top4_and_normalize(proj)
        w_full_w = np.zeros((n_w, 4), dtype=np.float32)
        w_full_i = np.zeros((n_w, 4), dtype=np.int32)
        w_full_w[lod_sel_w] = tw
        w_full_i[lod_sel_w] = ti
        sel_orig = lod_sel_w[lod_w.orig_to_welded]
        out_w[sel_orig] = w_full_w[lod_w.orig_to_welded[sel_orig]]
        out_i[sel_orig] = w_full_i[lod_w.orig_to_welded[sel_orig]]
        affected = int(np.sum(sel_orig))

    return {
        'partId': lod_mesh.part_id,
        'lodLevel': lod_mesh.lod_level,
        'bonePaths': lod_bones,
        'skinWeights': out_w,
        'skinIndices': out_i,
        'affectedVertices': affected,
        'selectedOrigMask': sel_orig,
    }
