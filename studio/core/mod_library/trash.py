"""Recycle-bin style soft deletion for EFF and EFMI mod folders.

Deleted folders are moved into
``<data_root>/<Work.LIBRARY_TRASH>/<ecosystem>/<id>/<relative mod id>`` with a
``meta.json`` sidecar so they can be restored later.  Permanent deletion stays
available through ``delete_eff_mod`` / ``library.delete`` with
``permanent: true``.

Trash moves write metadata before touching the payload and never recursively
delete a trash entry that still contains payload, so a failed move (including a
cross-device copy) cannot destroy the only copy of a mod.
"""
from __future__ import annotations

from collections.abc import Callable
import json
import os
from pathlib import Path
import shutil
import time
from typing import Any
import uuid

from studio.i18n import tr
from studio.core.mod_library.activation import checked_eff_mod_folder
from studio.core.mod_library.prefs import is_folder_ignored
from studio.paths import Work


def _trash_root(data_root: Path, ecosystem: str) -> Path:
    root = Path(data_root).resolve() / Work.LIBRARY_TRASH / ecosystem
    if root.resolve() != root:
        raise ValueError(f'Trash directory must not be redirected: {root}')
    return root


def trash_root(data_root: Path) -> Path:
    return _trash_root(data_root, 'eff')


def efmi_trash_root(data_root: Path) -> Path:
    return _trash_root(data_root, 'efmi')


def _valid_trash_id(trash_id: str) -> str:
    tid = str(trash_id or '').strip()
    if _safe_folder_name(tid) is None or tid.endswith('.'):
        raise ValueError(tr('library.errors.trash_not_found', id=tid))
    return tid


def _safe_folder_name(value: Any) -> str | None:
    """Return a single, safe folder name or ``None`` for unsafe input."""
    raw = str(value or '').strip()
    if not raw.rstrip(' .'):
        return None
    if any(ch in raw for ch in ('/', '\\', ':', '\x00')):
        return None
    return raw


def _safe_rel_id(value: Any) -> str | None:
    """Return a normalized relative mod id or ``None`` when unsafe.

    Rejects absolute paths, drive/stream separators, empty components and any
    ``.``/``..`` traversal.  Payload paths in trash entries are always derived
    from this value.
    """
    raw = str(value or '').replace('\\', '/').strip()
    if not raw or raw.startswith('/'):
        return None
    parts = raw.split('/')
    if any(not part or part.rstrip(' .') == '' for part in parts):
        return None
    if any(':' in part or '\x00' in part for part in parts):
        return None
    return '/'.join(parts)


def _lexists(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def _entry_dir(root: Path, trash_id: str) -> Path | None:
    """Resolve a trash entry directory, rejecting symlinks and non-directories."""
    entry_dir = root / trash_id
    if entry_dir.is_symlink() or entry_dir.is_junction() or not entry_dir.is_dir():
        return None
    return entry_dir


def _safe_payload(entry_dir: Path, rel_id: str) -> Path | None:
    """Resolve ``entry_dir / rel_id`` only when it is a real directory inside it."""
    rel = _safe_rel_id(rel_id)
    if not rel:
        return None
    payload = entry_dir.joinpath(*rel.split('/'))
    current = entry_dir
    for part in rel.split('/'):
        current = current / part
        if current.is_symlink() or current.is_junction():
            return None
    if not payload.is_dir():
        return None
    try:
        payload.resolve().relative_to(entry_dir.resolve())
    except (OSError, RuntimeError, ValueError):
        return None
    return payload


def _read_meta(entry_dir: Path) -> dict[str, Any] | None:
    meta_path = entry_dir / 'meta.json'
    if not meta_path.is_file() or meta_path.is_symlink():
        return None
    try:
        meta = json.loads(meta_path.read_text(encoding='utf-8'))
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(meta, dict):
        return None
    meta['id'] = entry_dir.name
    return meta


def _write_meta(entry_dir: Path, meta: dict[str, Any]) -> None:
    """Write ``meta.json`` atomically before the payload is moved."""
    tmp = entry_dir / f'.meta.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp'
    try:
        tmp.write_text(
            json.dumps(meta, ensure_ascii=False, indent=2),
            encoding='utf-8',
        )
        os.replace(tmp, entry_dir / 'meta.json')
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _move_payload(src: Path, entry_dir: Path, rel_id: str) -> None:
    """Move ``src`` under the trash entry, preserving ``entry_dir / rel_id``.

    On failure the source is restored when possible.  If the payload cannot be
    put back, the entry (metadata + payload) is deliberately left in place:
    recursive deletion of payload is never attempted after an error.
    """
    payload = entry_dir / rel_id
    try:
        payload.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(payload))
    except OSError:
        if _lexists(payload) and not _lexists(src):
            # If rollback itself fails, keep the entry, including its metadata.
            shutil.move(str(payload), str(src))
        if not _lexists(payload):
            _cleanup_entry(entry_dir)
        raise


def _cleanup_entry(entry_dir: Path) -> None:
    """Remove a fully restored entry without recursing into leftover payloads."""
    meta_path = entry_dir / 'meta.json'
    try:
        meta_path.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        return
    for dirpath, dirnames, _filenames in os.walk(entry_dir, topdown=False, followlinks=False):
        for name in dirnames:
            path = Path(dirpath) / name
            if path.is_symlink():
                continue
            try:
                path.rmdir()
            except OSError:
                pass
    try:
        entry_dir.rmdir()
    except OSError:
        pass


def _trash_folder(
    root: Path, src: Path, rel_id: str, *, char_id: str, char_display: str, size_mb: float,
    **owner: Any,
) -> dict[str, Any]:
    if root.is_relative_to(src) or src.is_relative_to(root) or rel_id.split('/')[0].casefold() == 'meta.json':
        raise ValueError(tr('library.errors.mod_not_found', folder=rel_id))
    stamp = time.strftime('%Y%m%d-%H%M%S')
    entry_dir = root / f'{stamp}-{uuid.uuid4().hex}'
    meta = {
        'id': entry_dir.name,
        'ecosystem': root.name,
        'folder_name': src.name,
        'original_path': str(src),
        'deleted_at': time.time(),
        'deleted_at_iso': time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime()),
        'size_mb': round(float(size_mb or 0.0), 2),
        'char_id': char_id,
        'char_display': char_display,
        **owner,
    }
    entry_dir.mkdir(parents=True)
    try:
        _write_meta(entry_dir, meta)
    except OSError:
        _cleanup_entry(entry_dir)
        raise
    _move_payload(src, entry_dir, rel_id)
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
    """Move an EFF mod folder into the Studio trash and return its metadata."""
    plugin_dir = Path(plugin_dir).resolve()
    if is_folder_ignored(data_root, plugin_dir, folder_name):
        raise ValueError(tr('library.errors.ignored_mod', folder=folder_name))
    src = checked_eff_mod_folder(plugin_dir, folder_name, in_mods)
    return _trash_folder(
        trash_root(data_root), src, folder_name, plugin_dir=str(plugin_dir), in_mods=bool(in_mods),
        char_id=char_id, char_display=char_display, size_mb=size_mb,
    )


def _meta_matches_plugin(meta: dict[str, Any], plugin_dir: Path) -> bool:
    want = os.path.normcase(str(Path(plugin_dir).resolve())).replace('\\', '/')
    recorded = str(meta.get('plugin_dir') or '').strip()
    if recorded:
        try:
            return os.path.normcase(str(Path(recorded).resolve())).replace('\\', '/') == want
        except (OSError, RuntimeError):
            return False
    orig = str(meta.get('original_path') or '').strip()
    if orig:
        try:
            parent_plugin = Path(orig).resolve().parent.parent
            return os.path.normcase(str(parent_plugin)).replace('\\', '/') == want
        except (OSError, RuntimeError):
            return False
    return False


def list_eff_trash(
    data_root: Path,
    *,
    plugin_dir: Path | None = None,
) -> list[dict[str, Any]]:
    return _list_trash(
        trash_root(data_root),
        lambda meta: plugin_dir is None or _meta_matches_plugin(meta, plugin_dir),
    )


def _list_trash(root: Path, matches: Callable[[dict], bool]) -> list[dict[str, Any]]:
    if not root.is_dir():
        return []
    items = []
    for path in root.iterdir():
        entry = _entry_dir(root, path.name)
        if entry is None:
            continue
        meta = _read_meta(entry)
        if not meta or not matches(meta):
            continue
        rel = (_safe_rel_id(meta.get('mod_id') or meta.get('folder_name'))
               if root.name == 'efmi' else _safe_folder_name(meta.get('folder_name')))
        if rel is None:
            continue
        meta['available'] = _safe_payload(entry, rel) is not None
        meta['trash_path'] = str(entry.resolve())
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
    entry_dir = _entry_dir(trash_root(data_root), tid)
    meta = _read_meta(entry_dir) if entry_dir is not None else None
    if not meta:
        raise ValueError(tr('library.errors.trash_not_found', id=tid))
    folder_name = _safe_folder_name(meta.get('folder_name'))
    if not folder_name:
        raise ValueError(tr('library.errors.trash_not_found', id=tid))
    plugin_dir = Path(plugin_dir).resolve()
    if not _meta_matches_plugin(meta, plugin_dir):
        raise ValueError(tr('library.errors.trash_not_found', id=tid))
    if is_folder_ignored(data_root, plugin_dir, folder_name):
        raise ValueError(tr('library.errors.ignored_mod', folder=folder_name))
    payload = _safe_payload(entry_dir, folder_name)
    if payload is None:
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
    if _lexists(dest):
        raise ValueError(tr('library.errors.trash_conflict', name=folder_name))
    if restored_to_library:
        from studio.core.mod_library.scanner import set_folder_inis_live

        set_folder_inis_live(payload, make_live=False)
    shutil.move(str(payload), str(dest))
    _cleanup_entry(entry_dir)
    restored = dict(meta)
    restored['restored_path'] = str(dest.resolve())
    if restored_to_library:
        restored['in_mods'] = False
        restored['restored_to_library'] = True
    return restored


def purge_eff_trash(
    data_root: Path,
    trash_id: str | None = None,
    *,
    plugin_dir: Path | None = None,
) -> list[str]:
    return _purge_trash(
        trash_root(data_root), trash_id,
        lambda meta: plugin_dir is None or _meta_matches_plugin(meta, plugin_dir),
    )


def _purge_trash(root: Path, trash_id: str | None, matches: Callable[[dict], bool]) -> list[str]:
    if not root.is_dir():
        return []
    ids = [_valid_trash_id(trash_id)] if trash_id is not None else os.listdir(root)
    purged = []
    for tid in ids:
        entry = _entry_dir(root, tid)
        if entry is None:
            continue
        meta = _read_meta(entry)
        if not meta or not matches(meta):
            if trash_id is not None:
                raise ValueError(tr('library.errors.trash_not_found', id=tid))
            continue
        shutil.rmtree(entry)
        purged.append(tid)
    return purged


def _efmi_meta_matches_root(meta: dict[str, Any], mods_root: Path) -> bool:
    """True when a trash entry was created from ``mods_root``.

    New metadata records ``mods_root`` directly.  Older entries only recorded
    an absolute ``original_path``; it is compared against ``mods_root`` plus the
    recorded relative mod id so old trash remains visible to the right root.
    """
    root_dir = Path(mods_root).resolve()
    recorded_root = str(meta.get('mods_root') or '').strip()
    if recorded_root:
        try:
            return Path(recorded_root).is_absolute() and Path(recorded_root).resolve() == root_dir
        except (OSError, RuntimeError):
            return False
    rel_id = _safe_rel_id(meta.get('mod_id') or meta.get('folder_name') or '')
    if not rel_id:
        return False
    original = str(meta.get('original_path') or '').strip()
    if not original:
        return False
    original_path = Path(original)
    if not original_path.is_absolute():
        return False
    try:
        return original_path.resolve() == root_dir.joinpath(*rel_id.split('/')).resolve()
    except (OSError, RuntimeError):
        return False


def trash_efmi_mod(
    data_root: Path,
    mods_root: Path,
    mod_id: str,
    *,
    char_id: str = '',
    char_display: str = '',
    size_mb: float = 0.0,
) -> dict[str, Any]:
    """Move an EFMI mod folder (relative mod id) into the EFMI trash."""
    root_dir = Path(mods_root).resolve()
    from studio.ecosystems.efmi.library import validated_efmi_mod_path

    src = validated_efmi_mod_path(data_root, root_dir, mod_id)
    rel_id = src.relative_to(root_dir).as_posix()
    return _trash_folder(
        efmi_trash_root(data_root), src, rel_id, mod_id=rel_id, mods_root=str(root_dir), in_mods=True,
        char_id=char_id, char_display=char_display, size_mb=size_mb,
    )


def list_efmi_trash(data_root: Path, mods_root: Path) -> list[dict[str, Any]]:
    return _list_trash(efmi_trash_root(data_root), lambda meta: _efmi_meta_matches_root(meta, mods_root))


def restore_efmi_mod(data_root: Path, mods_root: Path, trash_id: str) -> dict[str, Any]:
    tid = _valid_trash_id(trash_id)
    entry_dir = _entry_dir(efmi_trash_root(data_root), tid)
    meta = _read_meta(entry_dir) if entry_dir is not None else None
    if not meta:
        raise ValueError(tr('library.errors.trash_not_found', id=tid))
    rel_id = _safe_rel_id(meta.get('mod_id') or meta.get('folder_name') or '')
    if not rel_id:
        raise ValueError(tr('library.errors.trash_not_found', id=tid))
    root_dir = Path(mods_root).resolve()
    if not _efmi_meta_matches_root(meta, root_dir):
        raise ValueError(tr('library.errors.trash_not_found', id=tid))
    from studio.ecosystems.efmi.library import is_efmi_folder_ignored

    if is_efmi_folder_ignored(data_root, root_dir, rel_id):
        raise ValueError(tr('library.errors.ignored_mod', folder=rel_id))
    payload = _safe_payload(entry_dir, rel_id)
    if payload is None:
        raise ValueError(tr('library.errors.trash_not_found', id=tid))
    dest = root_dir / rel_id
    if dest.resolve() != dest:
        raise ValueError(tr('library.errors.trash_not_found', id=tid))
    if _lexists(dest):
        raise ValueError(tr('library.errors.trash_conflict', name=rel_id))
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(payload), str(dest))
    _cleanup_entry(entry_dir)
    restored = dict(meta)
    restored['restored_path'] = str(dest)
    return restored


def purge_efmi_trash(
    data_root: Path,
    mods_root: Path,
    trash_id: str | None = None,
) -> list[str]:
    return _purge_trash(
        efmi_trash_root(data_root), trash_id, lambda meta: _efmi_meta_matches_root(meta, mods_root),
    )
