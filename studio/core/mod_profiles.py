"""Mod conflict detection and named loadout profile persistence across EFF / EFMI / BEM."""
from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path
from typing import Any

from studio.paths import Work

_PROFILES_VERSION = 1


def normalized_character(value: str | None) -> str:
    """Exclude synthetic buckets from both warnings and exclusive activation."""
    key = str(value or '').strip().casefold()
    if key in ('-', '—', '未知', 'unknown', '其他 / 未分组', '其他/未分组',
               'other / ungrouped', 'other/ungrouped', '未归类', '未分组', 'other'):
        return ''
    return key


def character_key(entry: dict[str, Any], char_key: str = 'char_display', char_id_key: str = 'char_id') -> str:
    cid = str(entry.get(char_id_key) or '').strip()
    if cid and not normalized_character(cid):
        return ''
    display = normalized_character(entry.get(char_key))
    return (normalized_character(cid) or display) if display else ''


def compute_character_conflicts(
    entries: list[dict[str, Any]],
    *,
    id_key: str = 'folder_name',
    active_key: str = 'active',
    char_key: str = 'char_display',
    char_id_key: str = 'char_id',
    other_active_by_char: dict[str, list[tuple[str, str]]] | None = None,
) -> dict[str, Any]:
    """Detect same-character multi-active conflicts (and optional cross-ecosystem conflicts).

    Entries whose ``char_id`` is ``'other'`` (unclassified/MMD logic mods) are
    ignored: the shared "其他 / 未分组" display bucket is not a character.

    Returns ``{'byCharacter': {...}, 'byModId': {...}, 'totalConflicts': int}``.
    """
    active_by_char: dict[str, list[dict[str, Any]]] = {}
    for entry in entries:
        if not entry.get(active_key):
            continue
        ck = character_key(entry, char_key, char_id_key)
        if not ck:
            continue
        active_by_char.setdefault(ck, []).append(entry)

    by_char: dict[str, dict[str, Any]] = {}
    by_mod: dict[str, dict[str, Any]] = {}
    other_map = other_active_by_char or {}

    for ck, group in active_by_char.items():
        same_eco = len(group) > 1
        display = str(group[0].get(char_key) or ck)
        cross = other_map.get(normalized_character(display)) or []
        if not same_eco and not cross:
            continue
        mod_ids = [str(e.get(id_key) or '') for e in group]
        cross_ecos = sorted({eco for eco, _ in cross})
        cross_mods = [f'{eco.upper()}: {name}' for eco, name in cross]
        info = {
            'character': display,
            'sameEcosystem': same_eco,
            'activeCount': len(group),
            'mods': mod_ids,
            'crossEcosystems': cross_ecos,
            'crossMods': cross_mods,
        }
        key = display if display not in by_char else f'{display} ({ck})'
        by_char[key] = info
        for mid in mod_ids:
            others = [m for m in mod_ids if m != mid]
            by_mod[mid] = {
                'character': display,
                'sameEcosystem': same_eco,
                'otherMods': others,
                'crossEcosystems': cross_ecos,
                'crossMods': cross_mods,
            }

    return {
        'byCharacter': by_char,
        'byModId': by_mod,
        'totalConflicts': len(by_char),
    }


def _profiles_file(data_root: Path) -> Path:
    return Path(data_root) / Work.LOADOUTS


def _load_store(data_root: Path) -> list[dict[str, Any]]:
    path = _profiles_file(data_root)
    if not path.is_file():
        return []
    try:
        doc = json.loads(path.read_text(encoding='utf-8'))
        if isinstance(doc, dict) and isinstance(doc.get('profiles'), list):
            return [p for p in doc['profiles'] if isinstance(p, dict)]
    except (OSError, ValueError, TypeError):
        pass
    return []


def _save_store(data_root: Path, profiles: list[dict[str, Any]]) -> None:
    path = _profiles_file(data_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f'.{os.getpid()}.tmp')
    tmp.write_text(
        json.dumps({'version': _PROFILES_VERSION, 'profiles': profiles}, ensure_ascii=False, indent=2),
        encoding='utf-8',
    )
    tmp.replace(path)


def list_mod_profiles(data_root: Path, ecosystem: str | None = None) -> list[dict[str, Any]]:
    profiles = _load_store(data_root)
    if ecosystem:
        eco = ecosystem.strip().lower()
        profiles = [p for p in profiles if str(p.get('ecosystem') or 'eff').lower() == eco]
    return sorted(profiles, key=lambda p: float(p.get('updatedAt') or p.get('createdAt') or 0), reverse=True)


def save_mod_profile(
    data_root: Path,
    *,
    name: str,
    ecosystem: str,
    active_mods: list[str],
    state_snapshots: dict[str, str] | None = None,
) -> dict[str, Any]:
    clean_name = name.strip()
    if not clean_name:
        raise ValueError('profile name is required')
    eco = ecosystem.strip().lower()
    profiles = _load_store(data_root)
    now = time.time()
    # Overwrite existing profile with same (ecosystem, name) case-insensitively
    existing = next(
        (p for p in profiles if str(p.get('ecosystem') or 'eff').lower() == eco and str(p.get('name') or '').casefold() == clean_name.casefold()),
        None,
    )
    if existing is not None:
        existing['name'] = clean_name
        existing['activeMods'] = list(active_mods)
        existing['stateIni'] = dict(state_snapshots or {})
        existing['updatedAt'] = now
        saved = existing
    else:
        saved = {
            'id': uuid.uuid4().hex[:12],
            'name': clean_name,
            'ecosystem': eco,
            'activeMods': list(active_mods),
            'stateIni': dict(state_snapshots or {}),
            'createdAt': now,
            'updatedAt': now,
        }
        profiles.append(saved)
    _save_store(data_root, profiles)
    return saved


def get_mod_profile(data_root: Path, profile_id: str) -> dict[str, Any] | None:
    pid = str(profile_id or '').strip()
    for p in _load_store(data_root):
        if str(p.get('id') or '') == pid:
            return p
    return None


def delete_mod_profile(data_root: Path, profile_id: str) -> bool:
    pid = str(profile_id or '').strip()
    profiles = _load_store(data_root)
    remaining = [p for p in profiles if str(p.get('id') or '') != pid]
    if len(remaining) == len(profiles):
        return False
    _save_store(data_root, remaining)
    return True
