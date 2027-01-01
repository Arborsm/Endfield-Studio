"""Single-session fast EFMI -> EFF conversion + optional 3-in-1 Blender audit runner.

Eliminates 6 redundant Blender cold starts, 3 large intermediate .blend write/read
cycles, repeated official character/weapon .eff imports (via per-target .blend
cache), and double-importing the exported package for verify + geometry audits.

Run:
blender -b -noaudio --python studio/pipeline/blender/fast_pipeline.py -- <job_config.json>
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import runpy
import sys
import time
import traceback
from typing import Any

try:
    import bpy
except ImportError:  # pragma: no cover - imported outside Blender
    bpy = None  # type: ignore[assignment]
import numpy as np

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.paths import Work, migrated_work_path  # noqa: E402
from studio.deps.progress import emit_progress as _emit_progress  # noqa: E402
from studio.paths import data_root as _data_root  # noqa: E402
from studio.pipeline.blender.runtime import (  # noqa: E402
    import_eff_package,
    scene_rig_armatures,
)
import studio.pipeline.blender.reconstruct as br  # noqa: E402
from studio.pipeline.blender.runtime import ensure_eff_addon  # noqa: E402
from studio.pipeline.efmi.bone_offsets import resolve_draw_bone_offset  # noqa: E402
from studio.pipeline.efmi.buffers import draw_buffer_cache_key  # noqa: E402
from studio.pipeline.efmi.parser import mod_parse_session, parse_mod  # noqa: E402
from studio.pipeline.efmi.texture_heuristics import texture_probe_session  # noqa: E402
from studio.pipeline.blender.export.entry import ttl_export_args  # noqa: E402


def _stage_timer(name: str, t0: float) -> float:
    dt = time.time() - t0
    print(f'[FAST-STAGE] {name}: {dt:.2f}s', flush=True)
    return time.time()


#: Bumped when what the cache keeps changes, so a cache written by an older
#: rule is rebuilt instead of loaded.  v2: images with no users are kept.
_OFFICIAL_CACHE_VERSION = 2


def _load_or_cache_official(eff_dir: Path, cache_dir: Path) -> Path:
    cache_dir.mkdir(parents=True, exist_ok=True)
    mod_ini = eff_dir / 'mod.ini'
    mtime_ns = mod_ini.stat().st_mtime_ns if mod_ini.is_file() else 0
    cache_file = cache_dir / f'{eff_dir.name}_{mtime_ns}_v{_OFFICIAL_CACHE_VERSION}.blend'
    if not cache_file.is_file():
        for stale in cache_dir.glob(f'{eff_dir.name}_*.blend'):
            if stale != cache_file:
                try:
                    stale.unlink()
                    print(
                        f'[FAST-CACHE] dropped superseded cache: {stale.name}',
                        flush=True,
                    )
                except OSError:
                    pass
    if cache_file.is_file() and cache_file.stat().st_size > 4096:
        bpy.ops.wm.open_mainfile(filepath=str(cache_file))
        # The addon persists absolute source paths on objects, materials and
        # images. A moved checkout can still have the very same mod.ini mtime.
        sources = {
            Path(source)
            for obj in bpy.data.objects
            if (source := obj.get('eiem_author_package'))
        }
        if sources == {eff_dir.resolve()}:
            print(
                f'[FAST-CACHE] loaded official blend cache: {cache_file.name}',
                flush=True,
            )
            return cache_file
        print(
            f'[FAST-CACHE] missing or stale source path; rebuilding {cache_file.name} from {eff_dir}',
            flush=True,
        )
    bpy.ops.wm.read_homefile(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = 'METRIC'
    scene.unit_settings.scale_length = 1.0
    res = import_eff_package(
        eff_dir, clean=False, include_physics=False
    )
    print(
        f'[FAST-CACHE] imported official package {eff_dir.name} -> {res}',
        flush=True,
    )
    # The importer creates one image per [Texture*] of the package, most with
    # no users: material bindings name them by section, not through nodes.
    # Blender does not save zero-user datablocks, so a cache saved without
    # this loses every one of them and the exporter, comparing bindings
    # against images that no longer exist, writes official materials as edits
    # (Typhoeus Luxuria: three cloth materials only on a warm cache).
    for image in bpy.data.images:
        if image.users == 0:
            image.use_fake_user = True
    tmp_file = cache_dir / f'.tmp_{os.getpid()}_{cache_file.name}'
    try:
        bpy.ops.wm.save_as_mainfile(filepath=str(tmp_file), check_existing=False)
        try:
            os.replace(str(tmp_file), str(cache_file))
        except OSError:
            if tmp_file.exists():
                tmp_file.unlink(missing_ok=True)
    except Exception as exc:
        print(
            f'[FAST-CACHE] WARNING failed to save cache: {exc}', flush=True
        )
        if tmp_file.exists():
            tmp_file.unlink(missing_ok=True)
    return cache_file


def _reconstruct_into_scene(
    mod_root: Path,
    preview_dir: Path,
    manifest_path: Path,
    diffuse_manifest: Any = None,
    adapter_switches: dict[str, bool] | None = None,
    *,
    endpoints_enabled: bool = True,
    profile: dict[str, Any] | None = None,
    fail_on_broken_draws: bool = False,
) -> list[Any]:
    start = time.time()
    scene = bpy.context.scene
    scene.unit_settings.system = 'METRIC'
    scene.unit_settings.scale_length = 1.0
    parsed = parse_mod(mod_root, profile=profile, adapter_switches=adapter_switches)
    shape_specs = br.extract_shape_control_specs(parsed)
    shapes_by_buffer = br.load_draw_shape_keys(mod_root, parsed)
    diffuse_variants = br.read_diffuse_variants(diffuse_manifest)
    decisions = br.material_decisions_for(mod_root, parsed, adapter_switches, profile=profile)
    endpoint_draws = br.EndpointDraws(parsed, enabled=endpoints_enabled)

    root_col = br.new_collection('EFMI Reconstructed')
    manifest: dict[str, Any] = {
        'source': str(mod_root),
        'key_swaps': parsed.key_swaps,
        'resources': {
            name: {
                'filename': res.filename,
                'normalized_filename': res.normalized_filename,
            }
            for name, res in parsed.resources.items()
        },
        'objects': [],
        'warnings': br.unclaimed_shape_warnings(parsed),
    }

    created_objects: list[Any] = []
    failed_cids: set[int] = set()
    native_passthrough_cids: set[int] = set()
    for cid, comp in sorted(parsed.components.items()):
        if not comp.draws:
            continue
        comp_col = br.new_collection(
            f'Component{cid}_{comp.hash or "unknown"}', root_col
        )
        buffer_cache: dict[Any, Any] = {}

        def buffers_for_names(resource_names: dict[str, str]) -> dict[str, Any]:
            key = draw_buffer_cache_key(resource_names)
            if key not in buffer_cache:
                buffer_cache[key] = br.load_draw_buffers_safe(mod_root, parsed, resource_names)
            return buffer_cache[key]

        comp_fallbacks = br.genuine_component_texture_refs(comp, parsed)
        diffuse_res = comp_fallbacks.get('Diffuse')
        diffuse_file = None
        if diffuse_res and diffuse_res in parsed.resources:
            filename = parsed.resources[diffuse_res].normalized_filename
            if filename:
                diffuse_file = preview_dir / (Path(filename).stem + '.png')
        material = br.material_for(diffuse_res, diffuse_file)

        kept_draws, extra_emissive_by_idx = br.coalesce_emissive_overlay_draws(
            comp, parsed
        )
        any_draw_has_tex = any(
            bool(d.texture_refs) or bool(extra_emissive_by_idx.get(idx))
            for idx, d in kept_draws
        )
        draw_geom_cache: dict[Any, tuple[Any, int, int]] = {}
        for draw_index, draw in kept_draws:
            if br.is_native_redraw_passthrough(draw):
                native_passthrough_cids.add(cid)
                print(
                    'NATIVE_REDRAW_PASSTHROUGH',
                    cid,
                    draw.mesh_name,
                    f'first={draw.first} count={draw.count}',
                )
                continue
            try:
                names = br.effective_draw_resources(mod_root, parsed, comp, draw)
                for variant in endpoint_draws.variants_for(
                    draw, comp, names, decisions.get((cid, draw_index)), buffers_for_names,
                    fallbacks=comp_fallbacks, overlay=extra_emissive_by_idx.get(draw_index),
                ):
                    branch, owner, bindings, decision, exclude, guards, changes = variant
                    buffers = buffers_for_names(bindings)
                    eff_bone_off = int(comp.bone_index_offset or 0)
                    if buffers.get('blend_mode') != 'static' and not parsed.has_merged_skeleton:
                        eff_bone_off = resolve_draw_bone_offset(comp, branch, parsed.components)
                    geom_key = (draw_buffer_cache_key(bindings), draw.first, draw.count,
                                eff_bone_off, draw.inverse_atlas_uv, frozenset(exclude))
                    if geom_key in draw_geom_cache:
                        tpl_obj, unique_vertices, triangle_count = draw_geom_cache[geom_key]
                        obj, unique_vertices, triangle_count = br.clone_mesh_object(
                            tpl_obj, branch, owner, buffers, comp_col, endpoint_draws.defaults,
                            parsed=parsed, unique_vertices=unique_vertices,
                            triangle_count=triangle_count, diffuse_variants=diffuse_variants,
                        )
                    else:
                        keys = shapes_by_buffer.get(Path(buffers['position_path']))
                        obj, unique_vertices, triangle_count = br.build_mesh_object(
                            branch, owner, buffers, comp_col, material, endpoint_draws.defaults,
                            parsed=parsed, shape_keys=br.endpoint_shape_keys(keys, exclude), endpoint_mesh=bool(exclude),
                            diffuse_variants=diffuse_variants, shape_specs=shape_specs,
                        )
                        draw_geom_cache[geom_key] = obj, unique_vertices, triangle_count
                    endpoint_draws.record(obj, guards, changes, draw_index, buffers, bindings)
                    obj['efmi_draw_index'] = int(draw_index)
                    texture_meta = br.resolve_draw_texture_overrides(
                        branch, owner.texture_refs if owner is not comp else comp_fallbacks,
                        parsed, extra_draw_refs=extra_emissive_by_idx.get(draw_index),
                    )
                    if texture_meta or any_draw_has_tex:
                        obj['efmi_texture_overrides_json'] = json.dumps(texture_meta, ensure_ascii=False, separators=(',', ':'))
                    if decision is not None:
                        br.write_material_decision(obj, decision)
                    created_objects.append(obj)
                    manifest['objects'].append({
                        'object': obj.name, 'component': cid, 'hash': comp.hash, 'mesh_name': draw.mesh_name,
                        'first': draw.first, 'count': draw.count, 'conditions': branch.conditions,
                        'triangles': triangle_count, 'unique_vertices': unique_vertices,
                        'commented_vertex_count': draw.commented_vertex_count,
                        'shape_keys': obj.get('efmi_shape_keys', '').split(',') if obj.get('efmi_shape_keys') else [],
                        **({'inverse_atlas_uv': draw.inverse_atlas_uv} if draw.inverse_atlas_uv else {}),
                        'hidden_by_default_key_state': bool(obj.get('hidden_by_default_key_state', False)),
                    })
                    print(f'OBJECT {obj.name}: {triangle_count} tris, {unique_vertices} verts')
            except Exception as exc:
                failed_cids.add(cid)
                br.record_draw_failure(
                    manifest, cid, draw_index, draw, exc,
                    fail_on_broken_draws=fail_on_broken_draws,
                )

    endpoint_draws.finish(scene, manifest)
    br.write_scene_efmi_metadata(
        scene,
        mod_root,
        parsed,
        manifest['resources'],
        failed_cids,
        shape_specs,
        native_passthrough_cids,
    )

    manifest['elapsed_seconds'] = round(time.time() - start, 3)
    manifest['object_count'] = len(manifest['objects'])
    manifest['triangle_count'] = sum(x['triangles'] for x in manifest['objects'])
    br.save_reconstruction_report(
        manifest_path, manifest, parsed,
        fail_on_broken_draws=fail_on_broken_draws,
    )
    return created_objects


def _apply_bone_names_in_memory(slot_map_path: Path) -> dict[str, Any]:
    slot_map = json.loads(slot_map_path.read_text(encoding='utf-8-sig'))
    components = {int(k): v for k, v in slot_map['components'].items()}
    donor_only = {
        int(k): v
        for k, v in (slot_map.get('donor_only_components') or {}).items()
    }
    all_slot_owners = {**donor_only, **components}
    global_slots: dict[str, Any] = {}
    slot_component: dict[str, int] = {}
    slot_collisions: list[tuple[str, int, int]] = []
    for component_id, ce in sorted(all_slot_owners.items()):
        for global_slot, info in ce.get('slots', {}).items():
            gs = str(global_slot)
            if gs in global_slots:
                slot_collisions.append((gs, slot_component[gs], component_id))
            global_slots[gs] = info
            slot_component[gs] = component_id
    if slot_collisions:
        raise RuntimeError(
            f'slot_map has {len(slot_collisions)} colliding global bone slots across components '
            f'(first 5: {slot_collisions[:5]}); non-merged-skeleton offsets must be disjoint'
        )

    renamed_objects = 0
    renamed_groups = 0
    for obj in bpy.data.objects:
        if obj.type != 'MESH' or 'efmi_component' not in obj:
            continue
        cid = int(obj['efmi_component'])
        comp = components.get(cid)
        if not comp:
            continue
        if 'boss_rows' in comp:
            br.apply_boss_palette(obj, slot_map, comp)
        off = int(comp['offset'])
        count = int(comp['count'])
        local_indices = bool(comp.get('local_bone_indices'))
        slots = comp['slots']
        palette = [''] * count
        for _global_slot, info in slots.items():
            local = int(info['local_index'])
            if 0 <= local < count:
                palette[local] = info['path']

        entries: list[dict[str, Any]] = []
        for group in list(obj.vertex_groups):
            if not group.name.startswith('vg_'):
                continue
            try:
                slot = int(group.name[3:])
            except ValueError:
                continue
            # Standalone components inside a merged-skeleton mod bypass
            # MergedSkeleton_AttachComponent and store local palette indices
            # (0..count-1) in VB2 rather than global merged-skeleton slots.
            if local_indices and 0 <= slot < count and str(slot + off) in global_slots:
                slot = slot + off
            info = global_slots.get(str(slot))
            if not info:
                continue
            entries.append({
                'group': group,
                'slot': slot,
                'info': info,
                'component': slot_component.get(str(slot), cid),
            })

        path_names: dict[str, str] = {}
        assigned_names: set[str] = set()
        for entry in entries:
            path = entry['info']['path']
            if path in path_names:
                entry['target_name'] = path_names[path]
                continue
            leaf = entry['info']['leaf']
            name = leaf
            n = 2
            while name in assigned_names:
                name = f'{leaf}.{n:03d}'
                n += 1
            path_names[path] = name
            assigned_names.add(name)
            entry['target_name'] = name

        entries_by_name: dict[str, list[dict[str, Any]]] = {}
        for entry in entries:
            entries_by_name.setdefault(entry['target_name'], []).append(entry)

        group_paths: dict[str, str] = {}
        group_slots: dict[str, int] = {}
        group_components: dict[str, int] = {}
        for target_name, group_entries in entries_by_name.items():
            ordered = sorted(
                group_entries,
                key=lambda e: 0 if e['component'] == cid else 1,
            )
            canonical = ordered[0]
            if len(group_entries) == 1:
                group = group_entries[0]['group']
                group.name = target_name
            else:
                group_indices = {e['group'].index for e in group_entries}
                weights_by_vertex: dict[int, float] = {}
                for vertex in obj.data.vertices:
                    total = 0.0
                    for element in vertex.groups:
                        if element.group in group_indices:
                            total += element.weight
                    if total > 0.0:
                        weights_by_vertex[vertex.index] = min(total, 1.0)
                for e in group_entries:
                    obj.vertex_groups.remove(e['group'])
                group = obj.vertex_groups.new(name=target_name)
                batches: dict[int, list[int]] = {}
                for vertex_index, weight in weights_by_vertex.items():
                    weight_u16 = max(
                        0, min(65535, int(round(weight * 65535.0)))
                    )
                    if weight_u16:
                        batches.setdefault(weight_u16, []).append(vertex_index)
                for weight_u16, vertex_ids in sorted(batches.items()):
                    group.add(vertex_ids, weight_u16 / 65535.0, 'REPLACE')
            actual_name = group.name
            group_paths[actual_name] = canonical['info']['path']
            group_slots[actual_name] = canonical['slot']
            group_components[actual_name] = canonical['component']
            renamed_groups += 1

        obj['efmi_merged_skeleton_offset'] = off
        obj['efmi_merged_skeleton_count'] = count
        obj['eiem_bone_paths_json'] = json.dumps(palette, separators=(',', ':'))
        obj['eiem_vertex_group_bone_paths_json'] = json.dumps(
            group_paths, separators=(',', ':')
        )
        obj['efmi_vertex_group_bone_slots_json'] = json.dumps(
            group_slots, separators=(',', ':')
        )
        obj['efmi_vertex_group_bone_components_json'] = json.dumps(
            group_components, separators=(',', ':')
        )
        obj['reconstruction_status'] = (
            'geometry_uv_normals_named_vertex_groups'
        )
        renamed_objects += 1

    bpy.context.scene['efmi_bone_slot_map'] = str(slot_map_path)
    print(
        f'RENAMED objects={renamed_objects} groups={renamed_groups}',
        flush=True,
    )
    return slot_map


def _slot_map_is_static(slot_map: dict[str, Any]) -> bool:
    if slot_map.get('is_static_package'):
        return True
    comps = slot_map.get('components') or {}
    if not comps:
        return int(slot_map.get('total_slots', 0)) == 0
    return all(
        int(c.get('palette_count', len(c.get('slots', {})))) == 0
        for c in comps.values()
    )


def _attach_armature_in_memory(slot_map: dict[str, Any]) -> None:
    armatures = scene_rig_armatures(bpy)
    if len(armatures) == 0 and _slot_map_is_static(slot_map):
        static_count = 0
        for obj in bpy.data.objects:
            if obj.type != 'MESH' or 'efmi_component' not in obj:
                continue
            try:
                obj.hide_set(False)
            except RuntimeError:
                pass
            static_count += 1
        bpy.context.view_layer.update()
        print(
            f'ATTACHED_STATIC objects={static_count} armature=None', flush=True
        )
        return
    if len(armatures) != 1:
        raise RuntimeError(
            f'expected one official armature, got {len(armatures)}'
        )
    armature = armatures[0]
    attached = 0
    for obj in bpy.data.objects:
        if obj.type != 'MESH' or 'efmi_component' not in obj:
            continue
        try:
            obj.hide_set(False)
        except RuntimeError:
            pass
        mod = obj.modifiers.get('EFF Armature') or obj.modifiers.new(
            'EFF Armature', 'ARMATURE'
        )
        mod.object = armature
        mod.use_deform_preserve_volume = False
        attached += 1
    bpy.context.view_layer.update()
    print(
        f'ATTACHED objects={attached} armature={armature.name} '
        f'bones={len(armature.data.bones)}',
        flush=True,
    )


def _run_script_in_process(script_path: Path, script_args: list[str]) -> None:
    old_argv = list(sys.argv)
    sys.argv = [str(script_path), '--', *script_args]
    try:
        runpy.run_path(str(script_path), run_name='__main__')
    except SystemExit as exc:
        # The scripts run in this process; a failing one must not end the pipeline.
        if int(exc.code or 0):
            raise SystemExit(exc.code) from exc
    finally:
        sys.argv = old_argv


def _combined_import_and_geometry_audit(
    package_dir: Path,
    import_rep: Path,
    geom_rep: Path,
) -> None:
    t0 = time.time()
    bpy.ops.wm.read_homefile(use_empty=True)
    res = import_eff_package(
        package_dir, clean=False, include_physics=False
    )

    verify_objects: list[dict[str, Any]] = []
    geom_objects: list[dict[str, Any]] = []
    depsgraph = bpy.context.evaluated_depsgraph_get()
    for obj in bpy.data.objects:
        if obj.type != 'MESH':
            continue
        me = obj.data
        me.calc_loop_triangles()
        obj_eval = obj.evaluated_get(depsgraph)
        dims = list(obj_eval.dimensions)
        target_asset = str(me.get('eiem_target_asset') or '')
        edge_limit = (
            2.5
            if target_asset.lower().startswith('s_wpn_')
            or (len(obj.vertex_groups) == 0 and 'wpn_' in obj.name.lower())
            else 0.85
        )
        verify_objects.append({
            'name': obj.name,
            'vertices': len(me.vertices),
            'triangles': len(me.loop_triangles),
            'dimensions': dims,
            'vertex_groups': len(obj.vertex_groups),
            'materials': [
                s.material.name if s.material else None
                for s in obj.material_slots
            ],
            'eiem_section': me.get('eiem_section'),
            'eiem_target_asset': me.get('eiem_target_asset'),
            'hide_render': bool(obj.hide_render),
        })

        nv = len(me.vertices)
        bad = 0
        far = 0
        minv = None
        maxv = None
        if nv > 0:
            coords = np.empty(nv * 3, dtype=np.float32)
            me.vertices.foreach_get('co', coords)
            coords = coords.reshape((-1, 3))
            finite = np.isfinite(coords).all(axis=1)
            abs_c = np.abs(coords)
            bad = int(np.sum((~finite) | (abs_c > 20.0).any(axis=1)))
            far = int(np.sum((abs_c > 3.0).any(axis=1)))
            if finite.any():
                fc = coords[finite]
                minv = [float(x) for x in fc.min(axis=0)]
                maxv = [float(x) for x in fc.max(axis=0)]

            nt = len(me.loop_triangles)
            max_edge_len = 0.0
            huge_edge_tris = 0
            if nt > 0:
                tri_v = np.empty(nt * 3, dtype=np.int32)
                me.loop_triangles.foreach_get('vertices', tri_v)
                tri_v = tri_v.reshape((-1, 3))
                p0 = coords[tri_v[:, 0]]
                p1 = coords[tri_v[:, 1]]
                p2 = coords[tri_v[:, 2]]
                e0 = np.linalg.norm(p1 - p0, axis=1)
                e1 = np.linalg.norm(p2 - p1, axis=1)
                e2 = np.linalg.norm(p0 - p2, axis=1)
                emax = np.maximum(np.maximum(e0, e1), e2)
                finite_e = emax[np.isfinite(emax)]
                if len(finite_e):
                    max_edge_len = float(finite_e.max())
                    huge_edge_tris = int(np.sum(finite_e > edge_limit))
        else:
            max_edge_len = 0.0
            huge_edge_tris = 0

        weight_bad = 0
        weight_sum_bad = 0
        isfinite = math.isfinite
        for v in me.vertices:
            groups = v.groups
            if not groups:
                continue
            total = 0.0
            for g in groups:
                w = g.weight
                if not (0.0 <= w <= 1.0):
                    if not isfinite(w) or w < -1e-5 or w > 1.0001:
                        weight_bad += 1
                total += w
            if total < 0.999 or total > 1.001:
                weight_sum_bad += 1

        geom_objects.append({
            'name': obj.name,
            'section': me.get('eiem_section'),
            'target_asset': me.get('eiem_target_asset'),
            'vertices': nv,
            'polygons': len(me.polygons),
            'min': minv,
            'max': maxv,
            'bad_or_huge_vertices': bad,
            'vertices_over_3m': far,
            'bad_weight_values': weight_bad,
            'bad_weight_sums': weight_sum_bad,
            'max_edge_len': round(max_edge_len, 4),
            'huge_edge_tris': huge_edge_tris,
            'hide_render': bool(obj.hide_render),
        })

    armatures = [
        {'name': o.name, 'bones': len(o.data.bones)}
        for o in scene_rig_armatures(bpy)
    ]
    import_report = {
        'package': str(package_dir),
        'import_result': list(res),
        'objects': verify_objects,
        'armatures': armatures,
        'physics_objects': [],
        'counts': {
            'meshes': len(verify_objects),
            'armatures': len(armatures),
            'materials': len(bpy.data.materials),
            'images': len(bpy.data.images),
            'physics_objects': 0,
        },
        'elapsed_seconds': round(time.time() - t0, 3),
    }
    geom_report = {
        'package': str(package_dir),
        'import_result': list(res),
        'objects': geom_objects,
    }
    import_rep.parent.mkdir(parents=True, exist_ok=True)
    geom_rep.parent.mkdir(parents=True, exist_ok=True)
    import_rep.write_text(
        json.dumps(import_report, ensure_ascii=False, indent=2),
        encoding='utf-8',
    )
    geom_rep.write_text(
        json.dumps(geom_report, ensure_ascii=False, indent=2),
        encoding='utf-8',
    )
    print(
        f'COMBINED_IMPORT_GEOM_AUDIT result={list(res)} '
        f'meshes={len(verify_objects)} elapsed={time.time() - t0:.2f}s',
        flush=True,
    )


def main() -> int:
    """CLI entrypoint for single-session fast EFMI -> EFF conversion."""
    argv = sys.argv[sys.argv.index('--') + 1 :] if '--' in sys.argv else []
    if not argv:
        raise SystemExit('usage: blender_fast_pipeline.py -- <job_config.json>')
    probe_dir = Path(argv[2]) if len(argv) >= 3 and argv[1] == '--probe-dir' else None
    with texture_probe_session(probe_dir), mod_parse_session():
        analysis = argv[argv.index('--shader-analysis') + 1] if '--shader-analysis' in argv else None
        return _run_job(Path(argv[0]), analysis)


def _run_job(job: Path, analysis: str | None = None) -> int:
    cfg = json.loads(job.read_text(encoding='utf-8-sig'))
    data_root = _data_root()
    if job.resolve().is_relative_to(data_root / Work.CONVERT):
        # Replaying an older job must not recreate retired work directories.
        for key in ('mod', 'eff', 'slot_map', 'work', 'official_blend_cache',
                    'diffuse_manifest', 'switch_overrides_path', 'profile_path'):
            if cfg.get(key):
                cfg[key] = str(migrated_work_path(Path(cfg[key]), data_root))
    t_total = time.time()
    t = t_total

    ensure_eff_addon()

    mod_root = Path(cfg['mod'])
    eff_dir = Path(cfg['eff'])
    slot_map = Path(cfg['slot_map'])
    out_dir = Path(cfg['out'])
    work_dir = Path(cfg['work'])
    reports_dir = Path(cfg['reports'])
    stem = cfg['stem']
    cache_dir = Path(
        cfg.get('official_blend_cache')
        or (data_root / Work.BLENDS)
    )

    _emit_progress(
        stage='pipeline',
        step='reconstruct',
        name=f'加载官方源包 ({eff_dir.name})',
        percent=24,
    )
    _load_or_cache_official(eff_dir, cache_dir)
    t = _stage_timer('load_official', t)

    _emit_progress(
        stage='pipeline',
        step='reconstruct',
        name='重建 EFMI 网格与材质通道',
        percent=34,
    )
    created_objs = _reconstruct_into_scene(
        mod_root,
        work_dir / 'texture-previews',
        reports_dir / f'{stem}-reconstruct.json',
        cfg.get('diffuse_manifest'),
        cfg.get('adapters'),
        endpoints_enabled=cfg.get('efmi_switches', True),
        profile=cfg.get('profile'),
        fail_on_broken_draws=bool(cfg.get('fail_on_broken_draws', False)),
    )
    print(f'[FAST-RECONSTRUCT] reconstructed_objects={len(created_objs)}', flush=True)
    t = _stage_timer('reconstruct', t)

    _emit_progress(
        stage='pipeline',
        step='bones',
        name='写入骨骼槽位与顶点组元数据',
        percent=48,
    )
    slot_map_data = _apply_bone_names_in_memory(slot_map)
    t = _stage_timer('apply_bones', t)

    _emit_progress(
        stage='pipeline',
        step='attach',
        name='绑定官方骨架与蒙皮',
        percent=56,
    )
    _attach_armature_in_memory(slot_map_data)
    t = _stage_timer('attach', t)

    if cfg.get('keep_blends'):
        conv_blend = work_dir / '03_conversion.blend'
        conv_blend.parent.mkdir(parents=True, exist_ok=True)
        bpy.ops.wm.save_as_mainfile(
            filepath=str(conv_blend), check_existing=False
        )
        t = _stage_timer('save_conversion_blend', t)

    export_args = [
        str(slot_map),
        str(out_dir),
        '--report',
        str(cfg['export_report']),
        '--lods',
        str(cfg.get('lods', '0,1,2,3')),
    ]
    if cfg.get('efmi_materials', True):
        export_args.append('--efmi-materials')
    export_args.extend(ttl_export_args(
        bool(cfg.get('ttl_transparent', True)), str(cfg.get('ttl_material_token') or ''),
    ))
    if cfg.get('efmi_switches', True):
        export_args.append('--efmi-switches')
    if not cfg.get('generate_studio_panel', True):
        export_args.append('--no-studio-panel')
    if str(cfg.get('cutout_mode') or 'auto') in ('pixel', 'geometry'):
        export_args.extend(['--cutout-mode', str(cfg['cutout_mode'])])
    if int(cfg.get('cutout_max_dim') or 0) != 0:
        export_args.extend(['--cutout-max-dim', str(int(cfg['cutout_max_dim']))])
    material_highlight_policy = str(cfg.get('material_highlight_policy') or 'auto')
    if material_highlight_policy != 'auto':
        export_args.extend(['--material-highlight-policy', material_highlight_policy])
    if not cfg.get('color_switches', True):
        export_args.append('--no-color-switches')
    if cfg.get('switch_overrides_path'):
        export_args.extend([
            '--switch-overrides',
            str(cfg['switch_overrides_path']),
        ])
    if cfg.get('bake_shapes'):
        export_args.append('--bake-shapes')
    if cfg.get('body_base', True) is False:
        export_args.append('--no-body-base')
    if cfg.get('adapters'):
        # The same switches reconstruct got; without them every post-export
        # adapter ran even when ``--adapter NAME=off`` turned it off.
        export_args.extend(['--adapters', json.dumps(cfg['adapters'])])
    if cfg.get('profile_path'):
        export_args.extend(['--profile', str(cfg['profile_path'])])
    if cfg.get('force_out'):
        export_args.append('--force-out')
    for installed_root in cfg.get('installed_roots') or []:
        export_args.extend(['--installed-root', str(installed_root)])
    if analysis:
        export_args.extend(['--shader-analysis', analysis])
    if cfg.get('shape_probe'):
        export_args.append('--shape-probe')
    if cfg.get('dissolve_transitions'):
        export_args.append('--dissolve-transitions')
    if cfg.get('synthesize_rain_controls'):
        export_args.append('--synthesize-rain-controls')

    _emit_progress(
        stage='pipeline',
        step='export',
        name='导出 EFF 网格、材质、贴图与开关',
        percent=66,
    )
    _run_script_in_process(SCRIPT_DIR / 'export' / 'entry.py', export_args)
    t = _stage_timer('export', t)

    if cfg.get('audit'):
        _emit_progress(
            stage='pipeline',
            step='export',
            name='执行导出骨骼与几何审计',
            percent=86,
        )
        bone_rep = Path(cfg['bone_audit_report'])
        import_rep = Path(cfg['import_audit_report'])
        geom_rep = Path(cfg['geom_audit_report'])

        _run_script_in_process(
            SCRIPT_DIR / 'audits' / 'exported_bone_sources.py',
            [str(slot_map), str(out_dir), str(bone_rep)],
        )
        t = _stage_timer('audit_bones', t)

        _combined_import_and_geometry_audit(out_dir, import_rep, geom_rep)
        t = _stage_timer('audit_import_and_geom', t)

    print(f'[FAST-TOTAL] {time.time() - t_total:.2f}s', flush=True)
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception:
        traceback.print_exc()
        raise SystemExit(1)
