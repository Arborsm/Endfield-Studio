"""Offline Unity Humanoid (Mecanim) muscle-curve solver for local Endfield ACL clips.

Endfield's locomotion and combat ``AnimationClip`` assets use Unity Humanoid
rigs: ``m_AclCompressedBuffer.TransformBufferData`` only stores non-humanoid
auxiliary bones (hair, cloth, twist, accessories), while the 22 main body
bones (hips, spine, neck, head, arms, legs) are encoded as ``typeID == 95``
(``Animator``) muscle float curves in ``m_AclCompressedBuffer.FloatBufferData``.

This module extracts the character's ``Avatar.m_Avatar.m_Human`` definition
from the postmodel's ``Animator.m_Avatar`` reference and evaluates the
vectorized forward-kinematics + Center-of-Mass (``RootT``/``RootQ``) pose back
into glTF right-handed local TRS channels.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any
import zlib

import numpy as np

from studio.viewer.local_anim_index import default_eidx_path, lookup_cab_bundles

# Unity Animator (typeID == 95) attribute indices for body muscles in Endfield clips:
#   0..6   : MotionT (3) + MotionQ (4)
#   7..13  : RootT (3) + RootQ (4)
#   14..41 : LeftFoot/RightFoot/LeftHand/RightHand IK goals (4 * 7)
#   42..56 : Spine (42..44), Chest (45..47), UpperChest (48..50), Neck (51..53), Head (54..56)
#   57..62 : LeftEye (57..58), RightEye (59..60), Jaw (61..62)
#   63..73 : LeftLeg (UpperLeg 63..65, LowerLeg 66..67, Foot 68..69, Toes 70, extra 71..73)
#   74..84 : RightLeg (UpperLeg 74..76, LowerLeg 77..78, Foot 79..80, Toes 81, extra 82..84)
#   85..93 : LeftArm (Shoulder 85..86, UpperArm 87..89, LowerArm 90..91, Hand 92..93)
#   94..102: RightArm (Shoulder 94..95, UpperArm 96..98, LowerArm 99..100, Hand 101..102)
#
# Mapping: HumanBodyBones index (m_HumanBoneIndex[hi]) -> (attr_x_twist, attr_y_inout, attr_z_downup)
_HUMAN_MUSCLE_ATTRS: dict[int, tuple[int | None, int | None, int | None]] = {
    7: (44, 43, 42),       # Spine
    8: (47, 46, 45),       # Chest
    9: (50, 49, 48),       # UpperChest
    10: (53, 52, 51),      # Neck
    11: (56, 55, 54),      # Head
    1: (65, 64, 63),       # LeftUpperLeg
    3: (67, None, 66),     # LeftLowerLeg
    5: (None, 69, 68),     # LeftFoot
    20: (None, None, 70),  # LeftToes
    2: (76, 75, 74),       # RightUpperLeg
    4: (78, None, 77),     # RightLowerLeg
    6: (None, 80, 79),     # RightFoot
    21: (None, None, 81),  # RightToes
    12: (None, 86, 85),    # LeftShoulder
    14: (89, 88, 87),      # LeftUpperArm
    16: (91, None, 90),    # LeftLowerArm
    18: (None, 93, 92),    # LeftHand
    13: (None, 95, 94),    # RightShoulder
    15: (98, 97, 96),      # RightUpperArm
    17: (100, None, 99),   # RightLowerArm
    19: (None, 102, 101),  # RightHand
}

_ROOT_ATTRS = (7, 8, 9, 10, 11, 12, 13)


def has_humanoid_muscles(type95_attrs: list[int]) -> bool:
    """Return True when ``typeID == 95`` bindings carry Unity Humanoid body muscles."""
    if not type95_attrs:
        return False
    attr_set = set(type95_attrs)
    if not all(a in attr_set for a in _ROOT_ATTRS):
        return False
    return any(42 <= a <= 102 for a in attr_set)


def extract_human_avatar_data(
    exporter,
    postmodel_mgr,
    get_bundle_fn,
    deps_dir: Path | None = None,
) -> dict | None:
    """Resolve ``Animator.m_Avatar`` from *postmodel_mgr* and return serializable Humanoid data."""
    av_obj = None
    for af in postmodel_mgr.assetsFileList:
        externals = {i + 1: str(e.fileName) for i, e in enumerate(af.m_Externals)}
        for obj in af.Objects:
            if type(obj).__name__ != 'Animator':
                continue
            av_ptr = getattr(obj, 'm_Avatar', None)
            if av_ptr is None:
                continue
            fid = int(getattr(av_ptr, 'm_FileID', 0) or 0)
            pid = int(getattr(av_ptr, 'm_PathID', 0) or 0)
            if pid == 0:
                continue
            if fid == 0:
                if af.ObjectsDic.ContainsKey(pid):
                    av_obj = af.ObjectsDic[pid]
                    break
            else:
                cab = externals.get(fid, '')
                if not cab:
                    continue
                cab_map = lookup_cab_bundles(default_eidx_path(deps_dir), {cab})
                bundle = cab_map.get(cab)
                if not bundle:
                    continue
                try:
                    amgr = get_bundle_fn(exporter, bundle)
                except Exception:  # noqa: BLE001 - Broad catch: optional external Avatar bundle
                    continue
                for aaf in amgr.assetsFileList:
                    if aaf.ObjectsDic.ContainsKey(pid):
                        av_obj = aaf.ObjectsDic[pid]
                        break
            if av_obj is not None:
                break
        if av_obj is not None:
            break

    if av_obj is None:
        return None
    av = getattr(av_obj, 'm_Avatar', None)
    hum = getattr(av, 'm_Human', None) if av is not None else None
    if hum is None:
        return None
    skel = getattr(hum, 'm_Skeleton', None)
    pose = getattr(hum, 'm_SkeletonPose', None)
    if skel is None or pose is None or not getattr(skel, 'm_Node', None):
        return None

    tos: dict[int, str] = {}
    raw_tos = getattr(av_obj, 'm_TOS', None)
    if raw_tos is not None:
        for kv in raw_tos:
            tos[int(kv.Key)] = str(kv.Value)

    axes_arr = list(getattr(skel, 'm_AxesArray', None) or [])
    nodes_out: list[dict[str, Any]] = []
    n_nodes = len(skel.m_Node)
    for i in range(n_nodes):
        nd = skel.m_Node[i]
        x = pose.m_X[i]
        hid = int(skel.m_ID[i])
        path = tos.get(hid, '')
        ax_id = int(nd.m_AxesId)
        ax_dict = None
        if 0 <= ax_id < len(axes_arr):
            ax = axes_arr[ax_id]
            ax_dict = {
                'preQ': [float(ax.m_PreQ.X), float(ax.m_PreQ.Y), float(ax.m_PreQ.Z), float(ax.m_PreQ.W)],
                'postQ': [float(ax.m_PostQ.X), float(ax.m_PostQ.Y), float(ax.m_PostQ.Z), float(ax.m_PostQ.W)],
                'sgn': [float(ax.m_Sgn.X), float(ax.m_Sgn.Y), float(ax.m_Sgn.Z)],
                'min': [float(ax.m_Limit.m_Min.X), float(ax.m_Limit.m_Min.Y), float(ax.m_Limit.m_Min.Z)],
                'max': [float(ax.m_Limit.m_Max.X), float(ax.m_Limit.m_Max.Y), float(ax.m_Limit.m_Max.Z)],
                'length': float(ax.m_Length),
            }
        nodes_out.append({
            'parent': int(nd.m_ParentId),
            'crc': hid,
            'path': path,
            't': [float(x.t.X), float(x.t.Y), float(x.t.Z)],
            'q': [float(x.q.X), float(x.q.Y), float(x.q.Z), float(x.q.W)],
            'axes': ax_dict,
        })

    return {
        'scale': float(getattr(hum, 'm_Scale', 1.0) or 1.0),
        'upperLegTwist': float(getattr(hum, 'm_UpperLegTwist', 0.5) or 0.0),
        'legTwist': float(getattr(hum, 'm_LegTwist', 0.5) or 0.0),
        'armTwist': float(getattr(hum, 'm_ArmTwist', 0.5) or 0.0),
        'foreArmTwist': float(getattr(hum, 'm_ForeArmTwist', 0.5) or 0.0),
        'humanBoneIndex': [int(x) for x in hum.m_HumanBoneIndex],
        'humanBoneMass': [float(x) for x in hum.m_HumanBoneMass],
        'nodes': nodes_out,
    }


def _qmul(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Vectorized Hamilton product on (..., 4) xyzw quaternions."""
    ax, ay, az, aw = a[..., 0], a[..., 1], a[..., 2], a[..., 3]
    bx, by, bz, bw = b[..., 0], b[..., 1], b[..., 2], b[..., 3]
    return np.stack(
        [
            aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw,
            aw * bw - ax * bx - ay * by - az * bz,
        ],
        axis=-1,
    )


def _qconj(q: np.ndarray) -> np.ndarray:
    out = q.copy()
    out[..., :3] *= -1.0
    return out


def _qrot(q: np.ndarray, v: np.ndarray) -> np.ndarray:
    """Rotate 3D vector(s) *v* by unit xyzw quaternion(s) *q*."""
    qxyz = q[..., :3]
    qw = q[..., 3:4]
    t = 2.0 * np.cross(qxyz, v)
    return v + qw * t + np.cross(qxyz, t)


def _qaxis(angle: np.ndarray, axis: int) -> np.ndarray:
    half = angle * 0.5
    s = np.sin(half)
    c = np.cos(half)
    z = np.zeros_like(s)
    if axis == 0:
        return np.stack([s, z, z, c], axis=-1)
    if axis == 1:
        return np.stack([z, s, z, c], axis=-1)
    return np.stack([z, z, s, c], axis=-1)


def _mat3_to_quat(right: np.ndarray, up: np.ndarray, fwd: np.ndarray) -> np.ndarray:
    """Vectorized 3x3 orthonormal basis (columns: right, up, fwd) -> xyzw quaternion."""
    m00, m10, m20 = right[:, 0], right[:, 1], right[:, 2]
    m01, m11, m21 = up[:, 0], up[:, 1], up[:, 2]
    m02, m12, m22 = fwd[:, 0], fwd[:, 1], fwd[:, 2]
    n = right.shape[0]
    out = np.zeros((n, 4), dtype=np.float64)

    tr = m00 + m11 + m22
    mask0 = tr > 0.0
    if np.any(mask0):
        s = np.sqrt(tr[mask0] + 1.0) * 2.0
        out[mask0, 0] = (m21[mask0] - m12[mask0]) / s
        out[mask0, 1] = (m02[mask0] - m20[mask0]) / s
        out[mask0, 2] = (m10[mask0] - m01[mask0]) / s
        out[mask0, 3] = 0.25 * s

    rem = ~mask0
    mask1 = rem & (m00 > m11) & (m00 > m22)
    if np.any(mask1):
        s = np.sqrt(1.0 + m00[mask1] - m11[mask1] - m22[mask1]) * 2.0
        out[mask1, 0] = 0.25 * s
        out[mask1, 1] = (m01[mask1] + m10[mask1]) / s
        out[mask1, 2] = (m02[mask1] + m20[mask1]) / s
        out[mask1, 3] = (m21[mask1] - m12[mask1]) / s

    rem = rem & ~mask1
    mask2 = rem & (m11 > m22)
    if np.any(mask2):
        s = np.sqrt(1.0 + m11[mask2] - m00[mask2] - m22[mask2]) * 2.0
        out[mask2, 0] = (m01[mask2] + m10[mask2]) / s
        out[mask2, 1] = 0.25 * s
        out[mask2, 2] = (m12[mask2] + m21[mask2]) / s
        out[mask2, 3] = (m02[mask2] - m20[mask2]) / s

    mask3 = rem & ~mask2
    if np.any(mask3):
        s = np.sqrt(1.0 + m22[mask3] - m00[mask3] - m11[mask3]) * 2.0
        out[mask3, 0] = (m02[mask3] + m20[mask3]) / s
        out[mask3, 1] = (m12[mask3] + m21[mask3]) / s
        out[mask3, 2] = 0.25 * s
        out[mask3, 3] = (m10[mask3] - m01[mask3]) / s

    norms = np.linalg.norm(out, axis=1, keepdims=True)
    norms = np.where(norms > 1e-8, norms, 1.0)
    return out / norms


def decode_humanoid_channels(
    human: dict,
    fmat: np.ndarray,
    type95_attrs: list[int],
    crc_to_idx: dict[str, int],
    existing_targets: set[tuple[int, str]],
    collapse_allowed: bool,
) -> list[tuple[int, str, np.ndarray, bool]]:
    """Evaluate Unity Humanoid muscle + RootT/RootQ curves into glTF RH bone channels."""
    n_frames = int(fmat.shape[0])
    if n_frames == 0:
        return []
    n_cols = int(fmat.shape[1])
    attr_col = {int(a): i for i, a in enumerate(type95_attrs) if i < n_cols}
    if not all(a in attr_col for a in _ROOT_ATTRS):
        return []

    nodes = human.get('nodes') or []
    hbi = human.get('humanBoneIndex') or []
    masses = human.get('humanBoneMass') or []
    n_sk = len(nodes)
    if n_sk == 0 or not hbi:
        return []

    scale = float(human.get('scale', 1.0) or 1.0)
    upper_leg_twist = float(human.get('upperLegTwist', 1.0))
    leg_twist = float(human.get('legTwist', 0.0))
    arm_twist = float(human.get('armTwist', 1.0))
    forearm_twist = float(human.get('foreArmTwist', 0.0))

    # Map Humanoid skeleton nodes -> postmodel glTF node index via path CRC
    sk_to_gltf: dict[int, int] = {}
    for si, nd in enumerate(nodes):
        crc = int(nd['crc'])
        gidx = crc_to_idx.get(str(crc))
        if gidx is None and nd.get('path'):
            path_crc = zlib.crc32(str(nd['path']).encode('utf-8')) & 0xFFFFFFFF
            gidx = crc_to_idx.get(str(path_crc))
        if gidx is not None:
            sk_to_gltf[si] = gidx

    def _eval_angle(ax: dict, attr: int | None, ci: int) -> np.ndarray:
        if attr is None or attr not in attr_col:
            return np.zeros(n_frames, dtype=np.float64)
        m = fmat[:, attr_col[attr]].astype(np.float64)
        mn = float(ax['min'][ci])
        mx = float(ax['max'][ci])
        sgn = float(ax['sgn'][ci])
        ang = np.where(m >= 0.0, m * mx, -m * mn)
        return ang * sgn

    # Twist distribution rules matching Unity Mecanim:
    #   upper bone retains twist_weight; child bone absorbs (1 - twist_weight)
    twist_scale = {
        1: upper_leg_twist,
        2: upper_leg_twist,
        3: leg_twist,
        4: leg_twist,
        14: arm_twist,
        15: arm_twist,
        16: forearm_twist,
        17: forearm_twist,
    }
    twist_inherit = {
        3: (1, 65, 1.0 - upper_leg_twist),
        4: (2, 76, 1.0 - upper_leg_twist),
        5: (3, 67, 1.0 - leg_twist),
        6: (4, 78, 1.0 - leg_twist),
        16: (14, 89, 1.0 - arm_twist),
        17: (15, 98, 1.0 - arm_twist),
        18: (16, 91, 1.0 - forearm_twist),
        19: (17, 100, 1.0 - forearm_twist),
    }

    rest_t = [np.asarray(nd['t'], dtype=np.float64) for nd in nodes]
    rest_q = [np.asarray(nd['q'], dtype=np.float64) for nd in nodes]
    local_q: list[np.ndarray] = [np.broadcast_to(q, (n_frames, 4)).copy() for q in rest_q]
    driven_si: set[int] = set()

    for hi, (ax_x, ax_y, ax_z) in _HUMAN_MUSCLE_ATTRS.items():
        if hi >= len(hbi):
            continue
        si = int(hbi[hi])
        if si < 0 or si >= n_sk:
            continue
        ax = nodes[si].get('axes')
        if not ax:
            continue
        rx = _eval_angle(ax, ax_x, 0)
        if hi in twist_scale:
            rx = rx * twist_scale[hi]
        if hi in twist_inherit:
            parent_hi, parent_attr, weight = twist_inherit[hi]
            if weight != 0.0 and parent_hi < len(hbi):
                psi = int(hbi[parent_hi])
                pax = nodes[psi].get('axes') if 0 <= psi < n_sk else None
                if pax:
                    rx = rx + _eval_angle(pax, parent_attr, 0) * weight
        ry = _eval_angle(ax, ax_y, 1)
        rz = _eval_angle(ax, ax_z, 2)
        qm = _qmul(_qmul(_qaxis(rz, 2), _qaxis(ry, 1)), _qaxis(rx, 0))
        pre = np.asarray(ax['preQ'], dtype=np.float64)
        post_conj = _qconj(np.asarray(ax['postQ'], dtype=np.float64))
        local_q[si] = _qmul(_qmul(pre, qm), post_conj)
        driven_si.add(si)

    # Vectorized FK in Unity LH space to compute pose Center-of-Mass & torso orientation
    wp: list[np.ndarray] = [np.zeros((n_frames, 3), dtype=np.float64) for _ in range(n_sk)]
    wq: list[np.ndarray] = [np.zeros((n_frames, 4), dtype=np.float64) for _ in range(n_sk)]
    for i in range(n_sk):
        p = int(nodes[i]['parent'])
        if p < 0 or p >= i:
            wp[i] = np.broadcast_to(rest_t[i], (n_frames, 3)).copy()
            wq[i] = local_q[i]
        else:
            wp[i] = wp[p] + _qrot(wq[p], rest_t[i])
            wq[i] = _qmul(wq[p], local_q[i])

    # Solve Hips (humanBoneIndex[0]) from RootT/RootQ + pose Center-of-Mass
    si_hips = int(hbi[0]) if len(hbi) > 0 else -1
    hips_pos_gltf: np.ndarray | None = None
    hips_rot_gltf: np.ndarray | None = None
    if 0 <= si_hips < n_sk:
        com = np.zeros((n_frames, 3), dtype=np.float64)
        total_mass = 0.0
        for hi, m in enumerate(masses):
            if hi >= len(hbi) or m <= 0.0:
                continue
            si = int(hbi[hi])
            if si < 0 or si >= n_sk:
                continue
            total_mass += m
            ax = nodes[si].get('axes')
            if ax and ax.get('length', 0.0):
                post = np.asarray(ax['postQ'], dtype=np.float64)
                half_len = np.array([0.5 * float(ax['length']), 0.0, 0.0], dtype=np.float64)
                mid = wp[si] + _qrot(_qmul(wq[si], post), half_len)
            else:
                mid = wp[si]
            com += m * mid
        if total_mass > 0.0:
            com /= total_mass

        si_lt = int(hbi[1]) if len(hbi) > 1 else -1
        si_rt = int(hbi[2]) if len(hbi) > 2 else -1
        si_la = int(hbi[14]) if len(hbi) > 14 else -1
        si_ra = int(hbi[15]) if len(hbi) > 15 else -1
        if min(si_lt, si_rt, si_la, si_ra) >= 0:
            right_v = (wp[si_rt] + wp[si_ra]) - (wp[si_lt] + wp[si_la])
            up_v = (wp[si_la] + wp[si_ra]) - (wp[si_lt] + wp[si_rt])
            up_norm = np.linalg.norm(up_v, axis=1, keepdims=True)
            up_v = up_v / np.where(up_norm > 1e-8, up_norm, 1.0)
            fwd_v = np.cross(right_v, up_v)
            fwd_norm = np.linalg.norm(fwd_v, axis=1, keepdims=True)
            fwd_v = fwd_v / np.where(fwd_norm > 1e-8, fwd_norm, 1.0)
            right_v = np.cross(up_v, fwd_v)
            right_norm = np.linalg.norm(right_v, axis=1, keepdims=True)
            right_v = right_v / np.where(right_norm > 1e-8, right_norm, 1.0)
            com_q = _mat3_to_quat(right_v, up_v, fwd_v)
        else:
            com_q = np.broadcast_to(np.array([0.0, 0.0, 0.0, 1.0], dtype=np.float64), (n_frames, 4))

        rt = np.stack(
            [fmat[:, attr_col[7]], fmat[:, attr_col[8]], fmat[:, attr_col[9]]],
            axis=-1,
        ).astype(np.float64) * scale
        rq = np.stack(
            [fmat[:, attr_col[10]], fmat[:, attr_col[11]], fmat[:, attr_col[12]], fmat[:, attr_col[13]]],
            axis=-1,
        ).astype(np.float64)
        rq_norm = np.linalg.norm(rq, axis=1, keepdims=True)
        rq = rq / np.where(rq_norm > 1e-8, rq_norm, 1.0)

        delta_q = _qmul(rq, _qconj(com_q))
        hips_q = _qmul(delta_q, rest_q[si_hips])
        hips_p = rt + _qrot(delta_q, wp[si_hips] - com)

        # Unity LH -> glTF RH
        hips_pos_gltf = hips_p.astype(np.float32)
        hips_pos_gltf[:, 0] *= -1.0
        hips_rot_gltf = hips_q.astype(np.float32)
        hips_rot_gltf[:, 1] *= -1.0
        hips_rot_gltf[:, 2] *= -1.0
        r_norms = np.linalg.norm(hips_rot_gltf, axis=1, keepdims=True)
        hips_rot_gltf /= np.where(r_norms > 1e-8, r_norms, 1.0)

    channels_out: list[tuple[int, str, np.ndarray, bool]] = []

    def _push(node_idx: int, kind: str, data: np.ndarray) -> None:
        if (node_idx, kind) in existing_targets:
            return
        existing_targets.add((node_idx, kind))
        if collapse_allowed and data.shape[0] > 2:
            span = float(np.max(np.max(data, axis=0) - np.min(data, axis=0)))
            if span < 1e-6:
                channels_out.append((node_idx, kind, np.stack([data[0], data[-1]], axis=0), True))
                return
        channels_out.append((node_idx, kind, data, False))

    if 0 <= si_hips < n_sk and si_hips in sk_to_gltf and hips_pos_gltf is not None and hips_rot_gltf is not None:
        gidx = sk_to_gltf[si_hips]
        _push(gidx, 'translation', hips_pos_gltf)
        _push(gidx, 'rotation', hips_rot_gltf)

    for si in sorted(driven_si):
        gidx = sk_to_gltf.get(si)
        if gidx is None:
            continue
        rot = local_q[si].astype(np.float32)
        rot[:, 1] *= -1.0
        rot[:, 2] *= -1.0
        norms = np.linalg.norm(rot, axis=1, keepdims=True)
        rot /= np.where(norms > 1e-8, norms, 1.0)
        _push(gidx, 'rotation', rot)

    return channels_out
