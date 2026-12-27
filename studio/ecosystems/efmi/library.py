"""EFMI / XXMI Mods directory scanning and DISABLED-prefix lifecycle management."""
from __future__ import annotations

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
from studio.core.mod_library.efmi_scan import looks_like_efmi_character_mod
from studio.core.mod_library.efmi_scan import meaningful_efmi_mod_name
from studio.core.mod_library.efmi_scan import preserve_shared_namespace_assets
from studio.core.mod_library.efmi_scan import scan_efmi_mods_dir
from studio.core.mod_library.importer import safe_extract_archive
from studio.core.mod_library.importer import unique_dest
from studio.core.mod_library.prefs import is_folder_ignored
from studio.core.mod_library.prefs import list_ignored_folders
from studio.core.mod_library.scanner import dir_size_mb
from studio.core.mod_library.scanner import find_preview_in_dir
from studio.ecosystems.base import ModRecord
from studio.ecosystems.base import make_thumbnail
from studio.ecosystems.efmi.runtime import resolve_efmi_mods_dir
from studio.i18n import tr
from studio.paths import Work

_EFMI_MUTATION_LOCK = threading.Lock()
_DISABLED_PREFIX_RE = re.compile(r'^disabled[\s_-]*', re.IGNORECASE)


def _efmi_ignore_name(rel_or_name: str) -> str:
    """Return the scan-root-level folder name for an EFMI mod path/id."""
    raw = str(rel_or_name or '').replace('\\', '/').strip('/')
    return raw.split('/', 1)[0].strip() if raw else ''


def is_efmi_folder_ignored(data_root: Path | None, mods_root: Path, rel_or_name: str) -> bool:
    """True when the top-level folder under ``mods_root`` is in the EFMI ignore list.

    EFMI folders may carry a ``DISABLED `` prefix that is toggled when a mod is
    enabled/disabled, so matching is done against both the raw and cleaned name.
    """
    name = _efmi_ignore_name(rel_or_name)
    if not name:
        return False
    if is_folder_ignored(data_root, mods_root, name):
        return True
    cleaned = clean_efmi_folder_name(name)
    return bool(cleaned) and cleaned != name and is_folder_ignored(data_root, mods_root, cleaned)


def _is_disabled_rel(rel: Path) -> bool:
    return is_disabled_rel_path(rel)


def _clean_display_name(folder_name: str) -> str:
    return clean_efmi_folder_name(folder_name)


def _resolve_mod_path(mods_root: Path, mod_id: str) -> Path:
    raw = str(mod_id or '').strip().replace('\\', '/')
    if not raw or raw.startswith('/') or '..' in Path(raw).parts or ':' in raw:
        raise ValueError(f'invalid EFMI mod id: {mod_id}')
    target = (mods_root / raw).resolve()
    try:
        target.relative_to(mods_root.resolve())
    except ValueError as exc:
        raise ValueError('EFMI mod path escapes mods directory') from exc
    return target


def scan_efmi_library(
    ctx: Any,
    *,
    explicit_dir: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Scan the configured EFMI Mods directory and return active/disabled mod entries."""
    del force
    mods_root = resolve_efmi_mods_dir(ctx, explicit_dir)
    if mods_root is None or not mods_root.is_dir():
        return {
            'ecosystem': 'efmi',
            'dir': '',
            'entries': [],
            'active_count': 0,
            'library_count': 0,
            'conflict_chars': [],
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
    roster = {c['id']: c['display_name'] for c in list_characters()}

    entries: list[dict[str, Any]] = []
    active_by_char: dict[str, int] = {}
    active_count = 0
    disabled_count = 0

    for item in found:
        mod_path = Path(item['path']).resolve()
        try:
            rel = mod_path.relative_to(mods_root)
        except ValueError:
            continue
        if is_efmi_folder_ignored(data_root, mods_root, rel.as_posix()):
            continue
        rel_id = rel.as_posix()
        enabled = not _is_disabled_rel(rel)
        if enabled:
            active_count += 1
        else:
            disabled_count += 1

        try:
            char_id, det_reason = auto_detect_character(None, mod_path)
        except (OSError, ValueError, RuntimeError):
            char_id, det_reason = None, ''
        char_id = char_id or ''
        char_display = roster.get(char_id, char_id) if char_id else ''
        if enabled and char_id and char_id != 'other':
            active_by_char[char_id] = active_by_char.get(char_id, 0) + 1

        preview_src = find_preview_in_dir(mod_path)
        preview_ref = None
        preview_full = None
        if preview_src:
            p_src = Path(preview_src).resolve()
            if mods_root_id and p_src.is_file():
                try:
                    preview_full = {
                        'rootId': mods_root_id,
                        'relativePath': p_src.relative_to(mods_root).as_posix(),
                    }
                except ValueError:
                    pass
            thumb = make_thumbnail(ctx, p_src)
            if thumb and cache_root:
                preview_ref = {'rootId': cache_root, 'relativePath': thumb.name}
            elif preview_full:
                preview_ref = preview_full

        rec = ModRecord(
            id=rel_id,
            ecosystem='efmi',
            name=meaningful_efmi_mod_name(mod_path, stop_at=mods_root),
            path=str(mod_path),
            enabled=enabled,
            char_id=char_id,
            char_display=char_display,
            size_mb=round(dir_size_mb(mod_path), 2),
            preview=preview_ref,
            preview_full=preview_full,
            switch_count=0,
            managed=True,
            in_active_dir=enabled,
            meta={
                'folder_name': mod_path.name,
                'rel_id': rel_id,
                'ini': item.get('ini', ''),
                'detection_reason': det_reason or '',
                'ancestor_disabled': enabled is False
                and not mod_path.name.lower().startswith('disabled'),
            },
        )
        entries.append(rec.to_dict())

    conflict_chars = sorted(cid for cid, cnt in active_by_char.items() if cnt > 1)
    entries.sort(key=lambda e: (not e['enabled'], e['name'].lower()))
    return {
        'ecosystem': 'efmi',
        'dir': str(mods_root),
        'entries': entries,
        'active_count': active_count,
        'library_count': disabled_count,
        'conflict_chars': conflict_chars,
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
    with _EFMI_MUTATION_LOCK:
        target = _resolve_mod_path(mods_root, mod_id)
        if not target.is_dir():
            raise FileNotFoundError(f'EFMI mod folder not found: {mod_id}')
        rel = target.relative_to(mods_root)
        if is_efmi_folder_ignored(getattr(ctx, 'data_root', None), mods_root, rel.as_posix()):
            raise ValueError(tr('library.errors.ignored_mod', folder=rel.as_posix()))
        parent_disabled = any(bool(_DISABLED_PREFIX_RE.match(p)) for p in rel.parts[:-1])
        if enabled and parent_disabled:
            raise ValueError(
                'This mod sits inside a DISABLED parent folder; '
                'enable or move the parent folder first.'
            )

        base_name = _clean_display_name(target.name)
        desired_name = base_name if enabled else f'DISABLED {base_name}'
        if target.name == desired_name:
            return {'id': rel.as_posix(), 'enabled': enabled, 'path': str(target)}
        dest = target.with_name(desired_name)
        if dest.exists():
            dest = unique_dest(target.parent, desired_name)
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
    with _EFMI_MUTATION_LOCK:
        target = _resolve_mod_path(mods_root, mod_id)
        if not target.is_dir() or target == mods_root:
            raise FileNotFoundError(f'EFMI mod folder not found: {mod_id}')
        rel = target.relative_to(mods_root)
        if is_efmi_folder_ignored(getattr(ctx, 'data_root', None), mods_root, rel.as_posix()):
            raise ValueError(tr('library.errors.ignored_mod', folder=rel.as_posix()))
        shutil.rmtree(target)
        return mod_id


def import_efmi_mod(
    ctx: Any,
    source_path: Path,
    *,
    overwrite: bool = False,
    explicit_dir: str | None = None,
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
    with _EFMI_MUTATION_LOCK:
        def _install_dir(
            mod_dir: Path,
            preferred_name: str | None = None,
            tree_root: Path | None = None,
        ) -> Path:
            name = _clean_display_name(preferred_name or mod_dir.name)
            dest = mods_root / name
            if dest.exists():
                if overwrite:
                    shutil.rmtree(dest)
                else:
                    dest = unique_dest(mods_root, name)
            shutil.copytree(mod_dir, dest)
            if tree_root is not None and not find_preview_in_dir(dest):
                cur_anc = mod_dir.parent
                tree_res = tree_root.resolve()
                while cur_anc == tree_res or tree_res in cur_anc.parents:
                    anc_prev = find_preview_in_dir(cur_anc)
                    if anc_prev is not None:
                        shutil.copy2(anc_prev, dest / f'preview{anc_prev.suffix.lower()}')
                        break
                    if cur_anc == tree_res:
                        break
                    cur_anc = cur_anc.parent
            imported.append(str(dest))
            return dest

        if src.is_dir():
            if looks_like_efmi_character_mod(src) is not None:
                _install_dir(src, preferred_name=meaningful_efmi_mod_name(src))
            else:
                nested = scan_efmi_mods_dir(src, include_disabled=True)
                if not nested:
                    raise ValueError(f'No EFMI mod found in directory: {src}')
                src_mods = [Path(item['path']) for item in nested]
                dst_mods = [
                    _install_dir(
                        p,
                        preferred_name=meaningful_efmi_mod_name(
                            p, stop_at=src, fallback=src.name if len(src_mods) == 1 else ''
                        ),
                        tree_root=src,
                    )
                    for p in src_mods
                ]
                preserve_shared_namespace_assets(src, src_mods, target_mod_dirs=dst_mods)
        elif src.is_file() and src.suffix.lower() in ('.zip', '.7z', '.rar'):
            with tempfile.TemporaryDirectory(prefix='efmi-import-') as td:
                probe = Path(td)
                safe_extract_archive(src, probe)
                if looks_like_efmi_character_mod(probe) is not None:
                    _install_dir(probe, preferred_name=src.stem)
                else:
                    nested = scan_efmi_mods_dir(probe, include_disabled=True)
                    if not nested:
                        raise ValueError(f'No EFMI mod found in archive: {src.name}')
                    src_mods = [Path(item['path']) for item in nested]
                    dst_mods: list[Path] = []
                    for p in src_mods:
                        preferred = meaningful_efmi_mod_name(
                            p,
                            stop_at=probe,
                            fallback=src.stem if len(src_mods) == 1 else '',
                        )
                        dst_mods.append(
                            _install_dir(p, preferred_name=preferred, tree_root=probe)
                        )
                    preserve_shared_namespace_assets(probe, src_mods, target_mod_dirs=dst_mods)
        else:
            raise ValueError(f'Unsupported EFMI import source: {src}')
    return imported
