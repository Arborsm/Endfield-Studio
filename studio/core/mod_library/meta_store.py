"""Unified per-mod metadata ledger across EFF, EFMI, and BEM libraries.

Stored at ``<data_root>/work/config/library-meta.json`` and keyed by logical
mod key so EFF archive/activate moves and EFMI ``DISABLED`` prefix toggles
preserve imported timestamps, origin info, personal notes, tags, dismissed
converter upgrade revisions, and manual EFMI source links.
"""
from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import re
import threading
import time
from typing import Any

from studio.core.export_manifest import compute_efmi_fingerprint
from studio.core.mod_library.source_archive import find_archived_source
from studio.paths import Work

_META_LOCK = threading.RLock()
_META_VERSION = 1
_EFMI_FP_CACHE_LOCK = threading.Lock()
_EFMI_FP_CACHE: dict[tuple[str, int], str] = {}
_EFMI_FP_CACHE_MAX = 512
_WIN_DRIVE_RE = re.compile(r'^(?:[a-z]:/|//)', re.IGNORECASE)
_EFF_CONTAINER_RE = re.compile(r'/(?:mods|mod_library|disabled_mods)/([^/]+)$', re.IGNORECASE)
_EFMI_DISABLED_RE = re.compile(r'/disabled[\s_-]*([^/]+)$', re.IGNORECASE)
_GB_URL_RE = re.compile(r'https?://(?:www\.)?gamebanana\.com/mods/([1-9]\d*)', re.IGNORECASE)


def meta_store_path(data_root: Path) -> Path:
    return Path(data_root).resolve() / Work.LIBRARY_META


def _normalize_path(raw: str) -> str:
    cleaned = str(raw or '').replace('\\', '/').rstrip('/')
    return cleaned.lower() if _WIN_DRIVE_RE.match(cleaned) else cleaned


def logical_mod_key(ecosystem: str, path: str, mod_id: str = '') -> str:
    """Canonical logical key matching desktop ``modLogicalKey``."""
    eco = str(ecosystem or 'eff').strip().lower()
    norm = _normalize_path(path or mod_id)
    if eco == 'eff':
        norm = _EFF_CONTAINER_RE.sub(r'/\1', norm)
    elif eco == 'efmi':
        norm = _EFMI_DISABLED_RE.sub(r'/\1', norm)
    return f'{eco}:{norm}'


def parse_timestamp(value: Any) -> float:
    """Parse Unix epoch float/int or ISO/``YYYY-MM-DD HH:MM:SS`` string -> float epoch."""
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        return float(value)
    raw = str(value or '').strip()
    if not raw:
        return 0.0
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d'):
        try:
            return datetime.strptime(raw[:19], fmt).timestamp()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(raw).timestamp()
    except ValueError:
        return 0.0


def format_timestamp(ts: float) -> str:
    if not ts or ts <= 0:
        return ''
    try:
        return time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(float(ts)))
    except (OSError, OverflowError, ValueError):
        return ''


def fallback_fs_timestamp(path: Path) -> float:
    """Best-effort creation/import timestamp from the filesystem for legacy mods."""
    try:
        st = path.stat()
    except OSError:
        return 0.0
    # Prefer birthtime on Windows / macOS (NTFS creation time stays stable
    # across mod.ini <-> mod.ini.off toggles in the same directory).
    birth = getattr(st, 'st_birthtime', None)
    if isinstance(birth, (int, float)) and birth > 0:
        return float(birth)
    if os.name == 'nt' and st.st_ctime > 0:
        return float(st.st_ctime)
    return float(st.st_mtime or 0.0)


def _load_store(data_root: Path) -> dict[str, Any]:
    path = meta_store_path(data_root)
    if not path.is_file():
        return {'version': _META_VERSION, 'mods': {}}
    try:
        doc = json.loads(path.read_text(encoding='utf-8'))
        if isinstance(doc, dict) and isinstance(doc.get('mods'), dict):
            return doc
    except (OSError, ValueError, TypeError):
        pass
    return {'version': _META_VERSION, 'mods': {}}


def _save_store(data_root: Path, doc: dict[str, Any]) -> None:
    path = meta_store_path(data_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.{threading.get_ident()}.tmp')
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(tmp, path)


def load_all_mod_meta(data_root: Path | None) -> dict[str, dict[str, Any]]:
    if data_root is None:
        return {}
    with _META_LOCK:
        doc = _load_store(data_root)
        mods = doc.get('mods') or {}
        return {k: dict(v) for k, v in mods.items() if isinstance(v, dict)}


def get_mod_meta(
    data_root: Path | None,
    ecosystem: str,
    path: str,
    *,
    mod_id: str = '',
) -> dict[str, Any]:
    if data_root is None:
        return {}
    key = logical_mod_key(ecosystem, path, mod_id)
    with _META_LOCK:
        doc = _load_store(data_root)
        rec = (doc.get('mods') or {}).get(key)
        return dict(rec) if isinstance(rec, dict) else {}


def record_mod_import(
    data_root: Path | None,
    ecosystem: str,
    path: str | Path,
    *,
    origin: str = '',
    imported_at: float | None = None,
    gb_mod_id: int = 0,
    gb_file_id: int = 0,
    gb_url: str = '',
    overwrite_imported_at: bool = False,
) -> dict[str, Any]:
    """Record or preserve a mod's authoritative import timestamp and origin."""
    if data_root is None:
        return {}
    key = logical_mod_key(ecosystem, str(path))
    ts = float(imported_at) if imported_at and imported_at > 0 else time.time()
    with _META_LOCK:
        doc = _load_store(data_root)
        mods = doc.setdefault('mods', {})
        rec = dict(mods.get(key) or {})
        if overwrite_imported_at or not rec.get('imported_at'):
            rec['imported_at'] = ts
        if origin and (not rec.get('origin') or origin in ('converted', 'gamebanana')):
            rec['origin'] = origin
        if gb_mod_id:
            rec['gb_mod_id'] = int(gb_mod_id)
        if gb_file_id:
            rec['gb_file_id'] = int(gb_file_id)
        if gb_url:
            rec['gb_url'] = str(gb_url).strip()
        mods[key] = rec
        _save_store(data_root, doc)
        return dict(rec)


def update_mod_meta(
    data_root: Path,
    ecosystem: str,
    path: str,
    patch: dict[str, Any],
    *,
    mod_id: str = '',
) -> dict[str, Any]:
    """Update editable metadata fields (note, tags, dismissal, linked source, etc.)."""
    key = logical_mod_key(ecosystem, path, mod_id)
    with _META_LOCK:
        doc = _load_store(data_root)
        mods = doc.setdefault('mods', {})
        rec = dict(mods.get(key) or {})
        if 'note' in patch:
            rec['note'] = str(patch['note'] or '').strip()[:2000]
        if 'tags' in patch:
            raw_tags = patch['tags']
            if isinstance(raw_tags, list):
                cleaned: list[str] = []
                seen: set[str] = set()
                for t in raw_tags:
                    s = str(t or '').strip()[:32]
                    if s and s.casefold() not in seen:
                        seen.add(s.casefold())
                        cleaned.append(s)
                rec['tags'] = cleaned[:20]
        if 'dismissed_converter_rev' in patch or 'dismissedConverterRev' in patch:
            raw_rev = patch.get('dismissed_converter_rev', patch.get('dismissedConverterRev'))
            try:
                rec['dismissed_converter_rev'] = max(0, int(raw_rev or 0))
            except (TypeError, ValueError):
                pass
        if 'linked_efmi_path' in patch or 'linkedEfmiPath' in patch:
            raw_link = str(patch.get('linked_efmi_path', patch.get('linkedEfmiPath')) or '').strip()
            if raw_link:
                rec['linked_efmi_path'] = raw_link
            else:
                rec.pop('linked_efmi_path', None)
        if 'gb_url' in patch or 'gbUrl' in patch:
            raw_url = str(patch.get('gb_url', patch.get('gbUrl')) or '').strip()
            if raw_url:
                rec['gb_url'] = raw_url
                m = _GB_URL_RE.search(raw_url)
                if m:
                    rec['gb_mod_id'] = int(m.group(1))
            else:
                rec.pop('gb_url', None)
        if 'imported_at' in patch:
            ts = parse_timestamp(patch['imported_at'])
            if ts > 0:
                rec['imported_at'] = ts
        mods[key] = rec
        _save_store(data_root, doc)
        return dict(rec)


def rename_mod_meta(
    data_root: Path | None,
    ecosystem: str,
    old_path: str | Path,
    new_path: str | Path,
) -> None:
    """Migrate metadata entry when a mod folder is renamed."""
    if data_root is None:
        return
    old_key = logical_mod_key(ecosystem, str(old_path))
    new_key = logical_mod_key(ecosystem, str(new_path))
    if old_key == new_key:
        return
    with _META_LOCK:
        doc = _load_store(data_root)
        mods = doc.get('mods')
        if not isinstance(mods, dict) or old_key not in mods:
            return
        entry = mods.pop(old_key)
        mods[new_key] = entry
        _save_store(data_root, doc)


def ensure_imported_at_batch(
    data_root: Path | None,
    items: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Backfill and persist missing ``imported_at`` timestamps in a single atomic write.

    Each item in ``items`` should provide:
    ``ecosystem``, ``path``, optional ``id``, ``manifest_imported_at``,
    ``manifest_exported_at``, ``origin``.
    Returns a map of ``logical_key -> meta_dict``.
    """
    if data_root is None:
        return {}
    with _META_LOCK:
        doc = _load_store(data_root)
        mods = doc.setdefault('mods', {})
        dirty = False
        result: dict[str, dict[str, Any]] = {}
        for item in items:
            eco = str(item.get('ecosystem') or 'eff')
            path_str = str(item.get('path') or '')
            mod_id = str(item.get('id') or '')
            key = logical_mod_key(eco, path_str, mod_id)
            rec = mods.get(key)
            if not isinstance(rec, dict):
                rec = {}
            if not rec.get('imported_at'):
                ts = (
                    parse_timestamp(item.get('manifest_imported_at'))
                    or parse_timestamp(item.get('manifest_exported_at'))
                )
                if not ts and path_str:
                    ts = fallback_fs_timestamp(Path(path_str))
                if not ts:
                    ts = time.time()
                rec = dict(rec)
                rec['imported_at'] = ts
                if not rec.get('origin'):
                    rec['origin'] = str(item.get('origin') or ('converted' if item.get('manifest_exported_at') else 'local'))
                mods[key] = rec
                dirty = True
            result[key] = dict(rec)
        if dirty:
            _save_store(data_root, doc)
        return result


def _resolve_existing_efmi_path(raw_path: str) -> Path | None:
    """Resolve an EFMI folder or archive path, tolerating DISABLED prefix toggles."""
    from studio.core.mod_library.efmi_scan import clean_efmi_folder_name

    cleaned = str(raw_path or '').strip()
    if not cleaned:
        return None
    p = Path(cleaned)
    if p.is_dir() or p.is_file():
        return p.resolve()
    parent = p.parent
    if not parent.is_dir():
        return None
    base = clean_efmi_folder_name(p.name).casefold()
    if not base:
        return None
    try:
        for child in parent.iterdir():
            if child.is_dir() and clean_efmi_folder_name(child.name).casefold() == base:
                return child.resolve()
    except OSError:
        pass
    return None


def resolve_efmi_source(
    data_root: Path | None,
    *,
    manifest: dict[str, Any] | None = None,
    meta: dict[str, Any] | None = None,
    efmi_mods_dir: Path | None = None,
    scan_efmi_library_fallback: bool = True,
) -> dict[str, Any]:
    """Resolve the best available EFMI source for reconversion across 4 tiers.

    Tier 1: user-linked EFMI path or manifest ``source.efmi_path`` (tolerating DISABLED prefix)
    Tier 2: archived original EFMI archive in ``work/archive/efmi-sources``
    Tier 3: matching mod in the configured EFMI Mods directory (by fingerprint or name)
    Tier 4: GameBanana ``modId`` / URL fallback (cannot one-click reconvert locally)
    """
    src_block = manifest.get('source') if isinstance(manifest, dict) and isinstance(manifest.get('source'), dict) else {}
    meta_dict = meta if isinstance(meta, dict) else {}

    linked_path = str(meta_dict.get('linked_efmi_path') or '').strip()
    origin_path = str(src_block.get('efmi_path') or '').strip()
    efmi_name = str(src_block.get('efmi_name') or '').strip()
    fingerprint = str(src_block.get('efmi_fingerprint') or '').strip()
    archive_id = str(src_block.get('archive_id') or '').strip()
    gb_mod_id = int(meta_dict.get('gb_mod_id') or src_block.get('gb_mod_id') or 0)
    gb_file_id = int(meta_dict.get('gb_file_id') or src_block.get('gb_file_id') or 0)
    gb_url = str(meta_dict.get('gb_url') or src_block.get('gb_url') or '').strip()
    if not gb_mod_id and gb_url:
        m = _GB_URL_RE.search(gb_url)
        if m:
            gb_mod_id = int(m.group(1))
    if gb_mod_id and not gb_url:
        gb_url = f'https://gamebanana.com/mods/{gb_mod_id}'

    base_out: dict[str, Any] = {
        'status': 'missing',
        'path': '',
        'isArchive': False,
        'archiveId': archive_id,
        'archiveSizeBytes': 0,
        'originPath': origin_path,
        'efmiName': efmi_name,
        'fingerprint': fingerprint,
        'gbModId': gb_mod_id,
        'gbFileId': gb_file_id,
        'gbUrl': gb_url,
        'canOneClickReconvert': False,
    }

    # Tier 1a: explicit user-linked EFMI path
    if linked_path:
        hit = _resolve_existing_efmi_path(linked_path)
        if hit is not None:
            return {
                **base_out,
                'status': 'available',
                'path': str(hit),
                'isArchive': hit.is_file(),
                'canOneClickReconvert': True,
            }

    # Tier 1b: original local path recorded at conversion time
    if origin_path:
        hit = _resolve_existing_efmi_path(origin_path)
        if hit is not None:
            return {
                **base_out,
                'status': 'available',
                'path': str(hit),
                'isArchive': hit.is_file(),
                'canOneClickReconvert': True,
            }

    # Tier 2: retained compressed archive in work/archive/efmi-sources
    if data_root is not None:
        archived = find_archived_source(
            data_root,
            archive_id=archive_id,
            fingerprint=fingerprint,
            efmi_name=efmi_name,
            gb_mod_id=gb_mod_id,
            gb_file_id=gb_file_id,
        )
        if archived is not None:
            return {
                **base_out,
                'status': 'archived',
                'path': str(archived['path']),
                'isArchive': True,
                'archiveId': str(archived.get('id') or archive_id),
                'archiveSizeBytes': int(archived.get('size_bytes') or 0),
                'canOneClickReconvert': True,
            }

    # Tier 3: match inside configured EFMI Mods directory by name first (O(N) scandir, <1ms),
    # then fallback to cached fingerprint lookup without parsing every EFMI INI file.
    if scan_efmi_library_fallback and efmi_mods_dir is not None and efmi_mods_dir.is_dir() and (fingerprint or efmi_name):
        from studio.core.mod_library.efmi_scan import clean_efmi_folder_name

        cand_dirs: list[tuple[Path, int]] = []
        clean_target = clean_efmi_folder_name(efmi_name).casefold() if efmi_name else ''
        name_hit: Path | None = None
        try:
            with os.scandir(efmi_mods_dir) as it:
                for ent in it:
                    if ent.name.startswith('.') or not ent.is_dir(follow_symlinks=True):
                        continue
                    cand = Path(ent.path)
                    if clean_target and name_hit is None:
                        if clean_efmi_folder_name(ent.name).casefold() == clean_target:
                            name_hit = cand.resolve()
                            if not fingerprint:
                                break
                    try:
                        mtime_ns = ent.stat(follow_symlinks=True).st_mtime_ns
                    except OSError:
                        mtime_ns = 0
                    cand_dirs.append((cand, mtime_ns))
        except OSError:
            cand_dirs = []

        if name_hit is not None:
            return {
                **base_out,
                'status': 'efmi_library',
                'path': str(name_hit),
                'isArchive': False,
                'canOneClickReconvert': True,
            }

        if fingerprint:
            for cand, mtime_ns in cand_dirs:
                key = (str(cand), mtime_ns)
                with _EFMI_FP_CACHE_LOCK:
                    fp = _EFMI_FP_CACHE.get(key)
                if fp is None:
                    fp = compute_efmi_fingerprint(cand)
                    with _EFMI_FP_CACHE_LOCK:
                        if len(_EFMI_FP_CACHE) >= _EFMI_FP_CACHE_MAX:
                            _EFMI_FP_CACHE.clear()
                        _EFMI_FP_CACHE[key] = fp
                if fp == fingerprint:
                    return {
                        **base_out,
                        'status': 'efmi_library',
                        'path': str(cand.resolve()),
                        'isArchive': False,
                        'canOneClickReconvert': True,
                    }

    # Tier 4: GameBanana fallback
    if gb_mod_id or gb_url:
        return {
            **base_out,
            'status': 'gamebanana',
            'canOneClickReconvert': False,
        }

    return base_out
