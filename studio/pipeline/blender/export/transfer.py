"""Mesh transfer and pre-export preparation helpers for EFMI exports."""
from __future__ import annotations

from pathlib import Path
from typing import Any
import zlib


def normal_state_crc(mesh: Any) -> str:
    """Fingerprint Blender's evaluated corner normals matching EFF_Blender."""
    import numpy as np

    count = min(len(mesh.loops), len(mesh.corner_normals))
    indices = np.empty(len(mesh.loops), dtype=np.int32)
    normals = np.empty(len(mesh.corner_normals) * 3, dtype=np.float32)
    mesh.loops.foreach_get('vertex_index', indices)
    mesh.corner_normals.foreach_get('vector', normals)
    records = np.empty(count, dtype=[('vertex', '<u4'), ('normal', '<f4', (3,))])
    records['vertex'] = indices[:count]
    records['normal'] = normals.reshape(-1, 3)[:count]
    return '%08x' % (zlib.crc32(records) & 0xFFFFFFFF)


def record_normal_baseline(mesh: Any) -> str:
    """Store EFF_Blender's lossless-normal baseline CRC to preserve SourceNormal."""
    crc = normal_state_crc(mesh)
    mesh['eiem_normal_baseline_crc'] = crc
    return crc


def filter_unmodified_targets(
    bound: list[Any],
    target_token: Any,
    find_official: Any,
    switchable: dict[str, Any],
    coverage_by_obj: dict[str, float],
    overrides_by_obj: dict[str, bool],
) -> tuple[list[Any], list[dict[str, Any]]]:
    """Skip exporting single-draw targets whose geometry and material match vanilla.

    A reconstructed draw may intentionally have been expanded into several
    renderer-pass objects.  Those objects are one logical draw for this
    optimization: either all of them are skipped together, or all remain so
    the source renderer's material-pass structure stays intact.
    """
    bound_by_target: dict[str, list[Any]] = {}
    for obj in bound:
        bound_by_target.setdefault(target_token(obj), []).append(obj)
    skipped_unmodified_targets: list[dict[str, Any]] = []
    filtered_bound: list[Any] = []
    for token, objs in bound_by_target.items():
        logical_units: list[list[Any]] = []
        pass_groups: dict[str, list[Any]] = {}
        for obj in objs:
            group = obj.get('efmi_render_pass_group')
            if group:
                pass_groups.setdefault(str(group), []).append(obj)
            else:
                logical_units.append([obj])
        logical_units.extend(pass_groups.values())

        if len(logical_units) == 1:
            unit = logical_units[0]
            obj = next(
                (item for item in unit if not item.get('efmi_render_pass_primary')),
                unit[0],
            )
            off = find_official(token)
            has_variant_or_override = any(
                item.name in switchable
                or bool(item.get('efmi_colour_variable'))
                or bool(item.get('efmi_colour_conditions_json'))
                or bool(item.get('efmi_ttl_draw'))
                or bool(item.get('efmi_cutout_applied'))
                or overrides_by_obj.get(item.name, False)
                for item in unit
            )
            if (
                not obj.hide_render
                and not has_variant_or_override
                and len(obj.data.polygons) == len(off.data.polygons)
                and coverage_by_obj.get(obj.name, 0.0) >= 0.90
            ):
                skipped_unmodified_targets.append({
                    'target_token': token,
                    'object': obj.name,
                    'official_object': off.name,
                    'coverage': coverage_by_obj.get(obj.name, 0.0),
                })
                continue
        filtered_bound.extend(objs)
    if skipped_unmodified_targets:
        print(
            'SKIPPED_UNMODIFIED_TARGETS',
            len(skipped_unmodified_targets),
            [x['target_token'] for x in skipped_unmodified_targets],
        )
    return filtered_bound, skipped_unmodified_targets


def expand_renderer_material_passes(
    reconstructed: list[Any],
    components: dict[int, dict[str, Any]],
    official_by_component: dict[int, Any],
    switchable: dict[str, Any],
) -> tuple[list[Any], list[dict[str, Any]]]:
    """Expand repeated-last-submesh renderer materials into pass objects.

    Unity uses extra renderer materials (beyond the mesh's submesh count) as
    additional draws of the final submesh.  EFMI reconstruction produces one
    object per intercepted draw, while EFF Format 3 replaces a renderer with
    one material per Part.  Without these explicit pass objects, the second
    and later passes (for example transparent overlay/depth passes, not just
    hair) silently disappear in-game even though offline viewers still show
    the primary geometry.
    """
    from studio.pipeline.blender.export.materials import material_slot_for_object
    from studio.pipeline.blender.export.materials import renderer_material_pass_slots

    expanded: list[Any] = []
    reports: list[dict[str, Any]] = []
    for obj in reconstructed:
        expanded.append(obj)
        try:
            cid = int(obj.get('efmi_component', -1))
        except (TypeError, ValueError):
            continue
        entry = components.get(cid)
        off = official_by_component.get(cid)
        if entry is None or off is None:
            continue
        submesh_count = len(entry.get('official_submeshes') or [])
        material_count = len(off.material_slots)
        primary_slot = material_slot_for_object(obj, entry)
        pass_slots = renderer_material_pass_slots(
            submesh_count, material_count, primary_slot
        )
        if len(pass_slots) <= 1:
            continue

        group = f'{obj.name}#renderer-passes'
        obj['efmi_effective_material_slot'] = primary_slot
        obj['efmi_render_pass_group'] = group
        obj['efmi_render_pass_slot'] = primary_slot
        created: list[dict[str, Any]] = []
        for pass_slot in pass_slots[1:]:
            if pass_slot >= len(off.material_slots):
                continue
            pass_material = off.material_slots[pass_slot].material
            if pass_material is None:
                continue
            dup = obj.copy()
            dup.data = obj.data.copy()
            suffix = f'__mpass{pass_slot}'
            dup.name = (obj.name[:60 - len(suffix)] + suffix)[:60]
            if obj.users_collection:
                link_collection = obj.users_collection[0]
            else:
                import bpy

                link_collection = bpy.context.scene.collection
            link_collection.objects.link(dup)
            dup['efmi_effective_material_slot'] = pass_slot
            dup['efmi_render_pass_group'] = group
            dup['efmi_render_pass_slot'] = pass_slot
            dup['efmi_render_pass_primary'] = obj.name
            dup.hide_render = obj.hide_render
            try:
                dup.hide_set(False)
            except RuntimeError:
                pass
            if obj.name in switchable:
                switchable[dup.name] = switchable[obj.name]
            expanded.append(dup)
            created.append({
                'object': dup.name,
                'material_slot': pass_slot,
                'material': pass_material.name,
            })
        if created:
            reports.append({
                'object': obj.name,
                'component': cid,
                'official_object': off.name,
                'primary_slot': primary_slot,
                'submesh_count': submesh_count,
                'renderer_material_count': material_count,
                'passes': created,
            })
    return expanded, reports

def sanitize_vertex_groups(
    bound: list[Any],
    arm: Any,
    official_by_component: dict[int, Any],
) -> list[dict[str, Any]]:
    """Strip vertex groups absent from ``arm`` (or all groups on 0-armature meshes)."""
    skin_sanitized_reports: list[dict[str, Any]] = []
    if arm is None:
        for obj in bound:
            if obj.vertex_groups:
                removed = [g.name for g in list(obj.vertex_groups)]
                obj.vertex_groups.clear()
                skin_sanitized_reports.append({
                    'object': obj.name,
                    'removed_groups': removed,
                    'reassigned_vertices': 0,
                })
        return skin_sanitized_reports

    arm_bone_names = {b.name for b in arm.data.bones}
    for obj in bound:
        bad_groups = [
            g for g in list(obj.vertex_groups) if g.name not in arm_bone_names
        ]
        if not bad_groups:
            continue
        valid_groups = [
            g for g in obj.vertex_groups if g.name in arm_bone_names
        ]
        fallback_group = valid_groups[0] if valid_groups else None
        if fallback_group is None and 'efmi_component' in obj:
            cid = int(obj['efmi_component'])
            off_obj = official_by_component.get(cid)
            off_bone = next(
                (
                    g.name
                    for g in (off_obj.vertex_groups if off_obj else [])
                    if g.name in arm_bone_names
                ),
                None,
            )
            if off_bone:
                fallback_group = obj.vertex_groups.new(name=off_bone)
        bad_indices = {g.index for g in bad_groups}
        reassigned = 0
        for v in obj.data.vertices:
            has_valid = any(
                gr.group not in bad_indices and gr.weight > 0.0
                for gr in v.groups
            )
            if not has_valid and fallback_group is not None:
                fallback_group.add([v.index], 1.0, 'REPLACE')
                reassigned += 1
        bad_names = [g.name for g in bad_groups]
        for g in bad_groups:
            obj.vertex_groups.remove(g)
        skin_sanitized_reports.append({
            'object': obj.name,
            'removed_groups': bad_names,
            'reassigned_vertices': reassigned,
        })
        print('SKIN_SANITIZED', obj.name, 'removed', bad_names, 'reassigned', reassigned)
    return skin_sanitized_reports


def collect_hidden_targets(
    mapped_cids: set[int],
    recon_cids: set[int],
    components: dict[int, dict[str, Any]],
    failed_cids: set[int],
    find_official: Any,
) -> list[Any]:
    """Collect deduplicated official target objects that should emit ``[Replace]`` skips."""
    hidden_targets: list[Any] = []
    seen_objects: set[int] = set()
    # A multi-submesh official mesh is only hidden if NO submesh component
    # drew custom geometry onto that same official mesh token.
    active_tokens = {
        Path(components[cid]['mesh']).stem.casefold()
        for cid in recon_cids
        if cid in components
    }
    for cid in sorted(mapped_cids - recon_cids):
        comp_entry = components[cid]
        if comp_entry.get('texture_only_passthrough'):
            continue
        if comp_entry.get('vanilla_fallback_conditions'):
            continue
        token = Path(comp_entry['mesh']).stem
        if token.casefold() in active_tokens:
            continue
        if comp_entry.get('cpu_posed'):
            # The official mesh is redrawn as-is, so it stays visible and the
            # exporter applies the component's textures onto it.
            if comp_entry.get('pass_through_visible', True):
                continue
            print(
                'CONDITIONAL_PASSTHROUGH_HIDDEN',
                cid,
                token,
                comp_entry.get('pass_through_conditions'),
            )
        if cid in failed_cids:
            print(
                'FAILED_RECON_PASSTHROUGH',
                cid,
                token,
                '(kept visible because reconstruction failed)',
            )
            continue
        obj = find_official(token)
        ptr = obj.as_pointer() if hasattr(obj, 'as_pointer') else id(obj)
        if ptr in seen_objects:
            continue
        seen_objects.add(ptr)
        obj.hide_render = True
        hidden_targets.append(obj)
    return hidden_targets


def repair_degenerate_triangles(objects: list[Any]) -> list[dict[str, Any]]:
    """Nudge zero-UV/zero-area triangles and repair zero custom normals."""
    import numpy as np

    reports: list[dict[str, Any]] = []
    for obj in objects:
        mesh = obj.data
        if not mesh.loop_triangles:
            mesh.calc_loop_triangles()
        ntris = len(mesh.loop_triangles)
        if not ntris:
            continue
        tri_loops = np.empty(ntris * 3, dtype=np.int32)
        mesh.loop_triangles.foreach_get('loops', tri_loops)
        tri_loops = tri_loops.reshape(-1, 3)
        tri_verts = np.empty(ntris * 3, dtype=np.int32)
        mesh.loop_triangles.foreach_get('vertices', tri_verts)
        tri_verts = tri_verts.reshape(-1, 3)
        pos = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
        mesh.vertices.foreach_get('co', pos)
        pos = pos.reshape(-1, 3)
        uv_layer = (
            mesh.uv_layers.get('UV0') if hasattr(mesh.uv_layers, 'get') else None
        )
        if uv_layer is None and len(mesh.uv_layers):
            uv_layer = mesh.uv_layers[0]
        uv = None
        uv_det = None
        if uv_layer is not None:
            uv = np.empty(len(mesh.loops) * 2, dtype=np.float32)
            uv_layer.data.foreach_get('uv', uv)
            uv = uv.reshape(-1, 2)
            ua = uv[tri_loops[:, 0]]
            ub = uv[tri_loops[:, 1]]
            uc = uv[tri_loops[:, 2]]
            uv_det = (ub[:, 0] - ua[:, 0]) * (uc[:, 1] - ua[:, 1]) - (
                ub[:, 1] - ua[:, 1]
            ) * (uc[:, 0] - ua[:, 0])
        e1 = pos[tri_verts[:, 1]] - pos[tri_verts[:, 0]]
        e2 = pos[tri_verts[:, 2]] - pos[tri_verts[:, 0]]
        cross = np.cross(e1, e2)
        pos_area = np.einsum('ij,ij->i', cross, cross)
        uv_bad = (
            np.zeros(ntris, dtype=bool)
            if uv_det is None
            else ((~np.isfinite(uv_det)) | (np.abs(uv_det) < 1e-8))
        )
        pos_bad = (~np.isfinite(pos_area)) | (pos_area < 1e-14)
        uv_fixed = int(uv_bad.sum()) if uv is not None else 0
        pos_fixed = int(pos_bad.sum())
        normal_fixed = 0
        if uv is not None and uv_fixed:
            bad_uv_loops = tri_loops[uv_bad]
            bad_uv_flat = bad_uv_loops.reshape(-1)
            nonfinite_uv = ~np.isfinite(uv[bad_uv_flat]).all(axis=1)
            if nonfinite_uv.any():
                uv[bad_uv_flat[nonfinite_uv]] = 0.0
            np.add.at(uv, (bad_uv_loops[:, 1], 0), np.float32(1e-4))
            np.add.at(uv, (bad_uv_loops[:, 2], 1), np.float32(1e-4))
            uv_layer.data.foreach_set('uv', uv.reshape(-1))
        if pos_fixed:
            bad_pos_verts = tri_verts[pos_bad]
            bad_pos_flat = bad_pos_verts.reshape(-1)
            nonfinite_pos = ~np.isfinite(pos[bad_pos_flat]).all(axis=1)
            if nonfinite_pos.any():
                pos[bad_pos_flat[nonfinite_pos]] = 0.0
            np.add.at(pos, (bad_pos_verts[:, 1], 0), np.float32(1e-5))
            np.add.at(pos, (bad_pos_verts[:, 2], 1), np.float32(1e-5))
            mesh.vertices.foreach_set('co', pos.reshape(-1))
            mesh.update()
        if getattr(mesh, 'has_custom_normals', False):
            nloops = len(mesh.loops)
            cn = np.empty(nloops * 3, dtype=np.float32)
            mesh.corner_normals.foreach_get('vector', cn)
            cn = cn.reshape(-1, 3)
            bad_n = (~np.isfinite(cn).all(axis=1)) | (
                (cn * cn).sum(axis=1) < 1e-12
            )
            if bad_n.any():
                npolys = len(mesh.polygons)
                pn = np.empty(npolys * 3, dtype=np.float32)
                mesh.polygons.foreach_get('normal', pn)
                pn = pn.reshape(-1, 3)
                ltot = np.empty(npolys, dtype=np.int32)
                mesh.polygons.foreach_get('loop_total', ltot)
                loop_poly = np.repeat(np.arange(npolys, dtype=np.int32), ltot)
                cn[bad_n] = pn[loop_poly[bad_n]]
                mesh.normals_split_custom_set([tuple(v) for v in cn])
                mesh.update()
                normal_fixed = int(bad_n.sum())
        if not (uv_fixed or pos_fixed or normal_fixed):
            continue
        if (
            pos_fixed
            and not normal_fixed
            and mesh.get('eiem_normal_baseline_crc')
            and mesh.attributes.get('SourceNormal') is not None
        ):
            record_normal_baseline(mesh)
        reports.append({
            'object': obj.name,
            'uv_triangles_repaired': uv_fixed,
            'position_triangles_repaired': pos_fixed,
            'normals_repaired': normal_fixed,
        })
        print(
            'DEGENERATE_TRIANGLES_REPAIRED',
            obj.name,
            'uv=%d position=%d normals=%d'
            % (uv_fixed, pos_fixed, normal_fixed),
        )
    return reports
