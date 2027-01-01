"""Automatic skirt/cloth candidate detection, dual-shell pairing, and multi-view contact sheet rendering."""
from __future__ import annotations

import base64
import io
import re
from pathlib import Path
from typing import Any

import numpy as np

from studio.workshop.autorig.mesh_ops import (
    LoadedPartMesh,
    WeldedMesh,
    aggregate_welded_skin_weights,
    collect_package_bone_positions,
    horizontal_axes,
    load_part_mesh,
    weld_vertices,
)
from studio.workshop.package_io import inspect_workshop_package

_LEG_BONE_RE = re.compile(r'(?:thigh|calf|knee|leg|foot|toe|shin|hip_twist)', re.IGNORECASE)
_FOOT_HAND_BONE_RE = re.compile(
    r'(?:foot|toe|ankle|hand|finger|thumb|index|middle|ring|pinky)',
    re.IGNORECASE,
)
_BODY_TARGET_RE = re.compile(r'(?:^|[_\.\-])body(?:[_\.\-\d]|$)', re.IGNORECASE)
_ARM_BONE_RE = re.compile(r'(?:upperarm|uparm|forearm|foretwist|hand|clavicle|elbow|wrist)', re.IGNORECASE)
_PELVIS_BONE_RE = re.compile(r'(?:pelvis|hips?|waist|spine\b|spine0?\b)', re.IGNORECASE)
_EXISTING_CLOTH_RE = re.compile(r'(?:skirt|cloth|dress|cape|coat|ribbon|tail|hair|sleeve|hem|qipao)', re.IGNORECASE)
_SKIRT_PART_RE = re.compile(r'(?:skirt|skir|dress|qipao|qun|coat|cape|gown|hem|ribbon)', re.IGNORECASE)
_SLEEVE_PART_RE = re.compile(r'(?:sleeve|xiuzi|cuff|armcover|arm_cover|furisode)', re.IGNORECASE)
_NON_SKIRT_PART_RE = re.compile(
    r'(?:stocking|siwa|tui(?:_|\d|$)|shoe|boot|body_?base|legchain|leg_?chain|legbelt|kuzi|nk(?:_|\d|$)|jiao|skin|naked|feet|hair|face|eye|brow|lash|xiabanshen|(?:^|[_\.\-])(?:body|pants|underwear|panty|bra|socks?|tail|wings?)(?:[_\.\-\d]|$))',
    re.IGNORECASE,
)


def _compute_full_leg_clearance(
    pts: np.ndarray,
    bone_positions: dict[str, np.ndarray],
    landmarks: dict[str, Any],
    up_axis: int,
    pelvis_up: float,
) -> float:
    """Measure mean radial clearance from BOTH thighs and calves/feet for vertices below the pelvis.

    Measuring only the thigh segment caused calves and feet on full-body base meshes
    to appear 0.35m+ away from the thigh, disguising naked legs + boots as a long skirt.
    """
    thigh_l = _bone_pos_or_fallback(bone_positions, landmarks, 'thighL')
    thigh_r = _bone_pos_or_fallback(bone_positions, landmarks, 'thighR')
    if thigh_l is None or thigh_r is None or len(pts) == 0:
        return 0.08
    calf_l = _bone_pos_or_fallback(bone_positions, landmarks, 'calfL')
    calf_r = _bone_pos_or_fallback(bone_positions, landmarks, 'calfR')
    foot_l = _bone_pos_or_fallback(bone_positions, landmarks, 'footL')
    foot_r = _bone_pos_or_fallback(bone_positions, landmarks, 'footR')

    up_unit = np.eye(3)[up_axis]
    kl = calf_l if calf_l is not None else (thigh_l - up_unit * 0.42)
    kr = calf_r if calf_r is not None else (thigh_r - up_unit * 0.42)
    fl = foot_l if foot_l is not None else (kl - up_unit * 0.42)
    fr = foot_r if foot_r is not None else (kr - up_unit * 0.42)

    leg_band = pts[:, up_axis] <= pelvis_up - 0.04
    sample = pts[leg_band] if int(np.sum(leg_band)) >= 20 else pts
    d_min = np.minimum(
        _point_to_segment_distance(sample, thigh_l, kl),
        _point_to_segment_distance(sample, thigh_r, kr),
    )
    d_min = np.minimum(d_min, _point_to_segment_distance(sample, kl, fl))
    d_min = np.minimum(d_min, _point_to_segment_distance(sample, kr, fr))
    return float(np.mean(d_min))


def _compute_drop_below_arm(
    pts: np.ndarray,
    bone_positions: dict[str, np.ndarray],
    landmarks: dict[str, Any],
    up_axis: int,
    h0: int,
    center_h0: float,
    shoulder_up: float,
) -> float:
    """Measure true vertical drape hanging BELOW the UpperArm->Forearm->Hand polyline (95th pct).

    Unlike ``elbow_up - min_up`` (which falsely counts diagonal A-pose forearm slope as drop),
    projecting each vertex horizontally onto the arm polyline isolates real hanging sleeve drape
    from skin-tight opera gloves / arm covers.
    """
    if len(pts) == 0:
        return 0.0
    drops: list[np.ndarray] = []
    for side in ('L', 'R'):
        ua = _bone_pos_or_fallback(bone_positions, landmarks, f'upperArm{side}')
        fa = _bone_pos_or_fallback(bone_positions, landmarks, f'forearm{side}')
        ha = _bone_pos_or_fallback(bone_positions, landmarks, f'hand{side}')
        joints = [j for j in (ua, fa, ha) if j is not None]
        if len(joints) < 2:
            continue
        side_sign = 1.0 if float(joints[-1][h0] - center_h0) >= 0.0 else -1.0
        side_pts = pts[(pts[:, h0] - center_h0) * side_sign > 0.06]
        if len(side_pts) < 12:
            continue
        # Interpolate arm bone height at each vertex's horizontal reach along h0
        xs = np.array([float(j[h0] - center_h0) * side_sign for j in joints], dtype=np.float64)
        ys = np.array([float(j[up_axis]) for j in joints], dtype=np.float64)
        order = np.argsort(xs)
        xs, ys = xs[order], ys[order]
        px = (side_pts[:, h0] - center_h0) * side_sign
        arm_y_at_x = np.interp(px, xs, ys)
        drops.append(np.maximum(0.0, arm_y_at_x - side_pts[:, up_axis]))
    if drops:
        all_d = np.concatenate(drops)
        return float(np.percentile(all_d, 95)) if len(all_d) else 0.0
    # Fallback when hand/arm landmarks are missing: compare against lowest arm bone or wrist estimate
    hand_hs = [
        float(bone_positions[landmarks[k]][up_axis])
        for k in ('handL', 'handR')
        if landmarks.get(k) and landmarks[k] in bone_positions
    ]
    ref_up = float(min(hand_hs)) if hand_hs else (shoulder_up - 0.38)
    return max(0.0, ref_up - float(np.percentile(pts[:, up_axis], 5)))


def _classify_rig_status(role: str, leg_w: float, arm_w: float, cloth_w: float) -> tuple[str, bool, str]:
    """Classify whether a detected garment part actually needs Auto-Rig or already uses native cloth bones."""
    if role == 'fitted_sleeve':
        return (
            'fitted_sleeve',
            False,
            '紧身袖套/长手套（肘下垂坠不足，无宽袖摆），不建议挂垂坠广袖物理。',
        )
    if role in ('short_skirt', 'long_skirt', 'coat', 'cloth_other'):
        if cloth_w >= 0.55 and leg_w < 0.12:
            return (
                'native_cloth_rigged',
                False,
                '该部件主要由官方布料骨驱动（官方总览/展示动画自带手 K 帧与原生物理），默认不建议整件覆盖，以免丢失官方手 K 演出；仅在改模穿模或明确要求重写物理时替换。',
            )
        if leg_w >= 0.18 and cloth_w < 0.35:
            return ('limb_bound', True, '')
        if leg_w >= 0.10 or (cloth_w < 0.25 and role in ('short_skirt', 'long_skirt', 'coat')):
            return ('hybrid', True, '')
        return (
            'native_cloth_rigged',
            False,
            '该部件已有较完整的官方布料骨绑定，默认建议保留原权重。',
        )
    if role == 'sleeve':
        if cloth_w >= 0.55 and arm_w < 0.20:
            return (
                'native_cloth_rigged',
                False,
                '该袖摆主要由官方袖骨/飘带骨驱动（官方总览动画自带手 K 帧），默认不建议整件覆盖，以免丢失官方手 K 演出。',
            )
        if arm_w >= 0.25 and cloth_w < 0.40:
            return ('limb_bound', True, '')
        return ('hybrid', True, '')
    return ('non_garment', False, '')

_COMP_PALETTE = (
    (244, 114, 182),  # pink
    (56, 189, 248),   # sky
    (74, 222, 128),   # green
    (251, 191, 36),   # amber
    (167, 139, 250),  # violet
    (248, 113, 113),  # red
    (45, 212, 191),   # teal
    (251, 146, 60),   # orange
)


def _point_to_segment_distance(points: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    ab = b - a
    denom = float(np.dot(ab, ab))
    if denom < 1e-12:
        return np.linalg.norm(points - a[None, :], axis=1)
    t = np.clip(((points - a[None, :]) @ ab) / denom, 0.0, 1.0)
    proj = a[None, :] + t[:, None] * ab[None, :]
    return np.linalg.norm(points - proj, axis=1)


def _angular_coverage_stats(
    pts: np.ndarray,
    center: np.ndarray,
    h0: int,
    h1: int,
    sectors: int = 36,
) -> tuple[float, float, str]:
    """Return (coverage_ratio, max_gap_deg, suggested_connection_mode)."""
    if len(pts) < 6:
        return 0.0, 360.0, 'chain'
    dx = pts[:, h0] - center[h0]
    dy = pts[:, h1] - center[h1]
    r = np.hypot(dx, dy)
    valid = r > 1e-4
    if not np.any(valid):
        return 0.0, 360.0, 'chain'
    angles = np.arctan2(dy[valid], dx[valid])  # [-pi, pi]
    bins = np.floor(((angles + np.pi) / (2.0 * np.pi)) * sectors).astype(np.int32) % sectors
    occupied = np.zeros(sectors, dtype=bool)
    occupied[bins] = True
    occ_count = int(np.sum(occupied))
    coverage = occ_count / float(sectors)
    if occ_count == 0:
        return 0.0, 360.0, 'chain'
    if occ_count == sectors:
        return 1.0, 0.0, 'closed_surface'
    # Longest run of empty sectors on circular ring
    doubled = np.concatenate([occupied, occupied])
    max_empty = 0
    cur = 0
    for flag in doubled:
        if not flag:
            cur += 1
            if cur > max_empty:
                max_empty = cur
        else:
            cur = 0
    max_empty = min(max_empty, sectors)
    max_gap_deg = max_empty * (360.0 / sectors)
    if max_gap_deg <= 30.0 and coverage >= 0.78:
        mode = 'closed_surface'
    elif coverage >= 0.22:
        mode = 'open_surface'
    else:
        mode = 'chain'
    return round(coverage, 4), round(max_gap_deg, 1), mode


def _bone_pos_or_fallback(
    bone_positions: dict[str, np.ndarray],
    landmarks: dict[str, Any],
    key: str,
) -> np.ndarray | None:
    name = landmarks.get(key)
    if name and name in bone_positions:
        return bone_positions[name]
    return None


def _render_component_contact_sheet_bytes(
    welded: WeldedMesh,
    selected_comp_ids: set[int],
    up_axis: int,
    *,
    width: int = 780,
    height: int = 280,
) -> bytes | None:
    """Render a compact 3-view (front / side / back) color-coded component sheet as PNG bytes."""
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return None
    if len(welded.positions) == 0:
        return None

    h0, h1 = horizontal_axes(up_axis)
    pos = welded.positions
    cids = welded.component_ids
    mins = pos.min(axis=0)
    maxs = pos.max(axis=0)
    span = np.maximum(maxs - mins, 1e-4)
    center = 0.5 * (mins + maxs)
    scale_extent = float(max(span[h0], span[h1], span[up_axis])) * 1.15

    img = Image.new('RGB', (width, height), (18, 22, 28))
    draw = ImageDraw.Draw(img)
    panel_w = width // 3
    views = [
        ('Front', lambda p: (p[:, h0], p[:, up_axis], p[:, h1])),
        ('Side', lambda p: (p[:, h1], p[:, up_axis], -p[:, h0])),
        ('Back', lambda p: (-p[:, h0], p[:, up_axis], -p[:, h1])),
    ]

    # Subsample vertices for fast clean rendering (<25ms)
    step = max(1, len(pos) // 6000)
    p_sub = pos[::step] - center[None, :]
    c_sub = cids[::step]

    for v_idx, (title, proj_fn) in enumerate(views):
        x0 = v_idx * panel_w
        draw.rectangle([x0 + 2, 2, x0 + panel_w - 3, height - 3], outline=(42, 50, 62))
        draw.text((x0 + 10, 8), title, fill=(210, 220, 235))
        ux, uy, uz = proj_fn(p_sub)
        order = np.argsort(uz)
        cx = x0 + panel_w * 0.5
        cy = height * 0.54
        px_scale = min(panel_w - 28, height - 42) / max(scale_extent, 1e-4)
        for idx in order.tolist():
            cid = int(c_sub[idx])
            col = _COMP_PALETTE[cid % len(_COMP_PALETTE)]
            if selected_comp_ids and cid not in selected_comp_ids:
                col = (int(col[0] * 0.35), int(col[1] * 0.35), int(col[2] * 0.35))
            px = int(cx + ux[idx] * px_scale)
            py = int(cy - uy[idx] * px_scale)
            draw.rectangle([px - 1, py - 1, px + 1, py + 1], fill=col)

        # Component ID badges at projected centroids for top 8 components
        for cid in range(min(welded.component_count, 8)):
            mask = c_sub == cid
            if not np.any(mask):
                continue
            mx = int(cx + float(np.mean(ux[mask])) * px_scale)
            my = int(cy - float(np.mean(uy[mask])) * px_scale)
            col = _COMP_PALETTE[cid % len(_COMP_PALETTE)]
            tag = f'#{cid}' + ('*' if cid in selected_comp_ids else '')
            draw.rectangle([mx - 10, my - 7, mx + 22, my + 7], fill=(15, 18, 24), outline=col)
            draw.text((mx - 7, my - 5), tag, fill=col)

    buf = io.BytesIO()
    img.save(buf, format='PNG', optimize=True)
    return buf.getvalue()


def _render_component_contact_sheet(
    welded: WeldedMesh,
    selected_comp_ids: set[int],
    up_axis: int,
    *,
    width: int = 780,
    height: int = 280,
) -> str | None:
    png = _render_component_contact_sheet_bytes(welded, selected_comp_ids, up_axis, width=width, height=height)
    if not png:
        return None
    return f'data:image/png;base64,{base64.b64encode(png).decode("ascii")}'


def _render_package_overview_png(
    all_part_meshes: list[tuple[str, str, np.ndarray]],
    highlight_parts: list[tuple[str, str, np.ndarray]],
    up_axis: int,
    landmark_heights: dict[str, float],
    *,
    width: int = 900,
    height: int = 360,
) -> bytes | None:
    """Render a 3-view (Front / Side / Back) whole-character overview highlighting candidate garment parts."""
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return None
    if not all_part_meshes:
        return None

    h0, h1 = horizontal_axes(up_axis)
    bg_pts = np.vstack([pts[:: max(1, len(pts) // 800)] for _, _, pts in all_part_meshes if len(pts)])
    if len(bg_pts) == 0:
        return None
    mins = bg_pts.min(axis=0)
    maxs = bg_pts.max(axis=0)
    span = np.maximum(maxs - mins, 1e-4)
    center = 0.5 * (mins + maxs)
    scale_extent = float(max(span[h0], span[h1], span[up_axis])) * 1.12

    img = Image.new('RGB', (width, height), (14, 18, 24))
    draw = ImageDraw.Draw(img)
    legend_h = 44
    view_h = height - legend_h
    panel_w = width // 3
    views = [
        ('Front', lambda p: (p[:, h0], p[:, up_axis], p[:, h1])),
        ('Side', lambda p: (p[:, h1], p[:, up_axis], -p[:, h0])),
        ('Back', lambda p: (-p[:, h0], p[:, up_axis], -p[:, h1])),
    ]

    bg_centered = bg_pts - center[None, :]
    hl_centered = [
        (tag, label, pts[:: max(1, len(pts) // 2000)] - center[None, :])
        for tag, label, pts in highlight_parts[:8]
        if len(pts)
    ]

    for vi, (vlabel, proj) in enumerate(views):
        x0 = vi * panel_w
        draw.rectangle([x0 + 2, 2, x0 + panel_w - 3, view_h - 3], outline=(42, 50, 62))
        draw.text((x0 + 8, 6), vlabel, fill=(210, 220, 235))
        cx = x0 + panel_w * 0.5
        cy = view_h * 0.53
        px_scale = min(panel_w - 28, view_h - 34) / max(scale_extent, 1e-4)

        # Landmark reference lines (Shoulder / Pelvis / Knee)
        for lm_name, lm_h in landmark_heights.items():
            ly = int(cy - (lm_h - center[up_axis]) * px_scale)
            if 18 < ly < view_h - 10:
                draw.line([(x0 + 6, ly), (x0 + panel_w - 8, ly)], fill=(55, 65, 81), width=1)
                if vi == 0:
                    draw.text((x0 + 8, ly - 10), lm_name, fill=(148, 163, 184))

        # Dim character silhouette
        ux, uy, uz = proj(bg_centered)
        for idx in np.argsort(uz).tolist():
            px = int(cx + ux[idx] * px_scale)
            py = int(cy - uy[idx] * px_scale)
            draw.point((px, py), fill=(62, 70, 84))

        # Highlighted candidate parts
        for hi_idx, (tag, _lbl, hpts) in enumerate(hl_centered):
            col = _COMP_PALETTE[hi_idx % len(_COMP_PALETTE)]
            hux, huy, huz = proj(hpts)
            for idx in np.argsort(huz).tolist():
                px = int(cx + hux[idx] * px_scale)
                py = int(cy - huy[idx] * px_scale)
                draw.rectangle([px - 1, py - 1, px + 1, py + 1], fill=col)
            mx = int(cx + float(np.median(hux)) * px_scale)
            my = int(cy - float(np.median(huy)) * px_scale)
            draw.rectangle([mx - 12, my - 7, mx + 18, my + 7], fill=(12, 16, 22), outline=col)
            draw.text((mx - 9, my - 5), tag, fill=col)

    # Legend bar
    draw.rectangle([0, view_h, width, height], fill=(18, 24, 34))
    for hi_idx, (tag, lbl, _hpts) in enumerate(hl_centered):
        col = _COMP_PALETTE[hi_idx % len(_COMP_PALETTE)]
        lx = 8 + (hi_idx % 4) * (width // 4)
        ly = view_h + 4 + (hi_idx // 4) * 18
        draw.rectangle([lx, ly + 2, lx + 10, ly + 12], fill=col)
        draw.text((lx + 14, ly), f'{tag} {lbl[:24]}', fill=(226, 232, 240))

    buf = io.BytesIO()
    img.save(buf, format='PNG', optimize=True)
    return buf.getvalue()


def _skin_group_share(loaded: LoadedPartMesh, rx: re.Pattern[str]) -> float:
    if not loaded.bone_paths or not len(loaded.skin_weights):
        return 0.0
    cols = np.array([bool(rx.search(b.rsplit('/', 1)[-1])) for b in loaded.bone_paths], dtype=bool)
    if not np.any(cols):
        return 0.0
    idx = np.clip(loaded.skin_indices, 0, len(cols) - 1)
    ok = (loaded.skin_indices >= 0) & (loaded.skin_indices < len(cols))
    return float(np.where(ok & cols[idx], loaded.skin_weights, 0.0).sum(axis=1).mean())


def _dominant_bones(loaded: LoadedPartMesh, top_k: int = 3) -> list[str]:
    if not loaded.bone_paths or not len(loaded.skin_weights):
        return []
    sums = np.zeros(len(loaded.bone_paths), dtype=np.float64)
    for k in range(4):
        ci = loaded.skin_indices[:, k]
        cw = loaded.skin_weights[:, k]
        ok = (ci >= 0) & (ci < len(loaded.bone_paths)) & (cw > 0)
        if np.any(ok):
            np.add.at(sums, ci[ok], cw[ok])
    order = np.argsort(-sums)[:top_k]
    return [loaded.bone_paths[int(i)].rsplit('/', 1)[-1] for i in order if sums[int(i)] > 1e-4]


def inspect_all_garment_parts(
    pkg_dir: str | Path,
    *,
    render_overview: bool = False,
) -> dict[str, Any]:
    """Return a rich, deduplicated catalog of all LOD0 parts (heights, weights, bones, roles) + optional overview PNG."""
    root = Path(pkg_dir).resolve()
    info = inspect_workshop_package(root)
    bone_positions, landmarks, up_axis = collect_package_bone_positions(root, info)
    h0, h1 = horizontal_axes(up_axis)

    pelvis_pos = _bone_pos_or_fallback(bone_positions, landmarks, 'pelvis')
    calf_l = _bone_pos_or_fallback(bone_positions, landmarks, 'calfL')
    calf_r = _bone_pos_or_fallback(bone_positions, landmarks, 'calfR')
    spine2 = _bone_pos_or_fallback(bone_positions, landmarks, 'spine2')
    thigh_l = _bone_pos_or_fallback(bone_positions, landmarks, 'thighL')
    thigh_r = _bone_pos_or_fallback(bone_positions, landmarks, 'thighR')
    ua_l = _bone_pos_or_fallback(bone_positions, landmarks, 'upperArmL')
    ua_r = _bone_pos_or_fallback(bone_positions, landmarks, 'upperArmR')

    pelvis_up = float(pelvis_pos[up_axis]) if pelvis_pos is not None else 0.94
    knee_up = (
        0.5 * (float(calf_l[up_axis]) + float(calf_r[up_axis]))
        if (calf_l is not None and calf_r is not None)
        else (float(calf_l[up_axis]) if calf_l is not None else pelvis_up - 0.40)
    )
    shoulder_up = (
        0.5 * (float(ua_l[up_axis]) + float(ua_r[up_axis]))
        if (ua_l is not None and ua_r is not None)
        else (float(spine2[up_axis]) + 0.08 if spine2 is not None else pelvis_up + 0.38)
    )
    center_h0 = float(pelvis_pos[h0]) if pelvis_pos is not None else 0.0

    defaults = {str(v.get('variable') or ''): str(v.get('default') or '0') for v in (info.get('parameters') or [])}
    def _sw_dist(part: dict[str, Any]) -> int:
        tests = re.findall(r'(\$\w+)\s*==\s*(-?\d+)', part.get('visibleExpr') or '')
        return sum(defaults.get(name, '0') != value for name, value in tests)

    lod0_parts = [p for p in (info.get('parts') or []) if p.get('meshPath') and int(p.get('lodLevel') or 0) == 0]
    if not lod0_parts:
        lod0_parts = [p for p in (info.get('parts') or []) if p.get('meshPath')]

    seen_meshes: set[str] = set()
    rows: list[dict[str, Any]] = []
    all_meshes_for_img: list[tuple[str, str, np.ndarray]] = []
    hl_candidates: list[tuple[float, str, str, np.ndarray]] = []

    for p in sorted(lod0_parts, key=_sw_dist):
        mkey = str(p.get('meshPath') or p['id'])
        if mkey in seen_meshes:
            continue
        seen_meshes.add(mkey)
        if int(p.get('vertices') or 0) < 80:
            continue
        try:
            loaded = load_part_mesh(root, p)
        except Exception:
            continue
        if len(loaded.vertices) < 80:
            continue
        pts = loaded.vertices
        lo = float(pts[:, up_axis].min())
        hi = float(pts[:, up_axis].max())
        span = hi - lo
        lat_max = float(np.max(np.abs(pts[:, h0] - center_h0)))
        leg_w = _skin_group_share(loaded, _LEG_BONE_RE)
        foot_hand_w = _skin_group_share(loaded, _FOOT_HAND_BONE_RE)
        arm_w = _skin_group_share(loaded, _ARM_BONE_RE)
        cloth_w = _skin_group_share(loaded, _EXISTING_CLOTH_RE)
        pelvis_w = _skin_group_share(loaded, _PELVIS_BONE_RE)
        dom = _dominant_bones(loaded, top_k=3)
        pid = loaded.part_id
        target_asset = str(p.get('targetAsset') or '')
        mat_id = str(p.get('materialId') or '')
        ident_text = f'{pid} {target_asset} {mat_id}'
        is_body_target = bool(_BODY_TARGET_RE.search(ident_text))
        non_skirt_hint = bool(_NON_SKIRT_PART_RE.search(pid) or is_body_target)
        sleeve_hint = bool(_SLEEVE_PART_RE.search(pid)) or any('sleeve' in b.lower() for b in dom)
        skirt_hint = bool(_SKIRT_PART_RE.search(pid)) or any('skirt' in b.lower() for b in dom)

        # Compute mean clearance from FULL lower limbs (thighs + calves + feet) below pelvis
        # so base body meshes, stockings, calves, and boots never masquerade as flared skirts.
        mean_leg_clear = _compute_full_leg_clearance(
            pts, bone_positions, landmarks, up_axis, pelvis_up
        )

        # Compute vertical hanging drop below the UpperArm->Forearm->Hand polyline so skin-tight
        # A-pose arm gloves are distinguished from genuine hanging wide sleeves (Hanfu / kimono).
        drop_below_arm = _compute_drop_below_arm(
            pts, bone_positions, landmarks, up_axis, h0, center_h0, shoulder_up
        )

        # Classify likely role cleanly (exclude full-body / foot-skinned / body_01 BEFORE skirt rules!)
        if 'hair' in pid.lower() or (lo > shoulder_up - 0.15 and hi > shoulder_up + 0.18 and arm_w < 0.15):
            role = 'hair'
            pri = 0.1
        elif (sleeve_hint or (arm_w >= 0.30 and span >= 0.16 and lat_max >= 0.18 and lo >= knee_up - 0.40 and not non_skirt_hint)):
            is_hanging_wide_sleeve = drop_below_arm >= 0.14 or cloth_w >= 0.15
            role = 'sleeve' if is_hanging_wide_sleeve else 'fitted_sleeve'
            pri = (0.92 if sleeve_hint else (0.78 + min(span, 0.4) * 0.3)) if is_hanging_wide_sleeve else 0.15
        elif (non_skirt_hint and not skirt_hint) or (foot_hand_w >= 0.06 and cloth_w < 0.15 and not skirt_hint):
            role = 'body' if (is_body_target or span > 0.70 or foot_hand_w >= 0.06) else ('stocking_or_leg' if leg_w >= 0.30 else 'accessory')
            pri = 0.04
        elif span > 0.90 and lo < 0.15 and hi > shoulder_up - 0.05 and (foot_hand_w >= 0.02 or mean_leg_clear < 0.095) and cloth_w < 0.10 and not skirt_hint:
            role = 'body'
            pri = 0.04
        elif span < 0.14:
            role = 'accessory'
            pri = 0.05
        elif (lo < knee_up - 0.04 and hi >= pelvis_up - 0.12 and span >= 0.35 and (cloth_w >= 0.10 or skirt_hint or mean_leg_clear >= 0.085) and leg_w < 0.78):
            role = 'long_skirt'
            pri = 0.95 + min(len(pts) / 50000.0, 0.05)
        elif (lo <= pelvis_up + 0.04 and hi >= pelvis_up - 0.25 and span >= 0.15 and (skirt_hint or cloth_w >= 0.10 or (mean_leg_clear >= 0.080 and leg_w < 0.70))):
            role = 'coat' if hi > pelvis_up + 0.24 and arm_w >= 0.20 else 'short_skirt'
            pri = 0.88 if role == 'short_skirt' else 0.72
        elif leg_w >= 0.22 and mean_leg_clear < 0.082:
            role = 'stocking_or_leg'
            pri = 0.08
        else:
            role = 'cloth_other' if cloth_w >= 0.20 else 'accessory'
            pri = 0.45 if role == 'cloth_other' else 0.10

        rig_status, needs_autorig, native_warn = _classify_rig_status(role, leg_w, arm_w, cloth_w)
        if rig_status == 'limb_bound':
            pri = min(1.0, pri + 0.08)
        elif rig_status == 'native_cloth_rigged':
            pri = min(pri, 0.48)

        row = {
            'partId': pid,
            'meshId': loaded.mesh_id,
            'targetAsset': target_asset,
            'vertices': len(pts),
            'heightRange': [round(lo, 3), round(hi, 3)],
            'heightSpan': round(span, 3),
            'lateralMax': round(lat_max, 3),
            'dropBelowArm': round(drop_below_arm, 3),
            'meanLegClearance': round(mean_leg_clear, 3),
            'legWeight': round(leg_w, 2),
            'armWeight': round(arm_w, 2),
            'clothWeight': round(cloth_w, 2),
            'pelvisWeight': round(pelvis_w, 2),
            'dominantBones': dom,
            'likelyRole': role,
            'rigStatus': rig_status,
            'needsAutoRig': needs_autorig,
            'nativeClothWarning': native_warn,
            'defaultSwitchVisible': _sw_dist(p) == 0,
        }
        rows.append(row)
        all_meshes_for_img.append((pid, role, pts))
        if pri >= 0.40:
            hl_candidates.append((pri, pid, f'{role} ({len(pts)}v)', pts))

    rows.sort(key=lambda r: (
        0 if r['needsAutoRig'] else (1 if r['likelyRole'] in ('long_skirt', 'short_skirt', 'sleeve', 'coat', 'cloth_other') else 2),
        0 if r['rigStatus'] == 'limb_bound' else (1 if r['rigStatus'] == 'hybrid' else 2),
        -int(r['defaultSwitchVisible']),
        -r['vertices'],
    ))
    hl_candidates.sort(key=lambda x: -x[0])
    tagged_hl = [(f'P{i}', f'{pid.rsplit("_", 1)[-1]}:{lbl}', pts) for i, (_pri, pid, lbl, pts) in enumerate(hl_candidates[:8])]
    tag_map = {f'P{i}': pid for i, (_pri, pid, _lbl, _pts) in enumerate(hl_candidates[:8])}

    overview_png = None
    if render_overview:
        lm_h = {
            'Shoulder': shoulder_up,
            'Pelvis': pelvis_up,
            'Knee': knee_up,
        }
        overview_png = _render_package_overview_png(all_meshes_for_img, tagged_hl, up_axis, lm_h)

    return {
        'packageDir': str(root),
        'upAxis': up_axis,
        'landmarkHeights': {
            'shoulder': round(shoulder_up, 3),
            'pelvis': round(pelvis_up, 3),
            'knee': round(knee_up, 3),
        },
        'parts': rows[:24],
        'visualTags': tag_map,
        'overviewPngBytes': overview_png,
    }


def detect_cloth_candidates(
    pkg_dir: str | Path,
    *,
    part_id: str = '',
    garment_type: str = 'skirt',
    render_contact_sheet: bool = False,
) -> dict[str, Any]:
    """Inspect a package (and target part) to detect cloth/skirt connected components and bone landmarks."""
    root = Path(pkg_dir).resolve()
    info = inspect_workshop_package(root)
    bone_positions, landmarks, up_axis = collect_package_bone_positions(root, info)
    h0, h1 = horizontal_axes(up_axis)

    lod0_parts = [
        p for p in (info.get('parts') or [])
        if p.get('meshPath') and int(p.get('lodLevel') or 0) == 0
    ]
    if not lod0_parts:
        lod0_parts = [p for p in (info.get('parts') or []) if p.get('meshPath')]
    if not lod0_parts:
        raise ValueError('No mesh parts found in EFF package')

    pelvis_pos = _bone_pos_or_fallback(bone_positions, landmarks, 'pelvis')
    thigh_l = _bone_pos_or_fallback(bone_positions, landmarks, 'thighL')
    thigh_r = _bone_pos_or_fallback(bone_positions, landmarks, 'thighR')
    calf_l = _bone_pos_or_fallback(bone_positions, landmarks, 'calfL')
    calf_r = _bone_pos_or_fallback(bone_positions, landmarks, 'calfR')
    spine2 = _bone_pos_or_fallback(bone_positions, landmarks, 'spine2')
    head = _bone_pos_or_fallback(bone_positions, landmarks, 'head')

    # Pick target part automatically if omitted
    target_part = next((p for p in lod0_parts if p.get('id') == part_id), None) if part_id else None
    part_candidates: list[dict[str, Any]] = []

    for p in lod0_parts:
        pid = str(p.get('id') or '')
        verts_n = int(p.get('vertices') or 0)
        name_bonus = 0.35 if _SKIRT_PART_RE.search(pid) else 0.0
        part_candidates.append({
            'partId': pid,
            'meshId': str(p.get('meshId') or ''),
            'vertices': verts_n,
            'triangles': int(p.get('triangles') or 0),
            'nameHint': name_bonus > 0,
            'score': round(name_bonus + min(verts_n / 12000.0, 0.4), 3),
        })

    if target_part is None:
        # Score LOD0 parts by actually checking leg/pelvis height band & thigh weight if ambiguous
        best_score = -1.0
        best_part = lod0_parts[0]
        scored_parts: list[tuple[float, dict[str, Any]]] = []
        seen_meshes = set()
        # Prefer the default switch alias when several Part sections refer to
        # exactly the same mesh. The viewer still checks effective visibility.
        defaults = {v['variable']: v['default'] for v in info.get('parameters', [])}
        def switch_distance(part):
            tests = re.findall(r'(\$\w+)\s*==\s*(-?\d+)', part.get('visibleExpr') or '')
            return sum(defaults.get(name, '0') != value for name, value in tests)

        for p in sorted(lod0_parts, key=switch_distance):
            key = p.get('meshPath') or p['id']
            if key in seen_meshes:
                continue
            seen_meshes.add(key)
            pid = str(p.get('id') or '')
            s = 0.0
            try:
                loaded = load_part_mesh(root, p)
                if len(loaded.vertices) >= 60:
                    up_vals = loaded.vertices[:, up_axis]
                    lo_v = float(np.min(up_vals))
                    hi_v = float(np.max(up_vals))
                    v_span = hi_v - lo_v
                    ref_pelvis_up = float(pelvis_pos[up_axis]) if pelvis_pos is not None else float(np.percentile(up_vals, 75))
                    ref_knee_up = (
                        0.5 * (float(calf_l[up_axis]) + float(calf_r[up_axis]))
                        if (calf_l is not None and calf_r is not None)
                        else ref_pelvis_up - 0.40
                    )
                    leg_share = _skin_group_share(loaded, _LEG_BONE_RE)
                    arm_share = _skin_group_share(loaded, _ARM_BONE_RE)
                    cloth_share = _skin_group_share(loaded, _EXISTING_CLOTH_RE)

                    if garment_type == 'sleeve':
                        lat_span = float(np.max(np.abs(loaded.vertices[:, h0] - (float(pelvis_pos[h0]) if pelvis_pos is not None else 0.0))))
                        if _SLEEVE_PART_RE.search(pid):
                            s += 0.90
                        sleeve_bone_cols = [i for i, b in enumerate(loaded.bone_paths) if _SLEEVE_PART_RE.search(b.rsplit('/', 1)[-1])]
                        if sleeve_bone_cols:
                            sb_share = float((loaded.skin_weights * np.isin(loaded.skin_indices, sleeve_bone_cols)).sum(axis=1).mean())
                            s += 0.85 * min(1.0, sb_share * 3.0)
                        s += 0.55 * min(arm_share * 1.2, 1.0)
                        s += 0.30 * min(v_span / 0.25, 1.0) + 0.25 * min(lat_span / 0.35, 1.0)
                        if leg_share > 0.15 or lo_v < 0.08 or 'hair' in pid.lower():
                            s -= 0.70
                    else:
                        t_asset = str(p.get('targetAsset') or '')
                        m_id = str(p.get('materialId') or '')
                        foot_hand_share = _skin_group_share(loaded, _FOOT_HAND_BONE_RE)
                        is_body_p = bool(_BODY_TARGET_RE.search(f'{pid} {t_asset} {m_id}'))
                        if _SKIRT_PART_RE.search(pid):
                            s += 0.45
                        if (_NON_SKIRT_PART_RE.search(pid) or is_body_p) and not _SKIRT_PART_RE.search(pid):
                            s -= 1.25
                        if foot_hand_share >= 0.06 and cloth_share < 0.12 and not _SKIRT_PART_RE.search(pid):
                            s -= 1.20
                        band_lo_p = (ref_knee_up - 0.48) if garment_type == 'long_skirt' else (ref_pelvis_up - 0.62)
                        in_band = float(np.mean((up_vals >= band_lo_p) & (up_vals <= ref_pelvis_up + 0.22)))
                        mean_clear_p = _compute_full_leg_clearance(
                            loaded.vertices, bone_positions, landmarks, up_axis, ref_pelvis_up
                        )
                        clear_bonus = float(np.clip((mean_clear_p - 0.055) / 0.09, 0.0, 1.0))
                        span_bonus = float(np.clip((v_span - 0.12) / 0.35, 0.0, 1.0))
                        if v_span < 0.14:
                            s -= 0.65  # Reject narrow garter chains / belts / collars
                        if leg_share > 0.82 and mean_clear_p < 0.075 and cloth_share < 0.05:
                            s -= 0.65  # Reject skin-tight stockings / legs
                        if lo_v < 0.06 and hi_v > ref_pelvis_up + 0.45 and cloth_share < 0.05:
                            s -= 1.10  # Reject full body base mesh
                        s += 0.35 * in_band + 0.35 * clear_bonus + 0.30 * span_bonus
                        s += 0.25 * min(leg_share * 1.1, 0.8) if mean_clear_p >= 0.068 else 0.0
                        if garment_type in ('skirt', 'long_skirt', 'coat'):
                            skirt_cols = [i for i, b in enumerate(loaded.bone_paths) if re.search(r'skirt|dress|qipao|clothes', b.rsplit('/', 1)[-1], re.I)]
                            if skirt_cols:
                                share = (loaded.skin_weights * np.isin(loaded.skin_indices, skirt_cols)).sum(axis=1)
                                s += 0.85 * in_band * min(1.0, float(share.mean()) * 4.0)
                        if garment_type == 'long_skirt' and lo_v < ref_knee_up - 0.03 and v_span >= 0.35:
                            s += 0.50
            except Exception:
                pass
            scored_parts.append((s, p))
            if s > best_score:
                best_score = s
                best_part = p
        target_part = best_part
        score_by_id = {str(p.get('id') or ''): round(sc, 3) for sc, p in scored_parts}
        for pc in part_candidates:
            if pc['partId'] in score_by_id:
                pc['score'] = score_by_id[pc['partId']]
        part_candidates.sort(key=lambda x: (-x['score'], -x['vertices']))

    loaded: LoadedPartMesh = load_part_mesh(root, target_part)
    # Merge part-local bone positions so landmarks are as complete as possible
    for bp_name, bp_pos in loaded.bone_positions.items():
        bone_positions.setdefault(bp_name, bp_pos)
    if pelvis_pos is None:
        pelvis_pos = _bone_pos_or_fallback(bone_positions, landmarks, 'pelvis')
    if thigh_l is None:
        thigh_l = _bone_pos_or_fallback(bone_positions, landmarks, 'thighL')
    if thigh_r is None:
        thigh_r = _bone_pos_or_fallback(bone_positions, landmarks, 'thighR')
    if calf_l is None:
        calf_l = _bone_pos_or_fallback(bone_positions, landmarks, 'calfL')
    if calf_r is None:
        calf_r = _bone_pos_or_fallback(bone_positions, landmarks, 'calfR')

    welded = weld_vertices(loaded.vertices, loaded.triangles, loaded.normals)
    dense_w = aggregate_welded_skin_weights(
        welded, loaded.skin_weights, loaded.skin_indices, len(loaded.bone_paths)
    )

    leaf_names = [b.rsplit('/', 1)[-1] for b in loaded.bone_paths]
    leg_cols = np.array([bool(_LEG_BONE_RE.search(n)) for n in leaf_names], dtype=bool)
    pelvis_cols = np.array([bool(_PELVIS_BONE_RE.search(n)) for n in leaf_names], dtype=bool)
    cloth_cols = np.array([bool(_EXISTING_CLOTH_RE.search(n)) for n in leaf_names], dtype=bool)

    leg_w = dense_w[:, leg_cols].sum(axis=1) if np.any(leg_cols) else np.zeros(len(welded.positions), dtype=np.float32)
    pelvis_w = dense_w[:, pelvis_cols].sum(axis=1) if np.any(pelvis_cols) else np.zeros(len(welded.positions), dtype=np.float32)
    cloth_w = dense_w[:, cloth_cols].sum(axis=1) if np.any(cloth_cols) else np.zeros(len(welded.positions), dtype=np.float32)

    all_up = welded.positions[:, up_axis]
    mesh_min_up = float(np.min(all_up)) if len(all_up) else 0.0
    mesh_max_up = float(np.max(all_up)) if len(all_up) else 1.0

    # Reference center & vertical band per garment type
    if pelvis_pos is None:
        pelvis_pos = np.mean(welded.positions, axis=0) if len(welded.positions) else np.zeros(3)
        pelvis_pos[up_axis] = mesh_min_up + 0.65 * (mesh_max_up - mesh_min_up)
    pelvis_up = float(pelvis_pos[up_axis])

    if calf_l is not None and calf_r is not None:
        knee_up = 0.5 * (float(calf_l[up_axis]) + float(calf_r[up_axis]))
    elif calf_l is not None:
        knee_up = float(calf_l[up_axis])
    else:
        knee_up = pelvis_up - 0.42

    if garment_type == 'hair':
        band_lo = float(spine2[up_axis]) if spine2 is not None else pelvis_up + 0.1
        band_hi = float(head[up_axis]) + 0.35 if head is not None else mesh_max_up
        axis_center = head if head is not None else pelvis_pos
    elif garment_type == 'sleeve':
        ua_l = _bone_pos_or_fallback(bone_positions, landmarks, 'upperArmL')
        ua_r = _bone_pos_or_fallback(bone_positions, landmarks, 'upperArmR')
        sh_up = (
            0.5 * (float(ua_l[up_axis]) + float(ua_r[up_axis]))
            if (ua_l is not None and ua_r is not None)
            else (float(spine2[up_axis]) + 0.08 if spine2 is not None else pelvis_up + 0.38)
        )
        band_lo = knee_up - 0.35
        band_hi = sh_up + 0.12
        axis_center = spine2 if spine2 is not None else pelvis_pos
    elif garment_type in ('coat', 'long_skirt'):
        band_lo = min(0.02, knee_up - 0.50)
        band_hi = float(spine2[up_axis]) + 0.15 if spine2 is not None else pelvis_up + 0.30
        axis_center = pelvis_pos
    else:  # skirt / ribbon
        band_lo = knee_up - 0.18
        band_hi = pelvis_up + 0.18
        axis_center = pelvis_pos

    # Compute leg-axis radial clearance if thigh bones exist
    if thigh_l is not None and thigh_r is not None:
        knee_l = calf_l if calf_l is not None else (thigh_l - np.eye(3)[up_axis] * 0.42)
        knee_r = calf_r if calf_r is not None else (thigh_r - np.eye(3)[up_axis] * 0.42)
        leg_dist = np.minimum(
            _point_to_segment_distance(welded.positions, thigh_l, knee_l),
            _point_to_segment_distance(welded.positions, thigh_r, knee_r),
        )
    else:
        leg_dist = np.hypot(
            welded.positions[:, h0] - axis_center[h0],
            welded.positions[:, h1] - axis_center[h1],
        )

    components: list[dict[str, Any]] = []
    for cid in range(welded.component_count):
        mask = welded.component_ids == cid
        v_count = int(np.sum(mask))
        if v_count < 8:
            continue
        pts = welded.positions[mask]
        nrms = welded.normals[mask]
        up_c = pts[:, up_axis]
        h_min = float(np.min(up_c))
        h_max = float(np.max(up_c))
        h_span = h_max - h_min
        in_band_ratio = float(np.mean((up_c >= band_lo) & (up_c <= band_hi)))
        mean_leg = float(np.mean(leg_w[mask]))
        mean_pelvis = float(np.mean(pelvis_w[mask]))
        mean_cloth = float(np.mean(cloth_w[mask]))
        mean_clear = float(np.mean(leg_dist[mask]))

        # Radial outwardness: dot(normal_horiz, radial_dir) -> positive = outer shell, negative = inner lining
        rad = np.zeros_like(pts)
        rad[:, h0] = pts[:, h0] - axis_center[h0]
        rad[:, h1] = pts[:, h1] - axis_center[h1]
        r_len = np.linalg.norm(rad, axis=1, keepdims=True)
        rad_unit = rad / np.maximum(r_len, 1e-6)
        outward_dot = float(np.mean(np.sum(nrms * rad_unit, axis=1)))
        is_inner_lining = outward_dot < -0.15

        coverage, max_gap_deg, conn_mode = _angular_coverage_stats(pts, axis_center, h0, h1)

        # Heuristic cloth score in [0, 1]
        size_factor = min(v_count / 250.0, 1.0)
        span_factor = min(h_span / 0.14, 1.0)
        clear_factor = np.clip((mean_clear - 0.045) / 0.08, 0.0, 1.0)
        if garment_type in ('skirt', 'long_skirt', 'coat'):
            bind_factor = min((mean_leg + 0.6 * mean_pelvis + 0.5 * mean_cloth) * 1.15, 1.0)
            score = (
                0.30 * in_band_ratio
                + 0.25 * bind_factor
                + 0.20 * float(clear_factor)
                + 0.15 * span_factor
                + 0.10 * size_factor
            )
            if mean_leg >= 0.20 and in_band_ratio >= 0.5 and mean_clear >= 0.065:
                score = min(1.0, score + 0.12)  # Extra boost for leg-bound skirts!
        elif garment_type == 'sleeve':
            arm_cols = np.array([bool(_ARM_BONE_RE.search(n)) for n in leaf_names], dtype=bool)
            arm_w_c = float(np.mean(dense_w[mask][:, arm_cols].sum(axis=1))) if np.any(arm_cols) else 0.0
            lat_c = float(np.max(np.abs(pts[:, h0] - axis_center[h0])))
            lat_factor = float(np.clip((lat_c - 0.14) / 0.22, 0.0, 1.0))
            score = 0.35 * in_band_ratio + 0.30 * min(arm_w_c + mean_cloth, 1.0) + 0.20 * lat_factor + 0.15 * size_factor
        else:
            score = 0.40 * in_band_ratio + 0.30 * span_factor + 0.20 * size_factor + 0.10 * float(clear_factor)

        components.append({
            'id': cid,
            'weldedVertices': v_count,
            'heightMin': round(h_min, 4),
            'heightMax': round(h_max, 4),
            'heightSpan': round(h_span, 4),
            'inBandRatio': round(in_band_ratio, 3),
            'legWeightShare': round(mean_leg, 3),
            'pelvisWeightShare': round(mean_pelvis, 3),
            'existingClothWeightShare': round(mean_cloth, 3),
            'meanLegClearance': round(mean_clear, 4),
            'outwardDot': round(outward_dot, 3),
            'isInnerLining': is_inner_lining,
            'angularCoverage': coverage,
            'maxAngularGapDeg': max_gap_deg,
            'suggestedConnectionMode': conn_mode,
            'score': round(float(score), 3),
        })

    components.sort(key=lambda c: (-c['score'], -c['weldedVertices']))
    recommended = [c['id'] for c in components if c['score'] >= 0.48]
    if not recommended and components:
        recommended = [components[0]['id']]

    # Suggest waist & free transition heights from recommended components
    rec_mask = np.isin(welded.component_ids, recommended) if recommended else np.ones(len(welded.positions), dtype=bool)
    rec_up = welded.positions[rec_mask, up_axis] if np.any(rec_mask) else all_up
    if len(rec_up):
        rec_hi = float(np.percentile(rec_up, 96))
        rec_lo = float(np.percentile(rec_up, 4))
        rec_span = max(rec_hi - rec_lo, 0.05)
        # A high waistband follows the spine. Capping its pin ring at hip
        # height leaves rigid fabric in the path of the knee during a sprint.
        # Require a broad, spine-weighted band so a strap cannot raise the ring.
        high_waist = False
        if garment_type in ('skirt', 'long_skirt') and pelvis_up + 0.08 < rec_hi <= band_hi:
            band = rec_mask & (all_up >= rec_hi - 0.03)
            spine_cols = [i for i, name in enumerate(leaf_names) if re.search(r'spine[012]?$', name, re.I)]
            if spine_cols and np.any(band):
                coverage, _, _ = _angular_coverage_stats(welded.positions[band], axis_center, h0, h1)
                high_waist = coverage >= 0.60 and dense_w[band][:, spine_cols].sum(axis=1).mean() > 0.5
        suggested_waist = rec_hi
        if garment_type in ('skirt', 'long_skirt') and not high_waist:
            suggested_waist = min(rec_hi, pelvis_up + 0.08)
        if suggested_waist <= rec_lo + 0.04:
            suggested_waist = rec_hi
        transition = min(0.045, 0.16 * rec_span) if high_waist else min(0.14, 0.22 * rec_span)
        suggested_free = max(rec_lo + 0.15 * rec_span, suggested_waist - transition)
    else:
        rec_lo = pelvis_up - 0.25
        rec_hi = pelvis_up + 0.04
        suggested_waist = pelvis_up + 0.04
        suggested_free = pelvis_up - 0.04

    overall_cov, overall_gap, overall_mode = _angular_coverage_stats(
        welded.positions[rec_mask], axis_center, h0, h1
    ) if np.any(rec_mask) else (0.0, 360.0, 'closed_surface')

    is_long_skirt = bool(garment_type in ('skirt', 'long_skirt', 'coat') and rec_lo < knee_up - 0.03)
    free_drop = max(suggested_waist - rec_lo, 0.05)
    if garment_type == 'sleeve':
        rec_segments = int(np.clip(round(free_drop / 0.12), 3, 5))
        rec_chains = 8
        rec_style = 'wide_sleeve'
    elif is_long_skirt:
        rec_segments = int(np.clip(round(free_drop / 0.15), 4, 6))
        rec_chains = 12
        rec_style = 'long_gown'
    else:
        rec_segments = 3
        rec_chains = 12 if overall_mode == 'closed_surface' else 8
        rec_style = 'standard_skirt'

    landmark_coords: dict[str, list[float]] = {}
    for k in ('pelvis', 'spine2', 'head', 'thighL', 'thighR', 'calfL', 'calfR', 'footL', 'footR', 'upperArmL', 'upperArmR', 'forearmL', 'forearmR', 'handL', 'handR'):
        p = _bone_pos_or_fallback(bone_positions, landmarks, k)
        if p is not None:
            landmark_coords[k] = [round(float(x), 5) for x in p]

    contact_sheet = (
        _render_component_contact_sheet(welded, set(recommended), up_axis)
        if render_contact_sheet
        else None
    )

    part_leg_w = _skin_group_share(loaded, _LEG_BONE_RE)
    part_arm_w = _skin_group_share(loaded, _ARM_BONE_RE)
    part_cloth_w = _skin_group_share(loaded, _EXISTING_CLOTH_RE)
    center_h0 = float(pelvis_pos[h0]) if pelvis_pos is not None else 0.0
    shoulder_up_est = float(spine2[up_axis]) + 0.12 if spine2 is not None else (pelvis_up + 0.42)
    part_drop_below_arm = _compute_drop_below_arm(
        loaded.vertices, bone_positions, landmarks, up_axis, h0, center_h0, shoulder_up_est
    )
    if garment_type == 'sleeve' and part_drop_below_arm < 0.14 and part_cloth_w < 0.15:
        eff_role = 'fitted_sleeve'
    elif garment_type == 'sleeve':
        eff_role = 'sleeve'
    elif is_long_skirt:
        eff_role = 'long_skirt'
    elif garment_type in ('coat', 'ribbon', 'hair'):
        eff_role = garment_type if garment_type == 'coat' else 'cloth_other'
    else:
        eff_role = 'short_skirt'
    part_rig_status, part_needs_autorig, part_native_warn = _classify_rig_status(
        eff_role, part_leg_w, part_arm_w, part_cloth_w
    )

    rec_pts = welded.positions[rec_mask] if np.any(rec_mask) else welded.positions
    if len(rec_pts):
        rec_rad = np.hypot(rec_pts[:, h0] - axis_center[h0], rec_pts[:, h1] - axis_center[h1])
        ring_radius = max(float(np.percentile(rec_rad, 75)), 0.08)
    else:
        ring_radius = 0.18
    part_lo = float(np.percentile(all_up, 1)) if len(all_up) else float(rec_lo)
    part_hi = float(np.percentile(all_up, 99)) if len(all_up) else float(rec_hi)
    height_lo = min(part_lo, float(rec_lo), float(suggested_free))
    height_hi = max(part_hi, float(rec_hi), float(suggested_waist))
    if height_hi - height_lo < 0.05:
        height_hi = height_lo + 0.25
    vertex_comp_ids = (
        welded.component_ids[welded.orig_to_welded].astype(int).tolist()
        if len(welded.orig_to_welded) <= 150_000
        else []
    )

    return {
        'packageDir': str(root),
        'partId': loaded.part_id,
        'meshId': loaded.mesh_id,
        'meshPath': loaded.mesh_rel_path,
        'upAxis': up_axis,
        'vertexCount': len(loaded.vertices),
        'weldedVertexCount': len(welded.positions),
        'triangleCount': len(loaded.triangles),
        'garmentType': garment_type,
        'isLongSkirt': is_long_skirt,
        'recommendedIncludeCalves': is_long_skirt,
        'recommendedSegments': rec_segments,
        'recommendedChainCount': rec_chains,
        'recommendedPhysicsStyle': rec_style,
        'partLegWeightShare': round(part_leg_w, 3),
        'partArmWeightShare': round(part_arm_w, 3),
        'partClothWeightShare': round(part_cloth_w, 3),
        'dropBelowArm': round(part_drop_below_arm, 3),
        'rigStatus': part_rig_status,
        'needsAutoRig': part_needs_autorig,
        'nativeClothWarning': part_native_warn,
        'partCandidates': part_candidates,
        'components': components[:32],
        'recommendedComponentIds': recommended,
        'axisCenter': [round(float(x), 5) for x in axis_center],
        'ringRadius': round(float(ring_radius), 4),
        'heightBounds': [round(float(height_lo), 4), round(float(height_hi), 4)],
        'vertexComponentIds': vertex_comp_ids,
        'suggestedWaistHeight': round(float(suggested_waist), 4),
        'suggestedFreeHeight': round(float(suggested_free), 4),
        'suggestedConnectionMode': overall_mode,
        'angularCoverage': overall_cov,
        'maxAngularGapDeg': overall_gap,
        'landmarks': landmarks,
        'landmarkPositions': landmark_coords,
        'contactSheetDataUrl': contact_sheet,
    }
