"""Smoke-test an exported EFF package by importing it with the official addon.

Run:
blender -b -noaudio --python studio/pipeline/blender/audits/verify_import.py -- <package_dir> <out_json> [--include-physics]
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
import time
from typing import Any

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.pipeline.blender.runtime import (  # noqa: E402
    ensure_eff_addon,
    import_eff_package,
    scene_rig_armatures,
)


def main(argv: list[str] | None = None) -> int:
    """Import an exported EFF package and summarize meshes, armatures, and physics."""
    import bpy

    ensure_eff_addon()
    if argv is None:
        args = sys.argv[sys.argv.index('--') + 1 :] if '--' in sys.argv else []
    else:
        args = list(argv)
    if len(args) < 2:
        raise SystemExit(
            'usage: studio/pipeline/blender/audits/verify_import.py -- '
            '<package_dir> <out_json> [--include-physics]'
        )
    package = Path(args[0])
    out = Path(args[1])
    start = time.time()
    include_physics = '--include-physics' in args
    res = import_eff_package(
        package, clean=False, include_physics=include_physics
    )
    objects: list[dict[str, Any]] = []
    depsgraph = bpy.context.evaluated_depsgraph_get()
    for obj in bpy.data.objects:
        if obj.type != 'MESH':
            continue
        obj_eval = obj.evaluated_get(depsgraph)
        me = obj_eval.data
        me.calc_loop_triangles()
        dims = list(obj_eval.dimensions)
        objects.append({
            'name': obj.name,
            'vertices': len(me.vertices),
            'triangles': len(me.loop_triangles),
            'dimensions': dims,
            'vertex_groups': len(obj.vertex_groups),
            'materials': [
                s.material.name if s.material else None
                for s in obj.material_slots
            ],
            'eiem_section': obj.data.get('eiem_section'),
            'eiem_target_asset': obj.data.get('eiem_target_asset'),
            'eiem_material_scope': getattr(obj, 'eiem_material_scope', None),
            'eiem_material_slot': obj.get('eiem_material_slot'),
            'hide_render': bool(obj.hide_render),
        })
    armatures = [
        {'name': o.name, 'bones': len(o.data.bones)}
        for o in scene_rig_armatures(bpy)
    ]
    physics_objects: list[dict[str, Any]] = []
    for obj in bpy.data.objects:
        kind = obj.eiem_physics.kind if hasattr(obj, 'eiem_physics') else ''
        if kind:
            physics_objects.append({
                'name': obj.name,
                'kind': kind,
                'label': obj.eiem_physics.label,
                'nodes': len(obj.eiem_physics.nodes),
                'colliders': len(obj.eiem_physics.colliders),
            })
            if kind == 'GROUP' and obj.name.startswith('EFF_AutoCloth_'):
                physics_objects[-1]['native'] = {
                    field.label: float(field.value) if field.floating else int(field.integer)
                    for field in obj.eiem_native_physics.fields if '.curve.' not in field.label
                }
                physics_objects[-1]['gravity'] = obj.eiem_physics.gravity
                physics_objects[-1]['nodeRadius'] = obj.eiem_physics.node_radius
    report = {
        'package': str(package),
        'import_result': list(res),
        'objects': objects,
        'armatures': armatures,
        'physics_objects': physics_objects,
        'counts': {
            'meshes': len(objects),
            'armatures': len(armatures),
            'materials': len(bpy.data.materials),
            'images': len(bpy.data.images),
            'physics_objects': len(physics_objects),
        },
        'elapsed_seconds': time.time() - start,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8'
    )
    print(
        'IMPORT_RESULT',
        res,
        'meshes',
        len(objects),
        'armatures',
        len(armatures),
        'materials',
        len(bpy.data.materials),
        'images',
        len(bpy.data.images),
    )
    print('WROTE', out)
    return 0


if __name__ == '__main__':
    main()
