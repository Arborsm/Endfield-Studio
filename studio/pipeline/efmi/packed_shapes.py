"""Decode indexed, additive shape streams from compute passes with a frequency map."""
from __future__ import annotations

from pathlib import Path
import re

import numpy as np

from studio.pipeline.efmi.dense_morphs import dispatch_bindings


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
    active = (indices != -1) & (frequencies != 255)
    if np.any(indices[active] < 0) or np.any(indices[active] >= len(deltas)):
        raise ValueError(
            'Shape references a position delta outside the packed buffer'
        )
    for frequency in np.unique(frequencies[active]):
        offsets = np.flatnonzero(active & (frequencies == frequency))
        dense = np.zeros((vertices, 3), dtype=np.float32)
        np.add.at(dense, offsets // slots, deltas[indices[offsets]])
        yield int(frequency), dense


def packed_draw_shapes(root, sections, resources):
    """Yield ``(base_path, (channel_name, driver_name, dense_delta))`` from packed compute shaders."""
    for section in sections:
        if not section.name.lower().startswith('customshader'):
            continue
        binds = dispatch_bindings(section)
        required = ('cs-t51', 'cs-t52', 'cs-t53', 'cs-u5')
        if not all(k in binds for k in required):
            continue
        shader = (
            section.source_ini.parent if section.source_ini else Path(root)
        ) / binds.get('cs', '')
        if not shader.is_file() or shader.suffix.casefold() != '.hlsl':
            continue
        code = shader.read_text(encoding='utf-8-sig', errors='replace')
        slot_count = re.search(r'\buint\s+num_slots\s*=\s*(\d+)\s*;', code)
        weight = re.search(
            r'IniParams\[(\d+)\s*\+\s*freq_idx_slot\d+\]\.x', code
        )
        if not (
            slot_count
            and weight
            and 'merged_shapekey_pos_deltas[packed_index]' in code
            and 'vertex_freq_indices[packed_idx_slot' in code
        ):
            continue
        buffers = [
            resources.get(
                re.sub(
                    r'^(?:copy|ref|res|reference)\s+',
                    '',
                    binds[key],
                    flags=re.I,
                )
            )
            for key in required
        ]
        if any(b is None or not b.normalized_filename for b in buffers):
            continue
        data, index, freq, base = [
            Path(root) / b.normalized_filename for b in buffers
        ]
        stride = buffers[-1].stride
        if not stride or base.stat().st_size % stride:
            raise ValueError(
                f'Incorrect shape output stride in {section.name}'
            )
        shapes = unpack_frequencies(
            np.fromfile(data, '<f4').reshape(-1, 3),
            np.fromfile(index, '<i4'),
            np.fromfile(freq, '<u4'),
            base.stat().st_size // stride,
            int(slot_count[1]),
        )
        for channel, dense in shapes:
            driver = binds.get('x' + str(int(weight[1]) + channel), '')
            if re.fullmatch(r'\$[\\\w]+', driver):
                leaf = driver.lstrip('$').rsplit('\\', 1)[-1]
                yield base.resolve(), (leaf, leaf, dense)


def interpolated_draw_shapes(root, sections, resources):
    """Recover consecutive file-backed t50/t51 pairs and their authored knot weights."""
    for section in sections:
        shader = section.kv.get('cs', '').strip()
        if not shader.lower().endswith('.hlsl') or not section.source_ini:
            continue
        pairs = []
        left = right = None
        for raw in section.lines:
            line = raw.partition(';')[0].strip()
            if re.match(r'dispatch\s*=', line, re.I):
                break
            bind = re.fullmatch(
                r'cs-t(50|51)\s*=\s*(?:copy|ref|res|reference)\s+(Resource[\\\w.-]+)',
                line,
                re.I,
            )
            if bind:
                resource = resources.get(bind[2])
                if bind[1] == '50':
                    left = resource
                else:
                    right = resource
            weight = re.fullmatch(
                r'z88\s*=\s*\$([\\\w]+)\s*\*\s*(\d+)\s*-\s*(\d+)', line, re.I
            )
            if (
                weight
                and left
                and right
                and left.normalized_filename
                and right.normalized_filename
            ):
                pairs.append((
                    weight[1],
                    int(weight[2]),
                    int(weight[3]),
                    left,
                    right,
                ))
        if not pairs:
            continue
        raw_driver, count = pairs[0][:2]
        if len(pairs) != count or any(
            (name, scale, offset) != (raw_driver, count, i)
            or left.stride != 16
            or right.stride != 16
            or (i and left != pairs[i - 1][4])
            for i, (name, scale, offset, left, right) in enumerate(pairs)
        ):
            continue
        path = section.source_ini.parent / shader
        if not path.is_file():
            continue
        code = re.sub(
            r'\s+', '', path.read_text(encoding='utf-8-sig', errors='replace')
        )
        if not all(
            token in code
            for token in (
                'key_from:register(t50)',
                'key_to:register(t51)',
                'lerp(a.position,b.position,f)',
                'IniParams[88].z',
            )
        ):
            continue
        driver = raw_driver.rsplit('\\', 1)[-1]
        base = (Path(root) / pairs[0][3].normalized_filename).resolve()
        rest = np.fromfile(base, '<f4').reshape(-1, 4)[:, :3]
        for i, (_, _, _, _, right) in enumerate(pairs, 1):
            target = np.fromfile(
                Path(root) / right.normalized_filename, '<f4'
            ).reshape(-1, 4)[:, :3]
            if target.shape != rest.shape:
                raise ValueError(
                    f'Inconsistent morph vertex counts in {section.name}'
                )
            yield base, (
                f'{driver}@{100 * i / count:g}',
                driver,
                target - rest,
                100 * i / count,
            )


def bind_interpolated_channels(package, drivers, read_mesh):
    """Bind native multi-frame channels by inspecting their exported EFF resource."""
    if not drivers:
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
    if not bindings:
        return
    for name in sorted({name for _, name in bindings}):
        variable = '$efmi_shape_' + name.lower()
        sections.append(
            f'\n[ParameterEfmiShape_{name}]\nvariable={variable}\ndefault=0\n'
            f'min=0\nmax=1\npublic=true\nui.type=slider\nlabel={name}\n'
        )
    for i, (part, name) in enumerate(bindings):
        sections.append(
            f'\n[BindingEfmiShape{i}]\ntarget=shape.weight\npart={part}\n'
            f'channel={name}\nvalue=$efmi_shape_{name.lower()}\n'
        )
    ini.write_text(''.join(sections), encoding='utf8')
