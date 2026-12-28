"""Deterministic split-mesh matching and bone-palette correlation solver.

Handles game-version drift where a single EFMI component authored against an
older game build was later split by the game into two (or more) separate
official Unity meshes (for example, Rossi's legacy 21,849-index Component 2
splitting into ``S_actor_wulfa_hair_02_lod0`` [18,471] +
``S_actor_wulfa_cloth_07_lod0`` [3,378]).

Three deterministic steps:
1. ``find_split_mesh_match`` -- finds a unique pair of unclaimed LOD0 official
   meshes whose index counts sum to ``comp.match_index_count`` and whose bone
   palette union covers the component's skeleton slots.
2. ``solve_split_bone_palette`` -- correlates the mod component's decoded VB0
   positions and VB2 blend weights against the split official meshes' skin
   weights via nearest-vertex correlation, recovering the exact 1-to-1 slot ->
   ``(bone_path, donor_mesh, donor_local_index)`` bijection instead of guessing
   a concatenation order.
3. ``assign_draws_to_split_targets`` -- assigns each individual draw in the
   merged component to the split official mesh closest to that draw's vertices
   so each part inherits the proper renderer/material passes and replaces its
   corresponding official target cleanly without vanilla overlap.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping


def _unique_bone_paths(meshes: list[dict[str, Any]]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for m in meshes:
        for bp in (m.get('bone_paths') or m.get('bone_index_paths') or ()):
            if bp not in seen:
                seen.add(bp)
                out.append(bp)
    return out


def _component_max_blend_slot(mod_root: Path, parsed: Any, comp: Any) -> int | None:
    """Return ``max_blend_index + 1`` from the component's first draw VB2, or None."""
    from studio.pipeline.efmi import buffers

    for draw in getattr(comp, 'draws', ()) or ():
        vb2_name = (draw.resources or {}).get('vb2')
        if not vb2_name:
            continue
        vb2_res = (getattr(parsed, 'resources', {}) or {}).get(vb2_name)
        if vb2_res is None or not vb2_res.normalized_filename or not vb2_res.stride:
            continue
        vb2_path = Path(mod_root) / vb2_res.normalized_filename
        if not vb2_path.is_file():
            continue
        try:
            weights, indices = buffers.decode_blend(vb2_path, vb2_res.stride, vb2_res.layout)[:2]
        except Exception:
            continue
        max_slot = -1
        for ws, bs in zip(weights, indices):
            for w, b in zip(ws, bs):
                if float(w) > 0.001 and int(b) > max_slot:
                    max_slot = int(b)
        if max_slot >= 0:
            return max_slot + 1
    return None


def find_split_mesh_match(
    comp: Any,
    unclaimed_lod0: list[dict[str, Any]],
    *,
    mod_root: Path | None = None,
    parsed: Any = None,
    expected_bone_count: int | None = None,
) -> list[dict[str, Any]] | None:
    """Find a unique pair of unclaimed LOD0 meshes whose index counts sum to ``comp``.

    Returns ``[primary_mesh, secondary_mesh]`` ordered by descending
    ``index_count``, or ``None`` if no unambiguous split match exists.
    """
    want_ic = getattr(comp, 'match_index_count', None)
    if not isinstance(want_ic, int) or want_ic <= 0:
        return None
    if len(unclaimed_lod0) < 2:
        return None

    # Exact 2-sum over unclaimed LOD0 meshes.
    candidates: list[tuple[dict[str, Any], dict[str, Any]]] = []
    n = len(unclaimed_lod0)
    for i in range(n):
        ic_i = int(unclaimed_lod0[i].get('index_count') or 0)
        if ic_i <= 0 or ic_i >= want_ic:
            continue
        for j in range(i + 1, n):
            ic_j = int(unclaimed_lod0[j].get('index_count') or 0)
            if ic_i + ic_j == want_ic:
                pair = (
                    (unclaimed_lod0[i], unclaimed_lod0[j])
                    if ic_i >= ic_j
                    else (unclaimed_lod0[j], unclaimed_lod0[i])
                )
                candidates.append(pair)

    if not candidates:
        return None

    # Verify bone palette union against expected_bone_count / decoded VB2 max slot.
    min_slots = expected_bone_count
    if min_slots is None and mod_root is not None and parsed is not None:
        min_slots = _component_max_blend_slot(mod_root, parsed, comp)

    if min_slots is not None and min_slots > 0:
        exact_bone_pairs = [
            pair for pair in candidates
            if len(_unique_bone_paths(list(pair))) == min_slots
        ]
        if len(exact_bone_pairs) == 1:
            return list(exact_bone_pairs[0])
        if exact_bone_pairs:
            candidates = exact_bone_pairs
        else:
            covering = [
                pair for pair in candidates
                if len(_unique_bone_paths(list(pair))) >= min_slots
            ]
            if covering:
                candidates = covering

    if len(candidates) != 1:
        return None
    return list(candidates[0])


def _load_mod_component_vb(
    mod_root: Path,
    parsed: Any,
    comp: Any,
) -> tuple[Any, Any, Any, Any] | None:
    """Decode ``(ib, positions, weights, indices)`` for ``comp``'s primary draw buffers."""
    import numpy as np
    from studio.pipeline.efmi import buffers

    for draw in getattr(comp, 'draws', ()) or ():
        ib_name = (draw.resources or {}).get('ib')
        vb0_name = (draw.resources or {}).get('vb0')
        vb2_name = (draw.resources or {}).get('vb2')
        if not (ib_name and vb0_name and vb2_name):
            continue
        res_map = getattr(parsed, 'resources', {}) or {}
        ib_res = res_map.get(ib_name)
        vb0_res = res_map.get(vb0_name)
        vb2_res = res_map.get(vb2_name)
        if not (ib_res and vb0_res and vb2_res):
            continue
        if not (ib_res.normalized_filename and vb0_res.normalized_filename and vb2_res.normalized_filename):
            continue
        ib_p = Path(mod_root) / ib_res.normalized_filename
        vb0_p = Path(mod_root) / vb0_res.normalized_filename
        vb2_p = Path(mod_root) / vb2_res.normalized_filename
        if not (ib_p.is_file() and vb0_p.is_file() and vb2_p.is_file()):
            continue
        try:
            ib = buffers.decode_indices(ib_p, ib_res)
            pos = np.asarray(buffers.decode_positions(vb0_p, vb0_res.stride, vb0_res.layout)[0], dtype=np.float64)
            w, bi = buffers.decode_blend(vb2_p, vb2_res.stride, vb2_res.layout)[:2]
            weights = np.asarray(w, dtype=np.float64)
            indices = np.asarray(bi, dtype=np.int64)
            if len(pos) > 0 and len(pos) == len(weights):
                return ib, pos, weights, indices
        except Exception:
            continue
    return None


def _read_official_skin_cloud(
    pkg_dir: Path,
    mesh_files: list[str],
    bone_idx: dict[str, int],
    *,
    eiem_format: Any = None,
) -> tuple[Any, Any, Any, dict[str, tuple[str, int]], dict[int, Any]]:
    """Read official vertices, skin weights, donor provenance, and bone rest positions."""
    import numpy as np

    if eiem_format is None:
        from studio.pipeline.blender.bone_slots import _load_eiem_format
        eiem_format = _load_eiem_format()

    meshes_dir = Path(pkg_dir) / 'meshes'
    pos_parts: list[Any] = []
    w_rows: list[Any] = []
    b_rows: list[Any] = []
    donor_by_path: dict[str, tuple[str, int]] = {}
    bone_rest_pos: dict[int, Any] = {}

    for fname in mesh_files:
        mpath = meshes_dir / fname
        if not mpath.is_file():
            continue
        try:
            m = eiem_format.read_mesh(mpath)
        except Exception:
            continue
        v = np.asarray(m.get('vertices') or (), dtype=np.float64)
        if v.size == 0:
            continue
        v = v.reshape(-1, 3)
        paths = list(m.get('bone_paths') or m.get('bone_index_paths') or ())
        stem = Path(fname).stem
        l2g: list[int] = []
        for local_i, p in enumerate(paths):
            gi = bone_idx.get(p, -1)
            l2g.append(gi)
            if gi >= 0 and p not in donor_by_path:
                donor_by_path[p] = (stem, local_i)

        bps = m.get('bindposes') or ()
        for bp, gi in zip(bps, l2g):
            if gi >= 0 and gi not in bone_rest_pos:
                try:
                    mat = np.asarray(bp, dtype=np.float64).reshape(4, 4)
                    bone_rest_pos[gi] = np.linalg.inv(mat.T)[:3, 3]
                except Exception:
                    pass

        skin = m.get('skin') or ()
        if len(skin) != len(v):
            continue
        pos_parts.append(v)
        for ws, bs in skin:
            w_rows.append(ws)
            b_rows.append([l2g[b] if 0 <= b < len(l2g) else -1 for b in bs])

    if not pos_parts:
        empty = np.zeros((0, 3), dtype=np.float64)
        return empty, np.zeros((0, 4)), np.zeros((0, 4), dtype=np.int64), donor_by_path, bone_rest_pos
    return (
        np.vstack(pos_parts),
        np.asarray(w_rows, dtype=np.float64),
        np.asarray(b_rows, dtype=np.int64),
        donor_by_path,
        bone_rest_pos,
    )


def solve_split_bone_palette(
    mod_root: Path | None,
    parsed: Any,
    comp: Any,
    target_meshes: list[dict[str, Any]],
    *,
    pkg_dir: Path | None = None,
    all_meshes: list[dict[str, Any]] | None = None,
    expected_slot_count: int | None = None,
) -> list[dict[str, Any]]:
    """Resolve ordered per-slot bone entries ``[{local_index, path, leaf, donor_mesh, donor_local_index}]``.

    Uses nearest-vertex skin-weight correlation against ``target_meshes`` (plus
    any ``body_*_lod0`` official mesh as an additional spatial weight reference
    filtered strictly to the candidate bone union) so co-located twist bones and
    arbitrary post-split Unity bone orderings are recovered accurately.
    """
    bone_list = _unique_bone_paths(target_meshes)
    if not bone_list:
        return []

    # Record primary donor provenance for each candidate bone path.
    donor_map: dict[str, tuple[str, int]] = {}
    for m in target_meshes:
        m_stem = Path(str(m.get('file') or m.get('name') or '')).stem
        for li, bp in enumerate(m.get('bone_paths') or m.get('bone_index_paths') or ()):
            donor_map.setdefault(bp, (m_stem, li))

    def _default_ordered() -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for idx, bp in enumerate(bone_list):
            d_mesh, d_local = donor_map.get(bp, ('', idx))
            out.append({
                'local_index': idx,
                'path': bp,
                'leaf': bp.rsplit('/', 1)[-1] or 'root',
                'donor_mesh': d_mesh,
                'donor_local_index': d_local,
            })
        return out

    if mod_root is None or parsed is None or comp is None or pkg_dir is None:
        return _default_ordered()

    try:
        import numpy as np
    except ImportError:
        return _default_ordered()

    decoded = _load_mod_component_vb(Path(mod_root), parsed, comp)
    if decoded is None:
        return _default_ordered()
    _ib, mod_pos, mod_w, mod_i = decoded

    bone_idx = {bp: i for i, bp in enumerate(bone_list)}
    ref_files = [str(m['file']) for m in target_meshes if m.get('file')]
    # Include official body LOD0 mesh (if present) to boost weight density on
    # modified limbs/torso while keeping the candidate bone set strictly equal
    # to union(target_meshes).
    if all_meshes:
        for m in all_meshes:
            fname = str(m.get('file') or '')
            if (
                int(m.get('lod', 0)) == 0
                and 'body' in fname.lower()
                and fname not in ref_files
            ):
                ref_files.append(fname)
                break

    off_pos, off_w, off_b, _donors_seen, bone_rest_pos = _read_official_skin_cloud(
        Path(pkg_dir), ref_files, bone_idx
    )
    if len(off_pos) == 0:
        return _default_ordered()

    # Nearest official vertex per mod vertex (chunked numpy, no scipy required).
    n_mod = len(mod_pos)
    nn_idx = np.empty(n_mod, dtype=np.int64)
    nn_dist = np.empty(n_mod, dtype=np.float64)
    for start in range(0, n_mod, 512):
        chunk = mod_pos[start:start + 512]
        d2 = ((chunk[:, None, :] - off_pos[None, :, :]) ** 2).sum(axis=2)
        best = d2.argmin(axis=1)
        nn_idx[start:start + 512] = best
        nn_dist[start:start + 512] = np.sqrt(d2[np.arange(len(chunk)), best])

    # Determine slot count from active blend indices & candidate bones.
    active_mask = mod_w > 0.001
    max_slot = int(mod_i[active_mask].max()) if active_mask.any() else -1
    n_bones = len(bone_list)
    n_slots = max(max_slot + 1, expected_slot_count or 0, n_bones)
    n_slots = min(n_slots, n_bones)

    # Accumulate slot -> official bone weight correlation & per-slot 3D centroids.
    corr = np.zeros((n_slots, n_bones), dtype=np.float64)
    slot_centroid_sum = np.zeros((n_slots, 3), dtype=np.float64)
    slot_weight_sum = np.zeros(n_slots, dtype=np.float64)

    for vi in range(n_mod):
        p = mod_pos[vi]
        within = nn_dist[vi] <= 0.10
        oi = int(nn_idx[vi])
        for ms_raw, mw_raw in zip(mod_i[vi], mod_w[vi]):
            ms = int(ms_raw)
            mw = float(mw_raw)
            if mw <= 0.001 or ms < 0 or ms >= n_slots:
                continue
            slot_centroid_sum[ms] += p * mw
            slot_weight_sum[ms] += mw
            if not within:
                continue
            for ob_raw, ow_raw in zip(off_b[oi], off_w[oi]):
                ob = int(ob_raw)
                ow = float(ow_raw)
                if ob >= 0 and ow > 0.001:
                    corr[ms, ob] += mw * ow

    row_s = np.maximum(corr.sum(axis=1, keepdims=True), 1e-9)
    col_s = np.maximum(corr.sum(axis=0, keepdims=True), 1e-9)
    norm_corr = corr / np.sqrt(row_s * col_s)

    # Greedy normalized-correlation 1-to-1 matching for all correlated slots.
    assigned: dict[int, int] = {}
    used_bones: set[int] = set()
    pairs = [
        (float(norm_corr[s, b]), float(corr[s, b]), s, b)
        for s in range(n_slots)
        for b in range(n_bones)
        if corr[s, b] > 0.0
    ]
    pairs.sort(reverse=True)
    for _norm_val, _raw_val, s, b in pairs:
        if s in assigned or b in used_bones:
            continue
        assigned[s] = b
        used_bones.add(b)

    # Spatial rest-position fallback for any remaining slot with zero NN correlation.
    remaining_slots = [s for s in range(n_slots) if s not in assigned]
    remaining_bones = [b for b in range(n_bones) if b not in used_bones]
    if remaining_slots and remaining_bones:
        dist_pairs: list[tuple[float, int, int]] = []
        for s in remaining_slots:
            if slot_weight_sum[s] > 0:
                sc = slot_centroid_sum[s] / slot_weight_sum[s]
                for b in remaining_bones:
                    bp_pos = bone_rest_pos.get(b)
                    dist = float(np.linalg.norm(sc - bp_pos)) if bp_pos is not None else 1e6
                    dist_pairs.append((dist, s, b))
        dist_pairs.sort()
        for _d, s, b in dist_pairs:
            if s in assigned or b in used_bones:
                continue
            assigned[s] = b
            used_bones.add(b)

    # Assign any completely unused slots deterministically to remaining bones.
    leftover_bones = [b for b in range(n_bones) if b not in used_bones]
    for s in range(n_slots):
        if s not in assigned and leftover_bones:
            assigned[s] = leftover_bones.pop(0)

    resolved: list[dict[str, Any]] = []
    for s in range(n_slots):
        b = assigned.get(s)
        if b is None:
            continue
        bp = bone_list[b]
        d_mesh, d_local = donor_map.get(bp, ('', s))
        resolved.append({
            'local_index': s,
            'path': bp,
            'leaf': bp.rsplit('/', 1)[-1] or 'root',
            'donor_mesh': d_mesh,
            'donor_local_index': d_local,
        })
    return resolved


def assign_draws_to_split_targets(
    mod_root: Path | None,
    parsed: Any,
    comp: Any,
    target_meshes: list[dict[str, Any]],
    *,
    pkg_dir: Path | None = None,
) -> dict[str, str]:
    """Assign each draw index in ``comp`` to its nearest split official mesh stem.

    Returns ``{str(draw_index): official_mesh_stem}`` only when draws cleanly
    span multiple official meshes; returns ``{}`` otherwise.
    """
    if (
        mod_root is None
        or parsed is None
        or comp is None
        or pkg_dir is None
        or len(target_meshes) < 2
    ):
        return {}
    draws = getattr(comp, 'draws', ()) or ()
    if len(draws) < 2:
        return {}

    try:
        import numpy as np
        from studio.pipeline.blender.bone_slots import _load_eiem_format
    except ImportError:
        return {}

    decoded = _load_mod_component_vb(Path(mod_root), parsed, comp)
    if decoded is None:
        return {}
    ib, mod_pos, _w, _bi = decoded

    ef = _load_eiem_format()
    meshes_dir = Path(pkg_dir) / 'meshes'
    target_verts: list[tuple[str, Any]] = []
    for m in target_meshes:
        fname = str(m.get('file') or '')
        mpath = meshes_dir / fname
        if not mpath.is_file():
            continue
        try:
            data = ef.read_mesh(mpath)
            verts = np.asarray(data.get('vertices') or (), dtype=np.float64).reshape(-1, 3)
            if len(verts) > 0:
                target_verts.append((Path(fname).stem, verts))
        except Exception:
            continue

    if len(target_verts) < 2:
        return {}

    assignments: dict[str, str] = {}
    for idx, draw in enumerate(draws):
        first = int(getattr(draw, 'first', 0) or 0)
        count = int(getattr(draw, 'count', 0) or 0)
        if count <= 0 or first < 0 or first + count > len(ib):
            continue
        vset = np.unique(np.asarray(ib[first:first + count], dtype=np.int64))
        vset = vset[(vset >= 0) & (vset < len(mod_pos))]
        if len(vset) == 0:
            continue
        # Subsample up to 400 vertices per draw for fast median proximity check.
        step = max(1, len(vset) // 400)
        pts = mod_pos[vset[::step]]
        best_stem = ''
        best_med = float('inf')
        for stem, tv in target_verts:
            d2 = ((pts[:, None, :] - tv[None, :, :]) ** 2).sum(axis=2)
            med = float(np.median(np.sqrt(d2.min(axis=1))))
            if med < best_med:
                best_med = med
                best_stem = stem
        if best_stem:
            assignments[str(idx)] = best_stem

    return assignments
