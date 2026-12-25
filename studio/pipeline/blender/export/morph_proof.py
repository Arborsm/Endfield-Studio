"""Check final Format 3 Part controls and sparse EFFMESH frame data together."""
from __future__ import annotations

from collections import defaultdict
import configparser
import filecmp
from itertools import islice
import json
import math
from pathlib import Path
import re
from typing import Any

import numpy as np

from studio.pipeline.efmi.interpolated_morphs import InterpolatedMorph, interpolated_pass
from studio.pipeline.efmi.morph_endpoints import driver_key
from studio.pipeline.efmi.material_decisions import EffectTier
from studio.pipeline.efmi.model import ParsedMod
from studio.pipeline.efmi.resources import collect_resources, resolve_present_resource_aliases


class _Package:
    """Follow the post-deduplication Replace → Part → Mesh graph, not filenames."""

    def __init__(self, package: Path):
        ini = configparser.ConfigParser(interpolation=None, delimiters=('=',), strict=False)
        ini.optionxform = str  # type: ignore[assignment]
        ini.read(package / 'mod.ini', encoding='utf-8-sig')
        self.ini = ini
        self.package = package
        self.parts: set[str] = set()
        self.parameters = {}
        self.bindings = defaultdict(list)
        for name in ini.sections():
            row = ini[name]
            if name.startswith('Replace'):
                self.parts.update(p.strip() for p in row.get('parts', '').split(',') if p.strip())
            elif name.startswith('Parameter') and row.get('variable'):
                self.parameters[row['variable']] = row
            elif name.startswith('Binding') and row.get('target') == 'shape.weight':
                self.bindings[row.get('part'), row.get('channel')].append(row.get('value'))
        self.declared = set(self.parameters)
        if 'Constants' in ini:
            self.declared.update(k.removeprefix('persist ') for k in ini['Constants'])

    def mesh(self, part: str) -> Path | None:
        if part not in self.parts or part not in self.ini:
            return None
        row = self.ini[part]
        mesh = row.get('mesh', '')
        if row.get('visible', '').lower() in ('0', 'false') or mesh not in self.ini:
            return None
        relative = self.ini[mesh].get('path')
        return self.package / relative if relative else None

    def texture(self, part: str, prop: str) -> Path | None:
        material = self.ini[part].get('material', '')
        if material not in self.ini:
            return None
        texture = self.ini[material].get('texture.' + prop, '')
        if texture not in self.ini:
            return None
        relative = self.ini[texture].get('dds') or self.ini[texture].get('path')
        return self.package / relative if relative else None

    def variable(self, part: str, channel: str, *, initial: float | None = None) -> str | None:
        explicit = self.bindings.get((part, channel), ())
        direct = self.ini[part].get('shape.' + channel)
        if len(explicit) + bool(direct) != 1:
            return None
        var = direct or explicit[0]
        param = self.parameters.get(var)
        if param is None:
            return None
        try:
            lo, hi = float(param['min']), float(param['max'])
            if not (math.isfinite(lo) and math.isfinite(hi) and lo < hi):
                return None
            if param.get('value'):
                refs = set(re.findall(r'\$\w+', param['value']))
                if initial is None and refs and var not in refs and refs <= self.declared:
                    return var
                return None
            default = float(param['default'])
        except (KeyError, ValueError):
            return None
        if not lo <= default <= hi or param.get('public', '').lower() not in ('true', '1'):
            return None
        if initial is not None and ((lo, hi) != (0, 1) or default != initial):
            return None
        return var


_VERTEX = np.dtype([('id', '<i8'), ('position', '<f4', 3), ('normal', '<f4', 3), ('tangent', '<f4', 3)])


def _frames(mesh: dict, name: str, weights: tuple[float, ...]):
    """Respect both channel and frame offsets. Empty knots may encode a return to rest."""
    matches = [c for c in mesh.get('blend_channels', ()) if c[0] == name]
    if len(matches) != 1 or len(matches[0]) != 4:
        return None
    _, _, first, count = matches[0]
    frames = mesh.get('blend_frames', ())
    vertices = mesh.get('blend_vertices', ())
    actual = mesh.get('blend_weights', ())[first:first + count]
    if (first < 0 or count != len(weights) or first + count > len(frames)
            or len(actual) != count or not np.array_equal(actual, np.asarray(weights, dtype=np.float32))):
        return None
    result = []
    for frame in frames[first:first + count]:
        if len(frame) < 5 or frame[0] != name:
            return None
        _, start, size, normal, tangent, *_ = frame
        if start < 0 or size < 0 or start + size > len(vertices):
            return None
        rows = np.fromiter(islice(vertices, start, start + size), _VERTEX, count=size)
        ids = rows['id']
        if (size and (ids.min() < 0 or ids.max() >= mesh.get('vertex_count', 0)
                      or len(np.unique(ids)) != size)):
            return None
        if not all(np.isfinite(rows[field]).all() for field in ('position', 'normal', 'tangent')):
            return None
        result.append((rows, normal, tangent))
    return result


def verified_shape_bindings(package: Path, channels: set[str], read_mesh) -> dict[str, dict[str, str]]:
    """Single-frame position morphs with live direct or computed Part bindings."""
    if not channels:
        return {}
    catalog = _Package(Path(package))
    by_mesh = defaultdict(list)
    for part in catalog.parts:
        path = catalog.mesh(part)
        if path is None:
            continue
        for channel in channels:
            variable = catalog.variable(part, channel)
            if variable:
                by_mesh[path].append((part, channel, variable))
    result = {}
    for path, links in by_mesh.items():
        if not path.is_file():
            continue
        mesh = read_mesh(path)
        proven = set()
        for name in {name for _, name, _ in links}:
            frames = _frames(mesh, name, (100.0,))
            if frames and np.any(frames[0][0]['position']):
                proven.add(name)
        for part, name, variable in links:
            if name in proven:
                result.setdefault(name, {})[part] = variable
    return result


def _source_vertices(obj: Any, mesh: dict) -> np.ndarray | None:
    """Reconstruct the native writer's corner split, including coincident seams."""
    data = obj.data
    attr = data.attributes.get('efmi_morph_vertex')
    if attr is None or attr.domain != 'POINT':
        return None
    ids = np.empty(len(data.vertices), dtype=np.int32)
    attr.data.foreach_get('value', ids)
    count = mesh.get('vertex_count', 0)
    if count == len(ids):
        return ids
    # EFF_Blender.export_corner_map appends variants. Each native corner
    # still references its original triangle, reflected for Unity handedness.
    native = np.asarray(mesh.get('indices', ()), dtype=np.int64)
    if not count or native.size != 3 * len(data.loop_triangles) or not native.size:
        return None
    if native.min() < 0 or native.max() >= count:
        return None
    local = np.empty(native.size, dtype=np.int32)
    data.loop_triangles.foreach_get('vertices', local)
    mapped = np.full(count, -1, dtype=np.int32)
    corners = ids[local.reshape(-1, 3)[:, (0, 2, 1)]].ravel()
    mapped[native] = corners
    if np.any(mapped < 0) or not np.array_equal(mapped[native], corners):
        return None
    return mapped


def _matches(mesh: dict, channel: str, weights: tuple[float, ...], ids: np.ndarray,
             rest: np.ndarray, expected: list) -> bool:
    """Compare sparse position, normal and tangent records to source vertex IDs."""
    if not len(ids) or ids.min() < 0 or ids.max() >= len(rest):
        return False
    base = rest[ids]
    if not np.array_equal(base.ravel(), mesh.get('vertices', ())):
        return False
    frames = _frames(mesh, channel, weights)
    if not frames:
        return False
    moved = False
    for (rows, normal, tangent), frame in zip(frames, expected):
        # Blender stores absolute key coordinates; the add-on subtracts the
        # Basis in float32 and retains vectors with squared length > 1e-10.
        position = (base + frame.positions[ids]) - base
        vectors = (position, frame.normals[ids], frame.tangents[ids])
        active = np.zeros(len(ids), dtype=bool)
        for field, values, stored in zip(('position', 'normal', 'tangent'), vectors, (True, normal, tangent)):
            mask = np.einsum('ij,ij->i', values, values, dtype=np.float64) > 1e-10
            if not stored:
                if mask.any():
                    return False
                continue
            active |= mask
            if not np.allclose(rows[field], values[rows['id']], rtol=0, atol=1e-7):
                return False
        if active.sum() != len(rows) or not active[rows['id']].all():
            return False
        moved |= bool(active.any())
    return moved


def _verify_pass(item: InterpolatedMorph, objects: dict, catalog: _Package, read_mesh, defaults: dict):
    channel = item.channel
    if not objects:
        return None
    initial = min(1.0, max(0.0, defaults.get(channel) or 0.0))
    parts = defaultdict(list)
    for part, obj in objects.items():
        path = catalog.mesh(part)
        if path is None or not path.is_file():
            return None
        if catalog.variable(part, channel, initial=initial) != '$efmi_shape_' + channel.lower():
            return None
        parts[path].append(obj)
    rest = np.fromfile(item.files[0], '<f4').reshape(-1, 4)[:, :3]
    expected = list(item.frames())
    for path, targets in parts.items():
        mesh = read_mesh(path)
        previous = None
        for obj in targets:
            ids = _source_vertices(obj, mesh)
            if ids is None:
                return None
            if previous is not None and np.array_equal(ids, previous):
                continue
            if not _matches(mesh, channel, item.weights, ids, rest, expected):
                return None
            previous = ids
    return {'channel': channel, 'weights': list(item.weights), 'parts': sorted(objects), 'meshes': len(parts)}


def _endpoint_mesh_matches(obj, mesh, parsed, buffers) -> bool:
    """Follow the actual referenced VB and IB through compaction and cutouts."""
    from studio.pipeline.efmi.buffers import decode_indices

    streams = json.loads(obj.get('efmi_morph_endpoint_streams_json') or '{}')
    position = streams.get('vb0')
    index = streams.get('ib')
    if not position or not index:
        return False
    if position not in buffers:
        path = parsed.root / position
        if not path.is_file() or path.stat().st_size % 16:
            return False
        buffers[position] = np.fromfile(path, '<f4').reshape(-1, 4)[:, :3]
    ids = _source_vertices(obj, mesh)
    vb = buffers[position]
    if ids is None or not len(ids) or ids.min() < 0 or ids.max() >= len(vb):
        return False
    if not np.array_equal(vb[ids].ravel(), mesh.get('vertices', ())):
        return False
    if index not in buffers:
        resource = next((res for res in parsed.resources.values() if res.normalized_filename == index), None)
        if resource is None or not (parsed.root / index).is_file():
            return False
        buffers[index] = decode_indices(parsed.root / index, resource)
    first, count = int(obj['efmi_draw_first']), int(obj['efmi_draw_count'])
    source = buffers[index][first:first + count]
    native = np.asarray(mesh.get('indices', ()), dtype=np.int64)
    if (not native.size or native.size % 3 or native.min() < 0 or native.max() >= len(ids)
            or len(source) != count or count % 3):
        return False
    # Blender construction reverses each source triangle, the EFF writer
    # swaps corners 1/2. Allow only a subsequence for culled geometry.
    expected = source.reshape(-1, 3)[:, (2, 0, 1)]
    emitted = ids[native].reshape(-1, 3)
    if len(emitted) == len(expected):
        return np.array_equal(emitted, expected)
    if not (obj.get('efmi_cutout_applied') or obj.get('degenerate_3d_tris_dropped')):
        return False
    # Avoid allocating tuples for every triangle of every culled Part.
    rows = np.ascontiguousarray(expected, dtype='<u4').view('V12').ravel()
    wanted = np.ascontiguousarray(emitted, dtype='<u4').view('V12').ravel()
    indices = np.flatnonzero(np.isin(rows, wanted))
    if len(indices) == len(wanted):
        return np.array_equal(rows[indices], wanted)
    # Duplicate source triangles can have been culled independently.
    source_rows = iter(rows[indices])
    return all(face in source_rows for face in wanted)


def _object_part(obj, mesh_part_id):
    slot = int(obj.get('efmi_effective_material_slot', 0))
    if not slot and getattr(getattr(obj, 'data', None), 'polygons', None):
        slot = obj.data.polygons[0].material_index
    return 'Part' + mesh_part_id(obj.name, slot, 1).removeprefix('Mesh')


def _endpoint_parts(catalog: _Package, objects, mesh_part_id, read_mesh, controls, inputs, texture_inputs, parsed) -> dict[str, dict]:
    """Check emitted Parts, exact visibility guards and the actual DDS payloads."""
    from studio.pipeline.blender.export.branch_coverage import bound_texture
    from studio.pipeline.blender.export.textures import file_sha256, resolve_material_slot_for_kind
    from studio.pipeline.efmi.resource_dedupe import _Binary, _Lit, _Var, _parse_visible, _VisParseError

    def guarded(expr, variable, op):
        if expr == _Binary(op, _Var(variable), _Lit(1)):
            return True
        return isinstance(expr, _Binary) and expr.op == '&&' and (
            guarded(expr.left, variable, op) or guarded(expr.right, variable, op)
        )

    if not controls:
        return {}
    root = parsed.root
    buffers = {}
    rows = defaultdict(lambda: {'parts': [], 'independent_meshes': set(), 'unverified': [], 'states': [0, 0], 'textures': 0})
    for obj in objects:
        guards = json.loads(obj.get('efmi_morph_endpoint_json') or '{}')
        changes = json.loads(obj.get('efmi_morph_endpoint_changes_json') or '{}')
        if not guards:
            continue
        part = _object_part(obj, mesh_part_id)
        path = catalog.mesh(part)
        for driver, state in guards.items():
            if driver not in controls:
                continue
            row = rows[driver]
            variable = controls[driver]
            param = catalog.parameters.get(variable)
            if (path is None or param is None or not path.is_file()
                    or param.get('min') != '0' or param.get('max') != '1'
                    or param.get('public', '').casefold() not in ('true', '1')
                    or param.get('persist', '').casefold() not in ('true', '1')):
                row['unverified'].append(part)
                continue
            try:
                visible = _parse_visible(catalog.ini[part].get('visible', '1'))
            except _VisParseError:
                row['unverified'].append(part)
                continue
            if not guarded(visible, variable, '>=' if state else '<'):
                row['unverified'].append(part)
                continue
            row['states'][state] += 1
            if changes.get(driver) == 'mesh':
                mesh = read_mesh(path)
                channel = variable.removeprefix('$efmi_shape_')
                if (not _endpoint_mesh_matches(obj, mesh, parsed, buffers) or any(
                    data[0].casefold() == channel for data in mesh.get('blend_channels', ())
                )):
                    row['unverified'].append(part)
                    continue
                row['independent_meshes'].add(path.relative_to(catalog.package).as_posix())
            if state and changes.get(driver):
                if changes.get(driver) == 'material' and not inputs.get(obj.name):
                    row['unverified'].append(part + ':material')
                slot = obj.data.polygons[0].material_index if obj.data.polygons else 0
                material = obj.data.materials[slot] if slot < len(obj.data.materials) else None
                for kind, source in inputs.get(obj.name, {}).items():
                    if material is None:
                        row['unverified'].append(part + ':' + kind)
                        continue
                    prop, _ = resolve_material_slot_for_kind(kind, material, Path(source))
                    authored = str(material.get('eiem_texture.' + prop, '')) if prop else ''
                    expected = Path(authored)
                    target = catalog.texture(part, prop) if prop else None
                    origin = bound_texture(material, kind, texture_inputs)
                    if (target is None or not expected.is_file() or not target.is_file()
                            or file_sha256(expected) != file_sha256(target)
                            or not origin or Path(origin).resolve() != (root / source).resolve()):
                        row['unverified'].append(part + ':' + kind)
                    else:
                        row['textures'] += 1
            row['parts'].append(part)
    return {driver: {**row, 'independent_meshes': sorted(row['independent_meshes'])}
            for driver, row in rows.items()}


def _endpoint_loss(parsed: ParsedMod, curves: list[InterpolatedMorph]) -> list[str]:
    """A slider can select other file-backed resources at exactly 1, outside the CS."""
    losses = []
    for driver in sorted({curve.driver for curve in curves}):
        variants = []
        for value in (0, 1):
            sections = parsed.all_sections or parsed.sections
            res = collect_resources(sections)
            resolve_present_resource_aliases(sections, res, {**parsed.defaults, driver: value})
            variants.append({name: r.normalized_filename for name, r in res.items()
                             if name == r.name and r.normalized_filename})
        rest, full = variants
        keys = {curve.files[0]: curve.files[-1] for curve in curves if curve.driver == driver}
        changes = []
        for name, filename in full.items():
            if name not in rest or rest[name] == filename:
                continue
            base = (parsed.root / rest[name]).resolve()
            target = parsed.root / filename
            if base in keys and target.is_file():
                if filecmp.cmp(keys[base], target, shallow=False):
                    continue
                if not target.stat().st_size % 16:
                    filename += f' ({base.stat().st_size // 16} → {target.stat().st_size // 16} vertices)'
            changes.append(filename)
        if changes:
            losses.append(f'At {driver}=1, native shape weights do not switch resources: ' + ', '.join(changes))
    return losses


def reconcile_interpolated_morphs(reports: list[dict], diagnostics: list[dict], package: Path,
                                   parsed: ParsedMod, read_mesh, export_objects, mesh_part_id, *, defaults: dict,
                                   endpoint_controls: dict | None = None,
                                   endpoint_textures: dict | None = None,
                                   texture_inputs: dict | None = None,
                                   materials_enabled: bool = True) -> None:
    """Only settle a shader once every dispatch, active Part and knot is proven."""
    from studio.pipeline.adapters.effect_diagnostics import _refresh_effects

    effects = [r for r in reports if r.get('name') == 'effect_diagnostics' and r.get('enabled') and not r.get('failed')]
    root = parsed.root.resolve()
    candidates = defaultdict(list)
    for rows in (diagnostics, *(e['evidence']['diagnostics'] for e in effects)):
        for row in rows:
            if (row.get('tier') == EffectTier.UNSUPPORTED.value and row.get('capability') == 'vertex_displacement'
                    and row.get('layer') == 'pass'):
                candidates[row['draw_name'].replace('\\', '/').casefold()].append(row)
    if not candidates:
        return
    passes = defaultdict(list)
    for section in parsed.all_sections or parsed.sections:
        if not section.source_ini or 'cs' not in section.kv:
            continue
        shader = (section.source_ini.parent / section.kv['cs'].replace('\\', '/')).resolve()
        if shader.is_relative_to(root):
            key = shader.relative_to(root).as_posix().casefold()
            if key in candidates:
                passes[key].append(interpolated_pass(root, section, parsed.resources))
    catalog = _Package(package)
    endpoint_parts = _endpoint_parts(catalog, export_objects, mesh_part_id, read_mesh,
                                     endpoint_controls or {}, endpoint_textures or {}, texture_inputs or {}, parsed)
    objects = defaultdict(dict)
    for obj in export_objects:
        source = obj.get('efmi_shape_source')
        if source and obj.get('efmi_interpolated_channels'):
            part = _object_part(obj, mesh_part_id)
            for channel in json.loads(obj['efmi_interpolated_channels']):
                objects[Path(source), channel][part] = obj
    for key, items in passes.items():
        curves = list(dict.fromkeys(item for item in items if item is not None))
        if not curves:
            continue
        endpoint = _endpoint_loss(parsed, curves)
        proof = []
        for item in curves:
            if not item.files[0].is_relative_to(root):
                continue
            targets = objects.get((item.files[0], item.channel))
            info = _verify_pass(item, targets, catalog, read_mesh, defaults)
            if info is not None:
                proof.append({'source': item.files[0].relative_to(root).as_posix(), **info})
        complete = None not in items and len(proof) == len(curves) and len({c.shader for c in curves}) == 1
        for row in candidates[key]:
            row['morph_frames'] = proof
            endpoint_proof = {driver: endpoint_parts[driver] for item in curves
                              if (driver := driver_key(item.driver)) in endpoint_parts}
            if endpoint_proof:
                row['morph_endpoint_parts'] = endpoint_proof
            evidence = row.setdefault('evidence', [])
            evidence.extend(f"{p['source']}: {p['channel']} {p['weights']} ({len(p['parts'])} Parts)" for p in proof)
            losses = endpoint
            if complete and materials_enabled and endpoint_proof and all(
                all(p['states']) and (p['independent_meshes'] or p['textures']) and not p['unverified']
                for p in endpoint_proof.values()
            ) and set(endpoint_proof) == {driver_key(item.driver) for item in curves}:
                evidence.extend(f'{driver}=1: verified endpoint visibility and resource links ({len(p["parts"])} Parts)'
                                for driver, p in endpoint_proof.items())
                losses = ['Endpoint Parts are exported; in-game pass parity has not been verified.']
            elif endpoint_proof:
                # Do not report a proven failure from a comparison of defaults.
                # State exactly which part of the exported coverage is unknown.
                losses = ['Endpoint resource coverage could not be fully verified. '
                          'See morph_endpoint_parts.unverified for unresolved Parts.']
                evidence.extend(endpoint)
            evidence.extend(losses)
            if not complete:
                row['what_is_lost'] = ' '.join([row.get('what_is_lost', ''), *losses]).strip()
                continue
            names = sorted({p['channel'] for p in proof})
            row.update(
                tier=EffectTier.APPROXIMATE.value,
                effect_summary='多帧形态键已导出 / Interpolated morph exported as native shape frames',
                why_not_exact='EFF interpolates decoded vertex frames, not the original compute pass.',
                what_is_lost=' '.join(['No per-dispatch tangent orthogonalization, packed rounding '
                                       'or handedness changes.', *losses]),
                applied_fallback='Verified multi-frame shape sliders: ' + ', '.join(names),
            )
    for effect in effects:
        _refresh_effects(effect, effect['evidence']['diagnostics'])
