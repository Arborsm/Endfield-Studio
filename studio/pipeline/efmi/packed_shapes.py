"""Decode indexed, additive shape streams from compute passes with a frequency map."""
from __future__ import annotations

from dataclasses import dataclass
import filecmp
from pathlib import Path
import re
from typing import Any

import numpy as np

from studio.pipeline.efmi.dense_morphs import dispatch_bindings
from studio.pipeline.efmi.model import IniSection, ParsedMod
from studio.pipeline.efmi.shader_ir.hlsl_frontend import strip_comments


@dataclass(frozen=True)
class _PackedPass:
    shader: Path
    files: tuple[Path, ...]  # rest VB0, float3 offsets, signed index map, frequency map
    vertices: int
    slots: int
    row: int
    bindings: dict[str, str]

    def driver(self, frequency: int) -> str:
        value = self.bindings.get(f'x{self.row + frequency}', '')
        return value if re.fullmatch(r'\$[\\\w]+', value) else ''


def _kernel(shader: Path) -> tuple[int, int, int, int] | None:
    """Verify the entire unrolled additive kernel, including both sentinels and the store."""
    code = strip_comments(shader.read_text(encoding='utf-8-sig', errors='replace'))
    # Generated unused parameter aliases are comments in effect. Do not
    # silently ignore conditional compilation or macros that alter the body.
    defines = re.findall(r'^\s*#define\s+(\w+)\s+[^\n]+', code, re.M)
    code = re.sub(r'^\s*#define\s+\w+\s+[^\n]+', '', code, flags=re.M)
    if '#' in code or set(defines).intersection(re.findall(r'\w+', code)):
        return None
    code = re.sub(r'\s+', '', code)
    header = re.match(
        r'struct(?P<vertex>\w+)\{float3(?P<pos>\w+);(?P<tail>uint\w+;|float3\w+;float4\w+;)\};'
        r'RWStructuredBuffer<(?P=vertex)>(?P<out>\w+):register\(u5\);'
        r'StructuredBuffer<float3>(?P<data>\w+):register\(t51\);'
        r'StructuredBuffer<int>(?P<map>\w+):register\(t52\);'
        r'StructuredBuffer<uint>(?P<freq>\w+):register\(t53\);'
        r'Texture1D<float4>(?P<params>\w+):register\(t120\);'
        r'\[numthreads\((?P<threads>\d+),1,1\)\]voidmain\(uint3(?P<tid>\w+):SV_DispatchThreadID\)\{'
        r'uint(?P<i>\w+)=(?P=tid)\.x;'
        r'(?:uint(?P<n>\w+)=(?P=out)\.Length;if\((?P=i)>=(?P=n)\)\{return;\})?'
        r'(?P=vertex)(?P<value>\w+)=(?P=out)\[(?P=i)\];'
        r'float3(?P<total>\w+)=float3\(0(?:\.0+)?,0(?:\.0+)?,0(?:\.0+)?\);'
        r'uint(?P<count>\w+)=(?P<slots>\d+);', code,
    )
    if not header:
        return None
    slots = int(header['slots'])
    step = re.compile(
        rf'uint(?P<idx>\w+)={header["i"]}\*{header["count"]}\+(?P<slot>\d+);'
        rf'uint(?P<f>\w+)={header["freq"]}\[(?P=idx)\];if\((?P=f)!=255\)\{{'
        rf'float(?P<w>\w+)={header["params"]}\[(?P<row>\d+)\+(?P=f)\]\.x;'
        rf'int(?P<k>\w+)={header["map"]}\[(?P=idx)\];if\((?P=k)!=-1\)\{{'
        rf'{header["total"]}\+={header["data"]}\[(?P=k)\]\*(?P=w);\}}\}}',
    )
    offset = header.end()
    row = None
    for slot in range(slots):
        match = step.match(code, offset)
        if not match or int(match['slot']) != slot or row not in (None, match['row']):
            return None
        offset, row = match.end(), match['row']
    end = '{value}.{pos}+={total};{out}[{i}]={value};}}'.format(**header.groupdict())
    if not row or code[offset:] != end:
        return None
    stride = 16 if header['tail'].startswith('uint') else 40
    return slots, int(row), int(header['threads']), stride


def packed_pass(root: Path, section: IniSection, resources: dict) -> _PackedPass | None:
    """Match the live register layout at dispatch, not a shader name or post-unbinds."""
    if not section.name.casefold().startswith('customshader'):
        return None
    binds = dispatch_bindings(section)
    required = ('cs-u5', 'cs-t51', 'cs-t52', 'cs-t53')
    if not all(key in binds for key in required):
        return None
    # Relative keys are offsets from a fresh rest copy, never additions to a
    # previous frame's deformed output. A second dispatch could accumulate too.
    if (not binds['cs-u5'].casefold().startswith('copy ')
            or sum(bool(re.match(r'\s*dispatch\s*=', line, re.I)) for line in section.lines) != 1):
        return None
    dispatch = re.fullmatch(r'(\d+)\s*,\s*1\s*,\s*1', binds.get('dispatch', ''))
    shader = (section.source_ini.parent if section.source_ini else root) / binds.get('cs', '').replace('\\', '/')
    if not dispatch or shader.suffix.casefold() != '.hlsl' or not shader.is_file():
        return None
    if any(re.match(r'\s*(if|elif|else|endif)\b', line, re.I) for line in section.lines):
        return None
    kernel = _kernel(shader)
    if not kernel:
        return None
    slots, row, threads, vertex_stride = kernel
    paths = []
    for key, stride in zip(required, (vertex_stride, 12, 4, 4)):
        name = re.sub(r'^(?:copy|ref|res|reference)\s+', '', binds[key], flags=re.I)
        resource = resources.get(name)
        if not resource or resource.stride != stride or not resource.normalized_filename:
            return None
        path = (root / resource.normalized_filename).resolve()
        if not path.is_file() or path.stat().st_size % stride:
            return None
        paths.append(path)
    outputs = {key for key, value in binds.items() if key.startswith('resource')
               and re.fullmatch(r'(?:ref|res|reference)\s+cs-u5', value, re.I)}
    if not any(name.casefold() in outputs and res.normalized_filename
               and (root / res.normalized_filename).resolve() == paths[0]
               for name, res in resources.items()):
        return None
    vertices = paths[0].stat().st_size // vertex_stride
    if (not 0 < vertices <= int(dispatch[1]) * threads
            or any(path.stat().st_size != vertices * slots * 4 for path in paths[2:])):
        return None
    return _PackedPass(shader.resolve(), tuple(paths), vertices, slots, row, binds)


def unpack_frequencies(deltas, indices, frequencies, vertices, slots):
    """Unpack sparse additive vertex offsets grouped by frequency channel."""
    if (
        slots < 1
        or indices.size != vertices * slots
        or frequencies.size != indices.size
    ):
        raise ValueError(
            'Shape index buffer dimensions disagree with the output vertex buffer'
        )
    active = np.flatnonzero((indices != -1) & (frequencies != 255))
    selected = indices[active]
    if np.any(selected < 0) or np.any(selected >= len(deltas)):
        raise ValueError('Shape references a position delta outside the packed buffer')
    if not np.isfinite(deltas).all():
        raise ValueError('Non-finite packed shape position delta')
    channels = frequencies[active]
    for frequency in np.unique(channels):
        offsets = active[channels == frequency]
        dense = np.zeros((vertices, 3), dtype=np.float32)
        np.add.at(dense, offsets // slots, deltas[indices[offsets]])
        yield int(frequency), dense


def _passes(root, sections, resources):
    by_base = {}
    for section in sections:
        item = packed_pass(Path(root), section, resources)
        if item:
            by_base.setdefault(item.files[0], []).append(item)
    for matches in by_base.values():
        # Two writers on the same rest stream are not necessarily simultaneous.
        if len(matches) == 1:
            yield matches[0]


def packed_draw_shapes(root, sections, resources):
    """Yield ``(base_path, (channel_name, driver_name, dense_delta))`` from packed compute shaders."""
    for item in _passes(root, sections, resources):
        base, data, index, freq = item.files
        shapes = unpack_frequencies(
            np.fromfile(data, '<f4').reshape(-1, 3), np.fromfile(index, '<i4'),
            np.fromfile(freq, '<u4'), item.vertices, item.slots,
        )
        by_variable = {}
        for channel, dense in shapes:
            driver = item.driver(channel)
            if driver:
                leaf = driver.lstrip('$').rsplit('\\', 1)[-1]
                if leaf in by_variable:
                    by_variable[leaf] += dense
                else:
                    by_variable[leaf] = dense
        for name, dense in by_variable.items():
            yield base, (name, name, dense)


def _active_weights(item: _PackedPass) -> tuple[tuple[int, str], ...]:
    """An unused x-row is not an active shape; an unbound active row is a loss."""
    _, _, index, freq = item.files
    indices = np.fromfile(index, '<i4')
    frequencies = np.fromfile(freq, '<u4')
    live = np.unique(frequencies[(indices != -1) & (frequencies != 255)])
    return tuple((int(k), item.driver(int(k))) for k in live)


def expected_shape_parts(export_objects, mesh_part_id) -> dict[Path, dict[str, set[str]]]:
    """Only retained parts with nonzero local deltas should carry the native channel."""
    expected: dict[Path, dict[str, set[str]]] = {}
    for obj in export_objects:
        source = obj.get('efmi_shape_source')
        keys = obj.get('efmi_shape_keys')
        if not source or not keys:
            continue
        part = 'Part' + mesh_part_id(obj.name, 0, 1).removeprefix('Mesh')
        targets = expected.setdefault(Path(source), {})
        for name in keys.split(','):
            targets.setdefault(name, set()).add(part)
    return expected


def export_packed_shapes(
    parsed: ParsedMod, package: Path, read_mesh, export_objects, mesh_part_id,
) -> list[dict[str, Any]]:
    """Prove live controls per source stream before emitting any sampled tracks."""
    from studio.pipeline.blender.export.morph_proof import verified_shape_bindings
    from studio.pipeline.blender.export.shape_animation import export_shape_cycles

    root = Path(parsed.root).resolve()
    passes = [item for item in _passes(root, parsed.all_sections or parsed.sections, parsed.resources)
              if item.shader.is_relative_to(root)]
    if not passes:
        return []
    expected = expected_shape_parts(export_objects, mesh_part_id)
    if not expected:
        return []
    weights = [_active_weights(item) for item in passes]
    names = {var.lstrip('$').rsplit('\\', 1)[-1] for rows in weights for _, var in rows if var}
    package = Path(package)
    bindings = verified_shape_bindings(package, names, read_mesh)
    reports = []
    for item, rows in zip(passes, weights):
        if not rows:
            continue
        source = item.files[0]
        equivalent = ''
        if source not in expected:
            # The parser folds non-LOD0 draws. Prove equivalence from the rest
            # data, both maps, deltas and every active channel, never the name.
            for other, other_rows in zip(passes, weights):
                if (other.files[0] in expected and item.slots == other.slots and rows == other_rows
                        and all(filecmp.cmp(a, b, shallow=False) for a, b in zip(item.files, other.files))):
                    source = other.files[0]
                    equivalent = other.shader.relative_to(root).as_posix()
                    break
        channels, missing, parts = set(), set(), set()
        for index, var in rows:
            if not var:
                missing.add(f'x{item.row + index}')
                continue
            name = var.lstrip('$').rsplit('\\', 1)[-1]
            wanted = expected.get(source, {}).get(name, set())
            verified = bindings.get(name, {})
            found = {part for part in wanted if verified.get(part) in (
                '$efmi_shape_' + name.lower(), '$efmi_driven_' + name.lower(),
            )}
            if found:
                channels.add(name)
                parts.update(found)
            if not found or found != wanted:
                missing.add(name)
        reports.append({
            'shader': item.shader.relative_to(root).as_posix(), 'equivalent': equivalent,
            'channels': sorted(channels), 'missing': sorted(missing), 'parts': sorted(parts),
        })
    verified_names = {name for report in reports for name in report['channels']}
    animated, sampled, stateful = export_shape_cycles(parsed, package, verified_names)
    for report in reports:
        active = set(report['channels'])
        report.update(animated=sorted(active & animated), sampled=sorted(active & sampled),
                      stateful=sorted(active & stateful))
    return reports


def interpolated_draw_shapes(root, sections, resources):
    """Recover consecutive file-backed t50/t51 pairs and their authored knot weights."""
    from studio.pipeline.efmi.interpolated_morphs import interpolated_pass

    seen = set()
    for section in sections:
        item = interpolated_pass(Path(root), section, resources)
        if item is None or item in seen:
            continue
        seen.add(item)
        for weight, delta in zip(item.weights, item.frames()):
            yield item.files[0], (f'{item.channel}@{weight:g}', item.channel, delta, weight)


def bind_interpolated_channels(package, drivers, read_mesh, *, defaults=None, endpoint_channels=()):
    """Bind native multi-frame channels by inspecting their exported EFF resource."""
    if not drivers and not endpoint_channels:
        return
    ini = Path(package) / 'mod.ini'
    text = ini.read_text(encoding='utf-8-sig')
    sections = re.split(r'(?=^\[)', text, flags=re.M)
    shapes_by_mesh = {}
    for section in sections:
        header = re.match(r'^\[(Mesh[^\]]+)\]', section)
        path = re.search(r'^path=(.+)$', section, re.M)
        if header and path:
            mesh = read_mesh(ini.parent / path[1].strip())
            names = [
                channel[0]
                for channel in mesh.get('blend_channels', [])
                if channel[0] in drivers
            ]
            if names:
                shapes_by_mesh[header[1]] = names
    bindings = []
    for section in sections:
        part = re.match(r'^\[(Part[^\]]+)\]', section)
        mesh = re.search(r'^mesh=(.+)$', section, re.M)
        if part and mesh:
            bindings.extend(
                (part[1], name)
                for name in shapes_by_mesh.get(mesh[1].strip(), [])
            )
    channels = {name for _, name in bindings} | set(endpoint_channels)
    if not channels:
        return
    for name in sorted(channels):
        variable = '$efmi_shape_' + name.lower()
        initial = min(1.0, max(0.0, (defaults or {}).get(name) or 0.0))
        # The default must round-trip on the same side of the exact boundary.
        initial_text = str(int(initial)) if initial in (0, 1) else repr(float(initial))
        sections.append(
            f'\n[ParameterEfmiShape_{name}]\nvariable={variable}\ndefault={initial_text}\n'
            f'min=0\nmax=1\npublic=true\npersist=true\nui.type=slider\nlabel={name}\n'
        )
    next_index = max((int(n) for n in re.findall(r'^\[BindingEfmiShape(\d+)\]', text, re.M)), default=-1) + 1
    for i, (part, name) in enumerate(bindings, next_index):
        sections.append(
            f'\n[BindingEfmiShape{i}]\ntarget=shape.weight\npart={part}\n'
            f'channel={name}\nvalue=$efmi_shape_{name.lower()}\n'
        )
    ini.write_text(''.join(sections), encoding='utf8')
