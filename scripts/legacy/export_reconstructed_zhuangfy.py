"""Prototype EFMI reconstruction -> EFF Format 3 export for Zhuang Fangyi.

Historical baseline prototype preserved per ``AGENTS.md`` (prefer the generic
``studio/pipeline/`` stages for new work). Expects the armature-test ``.blend``
containing both the official ``chr_0030`` source import and reconstructed EFMI
objects.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.paths import Work, data_root  # noqa: E402


def _target_token(obj: Any) -> str | None:
    name = obj.name
    if name.startswith('C0_'):
        return 'cloth_01_lod0'
    if name.startswith('C1_'):
        return 'hair_01_lod0'
    if name.startswith('C3_'):
        return 'face_01_lod0'
    if name.startswith('C4_'):
        return 'body_01_lod0'
    if name.startswith('C5_'):
        return 'eyebrow_01_lod0'
    if name.startswith('C6_'):
        return 'iris_01_lod0'
    if name.startswith('C7_'):
        return 'eyeshadow_01_lod0'
    return None


def main(argv: list[str] | None = None) -> int:
    """Run the legacy Zhuang Fangyi prototype export inside Blender."""
    import bpy
    import EFF_Blender.eiem_blender_addon as addon

    try:
        import EFF_Blender.eiem_blender_controls as controls
    except ImportError:
        controls = None

    if argv is None:
        args = sys.argv[sys.argv.index('--') + 1 :] if '--' in sys.argv else []
    else:
        args = list(argv)
    if len(args) < 1:
        raise SystemExit(
            'usage: scripts/legacy/export_reconstructed_zhuangfy.py -- '
            '<output_dir> [--report path] [--lods 0,1,2,3] [--switches]'
        )
    out = Path(args[0]).resolve()
    report_path: Path | None = None
    lod_levels = [0]
    use_switches = False
    for i, arg in enumerate(args):
        if arg == '--report' and i + 1 < len(args):
            report_path = Path(args[i + 1]).resolve()
        if arg == '--lods' and i + 1 < len(args):
            lod_levels = [int(x) for x in args[i + 1].split(',') if x.strip()]
        if arg == '--switches':
            use_switches = True
    use_efmi_materials = '--efmi-materials' in args

    def find_official(token: str) -> Any:
        lowered = token.lower()
        candidates = [
            o
            for o in bpy.data.objects
            if o.type == 'MESH' and lowered in o.name.lower()
        ]
        if token == 'cloth_01_lod0':
            candidates = [
                o for o in candidates if 'cloth_01_lod0' in o.name.lower()
            ]
        if len(candidates) != 1:
            raise RuntimeError(
                f'official token {token} '
                f'candidates={[o.name for o in candidates]}'
            )
        return candidates[0]

    arm = next(
        (o for o in bpy.data.objects if o.type == 'ARMATURE'), None
    )
    if not arm:
        raise RuntimeError('missing armature')
    reconstructed = [
        o
        for o in bpy.data.objects
        if o.type == 'MESH' and re.match(r'^C[0134567]_', o.name)
    ]
    reconstructed = sorted(reconstructed, key=lambda o: o.name)
    if len(reconstructed) != 21:
        print('WARNING reconstruction count', len(reconstructed))

    copy_data_keys = (
        'eiem_section',
        'eiem_source',
        'eiem_asset',
        'eiem_target_path',
        'eiem_target_asset',
        'eiem_coordinate_space',
    )
    bindings: list[dict[str, Any]] = []
    bound: list[Any] = []
    for ef in reconstructed:
        token = _target_token(ef)
        if not token:
            continue
        off = find_official(token)
        for key in list(ef.data.keys()):
            if key.startswith('eiem_') or key.startswith('author_'):
                del ef.data[key]
        for key in copy_data_keys:
            if key in off.data:
                ef.data[key] = off.data[key]
        if ef.data.uv_layers:
            ef.data.uv_layers[0].name = 'UV0'

        group_path_map = ef.get('eiem_vertex_group_bone_paths_json')
        for key in list(ef.keys()):
            if key.startswith('eiem_'):
                del ef[key]
        for key in off.keys():
            if key.startswith('eiem_'):
                ef[key] = off[key]
        if group_path_map:
            ef['eiem_vertex_group_bone_paths_json'] = group_path_map

        while len(ef.data.materials):
            ef.data.materials.pop(index=0)
        for slot in off.material_slots:
            ef.data.materials.append(slot.material)
        for poly in ef.data.polygons:
            poly.material_index = 0

        mod = ef.modifiers.get('EFF Armature') or ef.modifiers.new(
            'EFF Armature', 'ARMATURE'
        )
        mod.object = arm
        ef.hide_render = False
        try:
            ef.hide_set(False)
        except RuntimeError:
            pass
        bound.append(ef)
        bindings.append({
            'efmi_object': ef.name,
            'target_token': token,
            'official_object': off.name,
            'target_path': str(ef.data.get('eiem_target_path', '')),
            'target_asset': str(ef.data.get('eiem_target_asset', '')),
            'vertices': len(ef.data.vertices),
            'triangles': (
                len(ef.data.loop_triangles)
                if ef.data.loop_triangles
                else len(ef.data.polygons)
            ),
            'vertex_groups': len(ef.vertex_groups),
            'materials': [
                s.material.name if s.material else None
                for s in ef.material_slots
            ],
        })

    bound_set = set(bound)
    for obj in bpy.data.objects:
        if (
            obj.type != 'MESH'
            or obj in bound_set
            or obj.find_armature() != arm
        ):
            continue
        if re.match(r'^C[28]_', obj.name) or re.match(
            r'^C[0134567]_', obj.name
        ):
            for key in list(obj.keys()):
                if key.startswith('eiem_'):
                    del obj[key]

    switch_info: list[dict[str, Any]] = []

    if use_efmi_materials:
        texroot = data_root() / Work.TEXTURE_PREVIEWS

        def tex(name: str) -> str:
            path = texroot / name
            if not path.is_file():
                raise RuntimeError(
                    'missing converted texture preview: ' + str(path)
                )
            return str(path)

        specs = {
            'cloth_01_lod0': {
                '_BaseMap': tex('0f9e1087-156318-0-DiffuseMap.png'),
                '_BumpMap': tex('0f9e1087-156318-0-NormalMap.png'),
            },
            'body_01_lod0': {
                '_BaseMap': tex('0f9e1087-156318-0-DiffuseMap.png'),
                '_BumpMap': tex('0f9e1087-156318-0-NormalMap.png'),
            },
            'hair_01_lod0': {
                '_BaseMap': tex('6af95e58-52332-0-DiffuseMap.png'),
            },
            'face_01_lod0': {
                '_BaseMap': tex('bdc966a9-11538-0-DiffuseMap.png'),
            },
            'eyebrow_01_lod0': {
                '_BaseMap': tex('59f6bc2f-3234-0-DiffuseMap.png'),
            },
            'iris_01_lod0': {
                '_BaseMap': tex('0d2ddddc-1032-0-DiffuseMap.png'),
            },
        }
        material_cache: dict[str, Any] = {}
        transparent_cloth = None

        def make_override(
            source_mat: Any,
            spec: dict[str, str],
            suffix: str = '_EFMI_override',
        ) -> Any:
            mat = source_mat.copy()
            mat.name = source_mat.name + suffix
            for prop, path in spec.items():
                mat['eiem_texture.' + prop] = path
            return mat

        def make_transparent(mat: Any) -> Any:
            copied = mat.copy()
            copied.name = mat.name + '_transparent'
            for key, value in {
                '_SurfaceType': '1',
                '_BlendMode': '4',
                '_SrcBlend': '1',
                '_DstBlend': '10',
                '_ZWrite': '1',
                '_TransparentDepthWrite': '1',
                '_EnableOutline': '0',
                '_UseEmission': '0',
            }.items():
                copied['eiem_float.' + key] = value
            return copied

        for obj in bound:
            token = _target_token(obj)
            spec = specs.get(token or '')
            if (
                not token
                or not spec
                or not obj.material_slots
                or not obj.material_slots[0].material
            ):
                continue
            if token not in material_cache:
                material_cache[token] = make_override(
                    obj.material_slots[0].material, spec
                )
            use_transparent = (
                bool(obj.get('efmi_ttl_draw')) and token == 'cloth_01_lod0'
            )
            if use_transparent:
                if transparent_cloth is None:
                    transparent_cloth = make_transparent(material_cache[token])
                obj.data.materials[0] = transparent_cloth
            else:
                obj.data.materials[0] = material_cache[token]
            for poly in obj.data.polygons:
                poly.material_index = 0

        colour_variants = []
        if '--efmi-material-switches' in args:
            base_cloth = material_cache.get('cloth_01_lod0')
            transparent_base = transparent_cloth or (
                make_transparent(base_cloth) if base_cloth is not None else None
            )
            colour_mats: dict[str, list[Any]] = {
                'clothcolor': [],
                'underwearcolor': [],
            }
            if base_cloth is not None:
                for variable, base in (
                    ('clothcolor', transparent_base),
                    ('underwearcolor', base_cloth),
                ):
                    if base is None:
                        continue
                    for index in range(6):
                        mat = base.copy() if index else base
                        if index:
                            mat.name = f'{base.name}_colour{index}'
                            mat['eiem_texture._BaseMap'] = tex(
                                f'0f9e1087-156318-0-DiffuseMap{index}.png'
                            )
                        colour_mats[variable].append(mat)
                additions = []
                for obj in list(bound):
                    match = re.search(r'__swapkey(\d+)=(\d+)', obj.name)
                    if not match:
                        continue
                    swap = int(match.group(1))
                    if swap in (3, 4):
                        variable = 'clothcolor'
                        options = 3
                    elif swap in (5, 6):
                        variable = 'underwearcolor'
                        options = 6
                    else:
                        continue
                    obj['efmi_colour_variable'] = variable
                    obj['efmi_colour_option'] = 0
                    for option in range(1, options):
                        dup = obj.copy()
                        dup.data = obj.data.copy()
                        dup.name = f'{obj.name}__{variable}{option}'
                        dup['efmi_colour_variable'] = variable
                        dup['efmi_colour_option'] = option
                        bpy.context.scene.collection.objects.link(dup)
                        dup.data.materials[0] = colour_mats[variable][option]
                        additions.append(dup)
                        colour_variants.append(dup)
                bound.extend(additions)
                print(
                    'EFMI_COLOUR_VARIANTS',
                    [
                        (
                            o.name,
                            o.get('efmi_colour_variable'),
                            o.get('efmi_colour_option'),
                        )
                        for o in colour_variants
                    ],
                )

    if use_switches:
        if controls is None:
            raise RuntimeError('controls module unavailable')
        root = next(
            (
                collection
                for collection in bpy.context.scene.collection.children
                if collection.get('eiem_switch_root')
            ),
            None,
        )
        if root is None:
            root = bpy.data.collections.new('EFF 切换')
            root['eiem_switch_root'] = True
            bpy.context.scene.collection.children.link(root)
        keymap = {
            0: 'CTRL+5',
            1: 'CTRL+6',
            2: 'CTRL+7',
            3: 'ALT+7',
            4: 'CTRL+8',
            5: 'ALT+5',
            6: 'ALT+6',
            7: 'ALT+8',
            8: 'CTRL+9',
            9: 'F4',
            10: 'F5',
        }
        cycle_count = {
            0: 2,
            1: 2,
            2: 2,
            3: 3,
            4: 2,
            5: 3,
            6: 3,
            7: 3,
            8: 2,
            9: 2,
            10: 2,
        }
        bykey: dict[int, dict[int, list[Any]]] = {}
        for obj in bound:
            match = re.search(r'__swapkey(\d+)=(\d+)', obj.name)
            if match:
                bykey.setdefault(int(match.group(1)), {}).setdefault(
                    int(match.group(2)), []
                ).append(obj)
        for key in sorted(bykey):
            states_by_value = bykey[key]
            group = bpy.data.collections.new(f'EFMI_swapkey{key}')
            group['eiem_switch_group'] = True
            group['eiem_key'] = controls.validate_switch_key(
                keymap.get(key, 'F12')
            )
            group['eiem_label'] = f'EFMI swapkey{key}'
            root.children.link(group)
            states = []
            count = cycle_count.get(key, 2)
            for value in range(count):
                state = bpy.data.collections.new(f'value{value}')
                state['eiem_switch_state'] = True
                state['eiem_state_value'] = value
                state['eiem_default'] = value == 0
                group.children.link(state)
                states.append(state)
            group['eiem_next_state'] = count
            for value, objs in states_by_value.items():
                if not 0 <= value < count:
                    continue
                for obj in objs:
                    if obj.name not in group.objects:
                        group.objects.link(obj)
                    if obj.name not in states[value].objects:
                        states[value].objects.link(obj)
            switch_info.append({
                'swapkey': key,
                'group': group.name,
                'key': group['eiem_key'],
                'states': {
                    str(value): [o.name for o in states[value].objects]
                    for value in range(count)
                },
            })
        for variable, key_chord, count in (
            ('clothcolor', 'CTRL+I', 3),
            ('underwearcolor', 'CTRL+L', 6),
        ):
            group = bpy.data.collections.new('EFMI_' + variable)
            group['eiem_switch_group'] = True
            group['eiem_key'] = controls.validate_switch_key(key_chord)
            group['eiem_label'] = 'EFMI ' + variable
            root.children.link(group)
            states = []
            for value in range(count):
                state = bpy.data.collections.new(f'value{value}')
                state['eiem_switch_state'] = True
                state['eiem_state_value'] = value
                state['eiem_default'] = value == 0
                group.children.link(state)
                states.append(state)
            group['eiem_next_state'] = count
            for obj in bound:
                if obj.get('efmi_colour_variable') != variable:
                    continue
                option = int(obj.get('efmi_colour_option', 0))
                if obj.name not in group.objects:
                    group.objects.link(obj)
                if obj.name not in states[option].objects:
                    states[option].objects.link(obj)
            switch_info.append({
                'colour': variable,
                'group': group.name,
                'key': group['eiem_key'],
                'states': {
                    str(value): [o.name for o in states[value].objects]
                    for value in range(count)
                },
            })

    hidden_targets = []
    if '--include-hidden-omissions' in args:
        for token in ('hairshadow_01_lod0', 'cloth_02_lod0'):
            obj = find_official(token)
            obj.hide_render = True
            hidden_targets.append(obj)
    export_objects = bound + hidden_targets
    print('HIDDEN_OMISSION_TARGETS', [o.name for o in hidden_targets])

    if out.exists():
        shutil.rmtree(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    print(
        f'EXPORT_START objects={len(export_objects)} '
        f'lods={lod_levels} switches={use_switches}'
    )
    if '--debug-lod' in args:
        plan = addon.plan_switch_export(
            export_objects, include_switches=use_switches
        )
        for sample_obj in (
            bound[:1] + [x for x in bound if x.name.startswith('C0_')][:1]
        ):
            print(
                'LOD_DEBUG',
                sample_obj.name,
                'level',
                addon.mesh_lod_level(sample_obj),
                'family',
                addon.mesh_lod_family(sample_obj),
                'discovered',
                sorted(addon.discover_mesh_lods(sample_obj)),
            )
        expanded = addon.expand_lod_plan(plan, lod_levels)
        print(
            'LOD_EXPAND_DEBUG input',
            len(plan['objects']),
            'output',
            len(expanded['objects']),
            'levels',
            sorted({
                addon.mesh_lod_level(x)
                for x in expanded['objects']
                if addon.mesh_lod_level(x) is not None
            }),
        )
    result = addon.export_package(
        out,
        mesh_objects=export_objects,
        armatures=[],
        physics_objects=[],
        lod_levels=lod_levels,
        include_switches=use_switches,
        effect_roots=[],
    )
    export_summary = {
        k: result.get(k)
        for k in ('meshes', 'materials', 'textures', 'effects', 'exportSeconds')
    }
    print('EXPORT_RESULT', export_summary)
    report = {
        'bindings': bindings,
        'switch_groups': switch_info,
        'export': export_summary,
        'lod_levels': lod_levels,
        'output': str(out),
    }
    if report_path:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8'
        )
    print('DONE')
    return 0


if __name__ == '__main__':
    main()
