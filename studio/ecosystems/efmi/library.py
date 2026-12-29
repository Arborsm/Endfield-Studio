"""EFMI / XXMI Mods directory scanning and DISABLED-prefix lifecycle management."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import re
import shutil
import tempfile
import threading
from typing import Any

from studio.core.characters import auto_detect_character
from studio.core.characters import list_characters
from studio.core.mod_library.efmi_scan import clean_efmi_folder_name
from studio.core.mod_library.efmi_scan import is_disabled_rel_path
from studio.core.mod_library.efmi_scan import is_scanned_efmi_mod
from studio.core.mod_library.efmi_scan import looks_like_efmi_character_mod
from studio.core.mod_library.efmi_scan import meaningful_efmi_mod_name
from studio.core.mod_library.efmi_scan import preserve_shared_namespace_assets
from studio.core.mod_library.efmi_scan import scan_efmi_mods_dir
from studio.core.mod_library.importer import safe_extract_archive
from studio.core.mod_library.importer import unique_dest
from studio.core.mod_library.meta_store import (
    ensure_imported_at_batch,
    format_timestamp,
    logical_mod_key,
    record_mod_import,
)
from studio.core.mod_library.prefs import matches_ignored_folder
from studio.core.mod_library.prefs import list_ignored_folders
from studio.core.mod_library.scanner import dir_size_mb
from studio.core.mod_library.scanner import find_preview_in_dir
from studio.core.mod_library.service import LIBRARY_MUTATION_LOCK
from studio.core.mod_profiles import compute_character_conflicts, normalized_character
from studio.ecosystems.base import ModRecord
from studio.ecosystems.base import make_thumbnail
from studio.ecosystems.efmi.runtime import resolve_efmi_mods_dir
from studio.i18n import current_language, tr
from studio.paths import Work

_DISABLED_PREFIX_RE = re.compile(r'^disabled[\s_-]*', re.IGNORECASE)
_EFMI_CACHE_LOCK = threading.Lock()
# Maps normalized mod path -> ((dir_mtime_ns, ini_mtime_ns, ini_size, lang), cached_meta)
_EFMI_FOLDER_CACHE: dict[str, tuple[tuple[int, int, int, str], dict[str, Any]]] = {}


def _efmi_thumb_dest(cache_dir: Path, src: Path, size: int, mtime_int: int) -> Path:
    digest = hashlib.md5(str(src).encode('utf-8'), usedforsecurity=False).hexdigest()[:16]
    return cache_dir / f'{digest}_{mtime_int}_{size}_720.jpg'


def _efmi_folder_sig(mod_path: Path, ini_rel: str, lang: str) -> tuple[int, int, int, str]:
    try:
        dir_mtime_ns = mod_path.stat().st_mtime_ns
    except OSError:
        dir_mtime_ns = -1
    ini_mtime_ns = -1
    ini_size = -1
    if ini_rel:
        ini_p = Path(ini_rel)
        if not ini_p.is_absolute():
            ini_p = mod_path / ini_p
        try:
            st = ini_p.stat()
            ini_mtime_ns = st.st_mtime_ns
            ini_size = st.st_size
        except OSError:
            pass
    return (dir_mtime_ns, ini_mtime_ns, ini_size, lang)


def matches_efmi_ignore(patterns: list[str], rel_id: str) -> bool:
    top = rel_id.replace('\\', '/').split('/', 1)[0].strip()
    if not patterns:
        return False
    cleaned = clean_efmi_folder_name(top)
    return matches_ignored_folder(patterns, top) or (cleaned != top and matches_ignored_folder(patterns, cleaned))


def is_efmi_folder_ignored(data_root: Path | None, mods_root: Path, rel_id: str) -> bool:
    return matches_efmi_ignore(list_ignored_folders(data_root, mods_root), rel_id)


def _is_disabled_rel(rel: Path) -> bool:
    return is_disabled_rel_path(rel)


def _clean_display_name(folder_name: str) -> str:
    return clean_efmi_folder_name(folder_name)


def validated_efmi_mod_path(data_root: Path | None, mods_root: Path, mod_id: str) -> Path:
    """Only a canonical ID for a mod discoverable in this root may be mutated."""
    raw = str(mod_id or '')
    rel = Path(raw)
    root = mods_root.resolve()
    if (not rel.parts or rel.anchor or '\x00' in raw or ':' in raw or '\\' in raw or '..' in rel.parts
            or rel.as_posix() != raw or raw != raw.strip()):
        raise ValueError(tr('library.errors.mod_not_found', folder=raw))
    target = root / rel
    if target.resolve() != target or not is_scanned_efmi_mod(root, rel):
        raise ValueError(tr('library.errors.mod_not_found', folder=raw))
    if is_efmi_folder_ignored(data_root, root, raw):
        raise ValueError(tr('library.errors.ignored_mod', folder=raw))
    return target


def scan_efmi_library(
    ctx: Any,
    *,
    explicit_dir: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Scan the configured EFMI Mods directory and return active/disabled mod entries."""
    mods_root = resolve_efmi_mods_dir(ctx, explicit_dir)
    if mods_root is None or not mods_root.is_dir():
        return {
            'ecosystem': 'efmi',
            'dir': '',
            'entries': [],
            'active_count': 0,
            'library_count': 0,
            'conflict_chars': [],
            'conflicts': compute_character_conflicts([]),
            'root_id': None,
            'ignored_folders': [],
        }

    data_root = getattr(ctx, 'data_root', None)
    ignored_folders = list_ignored_folders(data_root, mods_root)
    found = scan_efmi_mods_dir(mods_root, include_disabled=True)
    mods_root_id = ctx.register_dynamic_root('efmi-mods', mods_root)
    cache_dir = ctx.data_root / Work.THUMBNAILS
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_root = ctx.register_dynamic_root('thumbnails', cache_dir)
    roster = list_characters()
    display_names = {c['id']: c['display_name'] for c in roster}
    lang = current_language()

    entries: list[dict[str, Any]] = []
    active_by_char: dict[str, int] = {}
    active_count = 0
    disabled_count = 0
    cold_thumbs: list[tuple[int, Path]] = []
    live_keys: set[str] = set()

    for item in found:
        mod_path = Path(item['path']).resolve()
        try:
            rel = mod_path.relative_to(mods_root)
        except ValueError:
            continue
        if matches_efmi_ignore(ignored_folders, rel.as_posix()):
            continue
        rel_id = rel.as_posix()
        enabled = not _is_disabled_rel(rel)
        if enabled:
            active_count += 1
        else:
            disabled_count += 1

        ini_rel = str(item.get('ini') or '')
        cache_key = str(mod_path).lower()
        live_keys.add(cache_key)
        sig = _efmi_folder_sig(mod_path, ini_rel, lang)

        cached_meta: dict[str, Any] | None = None
        if not force:
            with _EFMI_CACHE_LOCK:
                hit = _EFMI_FOLDER_CACHE.get(cache_key)
                if hit is not None and hit[0] == sig:
                    cached_meta = hit[1]

        if cached_meta is None:
            try:
                char_id, det_reason = auto_detect_character(None, mod_path, roster=roster)
            except (OSError, ValueError, RuntimeError):
                char_id, det_reason = None, ''
            preview_src = find_preview_in_dir(mod_path)
            cached_meta = {
                'char_id': char_id or '',
                'det_reason': det_reason or '',
                'name': meaningful_efmi_mod_name(mod_path, stop_at=mods_root),
                'size_mb': round(dir_size_mb(mod_path), 2),
                'preview_src': str(Path(preview_src).resolve()) if preview_src else '',
            }
            with _EFMI_CACHE_LOCK:
                _EFMI_FOLDER_CACHE[cache_key] = (sig, cached_meta)

        char_id = cached_meta['char_id']
        det_reason = cached_meta['det_reason']
        char_display = display_names.get(char_id, char_id) if char_id else ''
        if enabled and normalized_character(char_id):
            active_by_char[char_id] = active_by_char.get(char_id, 0) + 1

        preview_src_str = cached_meta['preview_src']
        preview_ref = None
        preview_full = None
        if preview_src_str:
            p_src = Path(preview_src_str)
            try:
                p_stat = p_src.stat()
            except OSError:
                p_stat = None
            if p_stat is not None:
                if mods_root_id:
                    try:
                        preview_full = {
                            'rootId': mods_root_id,
                            'relativePath': p_src.relative_to(mods_root).as_posix(),
                        }
                    except ValueError:
                        pass
                thumb_dest = _efmi_thumb_dest(cache_dir, p_src, p_stat.st_size, int(p_stat.st_mtime))
                if thumb_dest.is_file() and cache_root:
                    preview_ref = {'rootId': cache_root, 'relativePath': thumb_dest.name}
                else:
                    if preview_full:
                        preview_ref = preview_full
                    if cache_root:
                        cold_thumbs.append((len(entries), p_src))

        rec = ModRecord(
            id=rel_id,
            ecosystem='efmi',
            name=cached_meta['name'],
            path=str(mod_path),
            enabled=enabled,
            char_id=char_id,
            char_display=char_display,
            size_mb=cached_meta['size_mb'],
            preview=preview_ref,
            preview_full=preview_full,
            switch_count=0,
            managed=True,
            in_active_dir=enabled,
            meta={
                'folder_name': mod_path.name,
                'rel_id': rel_id,
                'ini': ini_rel,
                'detection_reason': det_reason,
                'ancestor_disabled': enabled is False
                and not mod_path.name.lower().startswith('disabled'),
            },
        )
        entries.append(rec.to_dict())

    if cold_thumbs and cache_root:
        def _build_thumb(task: tuple[int, Path]) -> tuple[int, Path | None]:
            idx, src_p = task
            return idx, make_thumbnail(ctx, src_p)

        with ThreadPoolExecutor(max_workers=min(4, len(cold_thumbs)), thread_name_prefix='efmi-thumb') as pool:
            for idx, thumb in pool.map(_build_thumb, cold_thumbs):
                if thumb:
                    entries[idx]['preview'] = {'rootId': cache_root, 'relativePath': thumb.name}

    root_prefix = str(mods_root).lower()
    with _EFMI_CACHE_LOCK:
        stale = [k for k in _EFMI_FOLDER_CACHE if k.startswith(root_prefix) and k not in live_keys]
        for k in stale:
            _EFMI_FOLDER_CACHE.pop(k, None)

    if data_root is not None and entries:
        meta_by_key = ensure_imported_at_batch(
            data_root,
            [
                {'ecosystem': 'efmi', 'path': e['path'], 'id': e['id'], 'origin': 'local'}
                for e in entries
            ],
        )
        for e in entries:
            mrec = meta_by_key.get(logical_mod_key('efmi', e['path'], e['id'])) or {}
            ts = float(mrec.get('imported_at') or 0.0)
            e['imported_at'] = ts
            emeta = e.setdefault('meta', {})
            emeta['imported_at'] = ts
            emeta['imported_at_iso'] = format_timestamp(ts)
            emeta['origin'] = str(mrec.get('origin') or 'local')
            emeta['note'] = str(mrec.get('note') or '')
            emeta['tags'] = list(mrec.get('tags') or [])

    conflict_chars = sorted(cid for cid, cnt in active_by_char.items() if cnt > 1)
    entries.sort(key=lambda e: (not e['enabled'], e['name'].lower()))
    return {
        'ecosystem': 'efmi',
        'dir': str(mods_root),
        'entries': entries,
        'active_count': active_count,
        'library_count': disabled_count,
        'conflict_chars': conflict_chars,
        'conflicts': compute_character_conflicts(entries, id_key='id', active_key='enabled'),
        'root_id': mods_root_id,
        'ignored_folders': ignored_folders,
    }


def set_efmi_mod_enabled(
    ctx: Any,
    mod_id: str,
    enabled: bool,
    *,
    explicit_dir: str | None = None,
) -> dict[str, Any]:
    """Enable or disable an EFMI mod folder by toggling its ``DISABLED `` prefix."""
    mods_root = resolve_efmi_mods_dir(ctx, explicit_dir)
    if mods_root is None or not mods_root.is_dir():
        raise ValueError('EFMI Mods directory is not configured')
    with LIBRARY_MUTATION_LOCK:
        target = validated_efmi_mod_path(ctx.data_root, mods_root, mod_id)
        rel = target.relative_to(mods_root)
        parent_disabled = any(bool(_DISABLED_PREFIX_RE.match(p)) for p in rel.parts[:-1])
        if enabled and parent_disabled:
            raise ValueError(
                'This mod sits inside a DISABLED parent folder; '
                'enable or move the parent folder first.'
            )

        base_name = _clean_display_name(target.name)
        if base_name in ('.', '..'):
            raise ValueError(tr('library.errors.mod_not_found', folder=mod_id))
        desired_name = base_name if enabled else f'DISABLED {base_name}'
        if target.name == desired_name:
            return {'id': rel.as_posix(), 'enabled': enabled, 'path': str(target)}
        dest = target.with_name(desired_name)
        if dest.exists():
            dest = unique_dest(target.parent, desired_name)
        if is_efmi_folder_ignored(ctx.data_root, mods_root, dest.relative_to(mods_root).as_posix()):
            raise ValueError(tr('library.errors.ignored_mod', folder=dest.name))
        try:
            target.rename(dest)
        except PermissionError as exc:
            raise RuntimeError('Cannot rename EFMI mod folder while files are in use.') from exc
        new_rel = dest.relative_to(mods_root).as_posix()
        return {
            'id': new_rel,
            'previousId': rel.as_posix(),
            'enabled': enabled,
            'path': str(dest),
        }


def delete_efmi_mod(ctx: Any, mod_id: str, *, explicit_dir: str | None = None) -> str:
    """Delete an EFMI mod folder under ``mods_root``."""
    mods_root = resolve_efmi_mods_dir(ctx, explicit_dir)
    if mods_root is None or not mods_root.is_dir():
        raise ValueError('EFMI Mods directory is not configured')
    with LIBRARY_MUTATION_LOCK:
        target = validated_efmi_mod_path(ctx.data_root, mods_root, mod_id)
        shutil.rmtree(target)
        return mod_id


def import_efmi_mod(
    ctx: Any,
    source_path: Path,
    *,
    overwrite: bool = False,
    explicit_dir: str | None = None,
    move_source: bool = False,
) -> list[str]:
    """Deploy an EFMI mod folder or archive directly into the XXMI EFMI Mods directory."""
    if explicit_dir:
        Path(explicit_dir).expanduser().mkdir(parents=True, exist_ok=True)
    mods_root = resolve_efmi_mods_dir(ctx, explicit_dir)
    if mods_root is None:
        raise ValueError('EFMI Mods directory is not configured; set efmi_mods_dir first')
    mods_root.mkdir(parents=True, exist_ok=True)
    src = Path(source_path).resolve()
    if not src.exists():
        raise FileNotFoundError(f'EFMI import source not found: {src}')

    imported: list[str] = []
    with LIBRARY_MUTATION_LOCK:
        def _install_dir(
            mod_dir: Path,
            preferred_name: str | None = None,
            tree_root: Path | None = None,
            *,
            do_move: bool = False,
        ) -> Path:
            name = _clean_display_name(preferred_name or mod_dir.name)
            if not name or name in ('.', '..') or Path(name).name != name or ':' in name or '\\' in name:
                raise ValueError(tr('library.errors.mod_not_found', folder=name))
            dest = mods_root / name
            if is_efmi_folder_ignored(ctx.data_root, mods_root, name):
                raise ValueError(tr('library.errors.ignored_mod', folder=name))
            if dest.exists():
                if overwrite:
                    validated_efmi_mod_path(ctx.data_root, mods_root, name)
                    if mod_dir.is_relative_to(dest):
                        raise ValueError(f'Cannot overwrite the import source: {mod_dir}')
                    shutil.rmtree(dest)
                else:
                    dest = unique_dest(mods_root, name)
                    if is_efmi_folder_ignored(ctx.data_root, mods_root, dest.name):
                        raise ValueError(tr('library.errors.ignored_mod', folder=dest.name))
            anc_prev: Path | None = None
            if tree_root is not None and not find_preview_in_dir(mod_dir):
                cur_anc = mod_dir.parent
                tree_res = tree_root.resolve()
                while cur_anc == tree_res or tree_res in cur_anc.parents:
                    found_prev = find_preview_in_dir(cur_anc)
                    if found_prev is not None:
                        anc_prev = found_prev
                        break
                    if cur_anc == tree_res:
                        break
                    cur_anc = cur_anc.parent
            if do_move:
                shutil.move(str(mod_dir), str(dest))
            else:
                shutil.copytree(mod_dir, dest)
            (dest / '.studio-staged').unlink(missing_ok=True)
            if anc_prev is not None and not find_preview_in_dir(dest) and anc_prev.is_file():
                shutil.copy2(anc_prev, dest / f'preview{anc_prev.suffix.lower()}')
            record_mod_import(getattr(ctx, 'data_root', None), 'efmi', dest, origin='imported')
            imported.append(str(dest))
            return dest

        if src.is_dir():
            if looks_like_efmi_character_mod(src) is not None:
                _install_dir(src, preferred_name=meaningful_efmi_mod_name(src), do_move=move_source)
            else:
                nested = scan_efmi_mods_dir(src, include_disabled=True)
                if not nested:
                    raise ValueError(f'No EFMI mod found in directory: {src}')
                src_mods = [Path(item['path']) for item in nested]
                if not move_source:
                    dst_mods = [
                        _install_dir(
                            p,
                            preferred_name=meaningful_efmi_mod_name(
                                p, stop_at=src, fallback=src.name if len(src_mods) == 1 else ''
                            ),
                            tree_root=src,
                            do_move=False,
                        )
                        for p in src_mods
                    ]
                    preserve_shared_namespace_assets(src, src_mods, target_mod_dirs=dst_mods)
                else:
                    # Staged trees already ran preserve_shared_namespace_assets during classification.
                    for p in src_mods:
                        _install_dir(
                            p,
                            preferred_name=meaningful_efmi_mod_name(
                                p, stop_at=src, fallback=src.name if len(src_mods) == 1 else ''
                            ),
                            tree_root=src,
                            do_move=True,
                        )
                    shutil.rmtree(src, ignore_errors=True)
        elif src.is_file() and src.suffix.lower() in ('.zip', '.7z', '.rar'):
            # Extract into a same-volume temp dir inside mods_root so moves are O(1) renames.
            with tempfile.TemporaryDirectory(prefix='.efmi-import-', dir=mods_root) as td:
                probe = Path(td)
                safe_extract_archive(src, probe)
                if looks_like_efmi_character_mod(probe) is not None:
                    _install_dir(probe, preferred_name=src.stem, do_move=True)
                else:
                    nested = scan_efmi_mods_dir(probe, include_disabled=True)
                    if not nested:
                        raise ValueError(f'No EFMI mod found in archive: {src.name}')
                    src_mods = [Path(item['path']) for item in nested]
                    preserve_shared_namespace_assets(probe, src_mods)
                    for p in src_mods:
                        preferred = meaningful_efmi_mod_name(
                            p,
                            stop_at=probe,
                            fallback=src.stem if len(src_mods) == 1 else '',
                        )
                        _install_dir(p, preferred_name=preferred, tree_root=probe, do_move=True)
        else:
            raise ValueError(f'Unsupported EFMI import source: {src}')
    return imported
