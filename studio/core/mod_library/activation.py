"""Activate, deactivate, archive, and delete EFF library mods."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
from typing import Any

from studio.core.mod_library.importer import unique_dest
from studio.core.mod_library.junctions import is_mod_junction, remove_mod_junction
from studio.core.mod_library.prefs import is_folder_ignored
from studio.core.mod_profiles import normalized_character
from studio.core.mod_library.scanner import (
    MANAGED_MARKER,
    build_char_token_map,
    detect_mod_folder_char,
    find_mod_inis,
    inactive_base,
    scan_eff_library,
    set_folder_inis_live,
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

    if folder_names is not None:
        target_names = [
            name
            for name in folder_names
            if (mods_dir / name).is_dir()
            and not is_folder_ignored(data_root, plugin_dir, name)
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


def activate_mod_in_library(
    root: Path,
    plugin_dir: Path,
    folder_name: str,
    *,
    data_root: Path | None = None,
) -> dict[str, Any]:
    """Activate one mod (move from mod_library -> mods, rename mod.ini live, enforce per-char mutex)."""
    plugin_dir = Path(plugin_dir).resolve()
    mods_dir = plugin_dir / 'mods'
    lib_dir = plugin_dir / 'mod_library'
    mods_dir.mkdir(parents=True, exist_ok=True)
    lib_dir.mkdir(parents=True, exist_ok=True)
    _check_folder_name(folder_name)
    if is_folder_ignored(data_root, plugin_dir, folder_name):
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

    token_map = build_char_token_map(root)
    target_char = detect_mod_folder_char(root, target_dir, token_map)

    # Disable & move other active mods of the same character into mod_library (scanning only mods_dir, never mod_library).
    disabled: list[str] = []
    if normalized_character(target_char):
        try:
            candidates = sorted(os.scandir(mods_dir), key=lambda d: d.name.lower())
        except OSError:
            candidates = []
        for dent in candidates:
            if dent.name == folder_name or dent.name.startswith('.') or not dent.is_dir():
                continue
            if is_folder_ignored(data_root, plugin_dir, dent.name):
                continue
            other_src = Path(dent.path)
            if detect_mod_folder_char(root, other_src, token_map) != target_char:
                continue
            if toggle_linked_model(plugin_dir, dent.name, False):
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
            try:
                shutil.move(str(other_src), str(unique_dest(lib_dir, dent.name)))
            except (OSError, RuntimeError):
                pass
            disabled.append(dent.name)

    if not in_mods:
        src = target_dir
        dst = unique_dest(mods_dir, folder_name)
        shutil.move(str(src), str(dst))
        final_dir = dst
    else:
        final_dir = mods_dir / folder_name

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
    return {'activated': final_dir.name, 'disabled': disabled}


def deactivate_mod_to_library(
    plugin_dir: Path,
    folder_name: str,
    *,
    data_root: Path | None = None,
) -> str:
    plugin_dir = Path(plugin_dir).resolve()
    _check_folder_name(folder_name)
    if is_folder_ignored(data_root, plugin_dir, folder_name):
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
