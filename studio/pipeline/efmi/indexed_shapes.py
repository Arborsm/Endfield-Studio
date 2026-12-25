"""Switch-gated float3 additions into an existing position/packed-normal stream."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
import re

import numpy as np

from studio.pipeline.efmi.dense_morphs import dispatch_bindings
from studio.pipeline.efmi.model import IniSection, ResourceDef


@dataclass(frozen=True)
class IndexedShape:
    section: IniSection
    shader: Path
    base: Path
    output: str
    indices: Path
    deltas: Path
    count: int
    driver: str
    state: int
    channel: str


def _kernel(path: Path):
    from studio.pipeline.efmi.shader_ir.hlsl_frontend import _preprocess_hlsl

    try:
        text = path.read_text(encoding='utf-8-sig', errors='replace')
    except OSError:
        return None
    if 'RWStructuredBuffer' not in text or re.search(r'^\s*#\s*(?!define\b)\w', text, re.M):
        return None
    source, _ = _preprocess_hlsl(text)
    code = re.sub(r'\s+', '', source)
    layout = re.search(r'struct(\w+)\{float3(\w+);uint\w+;\};', code)
    if not layout:
        return None
    stream, pos = layout.groups()
    regs = {}
    for kind, name, slot in re.findall(r'(\w+<\w+>)(\w+):register\(([tu]\d+)\);', code):
        if kind in regs:
            return None
        regs[kind] = name, slot
    types = ('StructuredBuffer<int>', 'StructuredBuffer<float3>', f'RWStructuredBuffer<{stream}>', 'Texture1D<float4>')
    if regs.keys() != set(types):
        return None
    (indices, i_slot), (deltas, d_slot), (out, u_slot), (params, p_slot) = (regs[k] for k in types)
    if not (p_slot == 't120' and u_slot.startswith('u') and i_slot.startswith('t')
            and d_slot.startswith('t') and len({i_slot, d_slot, p_slot}) == 3):
        return None
    # Only the *read* parameter controls the shape. Another row may be bound
    # in the INI or defined as an unused macro without participating in main.
    body = re.search(
        r'\[numthreads\((?P<threads>\d+),1,1\)\]voidmain\(uint3(?P<tid>\w+):SV_DispatchThreadID\)\{'
        r'uint(?P<i>\w+)=(?P=tid)\.x;if\((?P=i)>=(?P<count>\d+)u?\)(?:return;|\{return;\})'
        rf'if\({params}\[(?P<row>\d+)\]\.(?P<lane>[xyzw])!=(?P<state>-?\d+)(?:\.0*)?f?\)(?:return;|\{{return;\}})'
        rf'uint(?P<v>\w+)=\(uint\){indices}\[(?P=i)\];{stream}(?P<item>\w+)={out}\[(?P=v)\];'
        rf'(?P=item)\.{pos}\+={deltas}\[(?P=i)\];{out}\[(?P=v)\]=(?P=item);\}}$', code,
    )
    if body:
        return (i_slot, d_slot, u_slot, body['lane'] + body['row'], int(body['state']),
                int(body['count']), int(body['threads']))
    return None


def _has_fresh_base(item: IndexedShape, sections: list[IniSection], dispatches, resources) -> bool:
    """A relative shape cannot model accumulating additions to last frame's buffer."""
    output = item.output
    reset = set()
    for name, binds in dispatches.items():
        for key, value in binds.items():
            if not key.startswith('cs-u') or not value.lower().startswith('copy '):
                continue
            src = resources.get(value[5:].strip())
            if not src or src.normalized_filename != resources[output].normalized_filename:
                continue
            if binds.get(output.lower(), '').lower() == 'ref ' + key:
                reset.add(name)
    if not reset:
        return False
    found = False
    for sec in sections:
        fresh = set()
        for raw in sec.lines:
            line = raw.partition(';')[0].strip().lower()
            if line.startswith(('if ', 'elif ', 'else', 'endif')):
                fresh.clear()
                continue
            lhs, sep, rhs = line.partition('=')
            if not sep or lhs.strip() not in ('run', 'post run', 'pre run'):
                continue
            phase = lhs.strip()
            target = rhs.strip()
            if target in reset:
                fresh.add(phase)
            elif target == item.section.name.lower():
                if phase not in fresh:
                    return False
                fresh.remove(phase)
                found = True
    return found


def scan_indexed_shapes(root: Path, sections: list[IniSection], resources: dict[str, ResourceDef], key_swaps) -> list[IndexedShape]:
    """Recognize an indexed pass after a fresh copy, never infer it from two slots alone."""
    kernels = {}
    candidates = []
    if not key_swaps:
        return []
    for sec in sections:
        if not (sec.source_ini and sec.name.lower().startswith('customshader') and 'dispatch' in sec.kv):
            continue
        if (sum(k.startswith('cs-t') for k in sec.kv) != 2 or sum(k.startswith('cs-u') for k in sec.kv) != 1
                or not any(re.fullmatch(r'[xyzw]\d+', key) for key in sec.kv)):
            continue
        binds = dispatch_bindings(sec)
        shader = sec.source_ini.parent / binds.get('cs', '').replace('\\', '/')
        if shader.suffix.casefold() != '.hlsl':
            continue
        if shader not in kernels:
            kernels[shader] = _kernel(shader)
        kernel = kernels[shader]
        if not kernel:
            continue
        i_slot, d_slot, u_slot, gate, state, count, threads = kernel
        dispatch = re.fullmatch(r'(\d+)\s*,\s*1\s*,\s*1', binds['dispatch'])
        if not dispatch or not 0 < count <= int(dispatch[1]) * threads:
            continue
        if any(re.match(r'\s*(?:if\b|run\s*=)', line, re.I) for line in sec.lines) or sum(
            bool(re.match(r'\s*dispatch\s*=', line, re.I)) for line in sec.lines
        ) != 1:
            continue
        driver = next((k for k in key_swaps if k.casefold() == binds.get(gate, '').casefold()), None)
        if not driver or state not in key_swaps[driver].get('values', ()) or not all(
            isinstance(value, int) for value in key_swaps[driver]['values']
        ):
            continue
        buffers = [resources.get(binds.get('cs-' + slot, '')) for slot in (i_slot, d_slot, u_slot)]
        if not all(r and r.normalized_filename for r in buffers) or [r.stride for r in buffers] != [4, 12, 16]:
            continue
        indices, deltas, base = ((root / r.normalized_filename).resolve() for r in buffers)
        # Reject mismatched tables before allocating a full position stream.
        if not all(p.is_file() for p in (indices, deltas, base)):
            continue
        size = base.stat().st_size
        if (not size or size % 16 or indices.stat().st_size != 4 * count or deltas.stat().st_size != 12 * count
                or count > size // 16):
            continue
        leaf = driver.rsplit('\\', 1)[-1].lstrip('$')
        channel = f'Offset_{leaf}_{state}'.replace('-', 'neg')
        if not re.fullmatch('[A-Za-z0-9_]{1,63}', channel):
            continue
        candidates.append(IndexedShape(sec, shader.resolve(), base, binds['cs-' + u_slot], indices, deltas,
                                       count, driver, state, channel))
    if not candidates:
        return []
    dispatches = {sec.name.lower(): dispatch_bindings(sec) for sec in sections
                  if sec.name.lower().startswith('customshader') and 'dispatch' in sec.kv}
    # Conditional alternatives for the same channel must not add twice.
    identities = Counter((item.base, item.channel) for item in candidates)
    valid = [item for item in candidates if identities[item.base, item.channel] == 1
             and _has_fresh_base(item, sections, dispatches, resources)]
    # A later report reconciles by shader. Never let one successful binding
    # stand in for another, incompatible dispatch of the same file.
    uses = Counter(
        (sec.source_ini.parent / sec.kv['cs'].replace('\\', '/')).resolve() for sec in sections
        if sec.source_ini and 'cs' in sec.kv and sec.name.lower().startswith('customshader')
    )
    proven = Counter(item.shader for item in valid)
    return [item for item in valid if uses[item.shader] == proven[item.shader]]


def indexed_draw_shapes(items: list[IndexedShape]):
    for item in items:
        vertices = item.base.stat().st_size // 16
        indices = np.fromfile(item.indices, '<i4')
        deltas = np.fromfile(item.deltas, '<f4').reshape(-1, 3)
        # Duplicate indices are a GPU read/modify/write race, not an additive scatter.
        if (len(indices) != item.count or len(deltas) != item.count or not np.isfinite(deltas).all()
                or indices.min() < 0 or indices.max() >= vertices or len(np.unique(indices)) != item.count):
            raise ValueError(f'{item.section.name}: invalid indexed position deltas or colliding vertex IDs')
        dense = np.zeros((vertices, 3), dtype=np.float32)
        dense[indices] = deltas
        yield item.base, (item.channel, item.channel, dense)
