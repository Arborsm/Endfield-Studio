"""BEM mod library scanning, runtime.ini enable/disable (with character exclusivity), options & import."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import shutil
import threading
import zipfile
from pathlib import Path
from typing import Any

from studio.core.characters import list_characters
from studio.core.mod_library.meta_store import (
    ensure_imported_at_batch,
    format_timestamp,
    logical_mod_key,
    record_mod_import,
)
from studio.core.mod_profiles import compute_character_conflicts, normalized_character
from studio.ecosystems.base import ModRecord, make_thumbnail_from_bytes
from studio.ecosystems.bem.reader import (
    BemFormatError,
    classify_bem_file,
    read_bem_summary,
)
from studio.ecosystems.bem.runtime import patch_runtime_ini, read_runtime_ini, resolve_bem_root
from studio.paths import Work

_BEM_MUTATION_LOCK = threading.Lock()
_BEM_CACHE_LOCK = threading.Lock()
# Maps normalized path -> (mtime_ns, size, summary_without_preview_bytes)
_BEM_SUMMARY_CACHE: dict[str, tuple[int, int, dict[str, Any]]] = {}


def _bem_thumb_dest(cache_dir: Path, bem_file: Path, size: int, mtime_int: int) -> Path:
    cache_key = f'bem|{bem_file}|{size}|{mtime_int}'
    digest = hashlib.md5(cache_key.encode('utf-8'), usedforsecurity=False).hexdigest()[:20]
    return cache_dir / f'mem_{digest}_720.jpg'


def _invalidate_bem_cache(bem_file: Path | None = None) -> None:
    with _BEM_CACHE_LOCK:
        if bem_file is None:
            _BEM_SUMMARY_CACHE.clear()
        else:
            _BEM_SUMMARY_CACHE.pop(str(bem_file.resolve()).lower(), None)


def _character_display_map() -> dict[str, tuple[str, str]]:
    """Map ``chr_XXXX_internal`` and ``id`` -> ``(char_id, display_name)``."""
    out: dict[str, tuple[str, str]] = {}
    for entry in list_characters():
        cid = str(entry.get('id') or '')
        internal = str(entry.get('internal') or '')
        disp = str(entry.get('display_name') or cid)
        if internal:
            out[internal.casefold()] = (cid, disp)
        if cid:
            out[cid.casefold()] = (cid, disp)
    return out


def _discover_bem_files(bem_root: Path) -> list[Path]:
    found: list[Path] = []
    seen: set[str] = set()
    for base in (bem_root / 'packages', bem_root):
        if not base.is_dir():
            continue
        for p in sorted(base.glob('*.bem'), key=lambda x: x.name.lower()):
            if not p.is_file():
                continue
            rp = str(p.resolve()).lower()
            if rp not in seen:
                seen.add(rp)
                found.append(p.resolve())
    return found


def scan_bem_library(ctx: Any, *, explicit_dir: str | None = None, force: bool = False) -> dict[str, Any]:
    bem_root, is_live = resolve_bem_root(ctx, explicit=explicit_dir, create_local_fallback=False)
    if bem_root is None or not bem_root.is_dir():
        return {
            'ecosystem': 'bem',
            'dir': '',
            'isLiveBeDir': False,
            'entries': [],
            'active_count': 0,
            'library_count': 0,
            'conflict_chars': [],
            'conflicts': compute_character_conflicts([]),
            'root_id': None,
        }

    ini_path = bem_root / 'runtime.ini'
    ini_data = read_runtime_ini(ini_path)
    char_map = _character_display_map()

    cache_dir = ctx.data_root / Work.THUMBNAILS
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_root = ctx.register_dynamic_root('thumbnails', cache_dir)
    bem_root_id = ctx.register_dynamic_root('bem-mods', bem_root)

    entries: list[dict[str, Any]] = []
    active_by_char: dict[str, int] = {}
    active_count = 0
    disabled_count = 0
    cold_thumbs: list[tuple[int, str, bytes]] = []
    bem_files = _discover_bem_files(bem_root)
    live_keys: set[str] = set()

    for bem_file in bem_files:
        cache_key = str(bem_file).lower()
        live_keys.add(cache_key)
        try:
            st = bem_file.stat()
        except OSError:
            continue
        sig = (st.st_mtime_ns, st.st_size)
        thumb_dest = _bem_thumb_dest(cache_dir, bem_file, st.st_size, int(st.st_mtime))
        thumb_cached = thumb_dest.is_file()

        summary: dict[str, Any] | None = None
        preview_bytes: bytes | None = None
        if not force:
            with _BEM_CACHE_LOCK:
                cached = _BEM_SUMMARY_CACHE.get(cache_key)
                if cached is not None and cached[0] == sig[0] and cached[1] == sig[1]:
                    summary = cached[2]

        # Skip Zstd preview decompression whenever the thumbnail is already cached on disk.
        need_preview = bool(cache_root) and not thumb_cached
        if summary is None or (need_preview and not summary.get('error')):
            if summary is None or summary.get('_has_preview', True):
                try:
                    raw_summary = read_bem_summary(bem_file, include_preview_bytes=need_preview)
                except BemFormatError as exc:
                    raw_summary = {
                        'path': str(bem_file),
                        'package_id': bem_file.stem,
                        'name': bem_file.stem,
                        'author': '',
                        'version': '',
                        'format_version': 'invalid',
                        'character_id': '',
                        'capabilities': [],
                        'appearances': [],
                        'option_groups': [],
                        'parameter_count': 0,
                        'driver_count': 0,
                        'drivers': [],
                        'size_mb': round(st.st_size / (1024 * 1024), 2),
                        'preview_bytes': None,
                        'error': str(exc)[:160],
                    }
                preview_bytes = raw_summary.pop('preview_bytes', None)
                if need_preview and not preview_bytes:
                    raw_summary['_has_preview'] = False
                elif preview_bytes:
                    raw_summary['_has_preview'] = True
                summary = raw_summary
                with _BEM_CACHE_LOCK:
                    _BEM_SUMMARY_CACHE[cache_key] = (sig[0], sig[1], summary)

        pkg_id = summary['package_id']
        sec_name = f'Mod.{pkg_id}'
        sec = ini_data.get(sec_name) or {}
        enabled = str(sec.get('enabled', 'false')).strip().lower() in ('1', 'true', 'yes', 'on')
        if enabled:
            active_count += 1
        else:
            disabled_count += 1

        raw_chr = summary.get('character_id') or ''
        char_id, char_display = char_map.get(raw_chr.casefold(), (raw_chr, raw_chr))
        if enabled and normalized_character(char_id):
            active_by_char[char_id] = active_by_char.get(char_id, 0) + 1

        preview_ref = None
        if thumb_cached and cache_root:
            preview_ref = {'rootId': cache_root, 'relativePath': thumb_dest.name}
        elif preview_bytes and cache_root:
            cold_thumbs.append((len(entries), f'bem|{bem_file}|{st.st_size}|{int(st.st_mtime)}', preview_bytes))
        if preview_ref is None and char_id:
            icon_name = f'{char_id}.png'
            if (ctx.resource_root / 'assets' / 'character_icons' / icon_name).is_file():
                preview_ref = ctx.roots.ref('resource', 'assets', 'character_icons', icon_name)

        minor = 0
        try:
            minor = int(str(summary['format_version']).split('.')[1])
        except (IndexError, ValueError, TypeError, KeyError):
            minor = 0

        rec = ModRecord(
            id=pkg_id,
            ecosystem='bem',
            name=summary['name'],
            path=str(bem_file),
            enabled=enabled,
            char_id=char_id,
            char_display=char_display,
            size_mb=float(summary['size_mb']),
            preview=preview_ref,
            preview_full=preview_ref,
            switch_count=len(summary.get('option_groups') or []) or (len(summary.get('appearances') or []) if len(summary.get('appearances') or []) > 1 else 0),
            managed=True,
            in_active_dir=enabled,
            meta={
                'package_id': pkg_id,
                'character_id': raw_chr,
                'author': summary.get('author', ''),
                'version': summary.get('version', ''),
                'format_version': summary.get('format_version', '1.0'),
                'capabilities': summary.get('capabilities') or [],
                'appearances': summary.get('appearances') or [],
                'option_groups': summary.get('option_groups') or [],
                'default_appearance_id': summary.get('default_appearance_id', ''),
                'selected_options': sec.get('options' if minor > 0 else 'appearance', ''),
                'parameters_saved': sec.get('parameters_saved', ''),
                'driver_hotkeys': sec.get('driver_hotkeys', ''),
                'parameter_count': int(summary.get('parameter_count') or 0),
                'driver_count': int(summary.get('driver_count') or 0),
                'drivers': summary.get('drivers') or [],
                'error': summary.get('error', ''),
            },
        )
        entries.append(rec.to_dict())

    if cold_thumbs and cache_root:
        def _build_thumb(task: tuple[int, str, bytes]) -> tuple[int, Path | None]:
            idx, tkey, raw = task
            return idx, make_thumbnail_from_bytes(ctx, tkey, raw)

        with ThreadPoolExecutor(max_workers=min(4, len(cold_thumbs)), thread_name_prefix='bem-thumb') as pool:
            for idx, thumb in pool.map(_build_thumb, cold_thumbs):
                if thumb:
                    ref = {'rootId': cache_root, 'relativePath': thumb.name}
                    entries[idx]['preview'] = ref
                    entries[idx]['preview_full'] = ref

    # Prune stale cache entries for files no longer in this root only when scanning the live dir.
    root_prefix = str(bem_root).lower()
    with _BEM_CACHE_LOCK:
        stale = [k for k in _BEM_SUMMARY_CACHE if k.startswith(root_prefix) and k not in live_keys]
        for k in stale:
            _BEM_SUMMARY_CACHE.pop(k, None)

    data_root = getattr(ctx, 'data_root', None)
    if data_root is not None and entries:
        meta_by_key = ensure_imported_at_batch(
            data_root,
            [
                {'ecosystem': 'bem', 'path': e['path'], 'id': e['id'], 'origin': 'local'}
                for e in entries
            ],
        )
        for e in entries:
            mrec = meta_by_key.get(logical_mod_key('bem', e['path'], e['id'])) or {}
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
        'ecosystem': 'bem',
        'dir': str(bem_root),
        'isLiveBeDir': is_live,
        'entries': entries,
        'active_count': active_count,
        'library_count': disabled_count,
        'conflict_chars': conflict_chars,
        'conflicts': compute_character_conflicts(entries, id_key='id', active_key='enabled'),
        'root_id': bem_root_id,
    }


def _read_bem_summary_cached(bem_file: Path) -> dict[str, Any]:
    cache_key = str(bem_file).lower()
    st = bem_file.stat()
    with _BEM_CACHE_LOCK:
        cached = _BEM_SUMMARY_CACHE.get(cache_key)
        if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return cached[2]
    summary = read_bem_summary(bem_file, include_preview_bytes=False)
    summary.pop('preview_bytes', None)
    with _BEM_CACHE_LOCK:
        _BEM_SUMMARY_CACHE[cache_key] = (st.st_mtime_ns, st.st_size, summary)
    return summary


def set_bem_mod_enabled(
    ctx: Any,
    package_id: str,
    enabled: bool,
    *,
    exclusive_per_character: bool = True,
    explicit_dir: str | None = None,
) -> dict[str, Any]:
    """Enable/disable a BEM package in ``runtime.ini``, enforcing BE's single-package-per-character rule."""
    bem_root, _ = resolve_bem_root(ctx, explicit=explicit_dir, create_local_fallback=True)
    assert bem_root is not None
    ini_path = bem_root / 'runtime.ini'
    need_peers = bool(enabled and exclusive_per_character)
    with _BEM_MUTATION_LOCK:
        target_file: Path | None = None
        target_summary: dict[str, Any] | None = None
        all_summaries: dict[str, tuple[Path, dict[str, Any]]] = {}
        for f in _discover_bem_files(bem_root):
            try:
                s = _read_bem_summary_cached(f)
            except (BemFormatError, OSError):
                continue
            if need_peers:
                all_summaries[s['package_id']] = (f, s)
            if s['package_id'] == package_id:
                target_file = f
                target_summary = s
                if not need_peers:
                    break
        if target_file is None or target_summary is None:
            raise FileNotFoundError(f'BEM package not found: {package_id}')

        rel_pkg = target_file.relative_to(bem_root).as_posix()
        updates: dict[str, dict[str, str | None]] = {}
        disabled_peers: list[str] = []

        ini_data = read_runtime_ini(ini_path) if need_peers or (
            enabled and target_summary.get('default_appearance_id') and not target_summary.get('option_groups')
        ) else {}

        target_chr = normalized_character(target_summary.get('character_id'))
        if need_peers and target_chr:
            for peer_id, (_pf, ps) in all_summaries.items():
                if peer_id == package_id:
                    continue
                if (ps.get('character_id') or '').casefold() == target_chr:
                    peer_sec = f'Mod.{peer_id}'
                    if str((ini_data.get(peer_sec) or {}).get('enabled', 'false')).lower() in ('1', 'true', 'yes', 'on'):
                        updates[peer_sec] = {'enabled': 'false'}
                        disabled_peers.append(peer_id)

        sec_patch: dict[str, str | None] = {
            'enabled': 'true' if enabled else 'false',
            'package': rel_pkg,
        }
        if enabled and target_summary.get('default_appearance_id') and not target_summary.get('option_groups'):
            existing = ini_data.get(f'Mod.{package_id}') or {}
            if not existing.get('appearance'):
                sec_patch['appearance'] = target_summary['default_appearance_id']

        updates[f'Mod.{package_id}'] = sec_patch
        patch_runtime_ini(ini_path, updates)
        return {'packageId': package_id, 'enabled': enabled, 'disabledPeers': disabled_peers}


def set_bem_mods_enabled_batch(
    ctx: Any,
    desired: dict[str, bool],
    *,
    explicit_dir: str | None = None,
) -> tuple[list[str], list[str]]:
    """Apply multiple BEM enable/disable changes in a single ``patch_runtime_ini`` call."""
    bem_root, _ = resolve_bem_root(ctx, explicit=explicit_dir, create_local_fallback=True)
    assert bem_root is not None
    ini_path = bem_root / 'runtime.ini'
    activated: list[str] = []
    deactivated: list[str] = []
    with _BEM_MUTATION_LOCK:
        ini_data = read_runtime_ini(ini_path)
        updates: dict[str, dict[str, str | None]] = {}
        for f in _discover_bem_files(bem_root):
            try:
                s = _read_bem_summary_cached(f)
            except (BemFormatError, OSError):
                continue
            pkg_id = s['package_id']
            if pkg_id not in desired:
                continue
            want_on = bool(desired[pkg_id])
            sec_name = f'Mod.{pkg_id}'
            existing = ini_data.get(sec_name) or {}
            is_on = str(existing.get('enabled', 'false')).strip().lower() in ('1', 'true', 'yes', 'on')
            if is_on == want_on:
                continue
            patch: dict[str, str | None] = {
                'enabled': 'true' if want_on else 'false',
                'package': f.relative_to(bem_root).as_posix(),
            }
            if want_on and s.get('default_appearance_id') and not s.get('option_groups'):
                if not existing.get('appearance'):
                    patch['appearance'] = s['default_appearance_id']
            updates[sec_name] = patch
            if want_on:
                activated.append(pkg_id)
            else:
                deactivated.append(pkg_id)
        if updates:
            patch_runtime_ini(ini_path, updates)
    return activated, deactivated


def save_bem_mod_selection(
    ctx: Any,
    package_id: str,
    *,
    appearance: str | None = None,
    options: str | None = None,
    driver_hotkeys: str | None = None,
    explicit_dir: str | None = None,
) -> dict[str, Any]:
    bem_root, _ = resolve_bem_root(ctx, explicit=explicit_dir, create_local_fallback=True)
    assert bem_root is not None
    ini_path = bem_root / 'runtime.ini'
    patch: dict[str, str | None] = {}
    if appearance is not None:
        patch['appearance'] = appearance
    if options is not None:
        patch['options'] = options
    if driver_hotkeys is not None:
        patch['driver_hotkeys'] = driver_hotkeys
    if not patch:
        return {'packageId': package_id, 'updated': False}
    with _BEM_MUTATION_LOCK:
        patch_runtime_ini(ini_path, {f'Mod.{package_id}': patch})
    return {'packageId': package_id, 'updated': True}


def delete_bem_mod(ctx: Any, package_id: str, *, explicit_dir: str | None = None) -> str:
    bem_root, _ = resolve_bem_root(ctx, explicit=explicit_dir, create_local_fallback=False)
    if bem_root is None:
        raise FileNotFoundError(f'BEM directory not found for {package_id}')
    ini_path = bem_root / 'runtime.ini'
    with _BEM_MUTATION_LOCK:
        removed = False
        for f in _discover_bem_files(bem_root):
            try:
                s = read_bem_summary(f)
                pid = s['package_id']
            except BemFormatError:
                pid = f.stem
            if pid == package_id:
                f.unlink()
                _invalidate_bem_cache(f)
                removed = True
                break
        if not removed:
            raise FileNotFoundError(f'BEM package not found: {package_id}')
        if ini_path.is_file():
            patch_runtime_ini(ini_path, {}, remove_sections={f'Mod.{package_id}'})
    return package_id


def import_bem_source(
    ctx: Any,
    source_path: Path,
    *,
    overwrite: bool = False,
    auto_enable: bool = False,
    explicit_dir: str | None = None,
) -> list[dict[str, Any]]:
    """Import a ``.bem`` file, BEM-ZIP, or BEM bundle ZIP into the BE packages folder."""
    bem_root, _ = resolve_bem_root(ctx, explicit=explicit_dir, create_local_fallback=True)
    assert bem_root is not None
    pkg_dir = bem_root / 'packages'
    pkg_dir.mkdir(parents=True, exist_ok=True)
    ini_path = bem_root / 'runtime.ini'
    src = Path(source_path).resolve()
    kind = classify_bem_file(src)
    if kind is None:
        raise ValueError(f'Not a valid BEM package or bundle: {src.name}')

    imported: list[dict[str, Any]] = []
    with _BEM_MUTATION_LOCK:
        def _register_bem(dest_file: Path, *, summary: dict[str, Any] | None = None) -> None:
            if summary is None:
                summary = read_bem_summary(dest_file, include_preview_bytes=False)
            pkg_id = summary['package_id']
            final_dest = pkg_dir / f'{pkg_id}.bem'
            if dest_file.resolve() != final_dest.resolve():
                if final_dest.exists() and not overwrite:
                    stem = pkg_id
                    idx = 2
                    while (pkg_dir / f'{stem}_{idx}.bem').exists():
                        idx += 1
                    final_dest = pkg_dir / f'{stem}_{idx}.bem'
                shutil.move(str(dest_file), str(final_dest))
            _invalidate_bem_cache(final_dest)
            rel_pkg = final_dest.relative_to(bem_root).as_posix()
            patch_runtime_ini(ini_path, {
                f'Mod.{pkg_id}': {
                    'enabled': 'true' if auto_enable else 'false',
                    'package': rel_pkg,
                },
            })
            record_mod_import(getattr(ctx, 'data_root', None), 'bem', final_dest, origin='imported')
            imported.append({'packageId': pkg_id, 'path': str(final_dest), 'name': summary['name']})

        if kind == 'bem':
            summary = read_bem_summary(src, include_preview_bytes=False)
            dest = pkg_dir / f"{summary['package_id']}.bem"
            if dest.exists() and not overwrite:
                idx = 2
                while (pkg_dir / f"{summary['package_id']}_{idx}.bem").exists():
                    idx += 1
                dest = pkg_dir / f"{summary['package_id']}_{idx}.bem"
            shutil.copy2(src, dest)
            _register_bem(dest, summary=summary)
        elif kind == 'bem_bundle':
            with zipfile.ZipFile(src, 'r') as zf:
                for info in zf.infolist():
                    if info.is_dir() or not info.filename.lower().endswith('.bem'):
                        continue
                    tmp_dest = pkg_dir / f'.import-{Path(info.filename).name}'
                    tmp_dest.write_bytes(zf.read(info))
                    _register_bem(tmp_dest)
        elif kind == 'bem_zip':
            # Copy BEM-ZIP as-is if BemConverter isn't available, or pack via BemConverter if present.
            dest = pkg_dir / (src.stem + '.bem')
            shutil.copy2(src, dest)
            summary = read_bem_summary(src)
            pkg_id = summary['package_id']
            patch_runtime_ini(ini_path, {
                f'Mod.{pkg_id}': {
                    'enabled': 'true' if auto_enable else 'false',
                    'package': dest.relative_to(bem_root).as_posix(),
                },
            })
            record_mod_import(getattr(ctx, 'data_root', None), 'bem', dest, origin='imported')
            imported.append({'packageId': pkg_id, 'path': str(dest), 'name': summary['name']})
    return imported
