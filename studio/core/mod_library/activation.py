"""Activate, deactivate, archive, and delete EFF library mods."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
from typing import Any

from studio.core.characters import list_characters
from studio.core.mod_library.importer import unique_dest
from studio.core.mod_library.junctions import is_mod_junction, remove_mod_junction
from studio.core.mod_library.prefs import (
    is_folder_ignored,
    list_ignored_folders,
    matches_ignored_folder,
)
from studio.core.mod_profiles import normalized_character
from studio.core.mod_library.scanner import (
    MANAGED_MARKER,
    build_char_token_map,
    detect_mod_folder_char,
    find_mod_inis,
    inactive_base,
    scan_eff_library,
    set_folder_inis_live,
    transfer_folder_meta_cache,
)
from studio.i18n import tr


def _check_folder_name(name: str) -> None:
    if (not name or name.startswith('.') or name != name.strip() or name.endswith('.')
            or any(c in name for c in ('/', '\\', ':', '\x00'))):
        raise ValueError(tr('library.errors.mod_not_found', folder=name))


def checked_eff_mod_folder(plugin_dir: Path, name: str, in_mods: bool) -> Path:
    """Only delete real packages; junction detachment is handled separately."""
    _check_folder_name(name)
    if (plugin_dir/'ui_texture_state/links').is_dir():
        from studio.textures.packages import model_links
        if name.casefold() in model_links(plugin_dir):
            raise ValueError('请先解除贴图联动，再删除模型包')
    path = (plugin_dir/'mods' if in_mods else inactive_base(plugin_dir, name)) / name
    if path.is_symlink() or is_mod_junction(path) or not any(find_mod_inis(path)):
        raise ValueError(tr('library.errors.mod_not_found', folder=name))
    return path


def archive_mods_to_library(
    root: Path,
    plugin_dir: Path,
    folder_names: list[str] | None = None,
    keep_one_per_char: bool = False,
    *,
    data_root: Path | None = None,
) -> dict[str, Any]:
    """Move EFF mod folders from `plugin/mods/` into `plugin/mod_library/` (renaming mod.ini -> mod.ini.off)."""
    plugin_dir = Path(plugin_dir).resolve()
    mods_dir = plugin_dir / 'mods'
    lib_dir = plugin_dir / 'mod_library'
    lib_dir.mkdir(parents=True, exist_ok=True)

    ignored = list_ignored_folders(data_root, plugin_dir)
    if folder_names is not None:
        target_names = [
            name
            for name in folder_names
            if (mods_dir / name).is_dir()
            and not matches_ignored_folder(ignored, name.strip())
        ]
    else:
        info = scan_eff_library(root, plugin_dir, data_root=data_root)
        in_mods = [e for e in info['entries'] if e['in_mods']]
        if keep_one_per_char:
            seen_chars: set[str] = set()
            targets = []
            for e in in_mods:
                cid = e['char_id']
                if cid != 'other' and e['active']:
                    if cid not in seen_chars:
                        seen_chars.add(cid)
                        continue
                if not e['active'] or cid in seen_chars:
                    targets.append(e)
        else:
            targets = in_mods
        target_names = [e['folder_name'] for e in targets]

    moved: list[str] = []
    failed: list[tuple[str, str]] = []
    for name in target_names:
        if name.startswith('.'):
            continue
        src = mods_dir / name
        if not src.is_dir():
            continue
        try:
            if toggle_linked_model(plugin_dir, name, False):
                moved.append(name)
                continue
            if is_mod_junction(src):
                remove_mod_junction(src)
                moved.append(name)
                continue
            (src / MANAGED_MARKER).unlink(missing_ok=True)
            set_folder_inis_live(src, make_live=False)
            dst = unique_dest(lib_dir, name)
            shutil.move(str(src), str(dst))
            transfer_folder_meta_cache(src, dst, live=False)
            moved.append(dst.name)
        except (OSError, RuntimeError, ValueError) as exc:
            failed.append((name, str(exc)))
    return {'moved': moved, 'failed': failed}


def toggle_linked_model(plugin_dir: Path, folder: str, enabled: bool, *, root=None, data_root=None) -> bool:
    if not (plugin_dir/'ui_texture_state/links').is_dir():
        return False
    from studio.textures.packages import linked_toggle, model_links
    record = model_links(plugin_dir).get(folder.casefold())
    if not record:
        return False
    linked_toggle(plugin_dir, record['textureId'], enabled, from_model=True, root=root, data_root=data_root)
    return True


def _ensure_switcher_multi_mod(plugin_dir: Path, char_id: str) -> bool:
    """Persist ``multi=<char_id>`` in ``eff_mod_switcher_state.ini`` when the switcher is present.

    Prevents ``eff_mod_switcher.dll`` from silently re-enforcing single-mod mutex
    on game launch after the user intentionally activated multiple mods for the
    same character in Studio.
    """
    cid = normalized_character(char_id)
    if not cid:
        return False
    state_file = Path(plugin_dir) / 'eff_mod_switcher_state.ini'
    switcher_dll = Path(plugin_dir) / 'eff_mod_switcher.dll'
    if not state_file.is_file() and not switcher_dll.is_file():
        return False
    raw = ''
    if state_file.is_file():
        try:
            raw = state_file.read_text(encoding='utf-8', errors='replace')
        except OSError:
            return False
    existing = {line.strip() for line in raw.splitlines()}
    entry = f'multi={cid}'
    if entry in existing:
        return False
    prefix = raw
    if prefix and not prefix.endswith(('\n', '\r')):
        prefix += '\r\n'
    new_text = f'{prefix}{entry}\r\n'
    tmp = state_file.with_name(f'.{state_file.name}.{os.getpid()}.tmp')
    try:
        tmp.write_text(new_text, encoding='utf-8', newline='')
        tmp.replace(state_file)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return False
    return True


def _sync_switcher_multi_if_needed(
    root: Path,
    plugin_dir: Path,
    final_dir: Path,
    ignored: list[str],
    *,
    roster: list[dict[str, Any]] | None = None,
    token_map: list[tuple[str, str, str]] | None = None,
) -> None:
    """If ``plugin_dir`` has the in-game switcher and ``final_dir`` shares a character with
    another live mod in ``mods/``, record ``multi=<char_id>`` in ``eff_mod_switcher_state.ini``."""
    state_file = plugin_dir / 'eff_mod_switcher_state.ini'
    switcher_dll = plugin_dir / 'eff_mod_switcher.dll'
    if not state_file.is_file() and not switcher_dll.is_file():
        return
    if roster is None:
        roster = list_characters(root)
    if token_map is None:
        token_map = build_char_token_map(root, characters=roster)
    target_char = detect_mod_folder_char(root, final_dir, token_map, roster=roster)
    if not normalized_character(target_char):
        return
    mods_dir = plugin_dir / 'mods'
    try:
        candidates = sorted(os.scandir(mods_dir), key=lambda d: d.name.lower())
    except OSError:
        return
    for dent in candidates:
        if dent.name == final_dir.name or dent.name.startswith('.') or not dent.is_dir():
            continue
        if matches_ignored_folder(ignored, dent.name.strip()):
            continue
        other_src = Path(dent.path)
        live_inis, _ = find_mod_inis(other_src)
        if not live_inis:
            continue
        if detect_mod_folder_char(root, other_src, token_map, roster=roster) == target_char:
            _ensure_switcher_multi_mod(plugin_dir, target_char)
            return


def activate_mod_in_library(
    root: Path,
    plugin_dir: Path,
    folder_name: str,
    *,
    data_root: Path | None = None,
    roster: list[dict[str, Any]] | None = None,
    token_map: list[tuple[str, str, str]] | None = None,
    ignored_folders: list[str] | None = None,
    enforce_mutex: bool = True,
) -> dict[str, Any]:
    """Activate one mod (move from mod_library -> mods, rename mod.ini live, enforce per-char mutex)."""
    plugin_dir = Path(plugin_dir).resolve()
    mods_dir = plugin_dir / 'mods'
    lib_dir = plugin_dir / 'mod_library'
    mods_dir.mkdir(parents=True, exist_ok=True)
    lib_dir.mkdir(parents=True, exist_ok=True)
    _check_folder_name(folder_name)
    ignored = list_ignored_folders(data_root, plugin_dir) if ignored_folders is None else ignored_folders
    if matches_ignored_folder(ignored, folder_name.strip()):
        raise ValueError(tr('library.errors.ignored_mod', folder=folder_name))

    in_mods = False
    target_dir = mods_dir / folder_name
    if target_dir.is_dir():
        in_mods = True
    else:
        target_dir = inactive_base(plugin_dir, folder_name) / folder_name
    if not target_dir.is_dir():
        raise RuntimeError(tr('library.errors.mod_not_found', folder=folder_name))
    if toggle_linked_model(plugin_dir, folder_name, True, root=root, data_root=data_root):
        return {'activated': folder_name, 'disabled': []}

    # Disable & move other active mods of the same character into mod_library (scanning only mods_dir, never mod_library).
    disabled: list[str] = []
    if enforce_mutex:
        if roster is None:
            roster = list_characters(root)
        if token_map is None:
            token_map = build_char_token_map(root, characters=roster)
        target_char = detect_mod_folder_char(root, target_dir, token_map, roster=roster)
        if normalized_character(target_char):
            try:
                candidates = sorted(os.scandir(mods_dir), key=lambda d: d.name.lower())
            except OSError:
                candidates = []
            for dent in candidates:
                if dent.name == folder_name or dent.name.startswith('.') or not dent.is_dir():
                    continue
                if matches_ignored_folder(ignored, dent.name.strip()):
                    continue
                other_src = Path(dent.path)
                if detect_mod_folder_char(root, other_src, token_map, roster=roster) != target_char:
                    continue
                if toggle_linked_model(plugin_dir, dent.name, False, root=root, data_root=data_root):
                    disabled.append(dent.name)
                    continue
                if is_mod_junction(other_src):
                    try:
                        remove_mod_junction(other_src)
                    except OSError:
                        pass
                    disabled.append(dent.name)
                    continue
                (other_src / MANAGED_MARKER).unlink(missing_ok=True)
                set_folder_inis_live(other_src, make_live=False)
                other_dst = unique_dest(lib_dir, dent.name)
                try:
                    shutil.move(str(other_src), str(other_dst))
                    transfer_folder_meta_cache(other_src, other_dst, live=False)
                except (OSError, RuntimeError):
                    pass
                disabled.append(dent.name)

    if not in_mods:
        src = target_dir
        dst = unique_dest(mods_dir, folder_name)
        shutil.move(str(src), str(dst))
        final_dir = dst
    else:
        src = mods_dir / folder_name
        final_dir = src

    set_folder_inis_live(final_dir, make_live=True)
    try:
        from studio.pipeline.efmi.texture_variants import repair_package_materials
        repair_package_materials(final_dir)
        from studio.pipeline.efmi.package_ini import normalize_package_ini
        normalize_package_ini(final_dir)
    except Exception:
        pass
    try:
        (final_dir / MANAGED_MARKER).write_text('managed=1\n', encoding='utf-8')
    except OSError:
        pass
    transfer_folder_meta_cache(src, final_dir, live=True)
    if not enforce_mutex:
        _sync_switcher_multi_if_needed(
            root,
            plugin_dir,
            final_dir,
            ignored,
            roster=roster,
            token_map=token_map,
        )
    return {'activated': final_dir.name, 'disabled': disabled}


def deactivate_mod_to_library(
    plugin_dir: Path,
    folder_name: str,
    *,
    data_root: Path | None = None,
    ignored_folders: list[str] | None = None,
) -> str:
    plugin_dir = Path(plugin_dir).resolve()
    _check_folder_name(folder_name)
    ignored = list_ignored_folders(data_root, plugin_dir) if ignored_folders is None else ignored_folders
    if matches_ignored_folder(ignored, folder_name.strip()):
        raise ValueError(tr('library.errors.ignored_mod', folder=folder_name))
    src = plugin_dir / 'mods' / folder_name
    lib_dir = plugin_dir / 'mod_library'
    lib_dir.mkdir(parents=True, exist_ok=True)
    if not src.is_dir() and not is_mod_junction(src):
        raise RuntimeError(tr('library.errors.mods_not_found', folder=folder_name))
    if toggle_linked_model(plugin_dir, folder_name, False):
        return folder_name
    if is_mod_junction(src):
        # Detach top-level NTFS junction safely without modifying external library target.
        remove_mod_junction(src)
        return folder_name
    (src / MANAGED_MARKER).unlink(missing_ok=True)
    set_folder_inis_live(src, make_live=False)
    dst = unique_dest(lib_dir, folder_name)
    shutil.move(str(src), str(dst))
    transfer_folder_meta_cache(src, dst, live=False)
    return dst.name


def delete_eff_mod(
    plugin_dir: Path,
    folder_name: str,
    in_mods: bool,
    *,
    data_root: Path | None = None,
) -> None:
    plugin_dir = Path(plugin_dir).resolve()
    _check_folder_name(folder_name)
    if is_folder_ignored(data_root, plugin_dir, folder_name):
        raise ValueError(tr('library.errors.ignored_mod', folder=folder_name))
    target = (plugin_dir/'mods' if in_mods else inactive_base(plugin_dir, folder_name)) / folder_name
    if is_mod_junction(target):
        remove_mod_junction(target)
        return
    shutil.rmtree(checked_eff_mod_folder(plugin_dir, folder_name, in_mods))
