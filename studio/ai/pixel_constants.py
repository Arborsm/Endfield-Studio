"""Bounded, read-only comparison of draw constants with official EFFMAT values."""
from __future__ import annotations

from math import isfinite
from os.path import commonprefix
from struct import iter_unpack

from studio.ai.mor import _local
from studio.pipeline.material_visibility import material_values, official_materials


def _vector_candidates(vectors, matches, templates):
    """Suggest experiments only: two related scalars near an RGBA sample are not a layout."""
    candidates = []
    for key, text in templates.items():
        name = key.split('.', 1)[1]
        anchors = {int(reg[1:].split('.')[0]): prop for reg, prop in matches.items()
                   if len(commonprefix([name, prop.split('.', 1)[1]]).rstrip('_')) >= 5}
        if len(set(anchors.values())) < 2:
            continue
        try:
            base = tuple(map(float, text.split(',')))
        except ValueError:
            continue
        if len(base) != 4 or not all(0 <= x <= 1 for x in base):
            continue
        linear = tuple(x / 12.92 if x <= .04045 else ((x + .055) / 1.055) ** 2.4
                       for x in base[:3]) + base[3:]
        if any(max(abs(x-y) for x, y in zip(v, ref)) < 1e-4
               for v in vectors.values() for ref in (base, linear)):
            continue
        for i, vec in vectors.items():
            nearby = [p for j, p in anchors.items() if abs(i-j) <= 2]
            if i in anchors or len(set(nearby)) < 2 or vec[3] != base[3] or not all(0 <= x <= 1 for x in vec):
                continue
            candidates.append({'register': f'c{i}', 'nearby': nearby,
                               'material_props': {key: ','.join(f'{x:.7g}' for x in vec)}})
            if len(candidates) >= 6:
                return candidates
    return candidates


def _compare(path, props):
    if path.suffix.lower() not in ('.buf', '.bin'):
        return {}
    with path.open('rb') as stream:
        data = stream.read(65537)
    if not data or len(data) > 65536 or len(data) % 16:
        return {}
    # Float interpretations are hypotheses. Never assign a fixed property to a register.
    vectors = {i: [round(x, 6) for x in v] for i, v in enumerate(iter_unpack('<4f', data))
               if all(isfinite(x) and abs(x) <= 1e5 for x in v)}
    scalars = {}
    for key, value in props.items():
        if key.startswith('float.'):
            try:
                x = round(float(value), 5)
            except ValueError:
                continue
            if isfinite(x) and not x.is_integer():
                scalars.setdefault(x, []).append(key)
    matches = {}
    for i, vec in vectors.items():
        for lane, x in zip('xyzw', vec):
            keys = scalars.get(round(x, 5), [])
            if len(keys) == 1:
                matches[f'c{i}.{lane}'] = keys[0]
    matched = [k.split('.', 1)[1] for k in matches.values()]
    def score(key):
        name = key.split('.', 1)[1]
        return max((len(commonprefix([name, other])) for other in matched), default=0)
    keys = sorted((k for k in props if k.startswith(('value4.', 'color.'))), key=score, reverse=True)
    hits = [int(k[1:].split('.')[0]) for k in matches][:16]
    selected = sorted(vectors, key=lambda i: min((abs(i - j) for j in hits), default=i))[:32]
    templates = {key: props[key] for key in keys[:16]}
    return {
        'register_count': len(data) // 16,
        'float4_samples': {f'c{i}': vectors[i] for i in sorted(selected)},
        'possible_scalar_matches': dict(list(matches.items())[:16]),
        'template_vectors': templates,
        'trial_candidates': _vector_candidates(vectors, matches, templates),
    }


def constant_evidence(root, parsed, report, package):
    rows = []
    materials = official_materials(package)
    assignments = (report or {}).get('material_assignments') or []
    filtered = {r.get('component') for r in (report or {}).get('filtered_lod_components') or []}
    for cid, comp in parsed.components.items():
        for idx, draw in enumerate(comp.draws):
            for slot, name in getattr(draw, 'pixel_constants', {}).items():
                if len(rows) >= 12:
                    return rows
                row = dict(component=cid, source_index=idx, slot=slot, resource=name,
                           mesh_name=draw.mesh_name, filtered_lod=cid in filtered)
                rows.append(row)
                if cid in filtered:
                    continue
                hits = [r for r in assignments if r.get('component') == cid and r.get('source_index') == idx]
                if len(hits) != 1:
                    continue
                hit = hits[0]
                source = str(hit.get('source_material') or '')
                row.update(source_material=source, applied_material_props=hit.get('applied_material_props') or {})
                stem = source.removeprefix('Material').rpartition('_')[0].casefold()
                if stem not in materials:
                    continue
                try:
                    path = _local(root, parsed.resources[name])
                    row.update(_compare(path, material_values(materials[stem])))
                except (OSError, ValueError, KeyError, RuntimeError):
                    continue
    return rows
