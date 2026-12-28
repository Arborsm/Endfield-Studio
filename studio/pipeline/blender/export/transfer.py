"""Mesh transfer and pre-export preparation helpers for EFMI exports."""
from __future__ import annotations

from pathlib import Path
from typing import Any
import zlib

from studio.pipeline.blender.export.naming import material_pass_name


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


def _uv_dimensions(mesh: Any) -> dict[int, int]:
    """Return ``{UV channel: component count}`` from a mesh's author UV record."""
    import json

    try:
        values = json.loads(mesh.get('author_uv_dimensions_json') or '[]')
    except (TypeError, ValueError):
        return {}
    return {
        channel: int(dim)
        for channel, dim in enumerate(values)
        if isinstance(dim, (int, float)) and int(dim) > 0
    }


def align_texcoord_channels(ef: Any, off: Any) -> dict[str, Any] | None:
    """Move decoded UV channels to the channel the replaced official mesh uses.

    The decision is ``buffers.texcoord_channel_moves``; this applies it to the
    Blender layer names and the author UV slot/dimension records the EFF
    exporter reads.  Returns a report row, or ``None`` when nothing moved.
    """
    import json

    from studio.pipeline.efmi.buffers import texcoord_channel_moves

    moves = texcoord_channel_moves(_uv_dimensions(ef.data), _uv_dimensions(off.data))
    if not moves:
        return None
    try:
        slots = json.loads(ef.data.get('author_uv_slots_json') or '[]')
        dims = json.loads(ef.data.get('author_uv_dimensions_json') or '[]')
    except (TypeError, ValueError):
        return None
    dims = list(dims) + [0] * max(0, 8 - len(dims))
    moved: dict[str, str] = {}
    for src, dst in moves.items():
        layer = ef.data.uv_layers.get(f'UV{src}')
        if layer is None:
            continue
        layer.name = f'UV{dst}'
        for record in slots:
            if int(record.get('channel', -1)) == src:
                record['channel'] = dst
                record['layer'] = layer.name
        dims[dst], dims[src] = dims[src], 0
        moved[f'UV{src}'] = f'UV{dst}'
    if not moved:
        return None
    slots.sort(key=lambda record: int(record.get('channel', 0)))
    encoded_dims = json.dumps(dims, separators=(',', ':'))
    ef.data['author_uv_slots_json'] = json.dumps(slots, separators=(',', ':'))
    ef.data['author_uv_dimensions_json'] = encoded_dims
    ef.data['eiem_uv_dimensions_json'] = encoded_dims
    return {'object': ef.name, 'official_object': off.name, 'moved': moved}


def filter_unmodified_targets(
    bound: list[Any],
    target_token: Any,
    find_official: Any,
    switchable: dict[str, Any],
    coverage_by_obj: dict[str, float],
    overrides_by_obj: dict[str, bool],
    *,
    keep_targets: list[str] | set[str] | tuple[str, ...] | None = None,
    transfer_matches_by_obj: dict[str, dict[str, int]] | None = None,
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
    keep_cf = {
        str(t).strip().casefold()
        for t in (keep_targets or ())
        if str(t).strip()
    }
    keep_all = '*' in keep_cf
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
            force_keep = (
                keep_all
                or str(token).casefold() in keep_cf
                or str(getattr(off, 'name', '')).casefold() in keep_cf
            )
            has_variant_or_override = any(
                item.name in switchable
                or bool(item.get('efmi_colour_variable'))
                or bool(item.get('efmi_colour_conditions_json'))
                or bool(item.get('efmi_ttl_draw'))
                or bool(item.get('efmi_cutout_applied'))
                or bool(item.get('efmi_shape_keys'))
                or item.get('efmi_material_component') is not None
                or overrides_by_obj.get(item.name, False)
                for item in unit
            )
            if (
                not force_keep
                and not obj.hide_render
                and not has_variant_or_override
                and len(obj.data.polygons) == len(off.data.polygons)
                and coverage_by_obj.get(obj.name, 0.0) >= 0.90
            ):
                row: dict[str, Any] = {
                    'target_token': token,
                    'object': obj.name,
                    'official_object': off.name,
                    'coverage': coverage_by_obj.get(obj.name, 0.0),
                }
                matches = (transfer_matches_by_obj or {}).get(obj.name)
                if isinstance(matches, dict):
                    matched_n = (
                        int(matches.get('exact', 0))
                        + int(matches.get('corner', 0))
                        + int(matches.get('position', 0))
                    )
                    unmatched_n = int(matches.get('unmatched', 0))
                    total_n = matched_n + unmatched_n
                    row['matches'] = dict(matches)
                    row['unmatched_vertices'] = unmatched_n
                    if total_n > 0:
                        row['matched_ratio'] = round(matched_n / total_n, 6)
                skipped_unmodified_targets.append(row)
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
    *,
    official_for_object: Any = None,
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
        primary_off = official_by_component.get(cid)
        off = official_for_object(obj) if official_for_object is not None else primary_off
        material_cid = obj.get('efmi_material_component')
        if material_cid in official_by_component and material_cid in components:
            entry = components[material_cid]
            primary_off = off = official_by_component[material_cid]
            # Downstream variant builders look up the geometry component.
            # Pin the consumer's slot even for a single-pass renderer.
            obj['efmi_effective_material_slot'] = material_slot_for_object(obj, entry)
        if entry is None or off is None:
            continue
        is_companion = primary_off is not None and off is not primary_off
        if is_companion:
            companion_sub_map = entry.get('split_companion_submeshes') or {}
            off_stem = str(off.data.get('eiem_asset', '') or off.name)
            submesh_count = int(companion_sub_map.get(off_stem, 1) or 1)
            primary_slot = (
                int(obj['efmi_effective_material_slot'])
                if 'efmi_effective_material_slot' in obj
                else 0
            )
        else:
            submesh_count = len(entry.get('official_submeshes') or [])
            primary_slot = material_slot_for_object(obj, entry)
        material_count = len(off.material_slots)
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
            dup.name = material_pass_name(obj.name, pass_slot)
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


def tangent_stuck_triangles(
    positions: Any, uvs: Any, tri_verts: Any, tri_loops: Any
) -> tuple[Any, Any]:
    """Return ``(uv_stuck, position_stuck)`` masks of triangles no tangent derives from.

    Mirrors EFF_Blender's fallback for a corner MikkTSpace left without a
    frame (``_recover_zero_uv_tangents``): it rebuilds the frame from that
    corner's own triangle in float64 and gives up only when the UV0
    determinant is exactly zero or not finite, or the positions are not finite
    or have an exactly zero cross product.  A thin but nonzero triangle is
    recoverable there, so it is not reported here.
    """
    import numpy as np

    pos = np.asarray(positions, dtype=np.float64)
    corners = pos[tri_verts]
    cross = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    position_stuck = (
        ~np.isfinite(corners).all(axis=(1, 2))
        | ~np.isfinite(cross).all(axis=1)
        | ~cross.any(axis=1)
    )
    if uvs is None:
        return np.zeros(len(tri_loops), dtype=bool), position_stuck
    uv = np.asarray(uvs, dtype=np.float64)
    d1 = uv[tri_loops[:, 1]] - uv[tri_loops[:, 0]]
    d2 = uv[tri_loops[:, 2]] - uv[tri_loops[:, 0]]
    det = d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0]
    return ~np.isfinite(det) | (det == 0), position_stuck


def unusable_tangent_frames(tangents: Any, signs: Any) -> Any:
    """Return the corners whose tangent frame EFF_Blender's export rejects.

    Same test as the add-on's ``usable``: finite, a nonzero direction and a
    sign of exactly -1 or 1.
    """
    import numpy as np

    tangents = np.asarray(tangents, dtype=np.float64).reshape(-1, 3)
    signs = np.asarray(signs, dtype=np.float64).reshape(-1)
    usable = (
        np.isfinite(tangents).all(axis=1)
        & np.isfinite(signs)
        & tangents.any(axis=1)
        & ((signs == 1) | (signs == -1))
    )
    return ~usable


def triangles_needing_tangent_repair(
    uv_stuck: Any, position_stuck: Any, tri_loops: Any, bad_frames: Any
) -> tuple[Any, Any]:
    """Return the ``(uv, position)`` triangles to nudge so every corner gets a tangent.

    A triangle needs it only when it is stuck (``tangent_stuck_triangles``)
    and one of its corners also has no usable MikkTSpace frame: that is the
    one case where the add-on rejects the mesh.  Anything wider costs vertices,
    because a UV0 value written per corner splits the vertex on export.
    """
    import numpy as np

    needed = np.asarray(bad_frames, dtype=bool)[tri_loops].any(axis=1)
    return uv_stuck & needed, position_stuck & needed


def _mikk_unusable_corners(mesh: Any, uv_name: str) -> Any:
    """Return the corners Blender's MikkTSpace leaves without a usable frame."""
    import numpy as np

    nloops = len(mesh.loops)
    try:
        mesh.calc_tangents(uvmap=uv_name)
    except RuntimeError:
        # Blender refuses n-gons; the add-on then tangents a triangulated
        # copy.  Without that frame, treat every corner as unresolved.
        return np.ones(nloops, dtype=bool)
    tangents = np.empty(nloops * 3, dtype=np.float32)
    signs = np.empty(nloops, dtype=np.float32)
    mesh.loops.foreach_get('tangent', tangents)
    mesh.loops.foreach_get('bitangent_sign', signs)
    mesh.free_tangents()
    return unusable_tangent_frames(tangents, signs)


def repair_degenerate_triangles(objects: list[Any]) -> list[dict[str, Any]]:
    """Repair zero custom normals and the triangles EFF_Blender cannot tangent.

    Only triangles the add-on would reject are touched
    (``triangles_needing_tangent_repair``).  A blanket nudge of every thin UV0
    triangle split each touched vertex on export (M14: Ardelia's legbelt grew
    from 3162 to 4666 vertices), so it is not done.
    """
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
        uv_fixed = pos_fixed = 0
        if uv_layer is not None:
            # Without UV0 the add-on writes no generated tangent at all.  The
            # frames are judged before zero custom normals are repaired below;
            # a zero normal only marks more frames unusable, never fewer.
            uv = np.empty(len(mesh.loops) * 2, dtype=np.float32)
            uv_layer.data.foreach_get('uv', uv)
            uv = uv.reshape(-1, 2)
            uv_stuck, pos_stuck = tangent_stuck_triangles(pos, uv, tri_verts, tri_loops)
            if (uv_stuck | pos_stuck).any():
                uv_bad, pos_bad = triangles_needing_tangent_repair(
                    uv_stuck, pos_stuck, tri_loops,
                    _mikk_unusable_corners(mesh, uv_layer.name),
                )
                uv_fixed = int(uv_bad.sum())
                pos_fixed = int(pos_bad.sum())
                if uv_fixed:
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
        normal_fixed = 0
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
