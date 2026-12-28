"""Verify proposed draw edits against the trial package, after export and deduplication."""
from __future__ import annotations

from math import isclose

from studio.pipeline.efmi.material_slots import texture_slots
from studio.pipeline.material_visibility import material_values, official_materials
from studio.pipeline.texture_parity import assignment_part


def _same(expected, actual):
    if actual is None:
        return False
    if str(expected) == str(actual):
        return True
    try:
        a, b = (list(map(float, str(v).split(','))) for v in (expected, actual))
        return len(a) == len(b) and all(isclose(x, y, abs_tol=1e-6, rel_tol=1e-6) for x, y in zip(a, b))
    except ValueError:
        return False


def verify_material_edits(package, official, report, decisions):
    from studio.cli.analyze import parse_export_ini
    from pathlib import Path

    requested = [d for d in decisions if d.get('textures') or d.get('material_props')]
    if not requested:
        return {'status': 'skip', 'checks': []}
    if not package or not report:
        return {'status': 'unverified', 'checks': [], 'reason': 'Missing package or conversion report'}
    root = package.resolve()
    sections = parse_export_ini(root / 'mod.ini')['sections']
    used = {s.get('material') for name, s in sections.items() if name.startswith('Part')}
    ids = report.get('material_ids') or {}
    remap = ((report.get('resource_dedupe') or {}).get('materials') or {}).get('remapped') or {}
    templates = official_materials(official)
    checks = []
    parity = {(c.get('part'), c.get('slot'), c.get('resource')): c
              for c in (report.get('texture_parity') or {}).get('checks', [])}
    optimized = (report.get('texture_optimization') or {}).get('changedPaths', [])

    def local(rel):
        path = (root / rel).resolve()
        return path if path.is_relative_to(root) and path.is_file() else None

    for decision in requested:
        cid, idx = decision['component'], decision.get('source_index')
        matches = [r for r in report.get('material_assignments', [])
                   if r.get('component') == cid and (idx is None or r.get('source_index') == idx)]
        if not matches:
            checks.append(dict(component=cid, source_index=idx, missing=['draw not exported']))
        for row in matches:
            name = row.get('exported_material')
            mid = ids.get(name, name)
            mid = remap.get(mid, mid)
            mat = sections.get(mid, {}) if mid and mid in used else {}
            part = assignment_part(row, sections)
            if row.get('object') and (not part or sections[part].get('material') != mid):
                checks.append(dict(component=cid, source_index=row.get('source_index'), part=part,
                                   material=mid, missing=['draw material binding']))
                continue
            missing, changes = [], {}
            bound = row.get('bound_resources') or {}
            for kind, resource in (decision.get('textures') or {}).items():
                for slot in texture_slots(kind):
                    texture = sections.get(mat.get('texture.' + slot), {})
                    if bound.get(slot) == resource and local(texture.get('dds', '')):
                        changes[slot] = {'resource': resource, 'dds': texture['dds']}
                        evidence = parity.get((part, slot, resource))
                        if evidence:
                            result = evidence['result']
                            changes[slot]['parity'] = result
                            if result == 'changed' and texture['dds'] not in optimized:
                                missing.append(kind + ': different pixels')
                            elif result in ('missing_source', 'missing_dds'):
                                missing.append(kind + ': ' + result)
                        break
                else:
                    missing.append(kind)
            if decision.get('material_props'):
                path = local(mat.get('path', ''))
                props = material_values(path) if path else {}
                donor = templates.get(Path(props.get('source', '')).stem.casefold())
                baseline = material_values(donor) if donor else {}
                effective = baseline | props if props.get('overrides') == 'true' else props
                for key, wanted in decision['material_props'].items():
                    actual = effective.get(key)
                    changes[key] = {'template': baseline.get(key), 'requested': wanted, 'exported': actual}
                    if not _same(wanted, actual):
                        missing.append(key)
            checks.append(dict(component=cid, source_index=row.get('source_index'),
                               material=mid, changes=changes, missing=missing))
    failures = [c for c in checks if c['missing']]
    return {'status': 'fail' if failures else 'ok', 'checked': len(checks),
            'failed': len(failures), 'checks': (failures + [c for c in checks if not c['missing']])[:24]}
