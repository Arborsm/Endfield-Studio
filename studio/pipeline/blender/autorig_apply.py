"""Apply a solved Auto-Rig & Auto-Weight cloth solution into an EFF Format 3 package via Blender + EFF_Blender.

Run:
blender -b -noaudio --python studio/pipeline/blender/autorig_apply.py -- <solution_json> <out_staging_dir> [report_json]
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.pipeline.blender.runtime import (  # noqa: E402
    ensure_eff_addon,
    import_eff_package,
    scene_rig_armatures,
)


def compute_capsule_collider_basis(
    bone_native_world: np.ndarray,
    point_a: np.ndarray,
    point_b: np.ndarray,
    radius_a: float,
    radius_b: float,
) -> tuple[np.ndarray, float, float, float]:
    """Compute bone-local ``matrix_basis`` for a centered EFF capsule collider.

    ``EFF_Blender`` maps Unity capsule axis ``+Y`` to Blender local ``+Z`` via
    ``unity_transform_matrix_to_blender_basis()`` and stores transforms in the
    parent bone's native frame (``matrix_basis``), not world space.  For a
    tapered centered capsule (``aligned_on_center=True``), the ``start`` cap
    (``radius_a``) sits at ``+start_distance`` and the ``end`` cap
    (``radius_b``) sits at ``-end_distance``, so the geometric center is
    shifted by ``0.5 * (radius_a - radius_b) * u`` toward ``point_a``.
    """
    bw = np.asarray(bone_native_world, dtype=np.float64).reshape(4, 4)
    pa = np.asarray(point_a, dtype=np.float64).reshape(3)
    pb = np.asarray(point_b, dtype=np.float64).reshape(3)
    ra = float(radius_a)
    rb = float(radius_b)
    # Point local +Z from end cap (pb, rb) toward start cap (pa, ra).
    axis = pa - pb
    span = float(np.linalg.norm(axis))
    if span < abs(ra - rb) + 0.005:
        rb = ra
    u = (axis / span) if span > 1e-6 else np.array([0.0, 0.0, 1.0], dtype=np.float64)
    center = 0.5 * (pa + pb) + 0.5 * (ra - rb) * u
    x_hint = np.array([1.0, 0.0, 0.0], dtype=np.float64)
    if abs(float(np.dot(u, x_hint))) > 0.999:
        x_hint = np.array([0.0, 1.0, 0.0], dtype=np.float64)
    y_axis = np.cross(u, x_hint)
    y_axis /= np.linalg.norm(y_axis)
    x_axis = np.cross(y_axis, u)
    x_axis /= np.linalg.norm(x_axis)
    rot = np.column_stack((x_axis, y_axis, u))
    target_rig_mat = np.eye(4, dtype=np.float64)
    target_rig_mat[:3, :3] = rot
    target_rig_mat[:3, 3] = center
    basis_mat = np.linalg.inv(bw) @ target_rig_mat
    return basis_mat, span, ra, rb


def _fit_mesh_to_blender_transform(
    eff_verts: np.ndarray,
    bl_verts: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, float]:
    """Fit exact 3x3 orthogonal/affine transform (R, t) mapping EFFMESH coords -> Blender coords."""
    if len(eff_verts) == len(bl_verts) and len(eff_verts) >= 4:
        step = max(1, len(eff_verts) // 512)
        src = eff_verts[::step]
        dst = bl_verts[::step]
        # Solve src @ R.T + t = dst via least squares
        aug = np.hstack([src, np.ones((len(src), 1), dtype=np.float64)])
        sol, *_ = np.linalg.lstsq(aug, dst, rcond=None)
        mat = sol[:3, :].T  # (3, 3)
        trans = sol[3, :]   # (3,)
        pred = src @ mat.T + trans[None, :]
        err = float(np.max(np.linalg.norm(pred - dst, axis=1)))
        if err < 5e-3:
            return mat, trans, err
    # Fallback: identity (Blender EFFMESH import preserves local coords on matching coordinate space)
    return np.eye(3, dtype=np.float64), np.zeros(3, dtype=np.float64), 0.0


def _apply_native_field(group: Any, path: str, value: float | int | bool) -> None:
    # field.path is JSON, not the dotted label. Use the installed add-on's
    # setter so missing fields fail the export rather than silently default.
    from EFF_Blender.eiem_physics_native import set_native_number
    set_native_number(group, path, value)


def _find_bone_in_rig(rig: Any, bone_path: str) -> Any | None:
    """Locate a Blender Bone in ``rig.data.bones`` by full EFF path or leaf name."""
    clean = str(bone_path or '').strip().strip('/')
    if not clean:
        return None
    leaf = clean.rsplit('/', 1)[-1]
    # 1. Exact eiem_path match stored by EFF_Blender
    for b in rig.data.bones:
        bpath = str(b.get('eiem_path') or b.get('eiem_bone_path') or '').strip().strip('/')
        if bpath and bpath.lower() == clean.lower():
            return b
    # 2. Exact Blender bone name match
    if leaf in rig.data.bones:
        return rig.data.bones[leaf]
    low = leaf.lower()
    for b in rig.data.bones:
        if b.name.lower() == low:
            return b
    return None


def _match_mesh_object(part_id: str, mesh_id: str, expected_verts: int) -> Any | None:
    """Locate the imported Blender mesh object corresponding to a Workshop part."""
    import bpy

    clean_part = part_id.strip()
    short_part = clean_part[4:] if clean_part.startswith('Part') else clean_part
    candidates = [o for o in bpy.data.objects if o.type == 'MESH']

    # 1. Exact eiem_part_section or eiem_section match
    for obj in candidates:
        ps = str(obj.get('eiem_part_section') or '')
        ms = str(obj.data.get('eiem_section') or '')
        if ps == clean_part or ps == short_part or (mesh_id and ms == mesh_id):
            return obj
    # 2. Name contains part / mesh identifier with matching vertex count
    for obj in candidates:
        if len(obj.data.vertices) == expected_verts and (
            short_part.lower() in obj.name.lower()
            or (mesh_id and mesh_id.lower() in obj.name.lower())
        ):
            return obj
    # 3. Any mesh with matching vertex count if unique
    exact_v = [o for o in candidates if len(o.data.vertices) == expected_verts]
    if len(exact_v) == 1:
        return exact_v[0]
    return None


def _write_weights_to_blender_mesh(
    obj: Any,
    bone_paths: list[str],
    skin_weights: np.ndarray,
    skin_indices: np.ndarray,
    affected_mask: np.ndarray | None,
    rig: Any,
) -> int:
    """Overwrite vertex group weights on affected vertices of ``obj`` with Top-4 solved weights."""
    # Map each bone_path -> Blender vertex group name (actual bone name in rig)
    path_to_vg_name: dict[int, str] = {}
    vgs = {g.name: g for g in obj.vertex_groups}
    for bi, bpath in enumerate(bone_paths):
        bone = _find_bone_in_rig(rig, bpath)
        vg_name = bone.name if bone is not None else bpath.rsplit('/', 1)[-1]
        path_to_vg_name[bi] = vg_name
        if vg_name not in vgs:
            vgs[vg_name] = obj.vertex_groups.new(name=vg_name)

    n_bl = len(obj.data.vertices)
    n_sol = len(skin_weights)
    if n_bl != n_sol:
        raise RuntimeError(
            f'Vertex count mismatch on {obj.name}: blender={n_bl}, solved={n_sol}'
        )

    if affected_mask is None:
        target_indices = list(range(n_bl))
    else:
        target_indices = [int(i) for i in np.flatnonzero(affected_mask)]

    if not target_indices:
        return 0

    # Clear existing group assignments on affected vertices first so no stale thigh weights survive
    for vg in obj.vertex_groups:
        try:
            vg.remove(target_indices)
        except RuntimeError:
            pass

    # Batch by bone index for speed
    for k in range(4):
        idx_col = skin_indices[target_indices, k]
        wt_col = skin_weights[target_indices, k]
        for vi, bi, wt in zip(target_indices, idx_col.tolist(), wt_col.tolist()):
            if wt <= 1e-5:
                continue
            vg_name = path_to_vg_name.get(bi)
            if vg_name:
                vgs[vg_name].add([vi], float(wt), 'ADD')
    # Update eiem_vertex_group_bone_paths_json and clear any stale snapshot-reuse pointer
    # so EFF_Blender builds a fresh skin snapshot including the newly weighted cloth bones.
    for stale_key in ('eiem_author_package', 'eiem_snapshot_cache'):
        if stale_key in obj:
            del obj[stale_key]
    raw_vg_map = obj.get('eiem_vertex_group_bone_paths_json')
    try:
        vg_map = json.loads(str(raw_vg_map)) if raw_vg_map else {}
        if not isinstance(vg_map, dict):
            vg_map = {}
    except (TypeError, ValueError):
        vg_map = {}
    for bi, vg_name in path_to_vg_name.items():
        bone = _find_bone_in_rig(rig, bone_paths[bi])
        if bone is not None:
            # Build exact EFF skeleton path from Blender hierarchy
            chain = []
            cur = bone
            while cur is not None:
                ep = str(cur.get('eiem_path') or '').strip()
                if ep:
                    chain.append(ep)
                    break
                chain.append(cur.name)
                cur = cur.parent
            full_path = '/'.join(reversed(chain))
            vg_map[vg_name] = full_path
    obj['eiem_vertex_group_bone_paths_json'] = json.dumps(vg_map, separators=(',', ':'))
    return len(target_indices)


def main(argv: list[str] | None = None) -> int:
    import bpy
    from mathutils import Matrix, Vector

    ensure_eff_addon()
    import EFF_Blender.eiem_blender_addon as addon
    import EFF_Blender.eiem_physics_authoring as author

    if argv is None:
        args = sys.argv[sys.argv.index('--') + 1 :] if '--' in sys.argv else []
    else:
        args = list(argv)
    if len(args) < 2:
        raise SystemExit(
            'usage: studio/pipeline/blender/autorig_apply.py -- '
            '<solution_json> <out_staging_dir> [report_json]'
        )

    started = time.time()
    sol_path = Path(args[0]).resolve()
    out_dir = Path(args[1]).resolve()
    report_path: Path | None = None
    official_source: Path | None = None
    i = 2
    while i < len(args):
        tok = args[i]
        if tok == '--official-source' and i + 1 < len(args):
            official_source = Path(args[i + 1]).resolve()
            i += 2
        elif report_path is None and not tok.startswith('--'):
            report_path = Path(tok).resolve()
            i += 1
        else:
            i += 1

    solution = json.loads(sol_path.read_text(encoding='utf-8'))
    pkg_dir = Path(solution['packageDir']).resolve()
    weights_npz = Path(solution['weightsNpz']).resolve()
    rig_spec = solution['rig']
    collider_specs = solution.get('colliders') or []
    physics_params = solution.get('physicsParams') or {}
    lods_spec = solution.get('lods') or []

    # 1. Import full EFF package cleanly into Blender
    import_eff_package(pkg_dir, clean=True, include_physics=True)
    bpy.context.view_layer.update()

    armatures = scene_rig_armatures(bpy)
    if not armatures and official_source is not None and official_source.is_dir():
        # Ordinary EFF Mod packages omit [Skeleton*] when reusing the vanilla skeleton.
        # Import the official character armature first, discard official visual meshes, then re-import the Mod.
        import_eff_package(official_source, clean=True, include_physics=False)
        bpy.context.view_layer.update()
        for obj in list(bpy.data.objects):
            if obj.type == 'MESH':
                bpy.data.objects.remove(obj, do_unlink=True)
        import_eff_package(pkg_dir, clean=False, include_physics=True)
        bpy.context.view_layer.update()
        armatures = scene_rig_armatures(bpy)
        if armatures:
            shared_rig = armatures[0]
            for obj in bpy.data.objects:
                if obj.type != 'MESH':
                    continue
                mod = next((m for m in obj.modifiers if m.type == 'ARMATURE'), None)
                if mod is None:
                    mod = obj.modifiers.new('Armature', 'ARMATURE')
                mod.object = shared_rig
    if not armatures:
        raise RuntimeError(
            f'No armature imported from EFF package ({pkg_dir}) and no official source found ({official_source})'
        )
    rig = armatures[0]
    rig.hide_set(False)
    bpy.context.view_layer.objects.active = rig

    # 2. Remove any previous EFF_AutoCloth_* / EFF_AutoCol_* helper objects & bones (idempotent!)
    group_prefix = 'EFF_AutoCloth_'
    col_prefix = 'EFF_AutoCol_'
    for obj in list(bpy.data.objects):
        if obj.name.startswith(group_prefix) or obj.name.startswith(col_prefix):
            bpy.data.objects.remove(obj, do_unlink=True)
        elif hasattr(obj, 'eiem_physics') and obj.eiem_physics.kind in ('GROUP', 'COLLIDER'):
            if obj.eiem_physics.label.startswith(group_prefix) or obj.eiem_physics.label.startswith(col_prefix):
                bpy.data.objects.remove(obj, do_unlink=True)

    # Fit exact coordinate transform from EFFMESH space -> Blender rig local space using LOD0 mesh
    lod0_spec = lods_spec[0]
    lod0_obj = _match_mesh_object(
        str(lod0_spec['partId']),
        str(solution.get('meshId') or ''),
        int(lod0_spec['vertexCount']),
    )
    if lod0_obj is None:
        raise RuntimeError(f"Could not locate imported Blender mesh for part {lod0_spec['partId']}")

    # Decode original EFFMESH vertices to compute exact EFF -> Blender rig space transform
    from studio.core.effmesh_io import decode_effmesh_fast
    from studio.core.effres import read_mesh_resource_meta

    lod0_mesh_file = pkg_dir / str(lod0_spec['meshPath'])
    meta0 = read_mesh_resource_meta(lod0_mesh_file)
    with lod0_mesh_file.open('rb') as f:
        f.seek(meta0.author_offset)
        dec0 = decode_effmesh_fast(f.read(meta0.author_bytes))
    eff_verts0 = np.asarray(dec0['vertices'], dtype=np.float64).reshape(-1, 3)

    rig_inv = rig.matrix_world.inverted()
    mw0 = lod0_obj.matrix_world
    bl_verts0 = np.array(
        [tuple(rig_inv @ (mw0 @ v.co)) for v in lod0_obj.data.vertices],
        dtype=np.float64,
    )
    mat_r, vec_t, fit_err = _fit_mesh_to_blender_transform(eff_verts0, bl_verts0)

    def _to_rig_vec(pt: list[float]) -> Vector:
        p = np.asarray(pt, dtype=np.float64) @ mat_r.T + vec_t
        return Vector((float(p[0]), float(p[1]), float(p[2])))

    # 3. Edit Armature: remove stale EFF_AutoCloth_* bones, then add new custom cloth bones
    bpy.context.view_layer.objects.active = rig
    rig.select_set(True)
    bpy.ops.object.mode_set(mode='EDIT')
    ebones = rig.data.edit_bones
    for eb in list(ebones):
        if eb.name.startswith(group_prefix):
            ebones.remove(eb)

    parent_bone_obj = _find_bone_in_rig(rig, str(rig_spec.get('parentBonePath') or ''))
    parent_eb = ebones.get(parent_bone_obj.name) if parent_bone_obj is not None else None
    if parent_eb is None:
        # Fallback to first bone containing pelvis
        parent_eb = next((b for b in ebones if 'pelvis' in b.name.lower()), ebones[0] if len(ebones) else None)

    created_bone_names: list[str] = []
    created_by_path: dict[str, Any] = {}
    for bspec in rig_spec.get('bones') or []:
        bname = str(bspec['name'])
        bpath = str(bspec['path'])
        ppath = str(bspec.get('parentPath') or '')
        head_v = _to_rig_vec(bspec['head'])
        tail_v = _to_rig_vec(bspec['tail'])
        if (tail_v - head_v).length < 1e-4:
            tail_v = head_v + Vector((0.0, 0.0, -0.03))
        eb = ebones.new(bname)
        eb.head = head_v
        eb.tail = tail_v
        eb.roll = 0.0
        eb.use_deform = True
        par = created_by_path.get(ppath)
        if par is None and ppath:
            existing_par = _find_bone_in_rig(rig, ppath)
            if existing_par is not None:
                par = ebones.get(existing_par.name)
        if par is None:
            par = parent_eb
        if par is not None:
            eb.parent = par
            eb.use_connect = False
        created_by_path[bpath] = eb
        created_bone_names.append(eb.name)

    bpy.ops.object.mode_set(mode='OBJECT')
    bpy.context.view_layer.update()

    # 4. Write solved vertex weights onto LOD0..LOD3 Blender meshes
    updated_lods: list[dict[str, Any]] = []
    with np.load(weights_npz, allow_pickle=True) as npz:
        for idx, lspec in enumerate(lods_spec):
            target_obj = lod0_obj if idx == 0 else _match_mesh_object(
                str(lspec['partId']), str(lspec['meshId']), int(lspec['vertexCount'])
            )
            if target_obj is None:
                raise RuntimeError(f"Missing mesh: {lspec['partId']}")
            w_arr = np.asarray(npz[lspec['weightsKey']], dtype=np.float32)
            i_arr = np.asarray(npz[lspec['indicesKey']], dtype=np.int32)
            b_paths = [str(x) for x in npz[lspec['bonePathsKey']].tolist()]
            sel_mask = np.asarray(npz[lspec['selectedKey']], dtype=bool)
            if any(entry['objectName'] == target_obj.name for entry in updated_lods):
                raise RuntimeError(f"Duplicate mesh: {target_obj.name}")
            changed_n = _write_weights_to_blender_mesh(
                target_obj, b_paths, w_arr, i_arr, sel_mask, rig
            )
            updated_lods.append({
                'partId': lspec['partId'],
                'objectName': target_obj.name,
                'lodLevel': lspec['lodLevel'],
                'changedVertices': changed_n,
            })

    # 5. Author EFFPHYS v5 BeyondBoneCloth group + fitted capsule colliders
    selection = [rig.data.bones[name] for name in created_bone_names if name in rig.data.bones]
    group = author.create_group(rig, selection, str(rig_spec.get('groupName') or 'EFF_AutoCloth_Group'))
    group.eiem_physics.gravity = float(physics_params.get('gravity', 9.8))
    group.eiem_physics.blendWeight = 1.0
    if 'nodeRadius' in physics_params:
        group.eiem_physics.node_radius = float(physics_params['nodeRadius'])

    # Configure native BeyondBoneCloth fields
    _apply_native_field(group, 'serializeData.connectionMode', int(rig_spec.get('connectionModeInt', 2)))
    _apply_native_field(group, 'serializeData.damping.value', float(physics_params.get('damping', 0.10)))
    _apply_native_field(
        group,
        'serializeData.angleRestorationConstraint.stiffness.value',
        float(physics_params.get('angleRestorationStiffness', 0.50)),
    )
    _apply_native_field(
        group,
        'serializeData.angleLimitConstraint.useAngleLimit',
        1 if physics_params.get('useAngleLimit', True) else 0,
    )
    _apply_native_field(
        group,
        'serializeData.angleLimitConstraint.limitAngle.value',
        float(physics_params.get('angleLimit', 45.0)),
    )
    _apply_native_field(
        group,
        'serializeData.inertiaConstraint.worldInertia',
        float(physics_params.get('worldInertia', 0.75)),
    )
    _apply_native_field(
        group,
        'serializeData.inertiaConstraint.localInertia',
        float(physics_params.get('localInertia', 0.75)),
    )
    _apply_native_field(group, 'serializeData.inertiaConstraint.teleportMode', 1)
    _apply_native_field(group, 'serializeData.colliderCollisionConstraint.mode', 1)
    _apply_native_field(
        group,
        'serializeData.colliderCollisionConstraint.friction',
        float(physics_params.get('colliderFriction', 0.05)),
    )
    _apply_native_field(
        group,
        'serializeData.colliderCollisionConstraint.limitDistance.value',
        float(physics_params.get('colliderLimitDistance', 0.05)),
    )
    author.rebuild_group(group)

    created_colliders: list[str] = []
    for cspec in collider_specs:
        col_bone = _find_bone_in_rig(rig, str(cspec.get('bonePath') or ''))
        if col_bone is None:
            raise RuntimeError(f"Missing collider bone: {cspec['bonePath']}")
        col_obj = author.create_collider(rig, col_bone, shape='CAPSULE', name=str(cspec['id']))
        pa = _to_rig_vec(cspec['pointA'])
        pb = _to_rig_vec(cspec['pointB'])
        bone_world = np.array(author.native_world(rig, col_bone), dtype=np.float64)
        basis_mat, span, ra, rb = compute_capsule_collider_basis(
            bone_world,
            np.array(pa, dtype=np.float64),
            np.array(pb, dtype=np.float64),
            float(cspec['radiusA']),
            float(cspec['radiusB']),
        )
        col_obj.matrix_basis = Matrix(basis_mat.tolist())
        p = col_obj.eiem_physics
        p.radius = ra
        p.end_radius = rb
        p.separate_radii = abs(ra - rb) > 1e-5
        p.span = span
        p.aligned_on_center = True
        author.rebuild_collider(p, bpy.context)
        group.eiem_physics.colliders.add().object = col_obj
        created_colliders.append(col_obj.name)

    # 6. Export ONLY the modified target mesh object(s) + new skeleton + new physics group.
    #    The host exporter surgically merges these freshly compiled Format 3 resources back into
    #    the original Mod package so all untouched parts, switches, materials, and textures stay
    #    100% byte-identical!
    updated_obj_names = {entry['objectName'] for entry in updated_lods}
    export_mesh_objs = [
        o for o in bpy.data.objects
        if o.type == 'MESH' and o.name in updated_obj_names
    ]
    if not export_mesh_objs:
        export_mesh_objs = [lod0_obj]
    for mobj in export_mesh_objs:
        # Ensure target mesh is visible AND detached from non-default switch state collections so
        # EFF_Blender's static export never classifies it into plan['hidden']. Original switch
        # bindings are preserved byte-identically by the surgical merge in exporter.py.
        for col in list(mobj.users_collection):
            if col != bpy.context.scene.collection:
                col.objects.unlink(mobj)
        if mobj.name not in bpy.context.scene.collection.objects:
            bpy.context.scene.collection.objects.link(mobj)
        mobj.hide_viewport = False
        mobj.hide_render = False
        try:
            mobj.hide_set(False)
        except RuntimeError:
            pass
        # Ensure every exported mesh carries an active Armature modifier bound to ``rig``
        # (packages that already bundle a [Skeleton*] file may import meshes without one).
        arm_mod = next((m for m in mobj.modifiers if m.type == 'ARMATURE'), None)
        if arm_mod is None:
            arm_mod = mobj.modifiers.new('Armature', 'ARMATURE')
        arm_mod.object = rig
        if len(mobj.data.materials) == 0:
            mat = bpy.data.materials.new(name=f'{mobj.name}_TempMat')
            mobj.data.materials.append(mat)
    bpy.context.view_layer.update()

    # Clear any imported v2/v3 control-program payloads from collections before partial export:
    # the host surgical merge preserves the original mod.ini interactions/switches byte-identically,
    # so partial export should only emit mesh + skeleton + physics resources.
    for col in bpy.data.collections:
        for stale_prop in ('eiem_controls_ini_json', 'eiem_control_program', 'eiem_controls_json'):
            if stale_prop in col:
                del col[stale_prop]

    # Stamp a dedicated AutoCloth 32-hex resource identity onto the armature so EFF_Blender
    # natively bakes non-colliding Format 3 section IDs ([SkeletonAutoClothRig],
    # [ResourcePhysics<32hex>]) and filenames into the binary .effres headers without colliding
    # with any original [ResourcePhysics] (hair/tail/cape) sections.
    rig.name = 'AutoClothRig'
    rig['eiem_physics_resource_id'] = 'a070c1074a070c1074a070c107400001'
    for stale_prop in ('eiem_skeleton_id', 'eiem_published_skeleton_id'):
        if stale_prop in rig:
            del rig[stale_prop]

    physics_groups = [group]

    out_dir.mkdir(parents=True, exist_ok=True)
    export_kwargs: dict[str, Any] = {
        'mesh_objects': export_mesh_objs,
        'armatures': [rig],
        'physics_objects': physics_groups,
        'lod_levels': sorted({int(e['lodLevel']) for e in updated_lods} or {0}),
        'include_switches': False,
        'effect_roots': [],
        'ignore_existing_ini': True,
    }
    if official_source is not None and official_source.is_dir():
        export_kwargs['source_baseline'] = str(official_source)
    from studio.pipeline.blender.export.resource_ids import preload_texture_template_patch

    with preload_texture_template_patch(getattr(addon, 'native_export', None)):
        export_result = addon.export_package(out_dir, **export_kwargs)

    report = {
        'ok': True,
        'packageDir': str(pkg_dir),
        'outDir': str(out_dir),
        'transformFitError': round(fit_err, 6),
        'createdBones': len(created_bone_names),
        'createdColliders': created_colliders,
        'physicsGroup': group.name,
        'connectionMode': rig_spec.get('connectionMode'),
        'updatedLods': updated_lods,
        'exportedMeshes': [
            {
                'objectName': o.name,
                'eiemSection': str(o.data.get('eiem_section') or ''),
                'eiemPartSection': str(o.get('eiem_part_section') or ''),
                'targetAsset': str(o.data.get('eiem_target_asset') or ''),
            }
            for o in export_mesh_objs
        ],
        'exportResult': str(export_result),
        'elapsedSeconds': round(time.time() - started, 2),
    }
    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print('AUTORIG_APPLY_OK ' + json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    main()
