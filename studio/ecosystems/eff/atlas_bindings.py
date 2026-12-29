"""Split Format 3 bindings at existing Mesh boundaries, never duplicate geometry."""
from __future__ import annotations

from collections import defaultdict
import hashlib
from pathlib import Path
import re
import stat

from studio.pipeline.efmi.texture_variants import _build_material_envelope, _read_material_envelope
from studio.pipeline.efmi.vanilla_base import _Section, _kv, _set_kv


def _clone_material(src: Path, dst: Path, old_id: str, new_id: str, new_rel: str) -> None:
    decoded = _read_material_envelope(src.read_bytes())
    if not decoded or decoded[0][1] != old_id:
        raise ValueError('Invalid source material identity or checksum')
    fields, payload = decoded
    fields[1:3] = [new_id, new_rel]
    with dst.open('xb') as out:
        out.write(_build_material_envelope(fields, payload))


_TOKEN_RE = re.compile(r'[\w.-]+')


def _safe_material_file(root: Path, rel: str, root_resolved_ok: bool, reparse_flag: int) -> bool:
    if not rel.startswith('materials/') or ':' in rel or any(p in ('', '.', '..') for p in rel.split('/')):
        return False
    target = root / rel
    if not root_resolved_ok:
        return target.resolve() == target and target.is_file()
    cur = root
    has_link = False
    for part in rel.split('/'):
        cur = cur / part
        try:
            st = cur.lstat()
        except OSError:
            return False
        if stat.S_ISLNK(st.st_mode) or (
            reparse_flag and (getattr(st, 'st_file_attributes', 0) & reparse_flag)
        ):
            has_link = True
            break
    if not has_link:
        return stat.S_ISREG(st.st_mode)
    return target.resolve() == target and target.is_file()


def build_split_check_index(root: Path, sections: list[_Section]) -> dict:
    """Pre-index INI section/key tokens once per package for O(1)-per-group split checks."""
    no_backup = not (root / '.auto-lod-backup.ini').is_file()
    root_resolved_ok = root.resolve() == root
    reparse_flag = getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0)
    mod_ok = True
    mat_path_ok: dict[str, bool] = {}
    global_tokens: set[str] = set()
    mat_parts: dict[str, set[str]] = defaultdict(set)
    findall = _TOKEN_RE.findall

    for sec in sections:
        sec_name = sec.name
        if sec_name == 'Mod' and _kv(sec, 'controls') != 'ini':
            mod_ok = False
        if sec_name.startswith('Material'):
            rel = _kv(sec, 'path')
            ok = _safe_material_file(root, rel, root_resolved_ok, reparse_flag)
            mat_path_ok[sec_name] = mat_path_ok.get(sec_name, True) and ok
        for line in sec.lines:
            key, _, val = line.partition('=')
            if key == 'material':
                if val:
                    for tok in findall(val):
                        mat_parts[tok].add(sec_name)
                continue
            if not key.startswith((';', '#')) and val:
                global_tokens.update(findall(val))

    return {
        'no_backup': no_backup,
        'mod_ok': mod_ok,
        'mat_path_ok': mat_path_ok,
        'global_tokens': global_tokens,
        'mat_parts': mat_parts,
    }


def can_split_materials(
    root: Path,
    sections: list[_Section],
    records: list[dict],
    *,
    index: dict | None = None,
) -> bool:
    """A clone cannot inherit ID-specific animation, rule or legacy baked bindings."""
    if len(records) < 2:
        return False
    if index is None:
        if (root / '.auto-lod-backup.ini').is_file():
            return False
        parts = {part for rec in records for part in rec['partIds']}
        materials = {mat for rec in records for mat in rec['materials']}
        findall = _TOKEN_RE.findall
        for sec in sections:
            if sec.name == 'Mod' and _kv(sec, 'controls') != 'ini':
                return False
            if sec.name in materials:
                rel = _kv(sec, 'path')
                if not rel.startswith('materials/') or (root / rel).resolve() != root / rel or not (root / rel).is_file():
                    return False
            for line in sec.lines:
                key, _, val = line.partition('=')
                if key == 'material' and sec.name in parts:
                    continue
                if not key.startswith((';', '#')) and not materials.isdisjoint(findall(val)):
                    return False
        return True

    if not index['no_backup'] or not index['mod_ok']:
        return False
    parts = {part for rec in records for part in rec['partIds']}
    materials = {mat for rec in records for mat in rec['materials']}
    mat_path_ok = index['mat_path_ok']
    for mat in materials:
        if mat in mat_path_ok and not mat_path_ok[mat]:
            return False
    if not materials.isdisjoint(index['global_tokens']):
        return False
    mat_parts = index['mat_parts']
    for mat in materials:
        refs = mat_parts.get(mat)
        if refs and not refs.issubset(parts):
            return False
    return True


def _name(base: str, i: int, used: set[str]) -> str:
    name = f'{base}__b{i}'
    if name.casefold() in used:
        raise ValueError(f'Generated resource name already exists: {name}')
    used.add(name.casefold())
    return name


def bind_bins(root: Path, sections: list[_Section], bins: list[dict], records: dict, textures: dict) -> list[dict]:
    """Return one source→destination file map per bin. Source files remain readable
    until *all* encodes finish. The first consumer of each resource reuses its ID.
    """
    by_name = {sec.name: sec for sec in sections}
    used = {s.casefold() for s in by_name}
    original = {s.name: tuple(s.lines) for s in sections if s.name.startswith(('Texture', 'Material'))}
    seen = defaultdict(int)
    outputs = []
    for bucket in bins:
        remap = {}
        paths = {}
        for tid in sorted(bucket['ids']):
            rel = textures[tid]['rel']
            i = seen[tid]
            seen[tid] += 1
            if not i:
                paths[tid] = rel
                continue
            alias = _name(tid, i, used)
            output = f'textures/atlas_{hashlib.sha256(alias.encode()).hexdigest()[:20]}.dds'
            if (root / output).exists():
                raise ValueError(f'Atlas output already exists: {output}')
            clone = _Section(alias, list(original[tid]))
            _set_kv(clone, 'dds', output)
            sections.append(clone)
            paths[tid] = output
            remap[tid] = alias
        outputs.append(paths)
        if len(bins) == 1:
            continue
        parts_by_material = defaultdict(list)
        for rel in bucket['meshes']:
            for pid in records[rel]['partIds']:
                part = by_name[pid]
                if mid := _kv(part, 'material'):
                    parts_by_material[mid].append(part)
        for mid, parts in sorted(parts_by_material.items()):
            material = by_name[mid]
            i = seen[mid]
            seen[mid] += 1
            if i:
                alias = _name(mid, i, used)
                material = _Section(alias, list(original[mid]))
                source = root / _kv(material, 'path')
                rel = f'materials/atlas_{hashlib.sha256(alias.encode()).hexdigest()[:20]}.effres'
                _clone_material(source, root / rel, mid, alias, rel)
                _set_kv(material, 'path', rel)
                sections.append(material)
                for part in parts:
                    _set_kv(part, 'material', alias)
            for line in original[mid]:
                key, _, value = line.partition('=')
                if not key.startswith('texture.') or value.strip() not in textures:
                    continue
                tid = value.strip()
                if tid not in paths:
                    raise ValueError(f'Incomplete texture set for {mid}: {tid}')
                _set_kv(material, key, remap.get(tid, tid))
    if set(seen).intersection(textures) != set(textures):
        raise ValueError('Atlas does not cover every participating texture')
    return outputs
