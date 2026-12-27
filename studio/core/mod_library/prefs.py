"""Persistent per-plugin preferences for the EFF mod library.

Stored under ``<data_root>/work/config/library-prefs.json`` and keyed by the normalized
``<game_dir>/plugin`` path so multiple game installs do not share state.

Two kinds of preferences live here:

* ``ignoredFolders`` -- case-insensitive glob patterns (``*`` / ``?``) for
  folders inside ``plugin/mods`` and ``plugin/mod_library`` that Studio must
  not scan, activate, archive, rename or delete.  This is user configuration,
  never a hard-coded list of third-party folders.
* ``groups`` -- user-defined display groups (EFF only) with members stored as
  logical mod keys (``eff:<normalized path without mods/mod_library>``).
"""
from __future__ import annotations

from fnmatch import fnmatchcase
import json
import os
from pathlib import Path
import re
import time
from typing import Any
import uuid

from studio.paths import Work

_PREFS_VERSION = 1


def _norm_key(value: str) -> str:
    return os.path.normcase(value).replace('\\', '/')


def _plugin_key(plugin_dir: Path) -> str:
    return _norm_key(str(Path(plugin_dir).resolve()))


def prefs_path(data_root: Path) -> Path:
    return Path(data_root) / Work.LIBRARY_PREFS


def _load_store(data_root: Path) -> dict[str, Any]:
    path = prefs_path(data_root)
    if not path.is_file():
        return {'version': _PREFS_VERSION, 'plugins': {}}
    try:
        doc = json.loads(path.read_text(encoding='utf-8'))
        if isinstance(doc, dict) and isinstance(doc.get('plugins'), dict):
            return doc
    except (OSError, ValueError, TypeError):
        pass
    return {'version': _PREFS_VERSION, 'plugins': {}}


def _save_store(data_root: Path, doc: dict[str, Any]) -> None:
    path = prefs_path(data_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.tmp')
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(path)


def _plugin_bucket(doc: dict[str, Any], plugin_dir: Path, *, create: bool = False) -> dict[str, Any] | None:
    plugins = doc.setdefault('plugins', {}) if create else doc.get('plugins') or {}
    key = _plugin_key(plugin_dir)
    bucket = plugins.get(key)
    if not isinstance(bucket, dict):
        if not create:
            return None
        bucket = {}
        plugins[key] = bucket
    return bucket


def clean_pattern(value: str) -> str:
    pattern = str(value or '').strip()
    # Folder names only: reject path separators and control characters.
    if any(ch in pattern for ch in ('/', '\\', '\x00', '\r', '\n')):
        raise ValueError('ignore pattern must be a folder name or glob, not a path')
    if pattern in ('.', '..'):
        raise ValueError('ignore pattern must not be "." or ".."')
    return pattern


def list_ignored_folders(data_root: Path | None, plugin_dir: Path) -> list[str]:
    if data_root is None:
        return []
    doc = _load_store(data_root)
    bucket = _plugin_bucket(doc, plugin_dir)
    raw = (bucket or {}).get('ignoredFolders') or []
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        pattern = str(item or '').strip()
        key = pattern.casefold()
        if pattern and key not in seen:
            seen.add(key)
            out.append(pattern)
    return out


def _sync_switcher_ini_exclusions(plugin_dir: Path, patterns: list[str]) -> None:
    """Keep ``plugin/eff_mod_switcher.ini`` ``exclude=`` in sync with Studio's ignore list."""
    ini_path = Path(plugin_dir) / 'eff_mod_switcher.ini'
    if not ini_path.is_file():
        return
    try:
        raw = ini_path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return
    newline = '\r\n' if '\r\n' in raw else '\n'
    out_lines: list[str] = []
    for line in raw.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith('exclude='):
            continue
        out_lines.append(line)
    if patterns:
        if out_lines and not out_lines[-1].endswith(('\n', '\r')):
            out_lines.append(newline)
        out_lines.append(f'exclude={",".join(patterns)}{newline}')
    tmp = ini_path.with_name(f'.{ini_path.name}.{os.getpid()}.tmp')
    try:
        tmp.write_text(''.join(out_lines), encoding='utf-8', newline='')
        tmp.replace(ini_path)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def set_ignored_folders(
    data_root: Path, plugin_dir: Path, patterns: list[str], *, sync_switcher: bool = True,
) -> list[str]:
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in patterns:
        try:
            pattern = clean_pattern(raw)
        except ValueError:
            continue
        key = pattern.casefold()
        if pattern and key not in seen:
            seen.add(key)
            cleaned.append(pattern)
    doc = _load_store(data_root)
    bucket = _plugin_bucket(doc, plugin_dir, create=True)
    assert bucket is not None
    bucket['ignoredFolders'] = cleaned
    _save_store(data_root, doc)
    if sync_switcher:
        _sync_switcher_ini_exclusions(plugin_dir, cleaned)
    return cleaned


def add_ignored_folder(
    data_root: Path, plugin_dir: Path, pattern: str, *, sync_switcher: bool = True,
) -> list[str]:
    clean = clean_pattern(pattern)
    current = list_ignored_folders(data_root, plugin_dir)
    if clean.casefold() not in {p.casefold() for p in current}:
        current.append(clean)
    return set_ignored_folders(data_root, plugin_dir, current, sync_switcher=sync_switcher)


def remove_ignored_folder(
    data_root: Path, plugin_dir: Path, pattern: str, *, sync_switcher: bool = True,
) -> list[str]:
    target = str(pattern or '').strip().casefold()
    current = list_ignored_folders(data_root, plugin_dir)
    remaining = [p for p in current if p.casefold() != target]
    return set_ignored_folders(data_root, plugin_dir, remaining, sync_switcher=sync_switcher)


def is_folder_ignored(data_root: Path | None, plugin_dir: Path, folder_name: str) -> bool:
    name = str(folder_name or '').strip()
    if not name or data_root is None:
        return False
    return matches_ignored_folder(list_ignored_folders(data_root, plugin_dir), name)


def matches_ignored_folder(patterns: list[str], name: str) -> bool:
    low = name.casefold()
    return any(fnmatchcase(low, pattern.casefold()) for pattern in patterns)


# ---------------------------------------------------------------------------
# Custom groups (EFF library)
# ---------------------------------------------------------------------------

def _clean_groups(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    groups: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for order, entry in enumerate(raw):
        if not isinstance(entry, dict):
            continue
        name = str(entry.get('name') or '').strip()
        if not name:
            continue
        gid = str(entry.get('id') or '').strip() or uuid.uuid4().hex[:10]
        if gid in seen_ids:
            gid = uuid.uuid4().hex[:10]
        seen_ids.add(gid)
        members_raw = entry.get('members') or []
        members: list[str] = []
        seen_members: set[str] = set()
        if isinstance(members_raw, list):
            for m in members_raw:
                key = str(m or '').strip()
                if key and key not in seen_members:
                    seen_members.add(key)
                    members.append(key)
        try:
            order_value = float(entry.get('order', order))
        except (TypeError, ValueError):
            order_value = float(order)
        color = str(entry.get('color') or '').strip()
        group = {
            'id': gid,
            'name': name,
            'order': order_value,
            'members': members,
        }
        if color:
            group['color'] = color
        groups.append(group)
    groups.sort(key=lambda g: (g['order'], g['name'].casefold()))
    # Older stores allowed multiple memberships. Preserve the first displayed owner.
    assigned: set[str] = set()
    for group in groups:
        group['members'] = [key for key in group['members'] if key not in assigned]
        assigned.update(group['members'])
    return groups


def list_library_groups(data_root: Path | None, plugin_dir: Path) -> list[dict[str, Any]]:
    if data_root is None:
        return []
    doc = _load_store(data_root)
    bucket = _plugin_bucket(doc, plugin_dir)
    return _clean_groups((bucket or {}).get('groups'))


def save_library_groups(
    data_root: Path,
    plugin_dir: Path,
    groups: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    cleaned = _clean_groups(groups)
    doc = _load_store(data_root)
    bucket = _plugin_bucket(doc, plugin_dir, create=True)
    assert bucket is not None
    bucket['groups'] = cleaned
    _save_store(data_root, doc)
    return cleaned


def _clean_char_assignments(raw: Any) -> dict[str, Any]:
    overrides: dict[str, str] = {}
    ungrouped: list[str] = []
    if isinstance(raw, dict):
        ov = raw.get('overrides')
        if isinstance(ov, dict):
            for k, v in ov.items():
                key = str(k or '').strip()
                char_id = str(v or '').strip()
                if key and char_id and char_id != 'other':
                    overrides[key] = char_id
        ug = raw.get('ungrouped')
        if isinstance(ug, list):
            seen: set[str] = set()
            for item in ug:
                key = str(item or '').strip()
                if key and key not in seen and key not in overrides:
                    seen.add(key)
                    ungrouped.append(key)
    return {'overrides': overrides, 'ungrouped': ungrouped}


def list_char_assignments(data_root: Path | None, plugin_dir: Path) -> dict[str, Any]:
    """Return manual character-group overrides and explicit ungrouped mod keys."""
    if data_root is None:
        return {'overrides': {}, 'ungrouped': []}
    doc = _load_store(data_root)
    bucket = _plugin_bucket(doc, plugin_dir)
    return _clean_char_assignments((bucket or {}).get('charAssignments'))


def save_group_assignments(
    data_root: Path, plugin_dir: Path, groups: list[dict[str, Any]], assignments: dict | None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Commit both parts of the EFF editor state in one preferences write."""
    doc = _load_store(data_root)
    bucket = _plugin_bucket(doc, plugin_dir, create=True)
    assert bucket is not None
    cleaned = _clean_groups(groups)
    members = {key for group in cleaned for key in group['members']}
    chars = _clean_char_assignments(bucket.get('charAssignments') if assignments is None else assignments)
    keys = members.union(chars['overrides'], chars['ungrouped'])
    if any(not key.startswith('eff:') for key in keys):
        raise ValueError('custom groups can contain only EFF mods')
    for key in members:
        chars['overrides'].pop(key, None)
    chars['ungrouped'] = [key for key in chars['ungrouped'] if key not in members]
    bucket.update(groups=cleaned, charAssignments=chars)
    _save_store(data_root, doc)
    return cleaned, chars


def save_char_assignments(
    data_root: Path,
    plugin_dir: Path,
    assignments: dict[str, Any] | None,
) -> dict[str, Any]:
    cleaned = _clean_char_assignments(assignments)
    doc = _load_store(data_root)
    bucket = _plugin_bucket(doc, plugin_dir, create=True)
    assert bucket is not None
    bucket['charAssignments'] = cleaned
    _save_store(data_root, doc)
    return cleaned


# ---------------------------------------------------------------------------
# Rename reference synchronization
# ---------------------------------------------------------------------------

def _key_is_case_folded(value: str) -> bool:
    """True when the logical key was normalized for a Windows-style path.

    The desktop ``modLogicalKey`` lowercases drive-letter and UNC paths (but
    not POSIX paths), so rename replacements must keep that lower-case form.
    """
    path = value.split(':', 1)[1] if ':' in value else value
    return bool(re.match(r'^[a-z]:/', path, re.IGNORECASE)) or path.startswith('//')


def _replace_folder_suffix(value: str, old_name: str, new_name: str) -> str:
    """Replace the trailing path segment when it equals ``old_name``."""
    if not value:
        return value
    stripped = value.rstrip('/\\')
    if not stripped:
        return value
    sep = max(stripped.rfind('/'), stripped.rfind('\\'))
    base = stripped[sep + 1:] if sep >= 0 else stripped
    if base.casefold() != old_name.casefold():
        return value
    replacement = new_name.lower() if _key_is_case_folded(value) else new_name
    return stripped[: sep + 1] + replacement


def rename_folder_references(
    data_root: Path | None,
    plugin_dir: Path,
    old_name: str,
    new_name: str,
) -> None:
    """Update persisted references (groups, loadout profiles) after a rename."""
    if data_root is None or old_name == new_name:
        return
    doc = _load_store(data_root)
    bucket = _plugin_bucket(doc, plugin_dir)
    changed = False
    if bucket is not None:
        groups = _clean_groups(bucket.get('groups'))
        for group in groups:
            members = []
            for member in group['members']:
                updated = _replace_folder_suffix(member, old_name, new_name)
                if updated != member:
                    changed = True
                members.append(updated)
            group['members'] = members
        if groups != (bucket.get('groups') or []):
            bucket['groups'] = groups
            changed = True
        previous_assign = _clean_char_assignments(bucket.get('charAssignments'))
        updated_assign = {
            'overrides': {
                _replace_folder_suffix(key, old_name, new_name): value
                for key, value in previous_assign['overrides'].items()
            },
            'ungrouped': [
                _replace_folder_suffix(key, old_name, new_name)
                for key in previous_assign['ungrouped']
            ],
        }
        if updated_assign != previous_assign:
            bucket['charAssignments'] = updated_assign
            changed = True
    if changed:
        _save_store(data_root, doc)

    # Mod loadout profiles live in work/config/mod-loadouts.json (see mod_profiles).
    from studio.core import mod_profiles

    profiles = mod_profiles._load_store(data_root)
    profiles_changed = False
    for profile in profiles:
        active = profile.get('activeMods')
        if isinstance(active, list):
            updated_active = [new_name if str(x) == old_name else x for x in active]
            if updated_active != active:
                profile['activeMods'] = updated_active
                profiles_changed = True
        snapshots = profile.get('stateIni')
        if isinstance(snapshots, dict) and old_name in snapshots:
            snapshots[new_name] = snapshots.pop(old_name)
            profiles_changed = True
    if profiles_changed:
        mod_profiles._save_store(data_root, profiles)


def now_iso() -> str:
    return time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime())
