"""Contact layers for one switch configuration. Mesh paths, not part names, own skinning."""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np

from .mesh_ops import LoadedPartMesh, load_part_mesh, project_weights_nearest_vertices
from .postprocess import _EXISTING_CLOTH_RE, _LEG_BONE_RE, clamp_top4_and_normalize


_ARM_BONE_RE = re.compile(r'(?:upperarm|forearm|hand|clavicle|wrist|finger|elbow|shoulder|arm)', re.I)
_NON_SKIRT_TRIM_RE = re.compile(
    r'(?:sleeve|xiuzi|arm|hand|glove|kuzi|pant|short|underwear|panty|bra|skin|body|siwa|stocking|sock|shoe|boot|hair|head|face|eye|weapon|hat|ear|tail)',
    re.I,
)


def _share(mesh, paths):
    cols = np.array([p in paths for p in mesh.bone_paths] + [False])
    idx = mesh.skin_indices
    return (mesh.skin_weights * cols[np.where((idx >= 0) & (idx < len(cols)-1), idx, -1)]).sum(axis=1)


def _switches(part):
    return dict(re.findall(r'(\$\w+)\s*==\s*(-?\d+)', part.get('visibleExpr') or ''))


def resolve_outfit(root: Path, parts: list[dict], primary: LoadedPartMesh, post: dict,
                   up: int, waist: float, sync: bool, defaults: dict[str, str] | None = None,
                   garment_type: str = 'skirt'):
    """Find limb samples, same-side panels and trim within reach of the selected fabric."""
    target = next(p for p in parts if p['id'] == primary.part_id)
    switches = _switches(target)
    param_defaults = defaults or {}
    aliases = {}
    for part in parts:
        if part['lodLevel'] != primary.lod_level:
            continue
        p_sw = _switches(part)
        if any(k in switches and switches[k] != v for k, v in p_sw.items()):
            continue
        if param_defaults and any(k not in switches and param_defaults.get(k, '0') != v for k, v in p_sw.items()):
            continue
        aliases.setdefault(part['meshPath'], []).append(part)
    cloth = {p for p in primary.bone_paths if _EXISTING_CLOTH_RE.search(p.split('/')[-1])}
    selected = post['selectedOrigMask']
    src = primary.vertices[selected]
    if not len(src):
        raise ValueError('No movable cloth vertices in selected region')
    if garment_type == 'sleeve':
        # For wide sleeves, report nearby body/torso contact layers without taking over skirt/leg parts.
        layers = []
        for path, options in aliases.items():
            if path == primary.mesh_rel_path:
                continue
            item = options[0]
            mesh = load_part_mesh(root, item)
            pts = mesh.vertices
            if not len(pts) or mesh.coordinate != primary.coordinate:
                continue
            near = np.all((pts >= src.min(0) - 0.08) & (pts <= src.max(0) + 0.08), axis=1)
            if not near.any():
                continue
            arm_share = _share(mesh, {p for p in mesh.bone_paths if re.search(r'arm|hand|clavicle|spine', p.split('/')[-1], re.I)})
            if arm_share[near].mean() > 0.15:
                layers.append(dict(
                    partId=item['id'],
                    aliases=[p['id'] for p in options],
                    meshPath=path,
                    role='body',
                    sharedBones=[],
                    affectedVertices=0,
                ))
        return layers, [], None
    layers, transfers, body = [], [], []
    for path, options in aliases.items():
        if path == primary.mesh_rel_path:
            continue
        item = options[0]
        mesh = load_part_mesh(root, item)
        pts = mesh.vertices
        if not len(pts) or mesh.coordinate != primary.coordinate:
            continue
        near = np.all((pts >= src.min(0)-0.08) & (pts <= src.max(0)+0.08), axis=1)
        if not near.any():
            continue
        shared = cloth.intersection(mesh.bone_paths)
        follow = _share(mesh, shared)
        legs = _share(mesh, {p for p in mesh.bone_paths if _LEG_BONE_RE.search(p.split('/')[-1])})
        arms = _share(mesh, {p for p in mesh.bone_paths if _ARM_BONE_RE.search(p.split('/')[-1])})
        # Distinguish real bilateral body/stocking limbs from single-side hanging skirt ribbons/tassels.
        long_leg = (legs > .35) & (pts[:, up] < src[:, up].min() - .15)
        h_axes = [a for a in (0, 1, 2) if a != up]
        bilateral_body = (
            float(pts[:, up].min()) < float(src[:, up].min()) - 0.35
            or (len(pts) >= 4000 and float(pts[:, h_axes[0]].min()) < -0.04 and float(pts[:, h_axes[0]].max()) > 0.04)
        )
        is_arm_or_non_skirt = (
            float(arms.mean()) > 0.10
            or float((arms > 0.25).mean()) > 0.08
            or bool(_NON_SKIRT_TRIM_RE.search(str(item.get('id') or '')))
        )
        if long_leg.sum() >= 20 and bilateral_body and not shared:
            role = 'body'
            body.append(pts[legs > .35])
        elif (follow[near] > .05).sum() >= 10:
            role = 'outer' if pts[:, up].max() > waist + .10 else 'lining'
        elif legs[near].mean() > .04 and (bilateral_body or len(pts) > len(src) * 0.65):
            role = 'inner'
        elif len(pts) < len(src) * .65 and not is_arm_or_non_skirt and float(legs.mean()) <= 0.35:
            role = 'trim'
        else:
            continue
        row = dict(partId=item['id'], aliases=[p['id'] for p in options], meshPath=path,
                   role=role, sharedBones=sorted(shared), affectedVertices=0)
        layers.append(row)
        if not sync or role not in ('outer', 'lining', 'trim'):
            continue
        # Never take over sleeves, shorts, or rigid coat pockets.
        # For outer coats, only gently blend shared-skirt-bone fabric very close to the skirt;
        # for skirt-attached hanging trim/tassels, move the entire hanging strip coherently with the skirt!
        anchors = {p for p in primary.bone_paths if re.search(r'pelvis|spine|waist', p.split('/')[-1], re.I)}
        if role == 'trim':
            # Hanging tassel/ribbon attached near the skirt: sync the whole strip smoothly below waist
            # (never cut across its middle by a tiny gap threshold, which tears a hanging tassel in two).
            attached_to_skirt = float(pts[:, up].max()) >= waist - 0.12
            if not attached_to_skirt:
                continue
            ids = np.flatnonzero(pts[:, up] < waist)
            if not len(ids):
                continue
            # Smoothly blend from 0 at waist to 1 below waist - 0.05 so attachment knot stays anchored
            blend = np.clip((waist - pts[ids, up]) / 0.05, 0.0, 1.0).astype(np.float32)
            valid = blend > 0.02
            ids, mix = ids[valid], blend[valid, None]
            if not len(ids):
                continue
            paths = list(dict.fromkeys(mesh.bone_paths + post['bonePaths']))
            remap = np.array([paths.index(p) for p in post['bonePaths']])
            dense = np.zeros((len(src), len(paths)), np.float32)
            np.add.at(dense, (np.arange(len(src))[:, None], remap[post['skinIndices'][selected]]),
                      post['skinWeights'][selected])
            projected = project_weights_nearest_vertices(src, dense, pts[ids], k_neighbors=4)
            original = np.zeros_like(projected)
            np.add.at(original, (np.arange(len(ids))[:, None], mesh.skin_indices[ids]), mesh.skin_weights[ids])
            w, i = mesh.skin_weights.copy(), mesh.skin_indices.copy()
            w[ids], i[ids] = clamp_top4_and_normalize(original * (1 - mix) + projected * mix)
        else:
            # Exact shared-cloth-rig substitution for outer coats / linings:
            # Once a layer shares official skirt/cloth bones with the target panel, replace ALL of
            # its lower-hem cloth bones (e.g. L/R_skirtA/B/C_01..03, M_skirtD_01..02) with projected
            # AutoCloth weights so the coat hem moves in 100% lockstep without splitting across chains,
            # while leaving 100% of upper-body / sleeve / arm / rigid-pocket bone weights untouched!
            mesh_cloth = {p for p in mesh.bone_paths if _EXISTING_CLOTH_RE.search(p.split('/')[-1])}
            cloth_follow = _share(mesh, mesh_cloth)
            ids = np.flatnonzero((cloth_follow > .02) & (pts[:, up] < waist + 0.10))
            if not len(ids):
                continue
            nearest = project_weights_nearest_vertices(src, src, pts[ids], k_neighbors=1)
            gap = np.linalg.norm(pts[ids] - nearest, axis=1)
            valid = gap < 0.30
            ids = ids[valid]
            if not len(ids):
                continue
            paths = list(dict.fromkeys(mesh.bone_paths + post['bonePaths']))
            remap = np.array([paths.index(p) for p in post['bonePaths']])
            dense = np.zeros((len(src), len(paths)), np.float32)
            np.add.at(dense, (np.arange(len(src))[:, None], remap[post['skinIndices'][selected]]),
                      post['skinWeights'][selected])
            projected = project_weights_nearest_vertices(src, dense, pts[ids], k_neighbors=6)
            original = np.zeros_like(projected)
            np.add.at(original, (np.arange(len(ids))[:, None], mesh.skin_indices[ids]), mesh.skin_weights[ids])
            cloth_cols = np.array([p in mesh_cloth for p in paths], dtype=bool)
            cloth_mass = original[:, cloth_cols].sum(axis=1, keepdims=True)
            original[:, cloth_cols] = 0.0
            combined = original + projected * cloth_mass
            w, i = mesh.skin_weights.copy(), mesh.skin_indices.copy()
            w[ids], i[ids] = clamp_top4_and_normalize(combined)
        mask = np.zeros(len(pts), bool)
        mask[ids] = True
        row['affectedVertices'] = len(ids)
        transfers.append(dict(partId=mesh.part_id, lodLevel=mesh.lod_level, bonePaths=paths,
                              skinWeights=w, skinIndices=i, selectedOrigMask=mask, affectedVertices=len(ids)))
    return layers, transfers, np.vstack(body) if body else None
