"""EFMI (mod.ini folder) 3D Viewer backend bridge.

Decodes EFMI binary vertex/index/blend buffers via shared
``studio.pipeline.efmi.buffers`` into cached ``EFFMESH\\0`` files under
``work/cache/viewer/meshes/efmi/<digest>/``, exposes ``$swapvar`` / color switches
directly as viewer ``switchGroups``, and — when the matching official
``inputs/eff-character-sources/<chr>_postmodel.eff`` package is present —
inherits its ``.skel`` skeleton, exact ``bindposes``/``bone_paths`` (supporting
both merged-skeleton global slot tables and local palettes), toon materials,
and unreplaced ``baseParts`` for full skeletal animation & facial expression
playback.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
from pathlib import Path
from typing import Any

import numpy as np

from studio.core.characters import auto_detect_character, list_characters
from studio.core.effmesh_io import (
    compact_indexed_mesh,
    load_official_skin_index,
    mirror_official_skeletons,
    prune_viewer_cache,
    write_effmesh,
)
from studio.core.warfarin_clips import resolve_character_key
from studio.paths import Work
from studio.pipeline.efmi.buffers import load_mesh_buffers
from studio.pipeline.efmi.expressions import eval_default_expression
from studio.pipeline.efmi.parser import parse_mod
from studio.pipeline.efmi.resources import resource_path
from studio.pipeline.efmi.switch_states import switch_states
from studio.pipeline.shared.bone_slots import parse_merged_skeleton_ranges


def _find_official_source_dir(ctx: Any, char_id: str, actor: str) -> Path | None:
    from studio.core.official_sources import find_official_character_source
    roster = {entry['id'].casefold(): entry for entry in list_characters()}
    internal = ''
    if char_id and char_id.casefold() in roster:
        internal = str(roster[char_id.casefold()].get('internal') or '')
    return find_official_character_source(
        ctx.data_root,
        internal=internal,
        actor=actor,
        resource_root=getattr(ctx, 'resource_root', None),
    )


def _build_efmi_skin_tables(
    parsed: Any,
    skin_index: dict[str, Any] | None,
) -> tuple[bool, dict[int, tuple[np.ndarray, str]], dict[int, dict[str, Any]]]:
    """Match EFMI components to official meshes and build merged-skeleton slot lookup."""
    if not skin_index:
        return False, {}, {}
    by_icnt: dict[int, dict[str, Any]] = skin_index['by_index_count']
    comp_official: dict[int, dict[str, Any]] = {}
    for cid, comp in parsed.components.items():
        icnt = int(getattr(comp, 'match_index_count', 0) or 0)
        if icnt and icnt in by_icnt:
            comp_official[cid] = by_icnt[icnt]

    ranges = parse_merged_skeleton_ranges(parsed)
    has_merged = bool(getattr(parsed, 'has_merged_skeleton', bool(ranges)))
    global_slots: dict[int, tuple[np.ndarray, str]] = {}
    if has_merged:
        if ranges:
            for cid, (offset, cnt) in sorted(ranges.items()):
                meta = comp_official.get(cid)
                if not meta:
                    continue
                bps: np.ndarray = meta['bindposes']
                bpaths: list[str] = meta['bone_paths']
                limit = min(int(cnt), len(bpaths), int(bps.shape[0]))
                for local_i in range(limit):
                    global_slots[int(offset) + local_i] = (bps[local_i], bpaths[local_i])
        else:
            cursor = 0
            for cid in sorted(parsed.components):
                meta = comp_official.get(cid)
                if not meta:
                    continue
                bps = meta['bindposes']
                bpaths = meta['bone_paths']
                limit = min(len(bpaths), int(bps.shape[0]))
                for local_i in range(limit):
                    global_slots[cursor + local_i] = (bps[local_i], bpaths[local_i])
                cursor += limit
    return has_merged, global_slots, comp_official


def _remap_efmi_skin(
    cid: int,
    raw_weights: np.ndarray | None,
    raw_indices: np.ndarray | None,
    has_merged: bool,
    global_slots: dict[int, tuple[np.ndarray, str]],
    comp_official: dict[int, dict[str, Any]],
) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[str]] | None:
    """Produce compact ``(skin_weights, skin_bones, bindposes, bone_paths)`` for an EFMI mesh."""
    if raw_weights is None or raw_indices is None or len(raw_weights) == 0:
        return None
    w = np.ascontiguousarray(raw_weights, dtype=np.float32).reshape((-1, 4)).copy()
    b = np.ascontiguousarray(raw_indices, dtype=np.uint32).reshape((-1, 4)).copy()

    if has_merged and global_slots:
        active_mask = w > 1e-6
        used_raw = np.unique(b[active_mask]) if np.any(active_mask) else np.unique(b[:, 0])
        mapped_slots = [int(s) for s in used_raw.tolist() if int(s) in global_slots]
        if not mapped_slots:
            return None
        slot_to_local = {slot: idx for idx, slot in enumerate(mapped_slots)}
        max_slot = max(int(b.max()), max(mapped_slots))
        lut = np.full(max_slot + 1, -1, dtype=np.int32)
        for slot, local_idx in slot_to_local.items():
            lut[slot] = local_idx
        mapped = lut[b]
        invalid = mapped < 0
        if np.any(invalid):
            w[invalid] = 0.0
            mapped[invalid] = 0
        row_sum = w.sum(axis=1, keepdims=True)
        zero_rows = row_sum[:, 0] <= 1e-6
        if np.any(zero_rows):
            w[zero_rows, 0] = 1.0
            row_sum[zero_rows, 0] = 1.0
        w /= row_sum
        bindposes = np.asarray([global_slots[s][0] for s in mapped_slots], dtype='<f4').reshape((-1, 16))
        bone_paths = [global_slots[s][1] for s in mapped_slots]
        return w.astype('<f4', copy=False), mapped.astype('<u4', copy=False), bindposes, bone_paths

    meta = comp_official.get(cid)
    if not meta:
        return None
    bps: np.ndarray = meta['bindposes']
    bpaths: list[str] = meta['bone_paths']
    nbones = min(len(bpaths), int(bps.shape[0]))
    if nbones <= 0:
        return None
    b = np.minimum(b, nbones - 1)
    row_sum = w.sum(axis=1, keepdims=True)
    zero_rows = row_sum[:, 0] <= 1e-6
    if np.any(zero_rows):
        w[zero_rows, 0] = 1.0
        row_sum[zero_rows, 0] = 1.0
    w /= row_sum
    return w.astype('<f4', copy=False), b.astype('<u4', copy=False), bps[:nbones].astype('<f4', copy=False), bpaths[:nbones]


def describe_efmi_for_viewer(ctx: Any, mod_dir: Path) -> dict[str, Any]:
    """Build a viewer ``PackageModel`` directly from an EFMI mod directory."""
    from studio.viewer.package_descriptor import describe_package, extract_material_props, resolve_toon_textures

    src = Path(mod_dir).resolve()
    parsed = parse_mod(src)
    det_char, _reason = auto_detect_character(None, src, parsed=parsed)
    roster_by_id = {entry['id'].casefold(): entry for entry in list_characters()}
    char_entry = roster_by_id.get((det_char or '').casefold())
    actor = ''
    if char_entry:
        m = re.match(r'^chr_\d+_([a-z0-9]+)', str(char_entry.get('internal') or ''), re.I)
        if m:
            actor = m.group(1).lower()

    official_dir = _find_official_source_dir(ctx, det_char or '', actor)
    ini_stat = parsed.ini_path.stat()
    cache_version = 'efmi-v5'
    digest = hashlib.md5(
        f'{cache_version}|{src}|{ini_stat.st_size}|{int(ini_stat.st_mtime)}|{official_dir or ""}'.encode('utf-8'),
        usedforsecurity=False,
    ).hexdigest()[:16]
    cache_root = (ctx.data_root / Work.VIEWER_MESHES / 'efmi').resolve()
    cache_dir = (cache_root / digest).resolve()
    (cache_dir / 'meshes').mkdir(parents=True, exist_ok=True)
    (cache_dir / 'textures').mkdir(parents=True, exist_ok=True)
    prune_viewer_cache(cache_root, cache_dir)

    # Load official skeleton, skin bindposes & materials if available
    official_model = describe_package(official_dir) if official_dir else None
    skin_index = load_official_skin_index(official_dir) if official_dir else None
    skeletons = mirror_official_skeletons(official_dir, official_model, cache_dir) if official_dir else {}
    has_merged, global_slots, comp_official = _build_efmi_skin_tables(parsed, skin_index)

    # Index official material payloads by asset name so EFMI parts inherit Warfarin toon shading
    official_mat_by_asset: dict[str, str] = {}
    if official_model:
        off_mat_payloads = official_model.get('materialPayloads') or {}
        for pinfo in (official_model.get('parts') or {}).values():
            asset = str(pinfo.get('sourceAsset') or '').casefold()
            mk = str(pinfo.get('material') or '')
            if asset and mk in off_mat_payloads and asset not in official_mat_by_asset:
                official_mat_by_asset[asset] = off_mat_payloads[mk]

    # Mirror referenced DDS files into cache_dir/textures (hardlink when on same volume, else copy)
    textures_meta: dict[str, dict[str, Any]] = {}
    res_to_tex_key: dict[str, str] = {}
    t_counter = 0
    for rname, rdef in parsed.resources.items():
        if not rdef.filename or not rdef.filename.lower().endswith('.dds'):
            continue
        fpath = resource_path(parsed.root, rdef)
        if not fpath or not fpath.is_file():
            continue
        tkey = f'TextureEfmi_{t_counter}'
        rel_dds = f'textures/tex_{t_counter}.dds'
        t_counter += 1
        dst_dds = cache_dir / rel_dds
        if not dst_dds.is_file():
            try:
                os.link(fpath, dst_dds)
            except OSError:
                shutil.copy2(fpath, dst_dds)
        is_linear = any(tok in fpath.name.lower() for tok in ('normal', '_n.', 'linear', 'bc5', 'mask', '_m.'))
        textures_meta[tkey] = {'dds': rel_dds, 'path': '', 'linear': is_linear, 'sourceAsset': fpath.stem}
        res_to_tex_key[rname] = tkey

    meshes_meta: dict[str, dict[str, Any]] = {}
    mesh_meta: dict[str, dict[str, Any]] = {}
    materials: dict[str, dict[str, Any]] = {}
    material_payloads: dict[str, str] = {}
    parts: dict[str, dict[str, Any]] = {}
    part_groups_list: list[dict[str, Any]] = []
    var_values_seen: dict[str, set[int]] = {}
    var_eq_re = re.compile(r'\$([\\\w]+)\s*==\s*(-?\d+)(?![\w.])')

    loaded_bufs_cache: dict[tuple[str, str, str, str], dict[str, Any] | None] = {}
    skin_cache: dict[tuple[int, str, str, str, str], tuple[np.ndarray, np.ndarray, np.ndarray, list[str]] | None] = {}
    written_mesh_cache: dict[tuple[Any, ...], tuple[str, int, int, int, int]] = {}
    default_env = {
        (k if k.startswith('$') else f'${k}'): float(v)
        for k, v in (parsed.defaults or {}).items()
    }
    _MAX_COMPONENT_GROUPS = 64
    part_idx = 0
    any_skinned = False

    def _draw_active_by_default(conds: list[str] | tuple[str, ...]) -> bool:
        for expr in conds:
            if not expr:
                continue
            try:
                val = eval_default_expression(expr, default_env)
                if val is not None and not bool(val):
                    return False
            except (ValueError, TypeError, KeyError, SyntaxError):
                pass
        return True

    for cid, comp in sorted(parsed.components.items()):
        if not comp.draws:
            continue
        grp_parts: list[dict[str, Any]] = []
        off_meta = comp_official.get(cid)
        off_asset = str((off_meta or {}).get('name') or '').casefold()
        comp_base_payload = official_mat_by_asset.get(off_asset, '')

        comp_tex_bindings: dict[str, str] = {}
        for kind, rname in (comp.texture_refs or {}).items():
            tkey = res_to_tex_key.get(rname)
            if not tkey:
                continue
            klow = kind.lower()
            if 'diffuse' in klow or 'base' in klow or 'albedo' in klow:
                comp_tex_bindings.setdefault('_BaseMap', tkey)
            elif 'normal' in klow or 'bump' in klow:
                comp_tex_bindings.setdefault('_BumpMap', tkey)
            elif 'light' in klow or 'mask' in klow:
                comp_tex_bindings.setdefault('_MetallicGlossMap', tkey)

        # Group draws sharing identical buffers + visibility expression + texture overrides
        # and deduplicate repeated (first, count) slices. For pathological mods with thousands
        # of combinatorial draws (e.g. shader-slot / color-matrix expansion like 118k draws
        # over 17 geometry slices), collapse to one representative draw per unique geometry
        # slice (preferring default-active draws) so cache stays ~10-30 MB and loads in seconds.
        source_draws = comp.draws
        if len(source_draws) > 512:
            active_only = [d for d in source_draws if _draw_active_by_default(d.conditions or ())]
            chosen_pool = active_only if active_only else source_draws
            dedup_by_slice: dict[tuple[Any, ...], Any] = {}
            for d in chosen_pool:
                rm = dict(comp.resources)
                rm.update(d.resources or {})
                skey_draw = (rm.get('vb0', ''), rm.get('ib', ''), int(d.first), int(d.count), d.inverse_atlas_uv)
                if skey_draw not in dedup_by_slice:
                    dedup_by_slice[skey_draw] = d
            source_draws = list(dedup_by_slice.values())

        grouped_draws: list[dict[str, Any]] = []
        group_index: dict[tuple[Any, ...], int] = {}
        for draw in source_draws:
            res_map = dict(comp.resources)
            res_map.update(draw.resources or {})
            vb0_name = res_map.get('vb0', '')
            vb1_name = res_map.get('vb1', '')
            vb2_name = res_map.get('vb2', '')
            ib_name = res_map.get('ib', '')
            if not vb0_name or not ib_name:
                continue
            tex_bindings = dict(comp_tex_bindings)
            inverse_uv = draw.inverse_atlas_uv
            for kind, rname in (draw.texture_refs or {}).items():
                tkey = res_to_tex_key.get(rname)
                if not tkey:
                    continue
                if 'diffuse' in kind.lower() or 'base' in kind.lower():
                    tex_bindings['_BaseMap'] = tkey
                elif inverse_uv and kind == 'NormalMap':
                    tex_bindings['_BumpMap'] = tkey
                elif inverse_uv and kind == 'LightMap':
                    tex_bindings['_MetallicGlossMap'] = tkey
            vis_expr = ' && '.join(c for c in (draw.conditions or []) if c)
            gkey = (vb0_name, vb1_name, vb2_name, ib_name, vis_expr, tuple(sorted(tex_bindings.items())), inverse_uv)
            if gkey not in group_index:
                group_index[gkey] = len(grouped_draws)
                grouped_draws.append({
                    'res_map': res_map,
                    'bkey': (vb0_name, vb1_name, vb2_name, ib_name),
                    'vis_expr': vis_expr,
                    'tex_bindings': tex_bindings,
                    'inverse_atlas_uv': inverse_uv,
                    'name': draw.mesh_name or f'C{cid}_{len(grouped_draws)}',
                    'slices': [],
                    'seen_slices': set(),
                    'conds': tuple(draw.conditions or ()),
                })
            entry = grouped_draws[group_index[gkey]]
            sl = (int(draw.first), int(draw.count))
            if sl[1] > 0 and sl not in entry['seen_slices']:
                entry['seen_slices'].add(sl)
                entry['slices'].append(sl)

        if len(grouped_draws) > _MAX_COMPONENT_GROUPS:
            default_groups = [g for g in grouped_draws if _draw_active_by_default(g['conds'])]
            grouped_draws = default_groups[:_MAX_COMPONENT_GROUPS] if default_groups else grouped_draws[:_MAX_COMPONENT_GROUPS]

        for d_i, grp in enumerate(grouped_draws):
            if not grp['slices']:
                continue
            bkey = grp['bkey']
            res_map = grp['res_map']
            inverse_uv = grp['inverse_atlas_uv']
            geom_key = (cid, bkey, tuple(grp['slices']), inverse_uv)
            if geom_key in written_mesh_cache:
                mkey, vcount_out, total_indices, bone_count, _fsize = written_mesh_cache[geom_key]
            else:
                mkey = f'MeshEfmi_C{cid}_{d_i}'
                rel_mesh = f'meshes/c{cid}_{d_i}.mesh'
                mesh_file = cache_dir / rel_mesh
                bone_count = 0
                total_indices = sum(cnt for _st, cnt in grp['slices'])
                vcount_out = 0

                if not mesh_file.is_file():
                    if bkey not in loaded_bufs_cache:
                        try:
                            loaded_bufs_cache[bkey] = load_mesh_buffers(parsed.root, parsed, res_map)
                        except (OSError, ValueError, KeyError, struct.error):
                            loaded_bufs_cache[bkey] = None
                    bufs = loaded_bufs_cache[bkey]
                    if not bufs:
                        continue
                    all_ib = bufs['ib']
                    ib_len = len(all_ib)
                    chunks = [
                        np.ascontiguousarray(all_ib[st:st + cnt], dtype=np.uint32)
                        for st, cnt in grp['slices']
                        if cnt > 0 and 0 <= st and st + cnt <= ib_len
                    ]
                    if not chunks:
                        continue
                    sub_ib = chunks[0] if len(chunks) == 1 else np.concatenate(chunks)
                    total_indices = int(sub_ib.size)

                    skey = (cid, *bkey)
                    if skey not in skin_cache:
                        skin_cache[skey] = _remap_efmi_skin(
                            cid,
                            bufs.get('weights'),
                            bufs.get('blend_indices'),
                            has_merged,
                            global_slots,
                            comp_official,
                        )
                    skin_tuple = skin_cache[skey]
                    if skin_tuple is not None:
                        sw, sb, bps, bpaths = skin_tuple
                        bone_count = len(bpaths)
                        any_skinned = True
                    else:
                        sw = sb = bps = bpaths = None

                    uv_extra = bufs.get('extra_uvs') or {}
                    compacted = compact_indexed_mesh(
                        sub_ib,
                        vertices=bufs['positions'],
                        normals=bufs.get('normals'),
                        tangents=bufs.get('tangents'),
                        uvs=[bufs.get('uv'), uv_extra.get(2)],
                        skin_weights=sw,
                        skin_bones=sb,
                    )
                    vcount_out = compacted['vertex_count']
                    if vcount_out == 0:
                        continue

                    if inverse_uv and compacted['uvs'][0] is not None:
                        affine = np.asarray(inverse_uv, dtype=np.float32)
                        uv0 = compacted['uvs'][0]
                        uv0 *= affine[:2]
                        uv0 += affine[2:]

                    write_effmesh(
                        mesh_file,
                        name=grp['name'],
                        vertices=compacted['vertices'],
                        normals=compacted['normals'],
                        tangents=compacted['tangents'],
                        uvs=compacted['uvs'],
                        indices=compacted['indices'],
                        submeshes=[(0, 0, int(compacted['indices'].size), 0, 0, vcount_out)],
                        skin_weights=compacted['skin_weights'],
                        skin_bones=compacted['skin_bones'],
                        bindposes=bps,
                        bone_paths=bpaths,
                        source='efmi-viewer',
                    )
                else:
                    if skeletons and (has_merged and global_slots or cid in comp_official):
                        any_skinned = True

                if not mesh_file.is_file():
                    continue

                fsize = mesh_file.stat().st_size
                meshes_meta[mkey] = {'path': rel_mesh}
                mesh_meta[mkey] = {
                    'path': rel_mesh,
                    'part': grp['name'],
                    'vertexCount': vcount_out,
                    'indexCount': int(total_indices),
                    'shapeNames': [],
                    'boneCount': bone_count,
                    'authorOffset': 0,
                    'authorLength': fsize,
                    'authorHash': '',
                    'material': '',
                }
                written_mesh_cache[geom_key] = (mkey, vcount_out, int(total_indices), bone_count, fsize)

            mat_key = f'MaterialEfmi_C{cid}_{d_i}'
            materials[mat_key] = {'path': '', 'sourcePath': '', 'textureBindings': grp['tex_bindings']}
            if comp_base_payload:
                material_payloads[mat_key] = comp_base_payload

            vis_expr = grp['vis_expr']
            for vm in var_eq_re.finditer(vis_expr):
                var_values_seen.setdefault('$' + vm.group(1), set()).add(int(vm.group(2)))

            clean_name = re.sub(r'^CommandList_Draw_', '', grp['name'], flags=re.I)
            pname = f'C{cid}_{clean_name}_{part_idx}'
            part_idx += 1
            parts[pname] = {
                'mesh': mkey,
                'visible': vis_expr,
                'materialSlot': '0',
                'material': mat_key,
                'materials': [mat_key],
                'defaultVisible': True,
            }
            grp_parts.append({'name': pname, 'displayName': clean_name, 'defaultVisible': True})

        if grp_parts:
            part_groups_list.append({
                'key': f'efmi_c{cid}',
                'label': f'Component {cid}',
                'parts': grp_parts,
            })

    # Build viewer switchGroups & constants from EFMI defaults + key_swaps
    constants: dict[str, dict[str, Any]] = {}
    for k, v in (parsed.defaults or {}).items():
        var = k if k.startswith('$') else f'${k}'
        constants[var] = {'value': v, 'persist': True}

    switch_groups: list[dict[str, Any]] = []
    for var in sorted(set(var_values_seen) | parsed.key_swaps.keys() | parsed.float_key_swaps.keys()):
        meta = parsed.key_swaps.get(var) or {}
        if var in parsed.float_key_swaps:
            vals = list(parsed.float_key_swaps[var])
            default_val = min(vals, key=lambda value: abs(value - parsed.defaults.get(var, vals[0])))
        else:
            vals, default_val = switch_states(var, meta.get('values') or [], var_values_seen.get(var, ()), parsed.defaults)
        if len(vals) <= 1:
            continue
        constants.setdefault(var, {'value': default_val, 'persist': True})
        switch_groups.append({
            'variable': var,
            'name': var.lstrip('$'),
            'label': var.lstrip('$'),
            'key': str(meta.get('key') or ''),
            'type': 'cycle',
            'defaultValue': default_val,
            'currentValue': default_val,
            'values': vals,
            'valuePartCounts': {},
        })

    material_props = extract_material_props(
        material_payloads,
        {key: info.get('textureBindings') or {} for key, info in materials.items()},
    )
    has_animation = bool(skeletons) and any_skinned

    root_id = ctx.register_dynamic_root('viewer-efmi', cache_dir)
    tex_cache_dir = (ctx.data_root / Work.TEXTURES).resolve()
    tex_cache_dir.mkdir(parents=True, exist_ok=True)
    tex_cache_root_id = ctx.register_dynamic_root('viewer-texcache-v2', tex_cache_dir)

    model: dict[str, Any] = {
        'id': src.name,
        'format': 'EFMI',
        'ecosystem': 'efmi',
        'capabilities': {
            'animation': has_animation,
            'expressions': has_animation,
            'saveState': False,
        },
        'actor': actor,
        'keySwitchEnabled': False,
        'constants': constants,
        'textures': textures_meta,
        'materials': materials,
        'materialPayloads': material_payloads,
        'materialProps': material_props,
        'meshes': meshes_meta,
        'skeletons': skeletons,
        'meshMeta': mesh_meta,
        'parts': parts,
        'partGroups': part_groups_list,
        'replaces': {},
        'keySwitches': [],
        'switchGroups': switch_groups,
        'shapeControls': [],
        'stateIni': None,
        'rootId': root_id,
        'packageDir': str(cache_dir),
        'sourceDir': str(src),
        'texCacheDir': str(tex_cache_dir),
        'texCacheRootId': tex_cache_root_id,
    }
    model['toonTextures'] = resolve_toon_textures(ctx, model)

    if char_entry:
        model['charId'] = char_entry['id']
        model['charDisplay'] = char_entry['display_name']
    elif actor:
        wf_key = resolve_character_key(actor)
        if wf_key:
            model['charDisplay'] = wf_key

    # Attach official character source as optional unreplaced baseParts when available
    if official_model and official_dir:
        base = dict(official_model)
        replaced_assets = {str(meta.get('name') or '').casefold() for meta in comp_official.values() if meta.get('name')}
        kept_parts = {}
        for pname, pinfo in (base.get('parts') or {}).items():
            asset = str(pinfo.get('sourceAsset') or '').casefold()
            if pinfo.get('defaultVisible') and asset not in replaced_assets:
                kept_parts[pname] = pinfo
        if kept_parts:
            base['parts'] = kept_parts
            base.update(
                rootId=ctx.register_dynamic_root('viewer-base', official_dir),
                packageDir=str(official_dir),
                texCacheDir=str(tex_cache_dir),
                texCacheRootId=tex_cache_root_id,
            )
            base['toonTextures'] = resolve_toon_textures(ctx, base)
            model['baseParts'] = base

    if has_animation and actor:
        from studio.viewer.local_companions import attach_actor_companions

        attach_actor_companions(ctx, model, actor, tex_cache_dir, tex_cache_root_id)

    return model
