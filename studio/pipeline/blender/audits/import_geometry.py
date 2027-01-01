"""Deep geometry audit for an exported EFF package.

Run:
blender -b -noaudio --python studio/pipeline/blender/audits/import_geometry.py -- <package_dir> <out_json>
"""
from __future__ import annotations

import json
import math
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.pipeline.blender.runtime import (  # noqa: E402
    ensure_eff_addon,
    import_eff_package,
)


def _edge_limit_for_object(obj: Any) -> float:
    target_asset = str(obj.data.get('eiem_target_asset') or '').lower()
    if target_asset.startswith('s_wpn_') or (
        len(obj.vertex_groups) == 0 and 'wpn_' in obj.name.lower()
    ):
        return 2.5
    return 0.85


def main(argv: list[str] | None = None) -> int:
    """Import an exported EFF package and audit vertex bounds, weights, and edge lengths."""
    import bpy

    ensure_eff_addon()
    if argv is None:
        args = sys.argv[sys.argv.index('--') + 1 :] if '--' in sys.argv else []
    else:
        args = list(argv)
    if len(args) < 2:
        raise SystemExit(
            'usage: studio/pipeline/blender/audits/import_geometry.py -- '
            '<package_dir> <out_json>'
        )
    package = Path(args[0]).resolve()
    out = Path(args[1]).resolve()

    res = import_eff_package(
        package, clean=False, include_physics=False
    )
    report: dict[str, Any] = {
        'package': str(package),
        'import_result': list(res),
        'objects': [],
    }
    for obj in bpy.data.objects:
        if obj.type != 'MESH':
            continue
        me = obj.data
        edge_limit = _edge_limit_for_object(obj)
        coords: list[tuple[float, float, float]] = []
        bad = 0
        far = 0
        minv = [math.inf] * 3
        maxv = [-math.inf] * 3
        for vert in me.vertices:
            co = vert.co
            vals = (co.x, co.y, co.z)
            coords.append(vals)
            if any((not math.isfinite(x)) or abs(x) > 20.0 for x in vals):
                bad += 1
            if any(abs(x) > 3.0 for x in vals):
                far += 1
            for i, x in enumerate(vals):
                minv[i] = min(minv[i], x)
                maxv[i] = max(maxv[i], x)
        weight_bad = 0
        weight_sum_bad = 0
        for vert in me.vertices:
            total = 0.0
            for group in vert.groups:
                w = float(group.weight)
                if not math.isfinite(w) or w < -1e-5 or w > 1.0001:
                    weight_bad += 1
                total += w
            if vert.groups and (total < 0.999 or total > 1.001):
                weight_sum_bad += 1
        max_edge_len = 0.0
        huge_edge_tris = 0
        for poly in me.polygons:
            if len(poly.vertices) < 3:
                continue
            p0 = me.vertices[poly.vertices[0]].co
            p1 = me.vertices[poly.vertices[1]].co
            p2 = me.vertices[poly.vertices[2]].co
            edge_len = max(
                (p1 - p0).length, (p2 - p1).length, (p0 - p2).length
            )
            if edge_len > max_edge_len:
                max_edge_len = edge_len
            if edge_len > edge_limit:
                huge_edge_tris += 1
        report['objects'].append({
            'name': obj.name,
            'section': me.get('eiem_section'),
            'target_asset': me.get('eiem_target_asset'),
            'vertices': len(me.vertices),
            'polygons': len(me.polygons),
            'min': minv if coords else None,
            'max': maxv if coords else None,
            'bad_or_huge_vertices': bad,
            'vertices_over_3m': far,
            'bad_weight_values': weight_bad,
            'bad_weight_sums': weight_sum_bad,
            'max_edge_len': round(max_edge_len, 4),
            'huge_edge_tris': huge_edge_tris,
            'hide_render': bool(obj.hide_render),
        })
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8'
    )
    print('IMPORT_RESULT', res, 'objects', len(report['objects']))
    print('WROTE', out)
    return 0


if __name__ == '__main__':
    main()
