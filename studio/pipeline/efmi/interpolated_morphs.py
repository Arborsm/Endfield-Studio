"""Consecutive packed VB0 keys blended by a scalar compute dispatch."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Iterator

import numpy as np

from studio.pipeline.efmi.buffers import decode_normals_10_10_10_2, decode_packed_tangents
from studio.pipeline.efmi.dense_morphs import MorphFrame, dispatch_bindings
from studio.pipeline.efmi.model import IniSection, ResourceDef
from studio.pipeline.efmi.shader_ir.hlsl_frontend import strip_comments


@dataclass(frozen=True)
class InterpolatedMorph:
    shader: Path
    driver: str
    files: tuple[Path, ...]  # rest followed by evenly spaced absolute keys
    output: str

    @property
    def channel(self) -> str:
        return self.driver.rsplit('\\', 1)[-1].lstrip('$')

    @property
    def weights(self) -> tuple[float, ...]:
        count = len(self.files) - 1
        return tuple(100 * i / count for i in range(1, count + 1))

    def frames(self) -> Iterator[MorphFrame]:
        """All deltas are relative to the same decoded Basis, never the previous knot."""
        rest = _decode(self.files[0])
        for file in self.files[1:]:
            key = _decode(file)
            if key.positions.shape != rest.positions.shape:
                raise ValueError(f'Inconsistent morph vertex counts in {file}')
            yield MorphFrame(key.positions - rest.positions, key.normals - rest.normals,
                             key.tangents - rest.tangents)


def _decode(file: Path) -> MorphFrame:
    # The fourth lane is a packed word; NaN bit patterns there are valid.
    vb = np.fromfile(file, dtype=[('position', '<f4', 3), ('tbn', '<u4')])
    if not len(vb) or file.stat().st_size != len(vb) * 16 or not np.isfinite(vb['position']).all():
        raise ValueError(f'Invalid interpolated vertex buffer: {file}')
    normals = decode_normals_10_10_10_2(vb['tbn'])
    tangents = decode_packed_tangents(vb['tbn'], normals)
    return MorphFrame(vb['position'], normals, tangents[:, :3])


def _kernel(shader: Path) -> tuple[str, int] | None:
    """Require the position lerp to feed the UAV, not just appear in comments."""
    if not shader.is_file():
        return None
    code = strip_comments(shader.read_text(encoding='utf-8-sig', errors='replace'))
    alias = re.search(r'^\s*#define\s+(\w+)\s+IniParams\[88\]\.z\s*$', code, re.M)
    if alias:
        code = re.sub(rf'\b{alias[1]}\b', 'IniParams[88].z', code[:alias.start()] + code[alias.end():])
    if '#' in code:
        return None
    code = re.sub(r'\s+', '', code)
    out = re.search(r'RWBuffer<uint4>(\w+):register\((u\d+)\);', code)
    main = re.search(r'\[numthreads\((\d+),1,1\)\]voidmain\(uint3(\w+):SV_DispatchThreadID\)\{', code)
    if not out or not main:
        return None
    body = code[main.end():]
    index = re.search(rf'uint(\w+)={main[2]}\.x;', body)
    if not index:
        return None
    i = index[1]
    keys = re.search(r'StructuredBuffer<(\w+)>key_from:register\(t50\);', code)
    if not keys or not all(token in code for token in (
        f'struct{keys[1]}{{float3position;uinttbn;}};',
        f'StructuredBuffer<{keys[1]}>key_to:register(t51);', 'IniParams:register(t120);',
    )):
        return None
    def write(vertex: str) -> str:
        return f'{out[1]}[{i}]=uint4(asuint({vertex}.position),{vertex}.tbn);'

    # Endpoint fast paths must select the same two keys, and no subsequent
    # assignment may change the result of the lerp before the actual store.
    endpoints = ('if(f<=0.0||f>=1.0){if(f<=0.0)' + write('a') + 'else' + write('b') + 'return;}')
    body = body.replace(endpoints, '')
    expected = (f'{keys[1]}a=key_from[{i}];{keys[1]}b=key_to[{i}];'
                f'floatf=saturate(IniParams[88].z);{keys[1]}o;'
                'o.position=lerp(a.position,b.position,f);o.tbn=')
    _, found, tail = body.partition(expected)
    if not found or tail.partition(';')[2] != write('o') + '}':
        return None
    return out[2], int(main[1])


def interpolated_pass(root: Path, section: IniSection, resources: dict[str, ResourceDef]) -> InterpolatedMorph | None:
    """Recognize the paired bindings, contiguous knot intervals and dispatch extent."""
    if (not section.source_ini or not section.name.lower().startswith('customshader')
            or not section.kv.get('cs', '').lower().endswith('.hlsl')
            or 'z88' not in section.kv or 'cs-t50' not in section.kv or 'cs-t51' not in section.kv):
        return None
    pairs = []
    branches = []
    pair = {}
    for raw in section.lines:
        line = raw.partition(';')[0].strip()
        if re.match(r'dispatch\s*=', line, re.I):
            break
        if re.match(r'(?:if|elif|else|endif)\b', line, re.I):
            branches.append(re.sub(r'\s+', '', line).casefold())
            pair.clear()
        bind = re.fullmatch(r'cs-t(50|51)\s*=\s*(?:copy|ref|res|reference)\s+(Resource[\\\w.-]+)', line, re.I)
        if bind:
            resource = resources.get(bind[2])
            if not resource or resource.stride != 16 or not resource.normalized_filename:
                return None
            pair[bind[1]] = (root / resource.normalized_filename).resolve()
        weight = re.fullmatch(r'z88\s*=\s*(\$[\\\w]+)\s*\*\s*(\d+)\s*-\s*(\d+)', line, re.I)
        if weight:
            if len(pair) != 2 or (int(weight[2]) > 1 and len(branches) != len(pairs) + 1):
                return None
            pairs.append((weight[1], int(weight[2]), int(weight[3]), pair['50'], pair['51']))
            pair.clear()
    if not pairs:
        return None
    driver, count, _, base, _ = pairs[0]
    if len(pairs) != count or any(
        (name, scale, offset) != (driver, count, i) or (i and left != pairs[i - 1][4])
        for i, (name, scale, offset, left, _) in enumerate(pairs)
    ):
        return None
    if count > 1:
        if len(branches) != count + 1 or branches[-2:] != ['else', 'endif']:
            return None
        for i, branch in enumerate(branches[:-2], 1):
            prefix = ('if' if i == 1 else 'elif') + driver.casefold() + '<'
            threshold = branch.removeprefix(prefix)
            if not re.fullmatch(r'\d*\.\d+', threshold) or abs(float(threshold) - i / count) > 1e-6:
                return None
    shader = (section.source_ini.parent / section.kv['cs'].replace('\\', '/')).resolve()
    kernel = _kernel(shader)
    if kernel is None:
        return None
    binds = dispatch_bindings(section)
    slot, threads = kernel
    target = resources.get(re.sub(r'^(?:copy|ref|res|reference)\s+', '', binds.get('cs-' + slot, ''), flags=re.I))
    dispatch = re.fullmatch(r'(\d+)\s*,\s*1\s*,\s*1', binds.get('dispatch', ''))
    if (not target or (target.type or '').lower() != 'rwbuffer'
            or (target.format or '').upper().removeprefix('DXGI_FORMAT_') != 'R32G32B32A32_UINT'
            or not dispatch or not base.is_file() or int(dispatch[1]) * threads * 16 < base.stat().st_size
            or sum(bool(re.match(r'\s*dispatch\s*=', line, re.I)) for line in section.lines) != 1):
        return None
    return InterpolatedMorph(shader, driver, (base, *(p[4] for p in pairs)), target.name)
