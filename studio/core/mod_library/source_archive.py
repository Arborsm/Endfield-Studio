"""Retention archive for original EFMI source archives (.zip/.7z/.rar).

Stored under ``<data_root>/work/archive/efmi-sources/`` with an atomic
``index.json`` manifest. Only raw compressed archives (from drag-and-drop or
GameBanana downloads) are archived; local EFMI folders are referenced in place
with zero disk duplication.

Quota & eviction policy:
- Default cap is ``8 GB`` (configurable via ``efmi_source_archive_max_gb``;
  ``0`` disables archiving, ``-1`` means unlimited).
- Never archives when the target volume has less than ``5 GB`` free space.
- Smart LRU eviction prefers evicting entries backed by a GameBanana ``modId``
  (which can be re-downloaded later) ahead of local-only dropped archives.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import threading
import time
from typing import Any
import uuid

from studio.paths import Work

DEFAULT_EFMI_ARCHIVE_MAX_GB = 8.0
MIN_FREE_DISK_BYTES = 5 * 1024 * 1024 * 1024  # 5 GiB safety floor
_ARCHIVE_LOCK = threading.RLock()
_INDEX_VERSION = 1
_SUPPORTED_ARCHIVE_EXTS = ('.zip', '.7z', '.rar')


def archive_root(data_root: Path) -> Path:
    return Path(data_root).resolve() / Work.EFMI_SOURCE_ARCHIVE


def _index_path(data_root: Path) -> Path:
    return archive_root(data_root) / 'index.json'


def _load_index(data_root: Path) -> dict[str, Any]:
    path = _index_path(data_root)
    if not path.is_file():
        return {'version': _INDEX_VERSION, 'entries': {}}
    try:
        doc = json.loads(path.read_text(encoding='utf-8'))
        if isinstance(doc, dict) and isinstance(doc.get('entries'), dict):
            return doc
    except (OSError, ValueError, TypeError):
        pass
    return {'version': _INDEX_VERSION, 'entries': {}}


def _save_index(data_root: Path, doc: dict[str, Any]) -> None:
    path = _index_path(data_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'.index.{os.getpid()}.{threading.get_ident()}.tmp')
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(tmp, path)


def _archive_file_digest(file_path: Path) -> str:
    """Fast content digest (size + head/mid/tail 256 KiB samples) for dedupe."""
    st = file_path.stat()
    size = st.st_size
    h = hashlib.sha256()
    h.update(str(size).encode('ascii'))
    chunk = 256 * 1024
    with file_path.open('rb') as fh:
        if size <= chunk * 3:
            h.update(fh.read())
        else:
            h.update(fh.read(chunk))
            fh.seek(size // 2)
            h.update(fh.read(chunk))
            fh.seek(max(0, size - chunk))
            h.update(fh.read(chunk))
    return h.hexdigest()[:24]


def resolve_archive_max_gb(settings: dict[str, Any] | None = None) -> float:
    """Return configured archive cap in GiB (``0`` = disabled, ``-1`` = unlimited)."""
    if not isinstance(settings, dict) or 'efmi_source_archive_max_gb' not in settings:
        return DEFAULT_EFMI_ARCHIVE_MAX_GB
    raw = settings.get('efmi_source_archive_max_gb')
    if raw is None or raw == '':
        return DEFAULT_EFMI_ARCHIVE_MAX_GB
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return DEFAULT_EFMI_ARCHIVE_MAX_GB
    if val < 0:
        return -1.0
    return val


def _prune_missing_entries(root: Path, entries: dict[str, Any]) -> bool:
    changed = False
    for aid in list(entries.keys()):
        rec = entries.get(aid)
        if not isinstance(rec, dict):
            entries.pop(aid, None)
            changed = True
            continue
        fname = str(rec.get('filename') or '')
        if not fname or not (root / fname).is_file():
            entries.pop(aid, None)
            changed = True
    return changed


def _trim_to_quota(
    root: Path,
    entries: dict[str, Any],
    max_bytes: int,
    *,
    protect_id: str = '',
) -> list[str]:
    """Evict entries until total size <= max_bytes.

    Prioritizes evicting entries backed by a GameBanana modId (re-downloadable)
    before local-only dropped archives; within each tier evicts oldest first.
    """
    if max_bytes < 0:
        return []
    total = sum(int(r.get('size_bytes') or 0) for r in entries.values() if isinstance(r, dict))
    if total <= max_bytes:
        return []
    candidates: list[tuple[int, float, str, int]] = []
    for aid, rec in entries.items():
        if aid == protect_id or not isinstance(rec, dict):
            continue
        has_gb = 0 if int(rec.get('gb_mod_id') or 0) > 0 else 1
        ts = float(rec.get('last_used_at') or rec.get('archived_at') or 0.0)
        sz = int(rec.get('size_bytes') or 0)
        candidates.append((has_gb, ts, aid, sz))
    candidates.sort(key=lambda x: (x[0], x[1]))
    removed: list[str] = []
    for _tier, _ts, aid, sz in candidates:
        if total <= max_bytes:
            break
        rec = entries.pop(aid, None)
        if rec:
            fname = str(rec.get('filename') or '')
            if fname:
                try:
                    (root / fname).unlink(missing_ok=True)
                except OSError:
                    pass
            total = max(0, total - sz)
            removed.append(aid)
    return removed


def archive_efmi_source_file(
    data_root: Path,
    src_archive: Path,
    *,
    mod_name: str = '',
    fingerprint: str = '',
    gb_mod_id: int = 0,
    gb_file_id: int = 0,
    settings: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Copy a raw EFMI archive into ``work/archive/efmi-sources`` if quota allows.

    Returns the archive entry dict (including ``id`` and ``path``) or ``None``
    when archiving is disabled, unsupported, or disk space is too low.
    """
    src = Path(src_archive).resolve()
    if not src.is_file() or src.suffix.lower() not in _SUPPORTED_ARCHIVE_EXTS:
        return None
    max_gb = resolve_archive_max_gb(settings)
    if max_gb == 0:
        return None

    try:
        file_size = src.stat().st_size
    except OSError:
        return None
    if file_size <= 0:
        return None

    max_bytes = -1 if max_gb < 0 else int(max_gb * 1024 * 1024 * 1024)
    if max_bytes > 0 and file_size > max_bytes:
        return None

    root = archive_root(data_root)
    root.mkdir(parents=True, exist_ok=True)
    try:
        free_bytes = shutil.disk_usage(root).free
    except OSError:
        free_bytes = MIN_FREE_DISK_BYTES + file_size + 1
    if free_bytes - file_size < MIN_FREE_DISK_BYTES:
        return None

    digest = _archive_file_digest(src)
    now = time.time()

    with _ARCHIVE_LOCK:
        doc = _load_index(data_root)
        entries = doc.setdefault('entries', {})
        _prune_missing_entries(root, entries)

        # Reuse an identical archived payload instead of duplicating bytes.
        for aid, rec in entries.items():
            if isinstance(rec, dict) and rec.get('digest') == digest:
                dest = root / str(rec.get('filename') or '')
                if dest.is_file():
                    rec['last_used_at'] = now
                    if fingerprint and not rec.get('fingerprint'):
                        rec['fingerprint'] = fingerprint
                    if mod_name and not rec.get('mod_name'):
                        rec['mod_name'] = mod_name
                    if gb_mod_id and not rec.get('gb_mod_id'):
                        rec['gb_mod_id'] = int(gb_mod_id)
                    if gb_file_id and not rec.get('gb_file_id'):
                        rec['gb_file_id'] = int(gb_file_id)
                    _save_index(data_root, doc)
                    return {**rec, 'id': aid, 'path': str(dest)}

        aid = f'efmi-{time.strftime("%Y%m%d")}-{uuid.uuid4().hex[:10]}'
        ext = src.suffix.lower()
        filename = f'{aid}{ext}'
        dest = root / filename
        tmp = root / f'.{filename}.tmp'
        try:
            shutil.copy2(src, tmp)
            os.replace(tmp, dest)
        except OSError:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            return None

        entry = {
            'id': aid,
            'filename': filename,
            'original_name': src.name,
            'mod_name': str(mod_name or src.stem),
            'fingerprint': str(fingerprint or ''),
            'digest': digest,
            'size_bytes': int(file_size),
            'gb_mod_id': int(gb_mod_id or 0),
            'gb_file_id': int(gb_file_id or 0),
            'archived_at': now,
            'last_used_at': now,
        }
        entries[aid] = entry
        if max_bytes >= 0:
            _trim_to_quota(root, entries, max_bytes, protect_id=aid)
        _save_index(data_root, doc)
        return {**entry, 'path': str(dest)}


def find_archived_source(
    data_root: Path,
    *,
    archive_id: str = '',
    fingerprint: str = '',
    efmi_name: str = '',
    gb_mod_id: int = 0,
    gb_file_id: int = 0,
) -> dict[str, Any] | None:
    """Locate an existing archived EFMI source by id, fingerprint, GB ids, or name."""
    root = archive_root(data_root)
    if not root.is_dir():
        return None
    with _ARCHIVE_LOCK:
        doc = _load_index(data_root)
        entries = doc.get('entries') or {}
        if not isinstance(entries, dict):
            return None

        def _hit(aid: str, rec: dict[str, Any]) -> dict[str, Any] | None:
            fname = str(rec.get('filename') or '')
            dest = root / fname if fname else None
            if dest is not None and dest.is_file():
                return {**rec, 'id': aid, 'path': str(dest)}
            return None

        if archive_id and archive_id in entries and isinstance(entries[archive_id], dict):
            found = _hit(archive_id, entries[archive_id])
            if found:
                return found

        if fingerprint:
            for aid, rec in entries.items():
                if isinstance(rec, dict) and rec.get('fingerprint') == fingerprint:
                    found = _hit(aid, rec)
                    if found:
                        return found

        if gb_mod_id and gb_file_id:
            for aid, rec in entries.items():
                if (
                    isinstance(rec, dict)
                    and int(rec.get('gb_mod_id') or 0) == int(gb_mod_id)
                    and int(rec.get('gb_file_id') or 0) == int(gb_file_id)
                ):
                    found = _hit(aid, rec)
                    if found:
                        return found

        if efmi_name:
            needle = efmi_name.strip().casefold()
            for aid, rec in entries.items():
                if not isinstance(rec, dict):
                    continue
                if (
                    str(rec.get('mod_name') or '').strip().casefold() == needle
                    or Path(str(rec.get('original_name') or '')).stem.strip().casefold() == needle
                ):
                    found = _hit(aid, rec)
                    if found:
                        return found
    return None


def remove_archived_source(data_root: Path, archive_id: str) -> dict[str, Any]:
    """Delete one archived EFMI source and return freed bytes."""
    root = archive_root(data_root)
    freed = 0
    removed = False
    with _ARCHIVE_LOCK:
        doc = _load_index(data_root)
        entries = doc.setdefault('entries', {})
        rec = entries.pop(str(archive_id or ''), None)
        if isinstance(rec, dict):
            fname = str(rec.get('filename') or '')
            if fname:
                p = root / fname
                try:
                    if p.is_file():
                        freed = p.stat().st_size
                        p.unlink(missing_ok=True)
                except OSError:
                    pass
            removed = True
            _save_index(data_root, doc)
    return {'removed': removed, 'freedBytes': freed}


def clear_source_archive(data_root: Path) -> dict[str, Any]:
    """Delete every archived EFMI source archive."""
    root = archive_root(data_root)
    freed = 0
    count = 0
    with _ARCHIVE_LOCK:
        doc = _load_index(data_root)
        entries = doc.get('entries') or {}
        if root.is_dir():
            for child in list(root.iterdir()):
                if child.name == 'index.json':
                    continue
                try:
                    if child.is_file():
                        freed += child.stat().st_size
                        child.unlink(missing_ok=True)
                        count += 1
                except OSError:
                    pass
        doc['entries'] = {}
        if _index_path(data_root).is_file() or entries:
            _save_index(data_root, doc)
    return {'cleared': count, 'freedBytes': freed, 'freedMb': round(freed / (1024 * 1024), 1)}


def enforce_source_archive_quota(data_root: Path, settings: dict[str, Any] | None = None) -> dict[str, Any]:
    """Trim existing EFMI source archives to match the updated quota setting."""
    max_gb = resolve_archive_max_gb(settings)
    root = archive_root(data_root)
    if max_gb == 0:
        return clear_source_archive(data_root)
    if max_gb < 0 or not root.is_dir():
        return {'trimmed': 0}
    max_bytes = int(max_gb * 1024 * 1024 * 1024)
    with _ARCHIVE_LOCK:
        doc = _load_index(data_root)
        entries = doc.setdefault('entries', {})
        dirty = _prune_missing_entries(root, entries)
        removed = _trim_to_quota(root, entries, max_bytes)
        if dirty or removed:
            _save_index(data_root, doc)
    return {'trimmed': len(removed)}


def source_archive_summary(
    data_root: Path,
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Inspect EFMI source archive usage and quota settings."""
    root = archive_root(data_root)
    max_gb = resolve_archive_max_gb(settings)
    with _ARCHIVE_LOCK:
        doc = _load_index(data_root)
        entries = doc.setdefault('entries', {})
        if _prune_missing_entries(root, entries):
            _save_index(data_root, doc)
        total_bytes = sum(int(r.get('size_bytes') or 0) for r in entries.values() if isinstance(r, dict))
        count = len(entries)
    return {
        'enabled': max_gb != 0,
        'maxGb': max_gb,
        'totalBytes': total_bytes,
        'totalMb': round(total_bytes / (1024 * 1024), 1),
        'count': count,
        'dir': str(root),
    }
