"""Share identical author mesh/material resources between Format-3 Parts.

A mod with many texture/colour variants exports the same draw geometry once per
variant: Rossi_Bunny ships 2567 mesh resources that decode to 94 distinct author
snapshots (1.59 GB of duplicated payload).  The runtime streams every resource
when the character loads, which makes the first spawn slow and can leave
materials on their native fallback until a reload.

Format 3 lets several Parts reference one ``[Mesh*]`` section, so this pass
groups mesh sections by their author payload (and skeleton), rewrites every
Part to the first section of the group and deletes the redundant files.
"""
from __future__ import annotations

import hashlib
import re
import struct
from pathlib import Path

from studio.core.effmesh_io import unwrap_effmesh_bytes
from studio.core.effres import EffresError, read_mesh_resource_meta
from studio.pipeline.efmi.vanilla_base import _kv, _read_ini, _Section, _set_kv, _write_ini

__all__ = [
    'dedupe_material_resources', 'dedupe_mesh_resources', 'dedupe_part_sections',
    'dedupe_resource_package',
]

_HEADER = struct.Struct('<16sIIQQ32s')
_ENVELOPE_MAGIC = b'EFF_AUTHOR_FILE3'
_EFFMESH_MAGIC = b'EFFMESH\x00'
_MATERIAL_KIND = 2
#: A section id as ``mod.ini`` values name it.
_SECTION_ID_RE = re.compile(r'[A-Za-z0-9_.-]+')


def _package_ini(root: Path) -> Path | None:
    for name in ('mod.ini', 'mod.ini.off'):
        candidate = root / name
        if candidate.is_file():
            return candidate
    return None


def _author_digest(path: Path) -> bytes | None:
    """Hash the unwrapped EFFMESH author snapshot of one mesh envelope.

    Only the author snapshot is hashed: the native (Unity) buffer can contain a
    few bytes of per-resource padding that differ between two exports of the
    same geometry, while the editable snapshot is byte-identical.  Unwrapping
    v7 zlib-compressed snapshots ensures v6 and v7 encodings of identical
    geometry produce the same digest.
    """
    snapshot: bytes | None = None
    try:
        meta = read_mesh_resource_meta(path)
    except (EffresError, OSError):
        meta = None
    if meta is not None and meta.author_bytes > 0:
        try:
            with path.open('rb') as stream:
                stream.seek(meta.author_offset)
                candidate = stream.read(meta.author_bytes)
        except OSError:
            return None
        if len(candidate) == meta.author_bytes:
            snapshot = candidate
    if snapshot is None:
        try:
            raw = path.read_bytes()
        except OSError:
            return None
        if len(raw) <= _HEADER.size:
            return None
        magic, _version, kind, metadata_bytes, payload_bytes, _digest = (
            _HEADER.unpack(raw[: _HEADER.size])
        )
        if magic != _ENVELOPE_MAGIC or kind != 1:
            return None
        start = _HEADER.size + metadata_bytes
        end = start + payload_bytes
        if start < 0 or end > len(raw):
            return None
        payload = raw[start:end]
        index = payload.find(_EFFMESH_MAGIC)
        if index < 0:
            return None
        snapshot = payload[index:]
    try:
        unwrapped = unwrap_effmesh_bytes(snapshot)
    except ValueError:
        return None
    return hashlib.sha256(unwrapped).digest()


def dedupe_mesh_resources(package: Path | str) -> list[dict[str, object]]:
    """Rewrite Parts onto shared Mesh sections and delete duplicate resources."""
    root = Path(package)
    ini_path = _package_ini(root)
    if ini_path is None:
        return []
    header, sections, crlf = _read_ini(ini_path)
    groups: dict[tuple[bytes, str], list[tuple[_Section, str]]] = {}
    for section in sections:
        if not section.name.startswith('Mesh'):
            continue
        relative = _kv(section, 'path')
        if not relative:
            continue
        digest = _author_digest(root / relative)
        if digest is None:
            continue
        key = (digest, _kv(section, 'skeleton'))
        groups.setdefault(key, []).append((section, relative))
    rewritten = 0
    removed_sections: set[str] = set()
    removed_files: set[str] = set()
    saved = 0
    for rows in groups.values():
        if len(rows) < 2:
            continue
        # The keeper is the least id, not the first in the file: the file
        # order follows the order the exporter met the Parts in.
        keeper, keeper_relative = min(rows, key=lambda row: row[0].name)
        for section, relative in rows:
            if section.name == keeper.name:
                continue
            for part in sections:
                if part.name.startswith('Part') and _kv(part, 'mesh') == section.name:
                    _set_kv(part, 'mesh', keeper.name)
                    rewritten += 1
            removed_sections.add(section.name)
            if relative != keeper_relative:
                removed_files.add(relative)
                try:
                    saved += (root / relative).stat().st_size
                except OSError:
                    pass
    if not removed_sections:
        return []
    remaining = [section for section in sections if section.name not in removed_sections]
    _write_ini(ini_path, header, remaining, crlf)
    for relative in removed_files:
        try:
            (root / relative).unlink(missing_ok=True)
        except OSError:
            pass
    return [{
        'unique_meshes': len(groups),
        'removed_meshes': len(removed_sections),
        'rewritten_parts': rewritten,
        'removed_bytes': saved,
    }]


def _material_signature(
    path: Path, section: _Section
) -> tuple[bytes, tuple[tuple[str, str], ...]] | None:
    """Hash a material payload plus its ini-side texture/property overrides."""
    raw = path.read_bytes()
    if len(raw) <= _HEADER.size:
        return None
    magic, _version, kind, metadata_bytes, payload_bytes, _digest = (
        _HEADER.unpack(raw[: _HEADER.size])
    )
    if magic != _ENVELOPE_MAGIC or kind != _MATERIAL_KIND:
        return None
    start = _HEADER.size + metadata_bytes
    end = start + payload_bytes
    if start < 0 or end > len(raw):
        return None
    payload = hashlib.sha256(raw[start:end]).digest()
    lines = tuple(
        sorted(
            (key, value)
            for key, value in (
                line.partition('=')[::2] for line in section.lines
            )
            if key != 'path'
        )
    )
    return payload, lines


def dedupe_material_resources(package: Path | str) -> list[dict[str, object]]:
    """Collapse Material sections that differ only by their resource id/path."""
    root = Path(package)
    ini_path = _package_ini(root)
    if ini_path is None:
        return []
    header, sections, crlf = _read_ini(ini_path)
    groups: dict[tuple[bytes, tuple[tuple[str, str], ...]], list[tuple[_Section, str]]] = {}
    for section in sections:
        if not section.name.startswith('Material'):
            continue
        relative = _kv(section, 'path')
        if not relative:
            continue
        try:
            signature = _material_signature(root / relative, section)
        except OSError:
            continue
        if signature is not None:
            groups.setdefault(signature, []).append((section, relative))
    rewritten = 0
    removed_sections: set[str] = set()
    removed_files: set[str] = set()
    remapped: dict[str, str] = {}
    saved = 0
    for rows in groups.values():
        if len(rows) < 2:
            continue
        keeper, keeper_relative = min(rows, key=lambda row: row[0].name)
        for section, relative in rows:
            if section.name == keeper.name:
                continue
            for part in sections:
                if part.name.startswith('Part') and _kv(part, 'material') == section.name:
                    _set_kv(part, 'material', keeper.name)
                    rewritten += 1
            removed_sections.add(section.name)
            remapped[section.name] = keeper.name
            if relative != keeper_relative:
                removed_files.add(relative)
                try:
                    saved += (root / relative).stat().st_size
                except OSError:
                    pass
    if not removed_sections:
        return []
    remaining = [section for section in sections if section.name not in removed_sections]
    # Keep a resource if anything outside a Part still names it explicitly.
    # Whole ids only: a removed ``MaterialX_0`` is a substring of a kept
    # ``MaterialX_0_2`` the rewritten Parts name (庄方宜墨韵).
    referenced = {
        token
        for section in remaining
        for line in section.lines
        for token in _SECTION_ID_RE.findall(line.partition('=')[2])
    }
    kept_sections = removed_sections & referenced
    if kept_sections:
        removed_sections -= kept_sections
        remaining = [section for section in sections if section.name not in removed_sections]
        removed_files = {
            _kv(section, 'path')
            for section in sections
            if section.name in removed_sections and _kv(section, 'path')
        }
    _write_ini(ini_path, header, remaining, crlf)
    for relative in removed_files:
        try:
            (root / relative).unlink(missing_ok=True)
        except OSError:
            pass
    return [{
        'unique_materials': len(groups),
        'removed_materials': len(removed_sections),
        'rewritten_parts': rewritten,
        'removed_bytes': saved,
        'remapped': {k: v for k, v in sorted(remapped.items()) if k not in kept_sections},
    }]


def dedupe_part_sections(package: Path | str) -> list[dict[str, object]]:
    """Remove Parts whose every key/value equals another Part's.

    Only Parts that are identical in all keys merge (a differing ``visible=``
    keeps both: the condition may be the only thing telling two pass branches
    apart).  Run after the mesh and material passes, so Parts of one payload
    already name the same ``mesh=`` and ``material=`` sections.  The Part of
    a group with the least id stays (not the first in the file, whose order
    follows the exporter's traversal); every ``parts=`` list that names a
    removed one drops it.
    """
    root = Path(package)
    ini_path = _package_ini(root)
    if ini_path is None:
        return []
    header, sections, crlf = _read_ini(ini_path)
    groups: dict[tuple[tuple[str, str], ...], list[_Section]] = {}
    for section in sections:
        if not section.name.startswith('Part'):
            continue
        groups.setdefault(_part_body(section), []).append(section)
    removed: set[str] = set()
    for rows in groups.values():
        keeper = min(section.name for section in rows)
        removed.update(section.name for section in rows if section.name != keeper)
    if not removed:
        return []
    # ``parts=`` lists are rewritten below; a duplicate named by any other
    # line is referenced by something this pass does not rewrite, so it stays.
    referenced = '\n'.join(
        line
        for section in sections
        if section.name not in removed
        for line in section.lines
        if not line.strip().startswith('parts=')
    )
    removed -= {name for name in removed if name in referenced}
    remaining = [section for section in sections if section.name not in removed]
    rewritten = 0
    for section in remaining:
        names = [item.strip() for item in (_kv(section, 'parts') or '').split(',') if item.strip()]
        if not any(name in removed for name in names):
            continue
        _set_kv(section, 'parts', ','.join(name for name in names if name not in removed))
        rewritten += 1
    _write_ini(ini_path, header, remaining, crlf)
    return [{
        'unique_parts': len(groups),
        'removed_parts': len(removed),
        'rewritten_parts_lists': rewritten,
    }]


def _part_body(section: _Section) -> tuple[tuple[str, str], ...]:
    body = []
    for line in section.lines:
        key, _sep, value = line.partition('=')
        if line.strip():
            body.append((key.strip(), value.strip()))
    return tuple(sorted(body))


def dedupe_resource_package(package: Path | str) -> dict[str, object]:
    """Run every resource-sharing pass against one exported package."""
    meshes = dedupe_mesh_resources(package)
    materials = dedupe_material_resources(package)
    parts = dedupe_part_sections(package)
    return {
        'meshes': meshes[0] if meshes else {},
        'materials': materials[0] if materials else {},
        'parts': parts[0] if parts else {},
    }
