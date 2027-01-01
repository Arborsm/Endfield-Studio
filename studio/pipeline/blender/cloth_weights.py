"""Transfer selected mesh weights to existing cloth bone chains.

This is an experimental, config-driven helper intended to run after
``studio/pipeline/blender/physics.py``. It does not create bones or colliders;
it only moves part of the weight of explicitly matched objects onto already
existing chains.

Run:
blender -b input.blend -noaudio --python studio/pipeline/blender/cloth_weights.py -- <rules_json> <out_blend> [report_json]
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
import time
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.pipeline.blender.runtime import scene_rig_armatures  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    """Apply configured cloth bone-chain weight transfer rules to a blend scene."""
    import bpy

    if argv is None:
        args = sys.argv[sys.argv.index('--') + 1 :] if '--' in sys.argv else []
    else:
        args = list(argv)
    if len(args) < 2:
        raise SystemExit(
            'usage: studio/pipeline/blender/cloth_weights.py -- '
            '<rules_json> <out_blend> [report_json]'
        )
    rules_path = Path(args[0]).resolve()
    out_blend = Path(args[1]).resolve()
    report_path = Path(args[2]).resolve() if len(args) > 2 else None
    rules = json.loads(rules_path.read_text(encoding='utf-8'))
    if isinstance(rules, dict):
        rules = rules.get('rules', [])
    if not isinstance(rules, list) or not rules:
        raise SystemExit(
            'cloth weight rules must be a non-empty list or '
            '{"rules": [...]} object'
        )

    armatures = scene_rig_armatures(bpy)
    if len(armatures) != 1:
        raise RuntimeError(
            f'expected exactly one armature, got {len(armatures)}'
        )
    arm = armatures[0]
    start = time.time()
    report: dict[str, Any] = {'rules': [], 'rule_count': len(rules)}

    for rule_index, rule in enumerate(rules):
        pattern = rule.get('object_pattern') or rule.get('object')
        prefixes = rule.get('bone_prefixes') or []
        if not pattern or not prefixes:
            raise RuntimeError(
                f'cloth weight rule {rule_index} requires object_pattern '
                f'and bone_prefixes'
            )
        objects = [
            o
            for o in bpy.data.objects
            if o.type == 'MESH' and pattern in o.name
        ]
        if not objects:
            raise RuntimeError(
                f'cloth weight rule {rule_index} matched no mesh objects: '
                f'{pattern}'
            )

        chains = []
        missing_prefixes = []
        for prefix in prefixes:
            bones = sorted(
                (b for b in arm.data.bones if b.name.startswith(prefix)),
                key=lambda b: b.name,
            )
            if len(bones) < 2:
                missing_prefixes.append(prefix)
            else:
                chains.append(bones)
        if missing_prefixes:
            raise RuntimeError(
                f'cloth weight rule {rule_index} missing bone chains: '
                f'{missing_prefixes}'
            )

        segments = []
        for bones in chains:
            for a_bone, b_bone in zip(bones[:-1], bones[1:]):
                segments.append((
                    a_bone.name,
                    b_bone.name,
                    a_bone.head_local.copy(),
                    b_bone.head_local.copy(),
                ))
        if not segments:
            raise RuntimeError(
                f'cloth weight rule {rule_index} produced no chain segments'
            )

        def nearest_segment(point: Any, segs: list[Any] = segments) -> tuple[str, str, float]:
            best = None
            for an, bn, a_pt, b_pt in segs:
                ab = b_pt - a_pt
                den = ab.length_squared
                t = (
                    0.0
                    if den < 1e-12
                    else max(0.0, min(1.0, (point - a_pt).dot(ab) / den))
                )
                q = a_pt + ab * t
                d = (point - q).length_squared
                if best is None or d < best[0]:
                    best = (d, an, bn, t)
            assert best is not None
            return best[1:]

        axis = rule.get('axis', 'z')
        axis_index = {'x': 0, 'y': 1, 'z': 2}.get(str(axis).lower())
        if axis_index is None:
            raise RuntimeError(
                f'cloth weight rule {rule_index} unsupported axis: {axis}'
            )
        high = float(rule.get('high', rule.get('z_hi', 1.06)))
        low = float(rule.get('low', rule.get('z_lo', 0.86)))
        max_transfer = float(rule.get('max_transfer', 0.9))
        if high <= low:
            raise RuntimeError(
                f'cloth weight rule {rule_index} requires high > low'
            )

        rule_report: dict[str, Any] = {
            'object_pattern': pattern,
            'objects': [],
            'segments': len(segments),
        }
        arm_inv = arm.matrix_world.inverted()
        for ob in objects:
            vgs = {g.name: g for g in ob.vertex_groups}
            for bones in chains:
                for bone in bones:
                    if bone.name not in vgs:
                        vgs[bone.name] = ob.vertex_groups.new(name=bone.name)
            changed = 0
            total_weight = 0.0
            max_seen = 0.0
            mw = ob.matrix_world
            for vert in ob.data.vertices:
                pt = arm_inv @ (mw @ vert.co)
                h = pt[axis_index]
                if h >= high:
                    continue
                factor = (
                    max_transfer
                    if h <= low
                    else max_transfer * (high - h) / (high - low)
                )
                if factor <= 0.0:
                    continue
                an, bn, t = nearest_segment(pt)
                for ge in vert.groups:
                    ge.weight *= 1.0 - factor
                vgs[an].add([vert.index], factor * (1.0 - t), 'ADD')
                vgs[bn].add([vert.index], factor * t, 'ADD')
                changed += 1
                total_weight += factor
                max_seen = max(max_seen, factor)
            rule_report['objects'].append({
                'object': ob.name,
                'vertices': len(ob.data.vertices),
                'changed': changed,
                'average_transfer': total_weight / max(1, changed),
                'max_transfer': max_seen,
            })
            print(
                'CLOTHWEIGHTS',
                ob.name,
                'changed',
                changed,
                'avg_f',
                total_weight / max(1, changed),
                'segments',
                len(segments),
            )
        report['rules'].append(rule_report)

    out_blend.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(
        filepath=str(out_blend), check_existing=False
    )
    report['elapsed_seconds'] = time.time() - start
    if report_path:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8'
        )
    print('SAVED', out_blend)
    return 0


if __name__ == '__main__':
    main()
