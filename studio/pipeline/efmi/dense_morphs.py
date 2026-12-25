"""Dual additive position/normal/tangent morphs in interleaved float4 records."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re

import numpy as np

from studio.pipeline.efmi.model import IniSection, ResourceDef


@dataclass(frozen=True)
class DenseMorphPass:
    section: IniSection
    shader: Path
    base: str
    morph: str
    output: str
    vertices: int
    drivers: tuple[str, str]


@dataclass(frozen=True)
class MorphFrame:
    positions: np.ndarray
    normals: np.ndarray
    tangents: np.ndarray


def dispatch_bindings(section: IniSection) -> dict[str, str]:
    """Last bindings in force at the first dispatch, excluding post-dispatch restores."""
    binds = {}
    for raw in section.lines:
        left, sep, right = raw.partition(';')[0].partition('=')
        if sep:
            key = left.strip().lower()
            binds[key] = right.strip()
            if key == 'dispatch':
                break
    return binds


def _kernel(path: Path) -> tuple[str, str, str, int, int] | None:
    """Prove the six lanes and the two additive weights, not a shader/file name."""
    from studio.pipeline.efmi.shader_ir.hlsl_frontend import strip_comments

    try:
        code = strip_comments(path.read_text(encoding='utf-8-sig', errors='replace'))
    except OSError:
        return None
    code = re.sub(r'\s+', '', code)
    registers = {}
    for kind, name, slot in re.findall(
        r'(Texture1D<float4>|RWBuffer<uint>|Buffer<uint>|Buffer<float4>)(\w+):register\(([tu]\d+)\);',
        code,
    ):
        if kind in registers:
            return None
        registers[kind] = (name, slot)
    if len(registers) != 4:
        return None
    params, ini_slot = registers['Texture1D<float4>']
    base, t_base = registers['Buffer<uint>']
    morph, t_morph = registers['Buffer<float4>']
    output, u_out = registers['RWBuffer<uint>']
    if (ini_slot != 't120' or not u_out.startswith('u') or not t_base.startswith('t')
            or not t_morph.startswith('t') or len({ini_slot, t_base, t_morph}) != 3):
        return None
    main = re.search(r'\[numthreads\((\d+),1,1\)\]voidmain\(uint3(\w+):SV_DispatchThreadID\)\{', code)
    if not main:
        return None
    body = code[main.end():]
    index = re.search(rf'uint(\w+)={main[2]}\.x[,;](?:uint)?(\w+)=\(uint\){params}\[(\d+)\]\.z;', body)
    if not index:
        return None
    i, count, row = index.groups()
    a = re.search(rf'uint(\w+)={i}\*4;', body)
    m = re.search(rf'uint(\w+)={i}\*6;', body)
    weights = re.search(
        rf'float(\w+)=saturate\({params}\[{row}\]\.x\)[,;](?:float)?'
        rf'(\w+)=saturate\({params}\[{row}\]\.y\);', body,
    )
    if not (a and m and weights and f'if({i}>={count})return;' in body):
        return None
    addr, offset = a[1], m[1]
    x, y = weights.groups()
    lanes = [f'{morph}[{offset}{"+" + str(k) if k else ""}].xyz' for k in range(6)]
    dp = re.search(rf'float3(\w+)={re.escape(lanes[0])}[,;](?:float3)?(\w+)={re.escape(lanes[1])};', body)
    words = ','.join(f'{base}[{addr}{"+" + str(k) if k else ""}]' for k in range(4))
    raw = re.search(rf'uint4(\w+)=uint4\({re.escape(words)}\);', body)
    if not dp or not raw:
        return None
    pos = re.search(rf'float3(\w+)=asfloat\({raw[1]}\.xyz\);', body)
    if not pos or f'{pos[1]}={pos[1]}+{x}*{dp[1]}+{y}*{dp[2]};' not in body:
        return None
    packed = re.search(rf'uint3(\w+)=asuint\({pos[1]}\);', body)
    if not packed or not all(
        f'{output}[{addr}{suffix}]={packed[1]}.{lane};' in body
        for suffix, lane in (('', 'x'), ('+1', 'y'), ('+2', 'z'))
    ):
        return None
    # The first pair is positional. The last two pairs must be applied to
    # the decoded normal and tangent respectively, not just read somewhere.
    decode = re.search(r'\b(\w+)\((\w+),(\w+),(\w+)\);float3(\w+)=\w+\(\3\+(\w+),\3\);', body)
    if not decode:
        return None
    fn, word, normal, tangent, new_normal, dn = decode.groups()
    dt = re.search(rf'float3(\w+)={tangent}\+(\w+);', body)
    if not dt or f'uint{word}={raw[1]}.w;' not in body:
        return None
    for lane, dst in ((2, dn), (4, dt[2])):
        if f'float3{dst}={x}*{lanes[lane]}+{y}*{lanes[lane + 1]};' not in body:
            return None
    if (f'{dt[1]}-{new_normal}*dot({new_normal},{dt[1]})' not in body
            or not re.search(rf'{word}=\w+\({new_normal},{dt[1]},{word}\);', body)
            or f'{output}[{addr}+3]={word};' not in body):
        return None
    # This kernel's diamond decoder uses basis x normal and 2*abs(angle)-1.
    # EFF DecodePackedMeshFrame uses normal x basis and 1-2*abs(angle).
    decoder = re.search(rf'void{fn}\(uint\w+,outfloat3\w+,outfloat3\w+\)\{{([^}}]+)\}}', code)
    if not decoder:
        return None
    basis = re.search(r'float3(\w+)=\w+\((\w+)\)[,;](?:float3)?(\w+)=cross\(\1,\2\);', decoder[1])
    if not (basis and re.search(r'=2(?:\.0)?\*abs\(\w+\.z\)-1(?:\.0)?;', decoder[1])
            and re.search(rf'{basis[1]}\*\w+\.x\+{basis[3]}\*\w+\.y', decoder[1])):
        return None
    return t_base, t_morph, u_out, int(row), int(main[1])


def _weight_sources(sections: list[IniSection], variables: set[str]) -> dict[str, str]:
    """Follow unambiguous slider copies, ignoring the two saturating clamp writes."""
    sources: dict[str, set[str]] = {var.casefold(): set() for var in variables}
    for section in sections:
        if not section.name.casefold().startswith('commandlist'):
            continue
        guard = ''
        for raw in section.lines:
            line = raw.partition(';')[0].strip()
            if not line.startswith('$'):
                guard = re.sub(r'\s+', '', line.casefold())
                continue
            lhs, _, rhs = line.partition('=')
            key = lhs.strip().casefold()
            if key not in sources:
                continue
            value = rhs.strip()
            if (guard.endswith(key + '<0') and value == '0') or (
                guard.endswith(key + '>1') and value == '1'
            ):
                continue
            sources[key].add(value)
    return {
        key: value for key, options in sources.items() if len(options) == 1
        for value in options if re.fullmatch(r'\$[\\\w]+', value)
    }


def scan_dense_morphs(sections: list[IniSection], resources: dict[str, ResourceDef]) -> list[DenseMorphPass]:
    """Recognise only file-backed, full-coverage vertex rewrites using the verified kernel."""
    candidates = []
    kernels = {}
    for section in sections:
        if not (section.source_ini and section.name.lower().startswith('customshader')
                and 'dispatch' in section.kv and 'cs' in section.kv
                and any(re.fullmatch(r'z\d+', key) for key in section.kv)):
            continue
        binds = dispatch_bindings(section)
        shader = section.source_ini.parent / binds.get('cs', '').replace('\\', '/')
        if shader.suffix.lower() != '.hlsl' or not any(k.startswith('cs-u') for k in binds):
            continue
        if shader not in kernels:
            kernels[shader] = _kernel(shader)
        kernel = kernels[shader]
        if kernel is None:
            continue
        t0, t1, u0, row, threads = kernel
        names = [re.sub(r'^(?:ref|res|reference)\s+', '', binds.get('cs-' + slot, ''), flags=re.I)
                 for slot in (t0, t1, u0)]
        base, morph, out = (resources.get(name) for name in names)
        if not (base and morph and out and base.normalized_filename and morph.normalized_filename
                and base.stride == morph.stride == out.stride == 16
                and (out.type or '').casefold() == 'rwbuffer'):
            continue
        formats = [(r.format or '').upper().removeprefix('DXGI_FORMAT_') for r in (base, morph, out)]
        if formats != ['R32_UINT', 'R32G32B32A32_FLOAT', 'R32_UINT']:
            continue
        dest = next((s for s in reversed(sections) if s.name == out.name), None)
        if not dest or 'vertex_buffer' not in dest.kv.get('bind_flags', '').lower().split():
            continue
        x, y, count = (binds.get(f'{lane}{row}', '') for lane in 'xyz')
        dispatch = re.fullmatch(r'(\d+)\s*,\s*1\s*,\s*1', binds.get('dispatch', ''))
        if not (dispatch and count.isdecimal() and 0 < int(count) <= int(dispatch[1]) * threads
                and dest.kv.get('array', count) == count
                and all(re.fullmatch(r'\$[\\\w]+', var) for var in (x, y))):
            continue
        candidates.append((section, shader, names, int(count), (x, y)))
    if not candidates:
        return []
    sources = _weight_sources(sections, {v for *_, pair in candidates for v in pair})
    result = []
    for section, shader, names, count, pair in candidates:
        x, y = (sources.get(v.casefold(), v) for v in pair)
        leaves = [v.lstrip('$').rsplit('\\', 1)[-1] for v in (x, y)]
        if (leaves[0].casefold() != leaves[1].casefold()
                and all(re.fullmatch(r'[A-Za-z_]\w*', name, re.ASCII) for name in leaves)):
            result.append(DenseMorphPass(section, shader, *names, count, (x, y)))
    # Conditional alternatives targeting the same stream are not simultaneous
    # additive keys. Leave ambiguous writers unclaimed rather than stacking them.
    writers = {}
    for item in result:
        identity = (item.base, item.morph, item.drivers)
        for key in (item.output, resources[item.base].normalized_filename):
            writers.setdefault(key, set()).add(identity)
    return [item for item in result if len(writers[item.output]) == 1
            and len(writers[resources[item.base].normalized_filename]) == 1]


def dense_draw_shapes(root: Path, passes: list[DenseMorphPass], resources: dict[str, ResourceDef]):
    """Yield shared views of native-space frame deltas, indexed by the original VB0."""
    seen = set()
    for item in passes:
        base = (root / resources[item.base].normalized_filename).resolve()
        morph = (root / resources[item.morph].normalized_filename).resolve()
        identity = (base, morph, item.drivers)
        if identity in seen:
            continue
        seen.add(identity)
        for path, stride in ((base, 16), (morph, 96)):
            if path.stat().st_size != item.vertices * stride:
                raise ValueError(f'{item.section.name}: expected {item.vertices} × {stride} bytes in {path}')
        data = np.fromfile(morph, '<f4').reshape(item.vertices, 6, 4)[:, :, :3]
        if not np.isfinite(data).all():
            raise ValueError(f'{item.section.name}: non-finite morph delta in {morph}')
        data[:, 4:] *= -1
        for lane, var in enumerate(item.drivers):
            name = var.lstrip('$').rsplit('\\', 1)[-1]
            yield base, (name, name, MorphFrame(data[:, lane], data[:, lane + 2], data[:, lane + 4]))
