"""Resource section collection and structured binary readers."""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import re

import numpy as np

from studio.pipeline.efmi.component_scan import build_section_map
from studio.pipeline.efmi.component_scan import resolve_section_name
from studio.pipeline.efmi.expressions import eval_condition_default
from studio.pipeline.efmi.model import BufferLayout, IniSection
from studio.pipeline.efmi.model import ResourceDef

_PRESENT_ACTIVE_VARS_RE = re.compile(
    r'^\$(?:\\[\w]+\\)*(?:'
    r'object_detected|mod_enabled|slot_active|active\d*|'
    r'wardrobe_character_detected|component_\d+_detected'
    r')$',
    re.IGNORECASE,
)


def collect_resources(sections: list[IniSection]) -> dict[str, ResourceDef]:
    """Collect ``[Resource*]`` definitions and namespace-qualified aliases."""
    resources: dict[str, ResourceDef] = {}
    for section in sections:
        if not section.name.startswith('Resource'):
            continue
        stride_raw = section.kv.get('stride', '')
        resource = ResourceDef(
            name=section.name,
            filename=section.kv.get('filename'),
            stride=int(stride_raw) if stride_raw.isdigit() else None,
            format=section.kv.get('format'),
            type=section.kv.get('type'),
        )
        resources[section.name] = resource
        if section.namespace and not section.name.startswith('Resource\\'):
            qualified = (
                'Resource\\'
                + section.namespace
                + '\\'
                + section.name[len('Resource'):]
            )
            resources[qualified] = resource
    return resources


def resource_path(root: Path, resource: ResourceDef) -> Path:
    """Resolve a ``ResourceDef``'s normalized relative filename against ``root``."""
    if not resource.normalized_filename:
        raise ValueError(f'{resource.name} has no filename')
    return root / resource.normalized_filename


def edge_digest(head: bytes, tail: bytes) -> str:
    return sha256(len(head).to_bytes(8, 'little') + head + tail).hexdigest()


def buffer_payload(path: Path, layout: BufferLayout | None = None) -> np.ndarray:
    """Only a cross-validated layout may narrow the file's byte range."""
    data = np.fromfile(path, dtype=np.uint8)
    if layout is None:
        return data
    start = layout.offset
    end = start + layout.length
    if end > len(data) or edge_digest(data[:start].tobytes(), data[end:].tobytes()) != layout.edges:
        raise ValueError(f'{path}: buffer changed after layout inference')
    return data[start:end]


def read_structured(path: Path, stride: int, layout: BufferLayout | None = None) -> np.ndarray:
    """Read a binary buffer file as a ``(N, stride)`` uint8 array."""
    data = buffer_payload(path, layout)
    if len(data) % stride:
        raise ValueError(
            f'{path}: {len(data)} bytes is not divisible by stride {stride}'
        )
    return data.reshape((-1, stride))


def _resolve_resource_entry(
    resources: dict[str, ResourceDef],
    resolved: dict[str, ResourceDef],
    name: str,
) -> ResourceDef | None:
    if name in resolved:
        return resolved[name]
    if name in resources:
        return resources[name]
    low = name.casefold()
    for key, val in resolved.items():
        if key.casefold() == low:
            return val
    for key, val in resources.items():
        if key.casefold() == low:
            return val
    if '\\' in name:
        tail = name.rsplit('\\', 1)[-1]
        for cand in (f'Resource{tail}', tail):
            if cand in resources:
                return resources[cand]
    return None


def resolve_present_resource_aliases(
    sections: list[IniSection],
    resources: dict[str, ResourceDef],
    defaults: dict[str, int | float],
) -> None:
    """Replay file-backed aliases in ``[Present]`` command lists at declared defaults."""
    lookup = build_section_map(sections)
    resolved: dict[str, ResourceDef] = {}
    eval_env: dict[str, int | float] = dict(defaults)
    known_cf: dict[str, int | float] = {
        k.casefold(): v for k, v in defaults.items()
    }
    for key in list(eval_env):
        if _PRESENT_ACTIVE_VARS_RE.match(key):
            eval_env[key] = 1
            known_cf[key.casefold()] = 1

    def _var_known(var: str) -> bool:
        if var in eval_env or var.casefold() in known_cf:
            return True
        if _PRESENT_ACTIVE_VARS_RE.match(var):
            eval_env[var] = 1
            known_cf[var.casefold()] = 1
            return True
        if '\\' in var:
            leaf = '$' + var.rsplit('\\', 1)[-1]
            if leaf.casefold() in known_cf:
                return True
        return False

    def walk(section: IniSection, parents: set[int]) -> None:
        if id(section) in parents:
            return
        parents = parents | {id(section)}
        active = True
        stack: list[tuple[bool, bool | None]] = []
        for raw in section.lines:
            line = raw.partition(';')[0].strip()
            if not line:
                continue
            branch = re.fullmatch(r'(if|elif|else if)\s+(.+)', line, re.I)
            if branch:
                expr = branch[2].strip()
                vars_in_expr = re.findall(r'\$[\\\w]+', expr)
                bare_ident = re.search(
                    r'(?<![$\\\w])[A-Za-z_]\w*', expr
                )
                known = (
                    bool(re.fullmatch(r'[\\\w$\s!=<>&|().+*/%-]+', expr))
                    and all(_var_known(v) for v in vars_in_expr)
                    and not bare_ident
                )
                result = (
                    eval_condition_default(expr, eval_env) if known else None
                )
                if branch[1].lower() == 'if':
                    stack.append((active, result))
                    active = bool(active and result)
                elif stack:
                    outer, taken = stack[-1]
                    active = bool(outer and taken is False and result)
                    merged_taken = (
                        True
                        if (taken is True or result is True)
                        else (
                            None
                            if (taken is None or result is None)
                            else False
                        )
                    )
                    stack[-1] = (outer, merged_taken)
                continue
            if line.lower() == 'else' and stack:
                outer, taken = stack[-1]
                active = bool(outer and taken is False)
            elif line.lower() == 'endif' and stack:
                active, _ = stack.pop()
            elif active:
                assign = re.fullmatch(
                    r'(Resource[\\.\w-]+)\s*=\s*(?:ref|res|reference)\s+(Resource[\\.\w-]+)',
                    line,
                    re.I,
                )
                if assign:
                    dest_name = assign[1]
                    dest = resources.get(dest_name)
                    if dest is None and '\\' in dest_name:
                        tail = dest_name.rsplit('\\', 1)[-1]
                        dest_name = (
                            f'Resource{tail}'
                            if f'Resource{tail}' in resources
                            else dest_name
                        )
                        dest = resources.get(dest_name)
                    src = _resolve_resource_entry(
                        resources, resolved, assign[2]
                    )
                    if dest and not dest.filename and src and src.filename:
                        resolved[dest_name] = src
                    continue
                call = re.fullmatch(r'run\s*=\s*(CommandList[^\s]+)', line, re.I)
                if call:
                    target = resolve_section_name(lookup, call[1])
                    if target is not None:
                        walk(target, parents)

    for section in sections:
        if section.name.casefold() == 'present':
            walk(section, set())
    for name, source in resolved.items():
        resource = resources[name]
        resource.filename = source.filename
        resource.stride = resource.stride or source.stride
        resource.format = resource.format or source.format
