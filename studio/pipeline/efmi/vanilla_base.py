"""Restore the body skin a transplant mod leaves un-drawn.

EFMI keeps the official renderer for every draw the mod never issues, so a mod
that only draws its own leotard/stockings still shows official bare skin
underneath.  EFF replaces the whole target renderer instead: any region the mod
never draws becomes a hole (for Gilberta the band between the stockings and the
official thigh).

The official body mesh itself cannot be shipped as-is: the runtime only loads
authored ``.effres`` resources and rejects a raw native ``.mesh`` with
``author resource signature differs``, which fails the whole prefab group.  So the
base Part reuses the mod's *own* skin geometry instead: the largest authored Part
that spans the official body mesh's lower edge, added as a complement-gated copy
(``visible=!(<source visible>)``) so it can never draw together with its source.
"""
from __future__ import annotations

import hashlib
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path

_SECTION_RE = re.compile(r'^\[([^\]]+)\]$')
_DEFAULT_ASSET_MARKERS = ('_body_01_lod0',)
_EFFMESH_MAGIC = b'EFFMESH\x00'
_ENVELOPE = struct.Struct('<16sIIQQ32s')
_ENVELOPE_MAGIC = b'EFF_AUTHOR_FILE3'
_ENVELOPE_VERSION = 3
_KIND_MESH = 1
_MESH_MARKER = 'EFF_AUTHOR_RESOURCE_METADATA/3'

__all__ = ['add_body_base_part']


@dataclass
class _Section:
    name: str
    lines: list[str] = field(default_factory=list)


def _read_ini(path: Path) -> tuple[list[str], list[_Section], bool]:
    raw = path.read_bytes().decode('utf-8-sig', errors='replace')
    crlf = '\r\n' in raw
    header: list[str] = []
    sections: list[_Section] = []
    current: _Section | None = None
    for line in raw.split('\n'):
        text = line.rstrip('\r')
        match = _SECTION_RE.fullmatch(text.strip())
        if match:
            current = _Section(match.group(1))
            sections.append(current)
        elif current is None:
            header.append(text)
        else:
            current.lines.append(text)
    return header, sections, crlf


def _write_ini(path: Path, header: list[str], sections: list[_Section], crlf: bool) -> None:
    parts: list[str] = list(header)
    for section in sections:
        parts.append(f'[{section.name}]')
        parts.extend(section.lines)
    while parts and parts[-1] == '':
        parts.pop()
    # Always LF bytes: the in-game panel renders labels verbatim, so CRLF leaves a
    # stray CR (a missing glyph) at the end of every switch label.
    path.write_bytes(('\n'.join(parts) + '\n').encode('utf-8'))


def _kv(section: _Section, key: str) -> str:
    prefix = f'{key}='
    for line in section.lines:
        if line.strip().startswith(prefix):
            return line.strip()[len(prefix):].strip()
    return ''


def _set_kv(section: _Section, key: str, value: str) -> None:
    prefix = f'{key}='
    for index, line in enumerate(section.lines):
        if line.strip().startswith(prefix):
            section.lines[index] = f'{key}={value}'
            return
    section.lines.append(f'{key}={value}')



_TERM_RE = re.compile(r'\$(\w+)\s*==\s*(-?\d+)')


def _switch_domains(sections) -> dict[str, list[int]]:
    """Read ``$switch_N=a,b,c`` value lists out of the ``[KeySwitch*]`` sections."""
    domains: dict[str, list[int]] = {}
    for section in sections:
        if not section.name.startswith('KeySwitch'):
            continue
        for line in section.lines:
            match = re.fullmatch(r'(\$\w+)\s*=\s*(-?\d+(?:\s*,\s*-?\d+)*)', line.strip())
            if not match:
                continue
            values = [int(item) for item in match.group(2).split(',') if item.strip()]
            if values:
                domains[match.group(1)] = values
    return domains


def _complement_visible(expr: str, domains: dict[str, list[int]]) -> str | None:
    """Return the domain-based complement of a single-variable equality list.

    The runtime packages never exercise ``!`` in ``visible=`` (every exported
    condition is positive), so the complement is materialised as the remaining
    switch values instead of a negated expression.
    """
    text = expr.strip()
    terms = _TERM_RE.findall(text)
    if not terms:
        return None
    variables = {name for name, _value in terms}
    if len(variables) != 1:
        return None
    residue = _TERM_RE.sub('', text)
    if re.search(r'[&!]', residue):
        return None
    if re.sub(r'[\s()|]', '', residue):
        return None
    variable = f'${terms[0][0]}'
    chosen = {int(value) for _name, value in terms}
    domain = domains.get(variable)
    if not domain:
        return None
    remaining = [value for value in domain if value not in chosen]
    if not remaining:
        return None
    return '(' + ' || '.join(f'{variable} == {value}' for value in remaining) + ')'


_SWITCH_VAR_RE = re.compile(r'\$switch_\w+')


def _eval_visible(expr: str, assignments: dict[str, int]) -> bool | None:
    """Evaluate a converter-generated ``visible`` expression under switch values."""
    text = expr.strip()
    if not text or text == '1':
        return True
    if text in ('0', 'false', '(false)'):
        return False

    def repl(match: re.Match) -> str:
        return str(assignments.get(match.group(0), -999999))

    body = _SWITCH_VAR_RE.sub(repl, text)
    body = body.replace('&&', ' and ').replace('||', ' or ')
    body = re.sub(r'!(?!=)', ' not ', body)
    if re.search(r'\$\w+', body):
        return None
    try:
        return bool(eval(body, {'__builtins__': {}}, {}))  # noqa: S307 - controlled grammar
    except Exception:  # noqa: BLE001 - any parse failure means "unknown"
        return None


def _visible_fully_covered(
    base_visible: str,
    sibling_visibles: list[str],
    domains: dict[str, list[int]],
) -> bool:
    """Return True when *every* assignment satisfying ``base_visible`` also
    shows at least one sibling Part.

    The body base exists for states where the mod draws nothing over the
    lower body.  When some complement states are already covered but others
    are not, the base is still needed for the uncovered ones — the converter
    accepts the author's layering for the covered states.  Only when every
    complement state has its own coverage would the base always z-fight, so
    it must be skipped.  Unknown domains or unparseable expressions are
    treated as covered: the base is a fallback, and whenever overlap cannot
    be ruled out the safe choice is to skip it rather than risk z-fighting
    the author's own coverage.
    """
    variables = sorted(set(_SWITCH_VAR_RE.findall(
        ' '.join([base_visible, *sibling_visibles])
    )))
    if len(variables) > 3:
        return True
    domain_lists: list[list[int]] = []
    for var in variables:
        domain = domains.get(var)
        if not domain:
            return True
        domain_lists.append(domain)
    import itertools

    saw_base_state = False
    for combo in itertools.product(*domain_lists):
        assignments = dict(zip(variables, combo, strict=True))
        verdict_base = _eval_visible(base_visible, assignments)
        if verdict_base is None:
            return True
        if not verdict_base:
            continue
        saw_base_state = True
        covered = False
        for sibling in sibling_visibles:
            verdict = _eval_visible(sibling, assignments)
            if verdict is None:
                return True
            if verdict:
                covered = True
                break
        if not covered:
            return False
    return saw_base_state


class _MetaReader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0

    def integer(self) -> int:
        value = struct.unpack_from('<Q', self.data, self.pos)[0]
        self.pos += 8
        return value

    def string(self) -> str:
        size = self.integer()
        value = self.data[self.pos:self.pos + size].decode('utf-8')
        self.pos += size
        return value

    def strings(self) -> list[str]:
        return [self.string() for _ in range(self.integer())]


def _pack_integer(value: int) -> bytes:
    return struct.pack('<Q', int(value))


def _pack_string(value: str) -> bytes:
    raw = str(value).encode('utf-8')
    return _pack_integer(len(raw)) + raw


def _clone_mesh_for_part(package: Path, mesh_rel: str, part: str) -> str | None:
    """Give a shared mesh its own ``.effres`` whose embedded Part matches ``part``.

    EFF binds a Mesh resource to exactly one Part: the envelope's metadata carries
    the Part id, and the runtime rejects a Part that references another Part's
    resource with ``author resource signature differs`` (which fails the whole
    prefab group).  Reusing a variant mesh therefore needs a per-Part copy whose
    payload stays byte-identical while the Part/file metadata is rewritten.
    """
    source = package / mesh_rel
    try:
        data = source.read_bytes()
    except OSError:
        return None
    if len(data) < _ENVELOPE.size:
        return None
    magic, version, kind, meta_len, payload_len, _digest = _ENVELOPE.unpack_from(data, 0)
    if magic != _ENVELOPE_MAGIC or version != _ENVELOPE_VERSION or kind != _KIND_MESH:
        return None
    if _ENVELOPE.size + meta_len + payload_len != len(data):
        return None
    meta = data[_ENVELOPE.size:_ENVELOPE.size + meta_len]
    payload = data[_ENVELOPE.size + meta_len:]
    reader = _MetaReader(meta)
    marker = reader.string()
    if marker != _MESH_MARKER or reader.integer() != 1:
        return None
    old_part = reader.string()
    reader.string()
    if old_part == part:
        return mesh_rel
    fields = {
        'part': part,
        'file': '',
        'logical': reader.string(),
        'marker': reader.string(),
        'native_hash': reader.string(),
        'material': reader.string(),
        'vertex_count': reader.integer(),
        'index_count': reader.integer(),
        'bone_paths': reader.strings(),
        'shape_names': reader.strings(),
    }
    binding_count = reader.integer()
    bindings = meta[reader.pos:reader.pos + binding_count * 8]
    reader.pos += binding_count * 8
    bounds_count = reader.integer()
    bounds = meta[reader.pos:reader.pos + bounds_count * 48]
    reader.pos += bounds_count * 48
    selected = reader.strings()
    native_bytes = reader.integer()
    author_bytes = reader.integer()
    author_hash = reader.string()
    if native_bytes + author_bytes != payload_len:
        return None

    slug = re.sub(r'[^A-Za-z0-9_.-]+', '_', part)
    clone_rel = f'meshes/{slug}.effres'
    fields['file'] = clone_rel

    out = bytearray()
    out.extend(_pack_string(marker))
    out.extend(_pack_integer(1))
    for key in ('part', 'file', 'logical', 'marker', 'native_hash', 'material'):
        out.extend(_pack_string(fields[key]))
    out.extend(_pack_integer(fields['vertex_count']))
    out.extend(_pack_integer(fields['index_count']))
    for key in ('bone_paths', 'shape_names'):
        out.extend(_pack_integer(len(fields[key])))
        for item in fields[key]:
            out.extend(_pack_string(item))
    out.extend(_pack_integer(binding_count))
    out.extend(bindings)
    out.extend(_pack_integer(bounds_count))
    out.extend(bounds)
    out.extend(_pack_integer(len(selected)))
    for item in selected:
        out.extend(_pack_string(item))
    out.extend(_pack_integer(native_bytes))
    out.extend(_pack_integer(author_bytes))
    out.extend(_pack_string(author_hash))
    new_meta = bytes(out)
    header = _ENVELOPE.pack(
        _ENVELOPE_MAGIC, _ENVELOPE_VERSION, _KIND_MESH,
        len(new_meta), len(payload), hashlib.sha256(new_meta).digest(),
    )
    target = package / clone_rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(header + new_meta + payload)
    return clone_rel

def _read_varint(buf: bytes, position: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while True:
        byte = buf[position]
        position += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, position
        shift += 7


def _native_mesh_bounds(path: Path) -> tuple[float, float] | None:
    """Return the ``z`` range of a raw ``EFFMESH`` file (official source package)."""
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if not raw.startswith(_EFFMESH_MAGIC):
        return None
    position = len(_EFFMESH_MAGIC) + 4
    for _ in range(3):
        size, position = _read_varint(raw, position)
        position += size
    position += 4  # vertex count
    count = struct.unpack_from('<i', raw, position)[0]
    position += 4
    if count <= 0 or position + count * 4 > len(raw):
        return None
    values = struct.unpack_from(f'<{count}f', raw, position)
    heights = values[2::3]
    if not heights:
        return None
    return min(heights), max(heights)


def _authored_mesh_info(path: Path, mesh_reader) -> tuple[float, float, int] | None:
    """Return ``(z_min, z_max, triangles)`` for an authored ``.effres`` mesh."""
    if mesh_reader is None:
        try:
            from EFF_Blender import eiem_format as _module

            mesh_reader = _module.read_format3_mesh_resource
        except Exception:  # noqa: BLE001 - Blender add-on unavailable (host tests)
            return None
    try:
        payload = mesh_reader(path)
    except Exception:  # noqa: BLE001 - any unreadable resource is simply skipped
        return None
    heights = (payload.get('vertices') or [])[2::3]
    if not heights:
        return None
    return min(heights), max(heights), len(payload.get('indices') or []) // 3


def add_body_base_part(
    package: Path,
    official_package: Path,
    asset_markers: tuple[str, ...] = _DEFAULT_ASSET_MARKERS,
    mesh_reader=None,
    part_name: str = 'PartBodyBase_0',
) -> list[dict]:
    """Add the mod's own skin Part where the official body mesh falls short."""
    package = Path(package)
    official_package = Path(official_package)
    mod_ini = package / 'mod.ini'
    if not mod_ini.is_file():
        mod_ini = package / 'mod.ini.off'
    if not mod_ini.is_file() or not asset_markers:
        return []

    header, sections, crlf = _read_ini(mod_ini)
    by_name = {section.name: section for section in sections}
    used_names = set(by_name)
    domains = _switch_domains(sections)
    reports: list[dict] = []

    for replace in [section for section in sections if section.name.startswith('Replace')]:
        asset = _kv(replace, 'target.asset')
        if not asset or not any(marker in asset for marker in asset_markers):
            continue
        bounds = _native_mesh_bounds(official_package / 'meshes' / f'{asset}.mesh')
        if bounds is None:
            continue
        base_bottom = bounds[0]
        best: tuple[tuple, str, str, str, tuple[float, float, int]] | None = None
        for name in (_kv(replace, 'parts') or '').split(','):
            name = name.strip()
            if not name or not name.startswith('Part'):
                continue
            part = by_name.get(name)
            if part is None or not _kv(part, 'material'):
                continue
            visible = _kv(part, 'visible')
            if not visible or visible.strip() == '1':
                continue
            mesh = by_name.get(_kv(part, 'mesh'))
            if mesh is None:
                continue
            info = _authored_mesh_info(package / _kv(mesh, 'path'), mesh_reader)
            if info is None:
                continue
            if info[0] >= base_bottom - 0.01 or info[1] <= base_bottom + 0.02:
                continue
            score = (info[2], base_bottom - info[0], info[1] - info[0])
            if best is None or score > best[0]:
                best = (score, name, _kv(part, 'mesh'), _kv(part, 'material'), info)
        if best is None:
            continue
        _score, source_part, mesh_name, material, source_info = best
        source_visible = _kv(by_name[source_part], 'visible')
        visible = _complement_visible(source_visible, domains)
        if visible is None:
            # A broad ``!(a && b)`` fallback also draws while *other* variants
            # of the same region are active.  For multi-variant mods that
            # duplicates the lower body (Liino), so skip the base rather than
            # inventing an unsafe complement.
            continue
        # Semantic safety: the domain complement is only correct when the
        # complement states leave the lower body *undrawn*.  Mods like Liino
        # Moonlit gate every lower-body variant on the same switch, so the
        # complement states already draw their own coverage (stockings, leg
        # shells, boots) — the base would z-fight them.  Skip the base when
        # every complement state already shows sibling geometry over the
        # same region.
        sibling_visibles: list[str] = []
        for name in (_kv(replace, 'parts') or '').split(','):
            name = name.strip()
            if not name or name == source_part or not name.startswith('Part'):
                continue
            part = by_name.get(name)
            if part is None or not _kv(part, 'material'):
                continue
            sibling_mesh = by_name.get(_kv(part, 'mesh'))
            if sibling_mesh is None:
                continue
            sibling_info = _authored_mesh_info(package / _kv(sibling_mesh, 'path'), mesh_reader)
            if sibling_info is None:
                continue
            z_overlap = (
                sibling_info[0] < source_info[1] - 0.01
                and sibling_info[1] > source_info[0] + 0.01
            )
            if not z_overlap:
                continue
            sibling_visibles.append(_kv(part, 'visible') or '1')
        if sibling_visibles and _visible_fully_covered(visible, sibling_visibles, domains):
            continue
        section_name = part_name
        serial = 1
        while section_name in used_names:
            section_name = f'PartBodyBase_{serial}'
            serial += 1
        mesh_section = by_name.get(mesh_name)
        if mesh_section is None:
            continue
        clone_rel = _clone_mesh_for_part(package, _kv(mesh_section, 'path'), section_name)
        if clone_rel is None or clone_rel == _kv(mesh_section, 'path'):
            continue
        clone_mesh_name = f'Mesh{section_name}'
        sections.append(_Section(clone_mesh_name, [f'path={clone_rel}']))
        mesh_name = clone_mesh_name
        sections.append(_Section(section_name, [
            f'mesh={mesh_name}',
            f'visible={visible}',
            'material_slot=0',
            f'material={material}',
        ]))
        used_names.add(section_name)
        parts = [
            item.strip()
            for item in (_kv(replace, 'parts') or '').split(',')
            if item.strip()
        ]
        # Draw the skin base first so authored garments win any depth tie.
        parts.insert(0, section_name)
        _set_kv(replace, 'parts', ','.join(parts))
        reports.append({
            'target': asset,
            'part': section_name,
            'source_part': source_part,
            'material': material,
            'official_body_bottom': round(base_bottom, 4),
        })

    if reports:
        _write_ini(mod_ini, header, sections, crlf)
    return reports
