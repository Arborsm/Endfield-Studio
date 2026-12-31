"""Automatic leg/pelvis capsule collider fitting and EFFPHYS v5 cloth presets."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np


PHYSICS_STYLE_PRESETS: dict[str, dict[str, Any]] = {
    'sheer_pleated': {
        'id': 'sheer_pleated',
        'label': '轻盈百褶 / 纱裙',
        'gravity': 9.8,
        'damping': 0.06,
        'angleRestorationStiffness': 0.35,
        'angleLimit': 75.0,
        'useAngleLimit': True,
        'worldInertia': 0.85,
        'localInertia': 0.80,
        'colliderFriction': 0.04,
        'colliderLimitDistance': 0.04,
        'nodeRadius': 0.010,
    },
    'standard_skirt': {
        'id': 'standard_skirt',
        'label': '标准日常裙摆',
        'gravity': 9.8,
        'damping': 0.10,
        'angleRestorationStiffness': 0.50,
        'angleLimit': 68.0,
        'useAngleLimit': True,
        'worldInertia': 0.75,
        'localInertia': 0.75,
        'colliderFriction': 0.05,
        'colliderLimitDistance': 0.05,
        'nodeRadius': 0.012,
    },
    'structured_gown': {
        'id': 'structured_gown',
        'label': '挺括礼服 / 披风',
        'gravity': 9.8,
        'damping': 0.16,
        'angleRestorationStiffness': 0.70,
        'angleLimit': 52.0,
        'useAngleLimit': True,
        'worldInertia': 0.60,
        'localInertia': 0.65,
        'colliderFriction': 0.08,
        'colliderLimitDistance': 0.06,
        'nodeRadius': 0.014,
    },
    'long_gown': {
        'id': 'long_gown',
        'label': '垂坠长裙 / 落地礼服',
        'gravity': 9.8,
        'damping': 0.12,
        'angleRestorationStiffness': 0.46,
        'angleLimit': 66.0,
        'useAngleLimit': True,
        'worldInertia': 0.72,
        'localInertia': 0.74,
        'colliderFriction': 0.05,
        'colliderLimitDistance': 0.05,
        'nodeRadius': 0.013,
    },
    'wide_sleeve': {
        'id': 'wide_sleeve',
        'label': '宽袖摆 / 振袖 / 广袖',
        'gravity': 9.8,
        'damping': 0.06,
        'angleRestorationStiffness': 0.08,
        'angleLimit': 135.0,
        'useAngleLimit': False,
        'worldInertia': 0.88,
        'localInertia': 0.85,
        'colliderFriction': 0.04,
        'colliderLimitDistance': 0.04,
        'nodeRadius': 0.011,
    },
}


@dataclass
class FittedCapsuleCollider:
    """Auto-fitted capsule collider in mesh rest space (ready for EFFPHYS v5 & 3D gizmo)."""

    id: str
    name: str
    bone_path: str
    bone_b_path: str
    point_a: np.ndarray   # (3,) start cap center
    point_b: np.ndarray   # (3,) end cap center
    radius_a: float
    radius_b: float

    @property
    def center(self) -> np.ndarray:
        return 0.5 * (self.point_a + self.point_b)

    @property
    def span(self) -> float:
        return float(np.linalg.norm(self.point_b - self.point_a))

    def to_dict(self) -> dict[str, Any]:
        return {
            'id': self.id,
            'name': self.name,
            'shape': 'CAPSULE',
            'bonePath': self.bone_path,
            'boneLeaf': self.bone_path.rsplit('/', 1)[-1],
            'boneBPath': self.bone_b_path,
            'boneBLeaf': self.bone_b_path.rsplit('/', 1)[-1] if self.bone_b_path else '',
            'pointA': [round(float(x), 5) for x in self.point_a],
            'pointB': [round(float(x), 5) for x in self.point_b],
            'center': [round(float(x), 5) for x in self.center],
            'span': round(self.span, 5),
            'radiusA': round(float(self.radius_a), 5),
            'radiusB': round(float(self.radius_b), 5),
        }


def _fit_limb_radii(
    all_positions: np.ndarray,
    a: np.ndarray,
    b: np.ndarray,
    default_r_a: float,
    default_r_b: float,
    margin: float,
) -> tuple[float, float]:
    """Estimate upper/lower limb capsule radii from nearby mesh vertices."""
    if len(all_positions) < 20:
        return default_r_a + margin, default_r_b + margin
    ab = b - a
    seg_len2 = float(np.dot(ab, ab))
    if seg_len2 < 1e-8:
        return default_r_a + margin, default_r_b + margin
    t = ((all_positions - a[None, :]) @ ab) / seg_len2
    in_seg = (t >= 0.15) & (t <= 0.95)
    if int(np.sum(in_seg)) < 12:
        return default_r_a + margin, default_r_b + margin
    pts = all_positions[in_seg]
    t_sub = t[in_seg]
    proj = a[None, :] + t_sub[:, None] * ab[None, :]
    radial = np.linalg.norm(pts - proj, axis=1)
    # Exclude hip/glute/wide-skirt points (> 0.115m) so thigh capsules match true leg volume
    body_like = radial <= 0.115
    if int(np.sum(body_like)) < 10:
        return default_r_a + margin, default_r_b + margin
    r_sub = radial[body_like]
    t_body = t_sub[body_like]
    upper = r_sub[t_body <= 0.55]
    lower = r_sub[t_body > 0.55]
    ra = float(np.percentile(upper, 68)) if len(upper) >= 6 else default_r_a
    rb = float(np.percentile(lower, 68)) if len(lower) >= 6 else default_r_b
    ra = float(np.clip(ra, 0.045, 0.082)) + margin
    rb = float(np.clip(rb, 0.038, 0.072)) + margin
    return ra, min(ra, rb)


def fit_body_colliders(
    bone_positions: dict[str, np.ndarray],
    landmarks: dict[str, Any],
    body_positions: np.ndarray | None = None,
    *,
    up_axis: int = 2,
    margin: float = 0.008,
    include_pelvis: bool = True,
    include_calves: bool = False,
) -> list[FittedCapsuleCollider]:
    """Fit Left/Right Thigh, Pelvis, and optional Left/Right Calf capsule colliders."""
    up_vec = np.zeros(3, dtype=np.float64)
    up_vec[up_axis] = 1.0
    pts = np.asarray(body_positions, dtype=np.float64).reshape(-1, 3) if body_positions is not None and len(body_positions) else np.empty((0, 3), dtype=np.float64)

    colliders: list[FittedCapsuleCollider] = []

    pelvis_name = landmarks.get('pelvis')
    pelvis_pos = bone_positions.get(pelvis_name) if pelvis_name else None

    for side, thigh_key, calf_key, cid, label in (
        ('L', 'thighL', 'calfL', 'EFF_AutoCol_ThighL', '左大腿防穿模胶囊'),
        ('R', 'thighR', 'calfR', 'EFF_AutoCol_ThighR', '右大腿防穿模胶囊'),
    ):
        thigh_name = landmarks.get(thigh_key)
        if not thigh_name or thigh_name not in bone_positions:
            continue
        thigh_p = bone_positions[thigh_name]
        calf_name = landmarks.get(calf_key) or ''
        calf_p = bone_positions.get(calf_name) if calf_name else None
        if calf_p is None:
            calf_p = thigh_p - up_vec * 0.40
        # Cover hip joint down to 85% of thigh so high-knee strides never slip past the upper capsule
        pt_a = thigh_p
        pt_b = thigh_p + (calf_p - thigh_p) * 0.85
        ra, rb = _fit_limb_radii(pts, pt_a, pt_b, 0.072, 0.056, margin)
        # Ensure centered capsule invariant from eiem_physics_document.py: span >= |ra - rb|
        span = float(np.linalg.norm(pt_b - pt_a))
        if span < abs(ra - rb) + 0.01:
            rb = ra
        colliders.append(
            FittedCapsuleCollider(
                id=cid,
                name=label,
                bone_path=thigh_name,
                bone_b_path=calf_name,
                point_a=pt_a,
                point_b=pt_b,
                radius_a=ra,
                radius_b=rb,
            )
        )

    if include_calves:
        for side, thigh_key, calf_key, foot_key, cid, label in (
            ('L', 'thighL', 'calfL', 'footL', 'EFF_AutoCol_CalfL', '左小腿防穿模胶囊'),
            ('R', 'thighR', 'calfR', 'footR', 'EFF_AutoCol_CalfR', '右小腿防穿模胶囊'),
        ):
            calf_name = landmarks.get(calf_key) or ''
            calf_p = bone_positions.get(calf_name) if calf_name else None
            foot_name = landmarks.get(foot_key) or ''
            foot_p = bone_positions.get(foot_name) if foot_name else None
            if calf_p is None:
                thigh_name = landmarks.get(thigh_key) or ''
                thigh_p = bone_positions.get(thigh_name) if thigh_name else None
                if thigh_p is not None and foot_p is not None:
                    # Synthesize knee/calf anchor when Bip001_L/R_Calf exists in skeleton path
                    # (parent of foot) even if no mesh vertex was directly skinned to Calf.
                    inferred_calf = foot_name.rsplit('/', 1)[0] if '/' in foot_name else ''
                    calf_name = inferred_calf if ('calf' in inferred_calf.lower()) else thigh_name
                    calf_p = 0.52 * thigh_p + 0.48 * foot_p
            if not calf_name or calf_p is None:
                continue
            if foot_p is None:
                foot_p = calf_p - up_vec * 0.38
            pt_a = calf_p
            pt_b = calf_p + (foot_p - calf_p) * 0.88
            ra_raw, rb_raw = _fit_limb_radii(pts, pt_a, pt_b, 0.048, 0.036, margin)
            ra = float(np.clip(ra_raw, 0.036 + margin, 0.064 + margin))
            rb = float(np.clip(rb_raw, 0.028 + margin, min(ra, 0.052 + margin)))
            span = float(np.linalg.norm(pt_b - pt_a))
            if span < abs(ra - rb) + 0.01:
                rb = ra
            colliders.append(
                FittedCapsuleCollider(
                    id=cid,
                    name=label,
                    bone_path=calf_name,
                    bone_b_path=foot_name,
                    point_a=pt_a,
                    point_b=pt_b,
                    radius_a=ra,
                    radius_b=rb,
                )
            )

    if include_pelvis and pelvis_name and pelvis_pos is not None:
        # Horizontal hip capsule spanning between left & right thigh origins (or compact vertical pelvis capsule)
        thigh_l = bone_positions.get(landmarks.get('thighL') or '')
        thigh_r = bone_positions.get(landmarks.get('thighR') or '')
        if thigh_l is not None and thigh_r is not None:
            span_vec = thigh_r - thigh_l
            mid = 0.5 * (thigh_l + thigh_r)
            mid[up_axis] = pelvis_pos[up_axis]
            pt_a = mid - 0.42 * span_vec
            pt_b = mid + 0.42 * span_vec
        else:
            pt_a = pelvis_pos - np.array([0.055, 0.0, 0.0])
            pt_b = pelvis_pos + np.array([0.055, 0.0, 0.0])
        r_pelvis = 0.082 + margin
        colliders.append(
            FittedCapsuleCollider(
                id='EFF_AutoCol_Pelvis',
                name='骨盆防穿模胶囊',
                bone_path=pelvis_name,
                bone_b_path='',
                point_a=pt_a,
                point_b=pt_b,
                radius_a=r_pelvis,
                radius_b=r_pelvis,
            )
        )

    return colliders


def fit_sleeve_colliders(
    bone_positions: dict[str, np.ndarray],
    landmarks: dict[str, Any],
    *,
    up_axis: int = 2,
    margin: float = 0.008,
    sides: tuple[str, ...] = ('L', 'R'),
) -> list[FittedCapsuleCollider]:
    """Fit torso ribcage + upper-arm + forearm capsule colliders for wide hanging sleeves."""
    up_vec = np.zeros(3, dtype=np.float64)
    up_vec[up_axis] = 1.0
    colliders: list[FittedCapsuleCollider] = []

    spine2_name = landmarks.get('spine2') or landmarks.get('spine1') or landmarks.get('spine')
    pelvis_name = landmarks.get('pelvis')
    spine2_p = bone_positions.get(spine2_name) if spine2_name else None
    pelvis_p = bone_positions.get(pelvis_name) if pelvis_name else None
    if spine2_name and spine2_p is not None:
        pt_b = spine2_p + up_vec * 0.05
        pt_a = pelvis_p + up_vec * 0.06 if pelvis_p is not None else (spine2_p - up_vec * 0.28)
        r_torso = 0.095 + margin
        colliders.append(
            FittedCapsuleCollider(
                id='EFF_AutoCol_Torso',
                name='躯干防穿模胶囊',
                bone_path=spine2_name,
                bone_b_path=pelvis_name or '',
                point_a=pt_a,
                point_b=pt_b,
                radius_a=r_torso,
                radius_b=r_torso * 0.95,
            )
        )

    for side in sides:
        ua_key = f'upperArm{side}'
        fa_key = f'forearm{side}'
        hd_key = f'hand{side}'
        ua_name = landmarks.get(ua_key)
        fa_name = landmarks.get(fa_key)
        hd_name = landmarks.get(hd_key) or ''
        ua_p = bone_positions.get(ua_name) if ua_name else None
        fa_p = bone_positions.get(fa_name) if fa_name else None
        hd_p = bone_positions.get(hd_name) if hd_name else None
        side_cn = '左' if side == 'L' else '右'
        if ua_name and ua_p is not None and fa_p is not None:
            r_ua = 0.036 + margin * 0.75
            r_el = 0.030 + margin * 0.75
            colliders.append(
                FittedCapsuleCollider(
                    id=f'EFF_AutoCol_UpperArm{side}',
                    name=f'{side_cn}上臂防穿模胶囊',
                    bone_path=ua_name,
                    bone_b_path=fa_name or '',
                    point_a=ua_p,
                    point_b=fa_p,
                    radius_a=r_ua,
                    radius_b=r_el,
                )
            )
        if fa_name and fa_p is not None:
            if hd_p is None:
                dir_v = (fa_p - ua_p) if ua_p is not None else np.array([1.0 if side == 'L' else -1.0, 0.0, -0.3])
                dn = float(np.linalg.norm(dir_v))
                hd_p = fa_p + (dir_v / max(dn, 1e-6)) * 0.22
            r_fa = 0.030 + margin * 0.75
            r_wr = 0.024 + margin * 0.75
            colliders.append(
                FittedCapsuleCollider(
                    id=f'EFF_AutoCol_Forearm{side}',
                    name=f'{side_cn}前臂防穿模胶囊',
                    bone_path=fa_name,
                    bone_b_path=hd_name,
                    point_a=fa_p,
                    point_b=fa_p + (hd_p - fa_p) * 0.88,
                    radius_a=r_fa,
                    radius_b=r_wr,
                )
            )
    return colliders


def resolve_physics_preset(style: str = 'standard_skirt', overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return an EFFPHYS v5 cloth parameter preset merged with optional user/LLM overrides."""
    base = dict(PHYSICS_STYLE_PRESETS.get(style) or PHYSICS_STYLE_PRESETS['standard_skirt'])
    if overrides:
        for k, v in overrides.items():
            if v is not None:
                base[k] = v
    return base
