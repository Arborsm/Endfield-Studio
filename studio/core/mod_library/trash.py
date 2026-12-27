"""Recycle-bin style soft deletion for EFF mod folders.

Deleted folders are moved into ``<data_root>/trash/library/eff/<id>/`` with a
``meta.json`` sidecar so they can be restored later.  Permanent deletion stays
available through ``delete_eff_mod`` / ``library.delete`` with
``permanent: true``.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import time
from typing import Any
import uuid

from studio.i18n import tr
from studio.core.mod_library.prefs import is_folder_ignored

TRASH_ECOSYSTEM_DIR = ('trash', 'library', 'eff')


def trash_root(data_root: Path) -> Path:
    return Path(data_root).joinpath(*TRASH_ECOSYSTEM_DIR)


def _valid_trash_id(trash_id: str) -> str:
    tid = str(trash_id or '').strip()
    if not tid or '/' in tid or '\\' in tid or tid in ('.', '..'):
        raise ValueError(tr('library.errors.trash_not_found', id=tid))
    return tid


def _read_meta(entry_dir: Path) -> dict[str, Any] | None:
    meta_path = entry_dir / 'meta.json'
    if not meta_path.is_file():
        return None
    try:
        meta = json.loads(meta_path.read_text(encoding='utf-8'))
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(meta, dict):
        return None
    meta.setdefault('id', entry_dir.name)
    return meta


def trash_eff_mod(
    data_root: Path,
    plugin_dir: Path,
    folder_name: str,
    in_mods: bool,
    *,
    char_id: str = '',
    char_display: str = '',
    size_mb: float = 0.0,
) -> dict[str, Any]:
    """Move a mod folder into the Studio trash and return its metadata."""
    plugin_dir = Path(plugin_dir).resolve()
    if is_folder_ignored(data_root, plugin_dir, folder_name):
        raise ValueError(tr('library.errors.ignored_mod', folder=folder_name))
    base = plugin_dir / ('mods' if in_mods else 'mod_library')
    src = base / folder_name
    if not src.is_dir():
        raise ValueError(tr('library.errors.mod_not_found', folder=folder_name))

    root = trash_root(data_root)
    root.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime('%Y%m%d-%H%M%S')
    trash_id = f'{stamp}-{uuid.uuid4().hex[:6]}'
    while (root / trash_id).exists():
        trash_id = f'{stamp}-{uuid.uuid4().hex[:6]}'
    entry_dir = root / trash_id
    entry_dir.mkdir(parents=True)
    meta = {
        'id': trash_id,
        'ecosystem': 'eff',
        'folder_name': folder_name,
        'in_mods': bool(in_mods),
        'plugin_dir': str(plugin_dir),
        'original_path': str(src.resolve()),
        'deleted_at': time.time(),
        'deleted_at_iso': time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime()),
        'size_mb': round(float(size_mb or 0.0), 2),
        'char_id': char_id,
        'char_display': char_display,
    }
    try:
        payload = entry_dir / folder_name
        shutil.move(str(src), str(payload))
        (entry_dir / 'meta.json').write_text(
            json.dumps(meta, ensure_ascii=False, indent=2),
            encoding='utf-8',
        )
    except Exception:
        # Best effort rollback: move the payload back if metadata write failed.
        payload = entry_dir / folder_name
        if payload.is_dir() and not src.exists():
            try:
                shutil.move(str(payload), str(src))
            except OSError:
                pass
        shutil.rmtree(entry_dir, ignore_errors=True)
        raise
    return meta


def _meta_matches_plugin(meta: dict[str, Any], plugin_dir: Path) -> bool:
    want = os.path.normcase(str(Path(plugin_dir).resolve())).replace('\\', '/')
    recorded = str(meta.get('plugin_dir') or '').strip()
    if recorded:
        return os.path.normcase(str(Path(recorded).resolve())).replace('\\', '/') == want
    orig = str(meta.get('original_path') or '').strip()
    if orig:
        try:
            parent_plugin = Path(orig).resolve().parent.parent
            return os.path.normcase(str(parent_plugin)).replace('\\', '/') == want
        except OSError:
            return True
    return True


def list_eff_trash(
    data_root: Path,
    *,
    plugin_dir: Path | None = None,
) -> list[dict[str, Any]]:
    root = trash_root(data_root)
    if not root.is_dir():
        return []
    items: list[dict[str, Any]] = []
    try:
        entries = list(os.scandir(root))
    except OSError:
        return []
    for dent in entries:
        if not dent.is_dir():
            continue
        meta = _read_meta(Path(dent.path))
        if not meta:
            continue
        if plugin_dir is not None and not _meta_matches_plugin(meta, plugin_dir):
            continue
        payload = Path(dent.path) / str(meta.get('folder_name') or '')
        meta['available'] = payload.is_dir()
        meta['trash_path'] = str(Path(dent.path).resolve())
        items.append(meta)
    items.sort(key=lambda m: float(m.get('deleted_at') or 0), reverse=True)
    return items


def _has_active_char_conflict(
    root: Path,
    plugin_dir: Path,
    char_id: str,
    data_root: Path,
) -> bool:
    want = str(char_id or '').strip().casefold()
    if not want or want == 'other':
        return False
    mods_dir = plugin_dir / 'mods'
    if not mods_dir.is_dir():
        return False
    from studio.core.mod_library.scanner import build_char_token_map, detect_mod_folder_char

    token_map = build_char_token_map(root)
    try:
        candidates = list(os.scandir(mods_dir))
    except OSError:
        return False
    for dent in candidates:
        if dent.name.startswith('.') or not dent.is_dir():
            continue
        if is_folder_ignored(data_root, plugin_dir, dent.name):
            continue
        if detect_mod_folder_char(root, Path(dent.path), token_map).casefold() == want:
            return True
    return False


def restore_eff_mod(
    data_root: Path,
    plugin_dir: Path,
    trash_id: str,
    *,
    root: Path | None = None,
) -> dict[str, Any]:
    tid = _valid_trash_id(trash_id)
    entry_dir = trash_root(data_root) / tid
    meta = _read_meta(entry_dir) if entry_dir.is_dir() else None
    if not meta:
        raise ValueError(tr('library.errors.trash_not_found', id=tid))
    folder_name = str(meta.get('folder_name') or '')
    if not folder_name:
        raise ValueError(tr('library.errors.trash_not_found', id=tid))
    plugin_dir = Path(plugin_dir).resolve()
    if is_folder_ignored(data_root, plugin_dir, folder_name):
        raise ValueError(tr('library.errors.ignored_mod', folder=folder_name))
    payload = entry_dir / folder_name
    if not payload.is_dir():
        raise ValueError(tr('library.errors.trash_not_found', id=tid))
    in_mods = bool(meta.get('in_mods', True))
    restored_to_library = False
    if (
        in_mods
        and root is not None
        and _has_active_char_conflict(root, plugin_dir, str(meta.get('char_id') or ''), data_root)
    ):
        # Avoid introducing a same-character active conflict in mods/: restore safely into mod_library/.
        in_mods = False
        restored_to_library = True
    dest_base = plugin_dir / ('mods' if in_mods else 'mod_library')
    dest_base.mkdir(parents=True, exist_ok=True)
    dest = dest_base / folder_name
    if dest.exists():
        raise ValueError(tr('library.errors.trash_conflict', name=folder_name))
    if restored_to_library:
        from studio.core.mod_library.scanner import set_folder_inis_live

        set_folder_inis_live(payload, make_live=False)
    shutil.move(str(payload), str(dest))
    shutil.rmtree(entry_dir, ignore_errors=True)
    restored = dict(meta)
    restored['restored_path'] = str(dest.resolve())
    if restored_to_library:
        restored['in_mods'] = False
        restored['restored_to_library'] = True
    return restored


def purge_eff_trash(data_root: Path, trash_id: str | None = None) -> list[str]:
    root = trash_root(data_root)
    if not root.is_dir():
        return []
    purged: list[str] = []
    if trash_id:
        tid = _valid_trash_id(trash_id)
        target = root / tid
        if target.is_dir():
            shutil.rmtree(target)
            purged.append(tid)
        return purged
    for dent in list(os.scandir(root)):
        if dent.is_dir():
            try:
                shutil.rmtree(dent.path)
                purged.append(dent.name)
            except OSError:
                pass
    return purged


# ---------------------------------------------------------------------------
# EFMI recycle bin (``<data_root>/trash/library/efmi/<id>/``)
# ---------------------------------------------------------------------------

def efmi_trash_root(data_root: Path) -> Path:
    return Path(data_root).joinpath('trash', 'library', 'efmi')


def _efmi_ignored(data_root: Path | None, mods_root: Path, rel_id: str) -> bool:
    from studio.core.characters import clean_efmi_folder_name

    top = str(rel_id or '').replace('\\', '/').strip('/').split('/', 1)[0].strip()
    if not top:
        return False
    if is_folder_ignored(data_root, mods_root, top):
        return True
    cleaned = clean_efmi_folder_name(top)
    return bool(cleaned) and cleaned != top and is_folder_ignored(data_root, mods_root, cleaned)


def trash_efmi_mod(
    data_root: Path,
    mods_root: Path,
    mod_id: str,
    *,
    char_id: str = '',
    char_display: str = '',
    size_mb: float = 0.0,
) -> dict[str, Any]:
    """Move an EFMI mod folder (relative mod id) into ``trash/library/efmi``."""
    root_dir = Path(mods_root).resolve()
    rel_id = str(mod_id or '').replace('\\', '/').strip('/')
    if not rel_id or '..' in Path(rel_id).parts or ':' in rel_id or rel_id.startswith('/'):
        raise ValueError(tr('library.errors.mod_not_found', folder=mod_id))
    src = (root_dir / rel_id).resolve()
    try:
        src.relative_to(root_dir)
    except ValueError as exc:
        raise ValueError(tr('library.errors.mod_not_found', folder=mod_id)) from exc
    if _efmi_ignored(data_root, root_dir, rel_id):
        raise ValueError(tr('library.errors.ignored_mod', folder=rel_id))
    if not src.is_dir():
        raise ValueError(tr('library.errors.mod_not_found', folder=rel_id))

    root = efmi_trash_root(data_root)
    root.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime('%Y%m%d-%H%M%S')
    trash_id = f'{stamp}-{uuid.uuid4().hex[:6]}'
    while (root / trash_id).exists():
        trash_id = f'{stamp}-{uuid.uuid4().hex[:6]}'
    entry_dir = root / trash_id
    entry_dir.mkdir(parents=True)
    meta = {
        'id': trash_id,
        'ecosystem': 'efmi',
        'folder_name': Path(rel_id).name,
        'mod_id': rel_id,
        'in_mods': True,
        'original_path': str(src),
        'deleted_at': time.time(),
        'deleted_at_iso': time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime()),
        'size_mb': round(float(size_mb or 0.0), 2),
        'char_id': char_id,
        'char_display': char_display,
    }
    try:
        payload = entry_dir / rel_id
        payload.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(payload))
        (entry_dir / 'meta.json').write_text(
            json.dumps(meta, ensure_ascii=False, indent=2),
            encoding='utf-8',
        )
    except Exception:
        payload = entry_dir / rel_id
        if payload.is_dir() and not src.exists():
            try:
                shutil.move(str(payload), str(src))
            except OSError:
                pass
        shutil.rmtree(entry_dir, ignore_errors=True)
        raise
    return meta


def list_efmi_trash(data_root: Path) -> list[dict[str, Any]]:
    root = efmi_trash_root(data_root)
    if not root.is_dir():
        return []
    items: list[dict[str, Any]] = []
    try:
        entries = list(os.scandir(root))
    except OSError:
        return []
    for dent in entries:
        if not dent.is_dir():
            continue
        meta = _read_meta(Path(dent.path))
        if not meta:
            continue
        rel_id = str(meta.get('mod_id') or meta.get('folder_name') or '')
        meta['available'] = (Path(dent.path) / rel_id).is_dir()
        meta['trash_path'] = str(Path(dent.path).resolve())
        items.append(meta)
    items.sort(key=lambda m: float(m.get('deleted_at') or 0), reverse=True)
    return items


def restore_efmi_mod(data_root: Path, mods_root: Path, trash_id: str) -> dict[str, Any]:
    tid = _valid_trash_id(trash_id)
    entry_dir = efmi_trash_root(data_root) / tid
    meta = _read_meta(entry_dir) if entry_dir.is_dir() else None
    if not meta:
        raise ValueError(tr('library.errors.trash_not_found', id=tid))
    rel_id = str(meta.get('mod_id') or meta.get('folder_name') or '')
    if not rel_id:
        raise ValueError(tr('library.errors.trash_not_found', id=tid))
    root_dir = Path(mods_root).resolve()
    if _efmi_ignored(data_root, root_dir, rel_id):
        raise ValueError(tr('library.errors.ignored_mod', folder=rel_id))
    payload = entry_dir / rel_id
    if not payload.is_dir():
        raise ValueError(tr('library.errors.trash_not_found', id=tid))
    dest = (root_dir / rel_id).resolve()
    try:
        dest.relative_to(root_dir)
    except ValueError as exc:
        raise ValueError(tr('library.errors.trash_not_found', id=tid)) from exc
    if dest.exists():
        raise ValueError(tr('library.errors.trash_conflict', name=rel_id))
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(payload), str(dest))
    shutil.rmtree(entry_dir, ignore_errors=True)
    restored = dict(meta)
    restored['restored_path'] = str(dest)
    return restored


def purge_efmi_trash(data_root: Path, trash_id: str | None = None) -> list[str]:
    root = efmi_trash_root(data_root)
    if not root.is_dir():
        return []
    purged: list[str] = []
    if trash_id:
        tid = _valid_trash_id(trash_id)
        target = root / tid
        if target.is_dir():
            shutil.rmtree(target)
            purged.append(tid)
        return purged
    for dent in list(os.scandir(root)):
        if dent.is_dir():
            try:
                shutil.rmtree(dent.path)
                purged.append(dent.name)
            except OSError:
                pass
    return purged
