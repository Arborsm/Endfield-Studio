"""Procedural symmetric cloth bone-chain generator for EFFSKEL v2 & EFFPHYS v5."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from studio.workshop.autorig.mesh_ops import horizontal_axes

CONNECTION_MODE_INT = {
    'chain': 0,
    'auto_surface': 1,
    'closed_surface': 2,
    'open_surface': 3,
}


@dataclass
class GeneratedBone:
    """One generated cloth bone in mesh rest coordinate space."""

    name: str
    path: str
    parent_path: str
    chain_index: int
    segment_index: int
    role: str              # 'FIXED' or 'MOVE'
    head: np.ndarray       # (3,) float64
    tail: np.ndarray       # (3,) float64

    def to_dict(self) -> dict[str, Any]:
        return {
            'name': self.name,
            'path': self.path,
            'parentPath': self.parent_path,
            'chainIndex': self.chain_index,
            'segmentIndex': self.segment_index,
            'role': self.role,
            'head': [round(float(x), 5) for x in self.head],
            'tail': [round(float(x), 5) for x in self.tail],
        }


@dataclass
class GeneratedRig:
    """Full generated bone hierarchy ready for weighting, preview, and EFFPHYS v5 authoring."""

    group_name: str
    parent_bone_path: str
    connection_mode: str         # 'chain' | 'auto_surface' | 'closed_surface' | 'open_surface'
    connection_mode_int: int     # 0 | 1 | 2 | 3
    chain_count: int
    segments_per_chain: int
    bones: list[GeneratedBone]
    up_axis: int
    waist_height: float
    free_height: float

    def to_dict(self) -> dict[str, Any]:
        return {
            'groupName': self.group_name,
            'parentBonePath': self.parent_bone_path,
            'connectionMode': self.connection_mode,
            'connectionModeInt': self.connection_mode_int,
            'chainCount': self.chain_count,
            'segmentsPerChain': self.segments_per_chain,
            'upAxis': self.up_axis,
            'waistHeight': round(float(self.waist_height), 5),
            'freeHeight': round(float(self.free_height), 5),
            'bones': [b.to_dict() for b in self.bones],
        }


def _find_angular_arc(
    angles: np.ndarray,
    sectors: int = 36,
) -> tuple[bool, float, float]:
    """Return (is_closed, start_rad, sweep_rad) covering occupied angles."""
    if len(angles) == 0:
        return True, -np.pi, 2.0 * np.pi
    bins = np.floor(((angles + np.pi) / (2.0 * np.pi)) * sectors).astype(np.int32) % sectors
    occupied = np.zeros(sectors, dtype=bool)
    occupied[bins] = True
    if np.all(occupied):
        return True, -np.pi, 2.0 * np.pi

    doubled = np.concatenate([occupied, occupied])
    best_len = 0
    best_end = 0
    cur = 0
    for i, flag in enumerate(doubled):
        if not flag:
            cur += 1
            if cur > best_len:
                best_len = cur
                best_end = i
        else:
            cur = 0
    best_len = min(best_len, sectors)
    gap_deg = best_len * (360.0 / sectors)
    if gap_deg <= 30.0:
        return True, -np.pi, 2.0 * np.pi
    # Start right after the biggest empty gap
    start_bin = (best_end + 1) % sectors
    occupied_bins = sectors - best_len
    start_rad = -np.pi + (start_bin + 0.25) * (2.0 * np.pi / sectors)
    sweep_rad = max(occupied_bins - 0.5, 1.0) * (2.0 * np.pi / sectors)
    return False, float(start_rad), float(sweep_rad)


def _sample_chain_points(
    surface_pts: np.ndarray,
    axis_center: np.ndarray,
    theta: float,
    levels: np.ndarray,
    up_axis: int,
    h0: int,
    h1: int,
    angular_half_width: float,
) -> np.ndarray:
    """Sample surface-hugging joint positions along one angular ray across height levels."""
    dx = surface_pts[:, h0] - axis_center[h0]
    dy = surface_pts[:, h1] - axis_center[h1]
    pt_theta = np.arctan2(dy, dx)
    pt_r = np.hypot(dx, dy)
    pt_up = surface_pts[:, up_axis]

    # Wrapped angular difference in [-pi, pi]
    ang_diff = np.abs(np.arctan2(np.sin(pt_theta - theta), np.cos(pt_theta - theta)))
    in_wedge = ang_diff <= angular_half_width
    if int(np.sum(in_wedge)) < 4:
        # Fallback: nearest 16 vertices in angle
        nearest = np.argsort(ang_diff)[: max(4, min(24, len(surface_pts)))]
        in_wedge = np.zeros(len(surface_pts), dtype=bool)
        in_wedge[nearest] = True

    w_pts = surface_pts[in_wedge]
    w_up = pt_up[in_wedge]
    w_r = pt_r[in_wedge]
    w_ang = ang_diff[in_wedge]

    level_span = abs(float(levels[0] - levels[-1]))
    h_sigma = max(level_span / max(len(levels) - 1, 1) * 0.65, 0.025)
    a_sigma = max(angular_half_width * 0.55, 0.12)

    out = np.zeros((len(levels), 3), dtype=np.float64)
    fallback_r = float(np.median(w_r)) if len(w_r) else 0.12

    for i, target_h in enumerate(levels):
        dh = (w_up - target_h) / h_sigma
        da = w_ang / a_sigma
        weights = np.exp(-0.5 * (dh * dh + da * da))
        w_sum = float(np.sum(weights))
        if w_sum > 1e-8:
            # Interpolate radial distance smoothly while keeping clean angular ray alignment
            r_est = float(np.sum(weights * w_r) / w_sum)
            p_est = np.sum(weights[:, None] * w_pts, axis=0) / w_sum
            # Blend 70% radial ray + 30% surface centroid to keep chains evenly spaced & surface-hugging
            ray_pt = axis_center.copy()
            ray_pt[h0] = axis_center[h0] + r_est * np.cos(theta)
            ray_pt[h1] = axis_center[h1] + r_est * np.sin(theta)
            ray_pt[up_axis] = target_h
            pt = 0.70 * ray_pt + 0.30 * p_est
            pt[up_axis] = target_h
            out[i] = pt
        else:
            pt = axis_center.copy()
            pt[h0] = axis_center[h0] + fallback_r * np.cos(theta)
            pt[h1] = axis_center[h1] + fallback_r * np.sin(theta)
            pt[up_axis] = target_h
            out[i] = pt

    # Gentle vertical 1D smoothing on horizontal coordinates to avoid kinks
    if len(out) >= 3:
        smoothed = out.copy()
        for i in range(1, len(out) - 1):
            smoothed[i, h0] = 0.2 * out[i - 1, h0] + 0.6 * out[i, h0] + 0.2 * out[i + 1, h0]
            smoothed[i, h1] = 0.2 * out[i - 1, h1] + 0.6 * out[i, h1] + 0.2 * out[i + 1, h1]
        out = smoothed
    return out


def generate_cloth_chains(
    positions: np.ndarray,
    selected_mask: np.ndarray,
    outer_mask: np.ndarray,
    axis_center: np.ndarray,
    parent_bone_path: str,
    *,
    up_axis: int = 2,
    garment_type: str = 'skirt',
    chain_count: int = 8,
    segments: int = 3,
    connection_mode: str = 'auto',
    waist_height: float | None = None,
    free_height: float | None = None,
    group_prefix: str = 'EFF_AutoCloth',
) -> GeneratedRig:
    """Generate procedural surface-hugging cloth bone chains for EFFSKEL v2 & EFFPHYS v5."""
    h0, h1 = horizontal_axes(up_axis)
    sample_mask = selected_mask & outer_mask
    if int(np.sum(sample_mask)) < 8:
        sample_mask = selected_mask
    surface_pts = np.asarray(positions[sample_mask], dtype=np.float64)
    if len(surface_pts) == 0:
        raise ValueError('Selected cloth region has no vertices')

    chain_count = max(1, min(int(chain_count), 24))
    segments = max(2, min(int(segments), 8))

    up_vals = surface_pts[:, up_axis]
    hi_up = float(np.percentile(up_vals, 97))
    lo_up = float(np.percentile(up_vals, 3))
    if hi_up - lo_up < 0.03:
        hi_up = float(np.max(up_vals))
        lo_up = float(np.min(up_vals))

    eff_waist = float(waist_height) if waist_height is not None else hi_up
    # When a single-piece dress/coat mesh has a very dense upper bodice, the global 3rd percentile
    # can stop mid-thigh instead of reaching the actual lower hem. Recompute lo_up from vertices
    # strictly below eff_waist so chains reach the true skirt hem.
    below_waist_up = up_vals[up_vals <= eff_waist]
    if len(below_waist_up) >= 24:
        lo_pct = 1.5 if garment_type == 'long_skirt' else 2.5
        lo_up = min(lo_up, float(np.percentile(below_waist_up, lo_pct)))

    eff_waist = min(max(eff_waist, lo_up + 0.03), hi_up + 0.05)
    eff_free = float(free_height) if free_height is not None else (eff_waist - 0.22 * max(eff_waist - lo_up, 0.05))
    eff_free = min(eff_free, eff_waist - 0.01)

    dx = surface_pts[:, h0] - axis_center[h0]
    dy = surface_pts[:, h1] - axis_center[h1]
    angles = np.arctan2(dy, dx)
    is_closed, start_rad, sweep_rad = _find_angular_arc(angles)

    mode_norm = str(connection_mode or 'auto').strip().lower()
    if mode_norm == 'auto':
        if garment_type == 'ribbon' or chain_count == 1:
            resolved_mode = 'chain'
        elif is_closed:
            resolved_mode = 'closed_surface'
        elif sweep_rad >= np.deg2rad(65.0):
            resolved_mode = 'open_surface'
        else:
            resolved_mode = 'chain'
    elif mode_norm in CONNECTION_MODE_INT:
        resolved_mode = mode_norm
    else:
        resolved_mode = 'closed_surface' if is_closed else 'open_surface'

    # Ensure even chain count for closed skirts so left/right mirror stays symmetric
    if resolved_mode == 'closed_surface':
        if chain_count < 4:
            chain_count = 4
        if chain_count % 2 == 1:
            chain_count += 1
        # Place chains symmetrically starting at front/back offset by half step
        step = 2.0 * np.pi / chain_count
        thetas = np.array([-np.pi + (i + 0.5) * step for i in range(chain_count)], dtype=np.float64)
        half_w = step * 0.72
    elif chain_count == 1:
        mean_ang = float(np.arctan2(np.mean(np.sin(angles)), np.mean(np.cos(angles))))
        thetas = np.array([mean_ang], dtype=np.float64)
        half_w = np.pi * 0.45
    else:
        thetas = np.linspace(start_rad, start_rad + sweep_rad, chain_count, dtype=np.float64)
        step = sweep_rad / max(chain_count - 1, 1)
        half_w = max(step * 0.72, np.deg2rad(16.0))

    # Height levels: S00 (FIXED root at waist) down to S{segments} (hem tip)
    levels = np.linspace(eff_waist, lo_up, segments + 1, dtype=np.float64)
    # Compute chains first as (chain_count, segments + 1, 3)
    chain_pts = np.zeros((chain_count, segments + 1, 3), dtype=np.float64)
    for ci, theta in enumerate(thetas):
        chain_pts[ci] = _sample_chain_points(
            surface_pts, axis_center, float(theta), levels, up_axis, h0, h1, half_w
        )

    # Gentle circular/neighbor smoothing across adjacent chains to keep surface mesh clean
    if chain_count >= 3:
        smoothed = chain_pts.copy()
        for ci in range(chain_count):
            if resolved_mode == 'closed_surface':
                prev_i = (ci - 1) % chain_count
                next_i = (ci + 1) % chain_count
                smoothed[ci] = 0.2 * chain_pts[prev_i] + 0.6 * chain_pts[ci] + 0.2 * chain_pts[next_i]
            elif 0 < ci < chain_count - 1:
                smoothed[ci] = 0.2 * chain_pts[ci - 1] + 0.6 * chain_pts[ci] + 0.2 * chain_pts[ci + 1]
        # Preserve vertical level exactly
        smoothed[:, :, up_axis] = levels[None, :]
        chain_pts = smoothed

    # Construct bone hierarchy (each bone i spans head=pt[i], tail=pt[i+1], last bone extends downward)
    prefix_tag = 'Skirt' if garment_type in ('skirt', 'long_skirt') else garment_type.capitalize()
    clean_prefix = f'{group_prefix}_{prefix_tag}'
    bones: list[GeneratedBone] = []
    parent_clean = parent_bone_path.strip('/')

    for ci in range(chain_count):
        cur_parent = parent_clean
        pts = chain_pts[ci]
        for si in range(segments):
            head = pts[si].copy()
            tail = pts[si + 1].copy()
            seg_vec = tail - head
            if float(np.linalg.norm(seg_vec)) < 1e-4:
                tail = head.copy()
                tail[up_axis] -= 0.03
            bname = f'{clean_prefix}_C{ci:02d}_S{si:02d}'
            bpath = f'{cur_parent}/{bname}' if cur_parent else bname
            role = 'FIXED' if si == 0 else 'MOVE'
            bones.append(
                GeneratedBone(
                    name=bname,
                    path=bpath,
                    parent_path=cur_parent,
                    chain_index=ci,
                    segment_index=si,
                    role=role,
                    head=head,
                    tail=tail,
                )
            )
            cur_parent = bpath

    return GeneratedRig(
        group_name=f'{clean_prefix}_Group',
        parent_bone_path=parent_clean,
        connection_mode=resolved_mode,
        connection_mode_int=CONNECTION_MODE_INT[resolved_mode],
        chain_count=chain_count,
        segments_per_chain=segments,
        bones=bones,
        up_axis=up_axis,
        waist_height=eff_waist,
        free_height=eff_free,
    )


def _project_onto_arm_polyline(
    pts: np.ndarray,
    p0: np.ndarray,
    p1: np.ndarray,
    p2: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Project 3D points onto 2-segment arm polyline (p0->p1->p2).

    Returns ``(u, closest_pts)`` where ``u in [0, 1]`` is normalized arc-length from shoulder to wrist.
    """
    v01 = p1 - p0
    l01 = max(float(np.linalg.norm(v01)), 1e-6)
    v12 = p2 - p1
    l12 = max(float(np.linalg.norm(v12)), 1e-6)
    total = l01 + l12

    t0 = np.clip(((pts - p0[None, :]) @ v01) / (l01 * l01), 0.0, 1.0)
    c0 = p0[None, :] + t0[:, None] * v01[None, :]
    d0 = np.sum((pts - c0) ** 2, axis=1)

    t1 = np.clip(((pts - p1[None, :]) @ v12) / (l12 * l12), 0.0, 1.0)
    c1 = p1[None, :] + t1[:, None] * v12[None, :]
    d1 = np.sum((pts - c1) ** 2, axis=1)

    use_second = d1 < d0
    closest = np.where(use_second[:, None], c1, c0)
    arc = np.where(use_second, l01 + t1 * l12, t0 * l01)
    return arc / total, closest


def generate_sleeve_chains(
    positions: np.ndarray,
    selected_mask: np.ndarray,
    outer_mask: np.ndarray,
    bone_positions: dict[str, np.ndarray],
    landmarks: dict[str, Any],
    *,
    up_axis: int = 2,
    chain_count: int = 8,
    segments: int = 3,
    connection_mode: str = 'auto',
    group_prefix: str = 'EFF_AutoCloth',
) -> tuple[GeneratedRig, np.ndarray, tuple[str, ...]]:
    """Generate downward-hanging wide-sleeve cloth chains attached to Left/Right UpperArm & Forearm.

    Returns ``(rig, drop_alpha_welded, active_sides)`` where ``drop_alpha_welded`` is a smooth
    per-vertex blend mask in ``[0, 1]`` measured along the downward drop below the arm axis.
    """
    h0, h1 = horizontal_axes(up_axis)
    n_verts = len(positions)
    sample_mask = selected_mask & outer_mask
    if int(np.sum(sample_mask)) < 8:
        sample_mask = selected_mask
    sel_pts = np.asarray(positions[selected_mask], dtype=np.float64)
    if len(sel_pts) == 0:
        raise ValueError('Selected sleeve region has no vertices')

    spine2_p = bone_positions.get(landmarks.get('spine2') or '')
    pelvis_p = bone_positions.get(landmarks.get('pelvis') or '')
    center_h0 = float(spine2_p[h0]) if spine2_p is not None else (float(pelvis_p[h0]) if pelvis_p is not None else 0.0)

    up_vec = np.zeros(3, dtype=np.float64)
    up_vec[up_axis] = 1.0

    # Determine which side (+h0 or -h0) corresponds to L vs R from actual arm bone coordinates
    arm_specs: dict[str, tuple[str, str, np.ndarray, np.ndarray, np.ndarray]] = {}
    for side in ('L', 'R'):
        ua_name = landmarks.get(f'upperArm{side}') or ''
        fa_name = landmarks.get(f'forearm{side}') or ''
        hd_name = landmarks.get(f'hand{side}') or ''
        ua_p = bone_positions.get(ua_name)
        fa_p = bone_positions.get(fa_name)
        hd_p = bone_positions.get(hd_name)
        if ua_p is None and fa_p is None:
            continue
        if ua_p is None:
            ua_p = fa_p + up_vec * 0.14
        if fa_p is None:
            fa_p = ua_p + np.array([0.20 if side == 'L' else -0.20, 0.0, -0.10])
        if hd_p is None:
            d = fa_p - ua_p
            dn = max(float(np.linalg.norm(d)), 1e-6)
            hd_p = fa_p + (d / dn) * 0.22
        arm_specs[side] = (ua_name or fa_name, fa_name or ua_name, ua_p, fa_p, hd_p)

    if not arm_specs:
        raise ValueError('No Left/Right UpperArm or Forearm bones found for sleeve rigging')

    # Assign each vertex to its nearest arm polyline (cleanly separates Left vs Right sleeves!)
    side_list = list(arm_specs.keys())
    side_dists = np.full((n_verts, len(side_list)), np.inf, dtype=np.float64)
    side_u = np.zeros((n_verts, len(side_list)), dtype=np.float64)
    side_drop = np.zeros((n_verts, len(side_list)), dtype=np.float64)
    for si_idx, side in enumerate(side_list):
        _, _, ua_p, fa_p, hd_p = arm_specs[side]
        u_vals, closest = _project_onto_arm_polyline(positions, ua_p, fa_p, hd_p)
        side_dists[:, si_idx] = np.linalg.norm(positions - closest, axis=1)
        side_u[:, si_idx] = u_vals
        side_drop[:, si_idx] = closest[:, up_axis] - positions[:, up_axis]

    nearest_side_idx = np.argmin(side_dists, axis=1)
    active_sides: list[str] = []
    for si_idx, side in enumerate(side_list):
        side_sel = selected_mask & (nearest_side_idx == si_idx)
        if int(np.sum(side_sel)) >= 16:
            active_sides.append(side)
    if not active_sides:
        active_sides = [side_list[0]]

    segments = max(2, min(int(segments), 6))
    chains_per_side = max(2, min(6, int(round(max(chain_count, 4) / max(len(active_sides), 1)))))
    mode_norm = str(connection_mode or 'auto').strip().lower()
    if len(active_sides) > 1:
        # Bilateral sleeves attach to separate Left & Right arms; force 'chain' mode so
        # EFFPHYS never links Left sleeve chain #N horizontally across the chest to Right sleeve #0!
        resolved_mode = 'chain'
    elif mode_norm == 'auto' or mode_norm not in CONNECTION_MODE_INT:
        resolved_mode = 'open_surface'
    else:
        resolved_mode = mode_norm

    bones: list[GeneratedBone] = []
    drop_alpha = np.zeros(n_verts, dtype=np.float32)
    global_chain_idx = 0
    waist_ref_list: list[float] = []
    free_ref_list: list[float] = []
    primary_parent = ''

    for side in active_sides:
        si_idx = side_list.index(side)
        ua_name, fa_name, ua_p, fa_p, hd_p = arm_specs[side]
        if not primary_parent:
            primary_parent = fa_name or ua_name
        side_sel = selected_mask & (nearest_side_idx == si_idx)
        side_samp = sample_mask & (nearest_side_idx == si_idx)
        if int(np.sum(side_samp)) < 12:
            side_samp = side_sel

        s_pts = positions[side_samp]
        s_u = side_u[side_samp, si_idx]
        s_drop = side_drop[side_samp, si_idx]

        max_drop = float(np.percentile(s_drop, 97))
        min_drop = float(np.percentile(s_drop, 10))
        eff_attach_drop = max(0.015, min(0.045, min_drop + 0.12 * max(max_drop - min_drop, 0.05)))
        eff_free_drop = max(eff_attach_drop + 0.03, eff_attach_drop + 0.25 * max(max_drop - eff_attach_drop, 0.06))
        if max_drop < 0.06:
            # Tight cuff sleeve: ramp over full downward extent
            eff_attach_drop = 0.0
            eff_free_drop = max(max_drop * 0.4, 0.025)

        # Per-vertex smoothstep blend alpha along downward drop below the arm bone centerline
        sel_idx = np.flatnonzero(side_sel)
        t_drop = np.clip((side_drop[sel_idx, si_idx] - eff_attach_drop) / max(eff_free_drop - eff_attach_drop, 1e-4), 0.0, 1.0)
        drop_alpha[sel_idx] = (t_drop * t_drop * (3.0 - 2.0 * t_drop)).astype(np.float32)

        # Sample chains along the occupied hanging arm span u in [u_lo, u_hi]
        hanging = s_drop >= eff_attach_drop
        u_src = s_u[hanging] if int(np.sum(hanging)) >= 12 else s_u
        u_lo = float(np.percentile(u_src, 8))
        u_hi = float(np.percentile(u_src, 94))
        if u_hi - u_lo < 0.08:
            u_lo, u_hi = max(0.05, u_lo - 0.08), min(0.95, u_hi + 0.08)

        u_targets = np.linspace(u_lo, u_hi, chains_per_side)
        u_sigma = max((u_hi - u_lo) / max(chains_per_side - 1, 1) * 0.65, 0.07)

        for local_ci, u_t in enumerate(u_targets):
            # Local weighted sleeve vertices near arm parameter u_t
            du = np.abs(s_u - float(u_t))
            in_slice = du <= u_sigma * 1.6
            if int(np.sum(in_slice)) < 6:
                nearest = np.argsort(du)[: max(6, min(24, len(s_pts)))]
                in_slice = np.zeros(len(s_pts), dtype=bool)
                in_slice[nearest] = True

            sl_pts = s_pts[in_slice]
            sl_drop = s_drop[in_slice]
            sl_u = s_u[in_slice]
            # Anchor height at arm axis for this slice, descending to local bottom hem
            lo_h = float(np.percentile(sl_pts[:, up_axis], 4))
            # Arm axis point at u_t
            l01 = max(float(np.linalg.norm(fa_p - ua_p)), 1e-6)
            l12 = max(float(np.linalg.norm(hd_p - fa_p)), 1e-6)
            split_u = l01 / (l01 + l12)
            if u_t <= split_u:
                arm_pt = ua_p + (float(u_t) / max(split_u, 1e-6)) * (fa_p - ua_p)
                chain_parent = ua_name or fa_name
            else:
                arm_pt = fa_p + ((float(u_t) - split_u) / max(1.0 - split_u, 1e-6)) * (hd_p - fa_p)
                chain_parent = fa_name or ua_name

            hi_h = float(arm_pt[up_axis]) - eff_attach_drop * 0.5
            if hi_h - lo_h < 0.05:
                lo_h = hi_h - 0.08
            waist_ref_list.append(hi_h)
            free_ref_list.append(hi_h - (eff_free_drop - eff_attach_drop))

            levels = np.linspace(hi_h, lo_h, segments + 1)
            h_sigma = max((hi_h - lo_h) / max(segments, 1) * 0.65, 0.025)
            pts_chain = np.zeros((segments + 1, 3), dtype=np.float64)
            for li, target_h in enumerate(levels):
                if li == 0:
                    pt = arm_pt.copy()
                    pt[up_axis] = target_h
                    pts_chain[li] = pt
                else:
                    dh = (sl_pts[:, up_axis] - target_h) / h_sigma
                    du_w = (sl_u - float(u_t)) / u_sigma
                    w = np.exp(-0.5 * (dh * dh + du_w * du_w))
                    ws = float(np.sum(w))
                    if ws > 1e-8:
                        pt = np.sum(w[:, None] * sl_pts, axis=0) / ws
                        pt[up_axis] = target_h
                        pts_chain[li] = pt
                    else:
                        pt = pts_chain[li - 1].copy()
                        pt[up_axis] = target_h
                        pts_chain[li] = pt

            cur_parent = chain_parent.strip('/')
            for si in range(segments):
                head = pts_chain[si].copy()
                tail = pts_chain[si + 1].copy()
                if float(np.linalg.norm(tail - head)) < 1e-4:
                    tail = head.copy()
                    tail[up_axis] -= 0.03
                bname = f'{group_prefix}_Sleeve_{side}_C{local_ci:02d}_S{si:02d}'
                bpath = f'{cur_parent}/{bname}' if cur_parent else bname
                role = 'FIXED' if si == 0 else 'MOVE'
                bones.append(
                    GeneratedBone(
                        name=bname,
                        path=bpath,
                        parent_path=cur_parent,
                        chain_index=global_chain_idx,
                        segment_index=si,
                        role=role,
                        head=head,
                        tail=tail,
                    )
                )
                cur_parent = bpath
            global_chain_idx += 1

    eff_waist = float(np.median(waist_ref_list)) if waist_ref_list else float(np.percentile(sel_pts[:, up_axis], 90))
    eff_free = float(np.median(free_ref_list)) if free_ref_list else eff_waist - 0.08
    rig = GeneratedRig(
        group_name=f'{group_prefix}_Sleeve_Group',
        parent_bone_path=primary_parent.strip('/'),
        connection_mode=resolved_mode,
        connection_mode_int=CONNECTION_MODE_INT[resolved_mode],
        chain_count=global_chain_idx,
        segments_per_chain=segments,
        bones=bones,
        up_axis=up_axis,
        waist_height=eff_waist,
        free_height=eff_free,
    )
    return rig, drop_alpha, tuple(active_sides)
