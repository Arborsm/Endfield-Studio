"""Deterministic quality & running-stride XPBD simulation evaluator for UI & LLM closed-loop tuning."""
from __future__ import annotations

import re
from typing import Any

import numpy as np

from studio.workshop.autorig.colliders import FittedCapsuleCollider
from studio.workshop.autorig.mesh_ops import WeldedMesh, horizontal_axes
from studio.workshop.autorig.rig_gen import GeneratedRig

_LEG_BONE_RE = re.compile(r'(?:thigh|calf|knee|leg|foot|toe|shin|hip_twist)', re.IGNORECASE)


def _rotate_around_axis(points: np.ndarray, origin: np.ndarray, axis: np.ndarray, angle_rad: float) -> np.ndarray:
    """Rodrigues rotation of points around a 3D axis through origin."""
    u = axis / max(float(np.linalg.norm(axis)), 1e-12)
    p = points - origin[None, :]
    c = float(np.cos(angle_rad))
    s = float(np.sin(angle_rad))
    return origin[None, :] + p * c + np.cross(u[None, :], p) * s + u[None, :] * ((p @ u)[:, None] * (1.0 - c))


def _capsule_signed_distance(
    points: np.ndarray,
    a: np.ndarray,
    b: np.ndarray,
    ra: float,
    rb: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Return (signed_distance, push_normal) from points to tapered capsule [a,b]."""
    ab = b - a
    denom = float(np.dot(ab, ab))
    if denom < 1e-12:
        t = np.zeros(len(points), dtype=np.float64)
    else:
        t = np.clip(((points - a[None, :]) @ ab) / denom, 0.0, 1.0)
    proj = a[None, :] + t[:, None] * ab[None, :]
    diff = points - proj
    dist = np.linalg.norm(diff, axis=1)
    rad = ra + (rb - ra) * t
    nrm = np.zeros_like(diff)
    nz = dist > 1e-8
    nrm[nz] = diff[nz] / dist[nz, None]
    nrm[~nz] = np.array([0.0, 1.0, 0.0])
    return dist - rad, nrm


def _simulate_running_stride_xpbd(
    rig: GeneratedRig,
    colliders: list[FittedCapsuleCollider],
    *,
    garment_type: str = 'skirt',
    stride_deg: float = 42.0,
    steps: int = 18,
    stiffness: float = 0.50,
    damping: float = 0.10,
) -> dict[str, Any]:
    """Run a fast deterministic XPBD cloth-bone simulation against swinging limb capsules."""
    if not rig.bones:
        return {
            'maxPenetrationMm': 0.0,
            'penetratingNodes': 0,
            'maxSwingDeg': 0.0,
            'strideDeg': stride_deg,
        }

    h0, _h1 = horizontal_axes(rig.up_axis)
    # Left-right rotation axis for forward/backward limb swing
    swing_axis = np.zeros(3, dtype=np.float64)
    swing_axis[h0] = 1.0

    # Organize chains as (C, S+1) node positions (including root head + each segment tail)
    chains: dict[int, list[Any]] = {}
    for b in rig.bones:
        chains.setdefault(b.chain_index, []).append(b)
    for ci in chains:
        chains[ci].sort(key=lambda b: b.segment_index)

    chain_ids = sorted(chains.keys())
    n_chains = len(chain_ids)
    seg_len = len(chains[chain_ids[0]])
    rest_nodes = np.zeros((n_chains, seg_len + 1, 3), dtype=np.float64)
    for idx, ci in enumerate(chain_ids):
        bs = chains[ci]
        rest_nodes[idx, 0] = bs[0].head
        for si, b in enumerate(bs):
            rest_nodes[idx, si + 1] = b.tail

    rest_seg_lens = np.linalg.norm(rest_nodes[:, 1:, :] - rest_nodes[:, :-1, :], axis=2)
    cur = rest_nodes.copy()
    prev = rest_nodes.copy()

    # Build rotated capsule states for peak motion:
    # - Skirts/coats: left thigh +stride_deg, right thigh -stride_deg (and calves follow knee flexion)
    # - Sleeves: left/right upperarm & forearm swing ±30 deg
    eff_stride = 30.0 if garment_type == 'sleeve' else stride_deg
    stride_rad = float(np.deg2rad(eff_stride))
    sim_capsules: list[tuple[np.ndarray, np.ndarray, float, float]] = []
    for col in colliders:
        low_id = col.id.lower()
        low_bp = col.bone_path.lower()
        if garment_type == 'sleeve':
            if 'arml' in low_id or '_l_' in low_bp:
                ang = stride_rad
            elif 'armr' in low_id or '_r_' in low_bp:
                ang = -stride_rad
            else:
                ang = 0.0
        else:
            if 'thighl' in low_id or 'calfl' in low_id or ('_l_' in low_bp and ('thigh' in low_bp or 'calf' in low_bp)):
                ang = stride_rad * (0.65 if 'calf' in low_id or 'calf' in low_bp else 1.0)
            elif 'thighr' in low_id or 'calfr' in low_id or ('_r_' in low_bp and ('thigh' in low_bp or 'calf' in low_bp)):
                ang = -stride_rad * (0.65 if 'calf' in low_id or 'calf' in low_bp else 1.0)
            else:
                ang = 0.0
        pts_ab = np.vstack([col.point_a, col.point_b])
        if abs(ang) > 1e-6:
            pts_ab = _rotate_around_axis(pts_ab, col.point_a, swing_axis, ang)
        sim_capsules.append((pts_ab[0], pts_ab[1], col.radius_a, col.radius_b))

    grav = np.zeros(3, dtype=np.float64)
    grav[rig.up_axis] = -9.8
    dt = 1.0 / 60.0
    restore_k = float(np.clip(stiffness, 0.05, 0.95)) * 0.25
    damp = 1.0 - float(np.clip(damping, 0.02, 0.6))

    for _step in range(steps):
        vel = (cur - prev) * damp
        prev = cur.copy()
        # Predict free nodes (j >= 1)
        cur[:, 1:, :] = cur[:, 1:, :] + vel[:, 1:, :] + grav[None, None, :] * (dt * dt)
        # Soft restoration toward rest pose
        cur[:, 1:, :] += (rest_nodes[:, 1:, :] - cur[:, 1:, :]) * restore_k
        # Pin roots
        cur[:, 0, :] = rest_nodes[:, 0, :]

        # Constraint projection (3 sub-iterations: distance + capsule collision + horizontal surface coupling)
        for _sub in range(3):
            for j in range(1, seg_len + 1):
                # Distance constraint to parent node
                diff = cur[:, j, :] - cur[:, j - 1, :]
                d = np.linalg.norm(diff, axis=1, keepdims=True)
                target_d = rest_seg_lens[:, j - 1 : j]
                cur[:, j, :] = cur[:, j - 1, :] + diff * (target_d / np.maximum(d, 1e-8))

                # Capsule collision push-out
                for ca, cb, ra, rb in sim_capsules:
                    sd, nrm = _capsule_signed_distance(cur[:, j, :], ca, cb, ra, rb)
                    hit = sd < 0.0
                    if np.any(hit):
                        cur[hit, j, :] -= nrm[hit] * sd[hit, None]

            # Horizontal cloth coupling for closed/open surfaces
            if rig.connection_mode in ('closed_surface', 'open_surface') and n_chains >= 3:
                for j in range(1, seg_len + 1):
                    nxt = cur[:, j, :].copy()
                    for ci in range(n_chains):
                        if rig.connection_mode == 'closed_surface':
                            p_i = (ci - 1) % n_chains
                            n_i = (ci + 1) % n_chains
                            nxt[ci] = 0.12 * cur[p_i, j, :] + 0.76 * cur[ci, j, :] + 0.12 * cur[n_i, j, :]
                        elif 0 < ci < n_chains - 1:
                            nxt[ci] = 0.12 * cur[ci - 1, j, :] + 0.76 * cur[ci, j, :] + 0.12 * cur[ci + 1, j, :]
                    cur[:, j, :] = nxt

    # Measure final penetration before collision push (residual penetration after distance constraints)
    free_pts = cur[:, 1:, :].reshape(-1, 3)
    max_pen = 0.0
    pen_count = 0
    for ca, cb, ra, rb in sim_capsules:
        sd, _ = _capsule_signed_distance(free_pts, ca, cb, ra, rb)
        neg = sd < -1e-4
        if np.any(neg):
            pen_count += int(np.sum(neg))
            max_pen = max(max_pen, float(np.max(-sd[neg])))

    # Compute maximum angular deflection of chains from rest pose
    rest_vec = rest_nodes[:, -1, :] - rest_nodes[:, 0, :]
    cur_vec = cur[:, -1, :] - cur[:, 0, :]
    dots = np.sum(rest_vec * cur_vec, axis=1) / np.maximum(
        np.linalg.norm(rest_vec, axis=1) * np.linalg.norm(cur_vec, axis=1), 1e-8
    )
    max_swing = float(np.rad2deg(np.max(np.arccos(np.clip(dots, -1.0, 1.0)))))

    return {
        'maxPenetrationMm': round(max_pen * 1000.0, 2),
        'penetratingNodes': pen_count,
        'maxSwingDeg': round(max_swing, 1),
        'strideDeg': stride_deg,
    }


def evaluate_autorig_solution(
    welded: WeldedMesh,
    selected_mask: np.ndarray,
    outer_mask: np.ndarray,
    rig: GeneratedRig,
    post_result: dict[str, Any],
    colliders: list[FittedCapsuleCollider],
    physics_params: dict[str, Any],
    *,
    garment_type: str = 'skirt',
) -> dict[str, Any]:
    """Compute numeric quality scorecard and actionable tuning hints for UI & LLM iteration."""
    bone_paths: list[str] = post_result['bonePaths']
    out_w: np.ndarray = post_result['skinWeights']
    out_i: np.ndarray = post_result['skinIndices']
    sel_orig: np.ndarray = post_result['selectedOrigMask']
    welded_dense: np.ndarray = post_result['weldedFinalDense']
    welded_alpha: np.ndarray = post_result['weldedAlpha']

    # 1. Normalization & Top-4 integrity
    w_sums = np.sum(out_w, axis=1) if len(out_w) else np.ones(1)
    max_norm_err = float(np.max(np.abs(w_sums - 1.0))) if len(out_w) else 0.0
    max_idx = int(np.max(out_i)) if len(out_i) else 0
    indices_valid = bool(max_idx < len(bone_paths) and np.all(out_i >= 0) and
                         np.all(np.isfinite(out_w)) and np.all(out_w >= 0))

    # 2. Residual leg weight inside free skirt zone (alpha >= 0.85)
    leg_cols = np.array(
        [bool(_LEG_BONE_RE.search(b.rsplit('/', 1)[-1])) for b in bone_paths],
        dtype=bool,
    )
    free_w_mask = selected_mask & (welded_alpha > 0) & (welded.positions[:, rig.up_axis] <= rig.free_height)
    if np.any(free_w_mask) and np.any(leg_cols):
        free_leg = welded_dense[free_w_mask][:, leg_cols].sum(axis=1)
        residual_leg_mean = float(np.mean(free_leg))
        residual_leg_max = float(np.max(free_leg))
    else:
        residual_leg_mean = 0.0
        residual_leg_max = 0.0

    # 3. Weight smoothness across welded triangle edges inside selected region
    max_edge_delta = 0.0
    p95_edge_delta = 0.0
    if len(welded.triangles) > 0 and np.any(selected_mask):
        t = welded.triangles
        tri_sel = selected_mask[t[:, 0]] & selected_mask[t[:, 1]] & selected_mask[t[:, 2]]
        if np.any(tri_sel):
            ts = t[tri_sel]
            e_a = np.concatenate([ts[:, 0], ts[:, 1], ts[:, 2]])
            e_b = np.concatenate([ts[:, 1], ts[:, 2], ts[:, 0]])
            # L1 half-distance (total variation distance in [0, 1]) between adjacent vertex weight distributions
            deltas = 0.5 * np.sum(np.abs(welded_dense[e_a] - welded_dense[e_b]), axis=1)
            max_edge_delta = float(np.max(deltas))
            p95_edge_delta = float(np.percentile(deltas, 95))

    # 4. Running stride / arm-swing XPBD check against fitted capsules
    sim = _simulate_running_stride_xpbd(
        rig,
        colliders,
        garment_type=garment_type,
        stiffness=float(physics_params.get('angleRestorationStiffness', 0.5)),
        damping=float(physics_params.get('damping', 0.1)),
    )

    hints: list[str] = []
    grade = 'pass'
    if not indices_valid or max_norm_err > 1e-3:
        grade = 'fail'
        hints.append('Weight normalization or bone index bounds failed validation.')
    if garment_type != 'sleeve' and residual_leg_mean > 0.02:
        grade = 'warn' if grade == 'pass' else grade
        hints.append(
            f'Free skirt region still carries {residual_leg_mean * 100:.1f}% thigh/leg weight; '
            'enable strip_leg_weights or raise free_height slightly.'
        )
    if sim['maxPenetrationMm'] > 12.0:
        grade = 'warn' if grade == 'pass' else grade
        hints.append(
            f'Motion simulation shows {sim["maxPenetrationMm"]:.1f}mm capsule penetration; '
            'increase colliderMargin (+0.004m..+0.008m) or increase chainCount.'
        )
    if p95_edge_delta > 0.28:
        grade = 'warn' if grade == 'pass' else grade
        hints.append(
            f'Weight transition across adjacent edges is steep (p95={p95_edge_delta:.2f}); '
            'increase smoothness (0.65..0.85) or widen transition band.'
        )
    if not hints:
        hints.append('All weight normalization, limb-isolation, smoothness, and motion collision checks passed.')

    return {
        'grade': grade,
        'affectedVertices': int(np.sum(sel_orig)),
        'totalVertices': len(out_w),
        'addedBoneCount': len(rig.bones),
        'colliderCount': len(colliders),
        'innerSyncedVertices': int(post_result.get('innerSyncedCount', 0)),
        'maxNormalizationError': round(max_norm_err, 6),
        'indicesValid': indices_valid,
        'residualLegWeightMean': round(residual_leg_mean, 4),
        'residualLegWeightMax': round(residual_leg_max, 4),
        'weightSmoothnessP95Delta': round(p95_edge_delta, 4),
        'weightSmoothnessMaxDelta': round(max_edge_delta, 4),
        'runningSimulation': sim,
        'hints': hints,
    }


def render_solution_preview_png(
    positions: np.ndarray,
    alpha: np.ndarray,
    rig: GeneratedRig,
    colliders: list[FittedCapsuleCollider],
    *,
    title: str = 'Auto-Rig Preview (Blue=Fixed, Red=FreeCloth, Cyan=Bones, Green=Colliders)',
    width: int = 840,
    height: int = 320,
) -> bytes | None:
    """Render a 3-view (Front / Side / Back) PNG of solved weights, bone chains, and colliders for VLM inspection."""
    try:
        import io
        from PIL import Image, ImageDraw
    except ImportError:
        return None
    if len(positions) == 0:
        return None

    up_axis = rig.up_axis
    h0, h1 = horizontal_axes(up_axis)
    pts = np.asarray(positions, dtype=np.float64)
    al = np.asarray(alpha, dtype=np.float64)

    all_box_pts = [pts]
    for b in rig.bones:
        all_box_pts.append(np.vstack([b.head, b.tail]))
    for c in colliders:
        all_box_pts.append(np.vstack([c.point_a, c.point_b]))
    stacked = np.vstack(all_box_pts)
    mins = stacked.min(axis=0)
    maxs = stacked.max(axis=0)
    span = np.maximum(maxs - mins, 1e-4)
    center = 0.5 * (mins + maxs)
    scale_extent = float(max(span[h0], span[h1], span[up_axis])) * 1.18

    img = Image.new('RGB', (width, height), (14, 18, 24))
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, width, 24], fill=(22, 28, 38))
    draw.text((10, 6), title[:115], fill=(226, 232, 240))

    panel_w = width // 3
    top_y = 26
    panel_h = height - top_y - 4
    views = [
        ('Front', lambda p: (p[:, h0], p[:, up_axis], p[:, h1])),
        ('Side', lambda p: (p[:, h1], p[:, up_axis], -p[:, h0])),
        ('Back', lambda p: (-p[:, h0], p[:, up_axis], -p[:, h1])),
    ]

    step = max(1, len(pts) // 7000)
    p_sub = pts[::step] - center[None, :]
    a_sub = al[::step]

    def _to_px(ux_v: float, uy_v: float, cx: float, cy: float, px_scale: float) -> tuple[int, int]:
        return int(cx + ux_v * px_scale), int(cy - uy_v * px_scale)

    for vi, (vlabel, proj) in enumerate(views):
        x0 = vi * panel_w
        draw.rectangle([x0 + 2, top_y, x0 + panel_w - 3, height - 3], outline=(42, 52, 68))
        draw.text((x0 + 10, top_y + 4), vlabel, fill=(148, 163, 184))
        cx = x0 + panel_w * 0.5
        cy = top_y + panel_h * 0.54
        px_scale = min(panel_w - 28, panel_h - 32) / max(scale_extent, 1e-4)

        ux, uy, uz = proj(p_sub)
        order = np.argsort(uz)
        for idx in order.tolist():
            a = float(a_sub[idx])
            if a <= 0.01:
                col = (58, 96, 158)
            else:
                # Blue -> Amber -> Red heatmap for cloth weight alpha in [0, 1]
                r = int(min(255, 60 + a * 195))
                g = int(min(255, 110 + (1.0 - abs(a - 0.5) * 2.0) * 120))
                b_c = int(max(30, 180 * (1.0 - a)))
                col = (r, g, b_c)
            px, py = _to_px(float(ux[idx]), float(uy[idx]), cx, cy, px_scale)
            draw.rectangle([px - 1, py - 1, px + 1, py + 1], fill=col)

        # Draw fitted capsule colliders in green
        for c in colliders:
            ab = np.vstack([c.point_a, c.point_b]) - center[None, :]
            cux, cuy, _ = proj(ab)
            p1 = _to_px(float(cux[0]), float(cuy[0]), cx, cy, px_scale)
            p2 = _to_px(float(cux[1]), float(cuy[1]), cx, cy, px_scale)
            rad_px = max(3, int(0.5 * (c.radius_a + c.radius_b) * px_scale))
            draw.line([p1, p2], fill=(74, 222, 128), width=2)
            draw.ellipse([p1[0] - rad_px, p1[1] - rad_px, p1[0] + rad_px, p1[1] + rad_px], outline=(74, 222, 128))
            draw.ellipse([p2[0] - rad_px, p2[1] - rad_px, p2[0] + rad_px, p2[1] + rad_px], outline=(74, 222, 128))

        # Draw generated cloth bone chains in bright cyan/white
        for b in rig.bones:
            ht = np.vstack([b.head, b.tail]) - center[None, :]
            bux, buy, _ = proj(ht)
            p1 = _to_px(float(bux[0]), float(buy[0]), cx, cy, px_scale)
            p2 = _to_px(float(bux[1]), float(buy[1]), cx, cy, px_scale)
            bcol = (255, 255, 255) if b.role == 'FIXED' else (56, 189, 248)
            draw.line([p1, p2], fill=bcol, width=2)
            draw.ellipse([p1[0] - 2, p1[1] - 2, p1[0] + 2, p1[1] + 2], fill=bcol)

    buf = io.BytesIO()
    img.save(buf, format='PNG', optimize=True)
    return buf.getvalue()
