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

from studio.core.effmesh_io import unwrap_effmesh_bytes
from studio.core.effres import EffresError, read_mesh_resource_meta

_SECTION_RE = re.compile(r'^\[([^\]]+)\]$')
# EFF ParseIni (eiem_resource_directory.h): indentation after these
# settings marks script lines, including comparisons and repeated assignments.
_CONTINUATION_KEYS = {
    'Rule': {'when', 'where', 'do', 'match', 'match.target', 'exclude.target', 'prefer'},
    'RigProfile': {'when'},
    'StageRule': {'when'},
    'Contact': {'when'},
    'ActorPool': {'prefer', 'exclude'},
    'Interact': {'enabled', 'match.character'},
    'Action': {'code'},
}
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
    continuation_keys = set()
    continuing = False
    for line in raw.split('\n'):
        text = line.rstrip('\r')
        match = _SECTION_RE.fullmatch(text.strip())
        if match:
            current = _Section(match.group(1))
            sections.append(current)
            continuation_keys = next(
                (keys for prefix, keys in _CONTINUATION_KEYS.items() if current.name.startswith(prefix)),
                set(),
            )
            continuing = False
        elif current is None:
            header.append(text)
        elif continuing and text.startswith((' ', '\t')):
            current.lines.append(text)
        else:
            # Resource passes also compare whole key prefixes. Canonicalize only
            # the delimiter, not expressions, comments or embedded '=' signs.
            if '=' in text and not text.lstrip().startswith((';', '#')):
                key, _, value = text.partition('=')
                key = key.strip()
                continuing = key in continuation_keys
                text = key + '=' + value.lstrip()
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


def _complement_visible(
    expr: str,
    domains: dict[str, list[int]],
    exclude: frozenset[int] = frozenset(),
) -> str | None:
    """Return the domain-based complement of a single-variable equality list.

    ``exclude`` are values to leave out as well: the states a same-mesh
    variant of the source Part draws in.  An empty ``exclude`` keeps the
    plain complement.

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
    remaining = [
        value for value in domain
        if value not in chosen and value not in exclude
    ]
    if not remaining:
        return None
    return '(' + ' || '.join(f'{variable} == {value}' for value in remaining) + ')'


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
        raw = unwrap_effmesh_bytes(path.read_bytes())
    except (OSError, ValueError):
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


def _authored_mesh_info_from_effres(path: Path) -> tuple[float, float, int] | None:
    """Pure-Python ``(z_min, z_max, triangles)`` reader for v6/v7 ``.effres`` snapshots."""
    try:
        meta = read_mesh_resource_meta(path)
        with path.open('rb') as stream:
            stream.seek(meta.author_offset)
            author_data = stream.read(meta.author_bytes)
        if len(author_data) != meta.author_bytes:
            return None
        raw = unwrap_effmesh_bytes(author_data)
    except (EffresError, OSError, ValueError):
        return None
    try:
        position = len(_EFFMESH_MAGIC) + 4
        for _ in range(3):
            size, position = _read_varint(raw, position)
            position += size
        position += 4  # vertex count
        v_floats = struct.unpack_from('<i', raw, position)[0]
        position += 4
        if v_floats <= 0 or position + v_floats * 4 > len(raw):
            return None
        values = struct.unpack_from(f'<{v_floats}f', raw, position)
        heights = values[2::3]
        if not heights:
            return None
        position += v_floats * 4
        # Skip remaining 11 float arrays (normals, tangents, colors, uv0..uv7)
        for _ in range(11):
            cnt = struct.unpack_from('<i', raw, position)[0]
            position += 4 + max(0, cnt) * 4
        icnt = struct.unpack_from('<i', raw, position)[0]
    except (IndexError, struct.error):
        return None
    return min(heights), max(heights), max(0, icnt) // 3


def _authored_mesh_info(path: Path, mesh_reader) -> tuple[float, float, int] | None:
    """Return ``(z_min, z_max, triangles)`` for an authored ``.effres`` mesh."""
    if mesh_reader is None:
        try:
            from EFF_Blender import eiem_format as _module

            mesh_reader = _module.read_format3_mesh_resource
        except Exception:  # noqa: BLE001 - Blender add-on unavailable (host tests)
            return _authored_mesh_info_from_effres(path)
    try:
        payload = mesh_reader(path)
    except Exception:  # noqa: BLE001 - any unreadable resource is simply skipped
        return _authored_mesh_info_from_effres(path)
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
    coverage=None,
) -> list[dict]:
    """Add the mod's own skin Part where the official body mesh falls short.

    ``coverage`` decides, per official asset, whether the author already draws
    over the body's lower edge in *every* switch state (see
    ``studio.pipeline.adapters.body_base``); such an asset gets no base Part.
    ``None`` keeps the geometric rule only.  The returned rows carry a ``skipped``
    reason for every asset that was considered and left alone.
    """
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
        if coverage is not None:
            verdict = coverage(asset, base_bottom)
            if verdict is not None:
                reports.append({
                    'target': asset,
                    'part': None,
                    'skipped': verdict,
                    'official_body_bottom': round(base_bottom, 4),
                })
                continue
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
        # A colour variant of the same mesh draws the same geometry in its
        # own state: the base must not draw there too.
        source_mesh_path = _kv(by_name[mesh_name], 'path')
        source_variables = {f'${name}' for name, _value in _TERM_RE.findall(source_visible)}
        exclude: set[int] = set()
        unexcluded: list[str] = []
        for name in (_kv(replace, 'parts') or '').split(','):
            part = by_name.get(name.strip())
            if part is None or name.strip() == source_part:
                continue
            variant_mesh = by_name.get(_kv(part, 'mesh'))
            if variant_mesh is None or _kv(variant_mesh, 'path') != source_mesh_path:
                continue
            variant_visible = _kv(part, 'visible')
            terms = _TERM_RE.findall(variant_visible)
            residue = _TERM_RE.sub('', variant_visible)
            plain_list = (
                not re.search(r'[&!]', residue)
                and not re.sub(r'[\s()|]', '', residue)
            )
            if terms and plain_list and {f'${n}' for n, _value in terms} == source_variables:
                exclude.update(int(value) for _name, value in terms)
            else:
                # Not an equality list of the source's variable: it cannot
                # narrow the complement, so the base stays whole.
                unexcluded.append(part.name)
        visible = _complement_visible(source_visible, domains, frozenset(exclude))
        if visible is None and exclude:
            reports.append({
                'target': asset,
                'part': None,
                'skipped': 'same-mesh variant draws it in every remaining state',
                'official_body_bottom': round(base_bottom, 4),
            })
            continue
        if visible is None:
            # A broad ``!(a && b)`` fallback also draws while *other* variants
            # of the same region are active.  For multi-variant mods that
            # duplicates the lower body (Liino), so skip the base rather than
            # inventing an unsafe complement.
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
            'excluded_values': sorted(exclude),
            'unexcluded_variants': unexcluded,
        })

    if any(row.get('part') for row in reports):
        _write_ini(mod_ini, header, sections, crlf)
    return reports
