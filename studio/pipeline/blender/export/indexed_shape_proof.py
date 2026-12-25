"""Reconcile indexed position additions against retained EFF parts and their actual switch bindings."""
from __future__ import annotations

import configparser
from pathlib import Path

from studio.pipeline.efmi.model import ParsedMod
from studio.pipeline.efmi.packed_shapes import expected_shape_parts


def indexed_shape_evidence(
    parsed: ParsedMod, package_dir: Path, read_mesh, driven_shape_reports, export_objects, mesh_part_id,
) -> list[dict]:
    if not parsed.indexed_shapes:
        return []
    from studio.pipeline.blender.export.morph_proof import verified_shape_bindings

    root = Path(parsed.root).resolve()
    expected = expected_shape_parts(export_objects, mesh_part_id)
    retained = {}
    for item in parsed.indexed_shapes:
        if item.shader.is_relative_to(root) and item.base in expected:
            retained.setdefault(item.shader, []).append(item)
    if not retained:
        return []
    package_dir = Path(package_dir)
    names = {item.channel for items in retained.values() for item in items}
    bindings = verified_shape_bindings(package_dir, names, read_mesh)
    config = configparser.ConfigParser(interpolation=None, delimiters=('=',), strict=False)
    config.read(package_dir / 'mod.ini', encoding='utf-8-sig')
    expressions = {row.get('variable'): row.get('value') for key, row in config.items() if key.startswith('Parameter')}
    controls = {row['channel']: row for row in driven_shape_reports}
    reports = []
    for shader, items in retained.items():
        first = items[0]
        driver, state, channel = first.driver, first.state, first.channel
        wanted = set().union(*(expected[item.base].get(channel, ()) for item in items))
        control = controls.get(channel)
        reason = ''
        parts = set()
        if any((item.driver, item.state) != (driver, state) for item in items):
            reason = 'Indexed pass has multiple source switch gates.'
        elif not control or control['driver_var'] != driver or str(state) not in control['state_map']:
            reason = f'No switch binding for {driver} == {state}.'
        else:
            variable = control['parameter']
            translated = control['state_map'][str(state)]
            gate = f"({control['eff_switch_var']} == {translated})"
            if expressions.get(variable) != gate:
                reason = f'Expected indexed position switch expression {gate}.'
            else:
                parts = {part for part in wanted if bindings.get(channel, {}).get(part) == variable}
                if not parts or parts != wanted:
                    reason = 'Indexed position channel or driver missing on retained mesh parts.'
        reports.append({
            'shader': shader.relative_to(root).as_posix(), 'channels': [channel], 'verified': not reason,
            'driver': driver, 'state': state, 'parts': sorted(parts), 'reason': reason,
            'sources': [item.section.name for item in items], 'offset_count': sum(item.count for item in items),
        })
    return reports
