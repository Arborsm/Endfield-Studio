"""Infer EFMI stream windows from draw extents and mutually consistent vertex rows."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import re

import numpy as np

from studio.pipeline.efmi.model import BufferLayout, ParsedMod, ResourceDef
from studio.pipeline.efmi.resources import edge_digest, resource_path

# Limit the search to metadata at the edges, never search inside arbitrary geometry.
_MAX_EDGE = 4096
_STRIDES = {'vb0': (16, 24, 40, 44), 'vb1': (8, 12, 16, 20), 'vb2': (4, 8, 12, 16, 24, 32)}


@dataclass(frozen=True)
class Stream:
    resource: ResourceDef
    path: Path
    size: int
    first: bytes
    last: bytes

    @classmethod
    def open(cls, root: Path, resource: ResourceDef) -> Stream:
        path = resource_path(root, resource).resolve()
        if not path.is_relative_to(root):
            raise ValueError('external resource')
        size = path.stat().st_size
        with path.open('rb') as f:
            first = f.read(_MAX_EDGE)
            f.seek(max(0, size - _MAX_EDGE))
            return cls(resource, path, size, first, f.read(_MAX_EDGE))


def _tag(data: bytes) -> bool:
    # Printable metadata with optional NUL padding, not padding alone.
    return bool(re.fullmatch(rb'[\x20-\x7e]{4,}\x00*', data))


def _windows(stream: Stream, rows: int, stride: int, peers: list[Stream]):
    length = rows * stride
    extra = stream.size - length
    if not 0 <= extra <= 2 * _MAX_EDGE:
        return
    # Try either end independently. For a two-sided wrapper also try the
    # shared prefix boundary or the end of a padded text header.
    offsets = {0, extra}
    if extra:
        match = re.match(rb'[\x20-\x7e]{4,}\x00*', stream.first)
        if match:
            offsets.add(match.end())
        # A zero-valued first vertex can be indistinguishable from header
        # padding. Locate the other boundary independently from the back.
        suffix = re.match(rb'\x00*[\x20-\x7e]{4,}', stream.last[::-1])
        if suffix:
            offsets.add(extra - suffix.end())
        for peer in peers:
            if peer is stream:
                continue
            for a, b, reverse in [(stream.first, peer.first, False), (stream.last[::-1], peer.last[::-1], True)]:
                common = 0
                for x, y in zip(a, b):
                    if x != y or common >= extra:
                        break
                    common += 1
                if common >= 4:
                    offsets.add(extra - common if reverse else common)
    for start in sorted(offsets):
        end = extra - start
        if not (0 <= start <= _MAX_EDGE and 0 <= end <= _MAX_EDGE):
            continue
        head, tail = stream.first[:start], stream.last[-end:] if end else b''
        if head or tail:
            if not all(not edge or _tag(edge) or (
                len(edge) >= 8 and len(set(edge)) >= 4 and any(
                    p is not stream and (p.first.startswith(edge) if front else p.last.endswith(edge))
                    for p in peers
                )
            ) for edge, front in ((head, True), (tail, False))):
                continue
        yield BufferLayout(start, length, stride, edge_digest(head, tail))


def _streams(parsed: ParsedMod, cid: int) -> dict[str, Stream]:
    comp = parsed.components[cid]
    root = Path(parsed.root).resolve()
    streams = {}
    for slot in ('ib', 'vb0', 'vb1', 'vb2'):
        names = {d.resources.get(slot) or comp.resources.get(slot) for d in comp.draws}
        if len(names) != 1:
            return {}
        rd = parsed.resources.get(names.pop())
        if not rd or not rd.normalized_filename:
            rd = parsed.resources.get(f'Resource_Component{cid}_{slot.upper()}')
        if not rd or not rd.normalized_filename:
            if slot == 'vb2':
                continue
            return {}
        streams[slot] = Stream.open(root, rd)
    return streams if len({s.path for s in streams.values()}) == len(streams) else {}


def _index_width(rd: ResourceDef) -> int | None:
    fmt = (rd.format or '').upper().removeprefix('DXGI_FORMAT_')
    if fmt == 'R16_UINT' or rd.stride in (2, 6):
        return 2
    if fmt == 'R32_UINT' or rd.stride in (4, 12):
        return 4
    return None


def _solutions(streams: dict[str, Stream], count: int):
    ib = streams['ib']
    width = _index_width(ib.resource)
    if not width:
        return
    vbs = {k: s for k, s in streams.items() if k != 'ib'}
    peers = list(streams.values())
    if ib.size == count * width and all(s.resource.stride in _STRIDES[k] and not s.size % s.resource.stride
                                        for k, s in vbs.items()):
        if len({s.size // s.resource.stride for s in vbs.values()}) == 1:
            return  # A consistent declared layout wins, even with unused vertices.
    for index in _windows(ib, count, width, peers):
        indices = np.fromfile(ib.path, dtype=f'<u{width}', count=count, offset=index.offset)
        if len(indices) != count:
            continue
        vertices = int(indices.max()) + 1
        options = []
        for slot, stream in vbs.items():
            choices = [w for stride in _STRIDES[slot] for w in _windows(stream, vertices, stride, peers)]
            declared = [w for w in choices if w.stride == stream.resource.stride]
            options.append(declared or choices)
        for windows in product(*options):
            plan = dict(zip(vbs, windows))
            plan['ib'] = index
            changed = [k for k in vbs if plan[k].stride != vbs[k].resource.stride]
            if len(changed) > 1 or (changed and len(vbs) < 3):
                continue
            if not changed and all(plan[k].length == s.size for k, s in streams.items()):
                continue
            yield vertices, plan, changed


def _describe(streams, vertices, plan, changed):
    details = {}
    for k, stream in streams.items():
        w = plan[k]
        details[k] = {'resource': stream.resource.name, 'offset': w.offset,
                      'length': w.length, 'trailing': stream.size - w.offset - w.length,
                      'stride': w.stride, 'declared': stream.resource.stride}
    signature = json.dumps([details, [plan[k].edges for k in sorted(plan)]], sort_keys=True)
    return {'id': sha256(signature.encode()).hexdigest()[:16], 'vertices': vertices,
            'streams': details, 'stride_changes': changed}


def _infer(parsed: ParsedMod, cid: int):
    comp = parsed.components[cid]
    if not comp.draws or any(d.first < 0 or d.count <= 0 or d.count % 3 for d in comp.draws):
        return None
    streams = _streams(parsed, cid)
    if not streams:
        return None
    count = max(d.first + d.count for d in comp.draws)
    plans = {}
    for vertices, plan, changed in _solutions(streams, count):
        info = _describe(streams, vertices, plan, changed)
        plans[info['id']] = (info, plan)
        if len(plans) > 8:
            return None  # Too ambiguous to propose a bounded choice.
    return (streams, plans) if plans else None


def _apply(streams, plan):
    for slot, stream in streams.items():
        resource = stream.resource
        resource.layout = plan[slot]
        if slot != 'ib':
            resource.stride = plan[slot].stride


def infer_buffer_layouts(parsed: ParsedMod) -> None:
    """Keep decisions on the parsed mod, never in a global path cache."""
    # Several components can reference the very same ResourceDef. An inferred
    # window for a short draw must never truncate a longer consumer's stream.
    owners = {}
    for cid, comp in parsed.components.items():
        for name in {name for draw in comp.draws for name in (comp.resources | draw.resources).values()}:
            rd = parsed.resources.get(name)
            if rd:
                owners.setdefault(id(rd), set()).add(cid)
    for cid in sorted(parsed.components):
        try:
            result = _infer(parsed, cid)
        except (OSError, ValueError, RuntimeError):
            continue  # Normal reconstruction reports missing or invalid inputs.
        if not result:
            continue
        streams, plans = result
        if any(owners.get(id(stream.resource), set()) - {cid} for stream in streams.values()):
            continue
        info, plan = next(iter(plans.values()))
        auto = len(plans) == 1 and not info['stride_changes']
        if auto:
            _apply(streams, plan)
        parsed.buffer_layouts.append({'component': cid, 'state': 'handled' if auto else 'candidate',
                                      'candidates': [item[0] for item in plans.values()]})


def select_layout(parsed: ParsedMod, cid: int, candidate: str, *, apply: bool = False) -> bool:
    """A profile can select only a locally recomputed candidate, never supply offsets."""
    if not any(row['component'] == cid and row['state'] == 'candidate' and
               any(option['id'] == candidate for option in row['candidates'])
               for row in parsed.buffer_layouts):
        return False
    try:
        result = _infer(parsed, cid)
    except (OSError, ValueError, RuntimeError, KeyError):
        return False
    if not result or not isinstance(candidate, str):
        return False
    streams, plans = result
    if candidate not in plans:
        return False
    if apply:
        _apply(streams, plans[candidate][1])
        for row in parsed.buffer_layouts:
            if row['component'] == cid:
                row.update(state='handled', selected=candidate)
    return True


def related_layout(path: Path, base: BufferLayout | None) -> BufferLayout | None:
    """A linear shape shares the base vertex count, but may use different metadata."""
    if not base or base.stride != 16:
        return None
    stream = Stream.open(path.parent.resolve(), ResourceDef(path.name, path.name, 16))
    options = list(_windows(stream, base.length // 16, 16, []))
    if len(options) != 1:
        raise ValueError(f'{path}: cannot establish shape layout against base vertices')
    return options[0]
