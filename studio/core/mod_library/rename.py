"""Safe folder renaming for EFF library mods.

Renaming keeps the on-disk live/off state (``mod.ini`` / ``mod.ini.off``), the
``.eff_managed`` marker and all persisted references in sync:

* ``plugin/eff_mod_switcher_state.ini`` (``mod=`` / ``sel_<char>=`` values);
* custom group memberships in ``library-prefs.json``;
* EFF loadout profiles in ``work/config/mod-loadouts.json``.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from studio.core.mod_library.prefs import (
    is_folder_ignored,
    rename_folder_references,
)
from studio.i18n import tr

_WINDOWS_RESERVED = {
    'CON', 'PRN', 'AUX', 'NUL',
    *(f'COM{i}' for i in range(1, 10)),
    *(f'LPT{i}' for i in range(1, 10)),
}
_INVALID_CHARS = set('<>:"/\\|?*')


def validate_folder_name(name: str) -> str:
    clean = str(name or '').strip()
    if not clean or clean in ('.', '..') or clean.startswith('.'):
        raise ValueError(tr('library.errors.rename_invalid', name=clean))
    if clean.endswith('.') or clean.endswith(' '):
        raise ValueError(tr('library.errors.rename_invalid', name=clean))
    if any(ch in _INVALID_CHARS or ord(ch) < 32 for ch in clean):
        raise ValueError(tr('library.errors.rename_invalid', name=clean))
    if clean.split('.', 1)[0].upper() in _WINDOWS_RESERVED:
        raise ValueError(tr('library.errors.rename_invalid', name=clean))
    if len(clean) > 200:
        raise ValueError(tr('library.errors.rename_invalid', name=clean))
    return clean


def _sync_switcher_state(plugin_dir: Path, old_name: str, new_name: str) -> bool:
    state_file = Path(plugin_dir) / 'eff_mod_switcher_state.ini'
    if not state_file.is_file():
        return False
    try:
        raw = state_file.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return False
    changed = False
    out_lines: list[str] = []
    for line in raw.splitlines(keepends=True):
        body = line.rstrip('\r\n')
        ending = line[len(body):]
        key = ''
        value = ''
        if '=' in body:
            key, value = body.split('=', 1)
        if key == 'mod' and value == old_name:
            out_lines.append(f'mod={new_name}{ending}')
            changed = True
        elif key.startswith('sel_') and value == old_name:
            out_lines.append(f'{key}={new_name}{ending}')
            changed = True
        else:
            out_lines.append(line)
    if not changed:
        return False
    tmp = state_file.with_name(f'.{state_file.name}.{os.getpid()}.tmp')
    try:
        tmp.write_text(''.join(out_lines), encoding='utf-8', newline='')
        tmp.replace(state_file)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return False
    return True


def rename_eff_mod(
    root: Path,
    plugin_dir: Path,
    folder_name: str,
    new_name: str,
    in_mods: bool,
    *,
    data_root: Path | None = None,
) -> dict[str, Any]:
    plugin_dir = Path(plugin_dir).resolve()
    old = str(folder_name or '').strip()
    if not old or '/' in old or '\\' in old or old in ('.', '..'):
        raise ValueError(tr('library.errors.rename_invalid', name=old))
    if is_folder_ignored(data_root, plugin_dir, old):
        raise ValueError(tr('library.errors.ignored_mod', folder=old))
    clean_new = validate_folder_name(new_name)
    if is_folder_ignored(data_root, plugin_dir, clean_new):
        raise ValueError(tr('library.errors.ignored_target', name=clean_new))

    from studio.core.mod_library.scanner import inactive_base
    from studio.textures.packages import model_links
    if old.casefold() in model_links(plugin_dir):
        raise ValueError('请先解除贴图联动，再重命名模型')
    base = plugin_dir/'mods' if in_mods else inactive_base(plugin_dir, old)
    src = base / old
    if not src.is_dir():
        raise ValueError(tr('library.errors.mod_not_found', folder=old))
    if clean_new == old:
        return {
            'old': old,
            'new': old,
            'path': str(src.resolve()),
            'in_mods': bool(in_mods),
            'state_synced': False,
        }
    dst = base / clean_new
    case_only = old.casefold() == clean_new.casefold()
    if dst.exists() and not (case_only and dst.resolve() == src.resolve()):
        raise ValueError(tr('library.errors.rename_exists', name=clean_new))
    try:
        if case_only:
            # Two-step hop ensures case-only renames succeed on case-insensitive NTFS/APFS.
            hop = base / f'.rename-tmp-{os.getpid()}-{id(src)}'
            while hop.exists():
                hop = base / f'{hop.name}_x'
            src.rename(hop)
            try:
                hop.rename(dst)
            except OSError:
                try:
                    hop.rename(src)
                except OSError:
                    pass
                raise
        else:
            src.rename(dst)
    except OSError as exc:
        raise RuntimeError(tr('library.errors.rename_failed', error=str(exc))) from exc

    state_synced = _sync_switcher_state(plugin_dir, old, clean_new)
    try:
        rename_folder_references(data_root, plugin_dir, old, clean_new)
    except Exception:  # noqa: BLE001 - reference sync must not undo the rename
        pass
    try:
        from studio.core.mod_library.meta_store import rename_mod_meta
        rename_mod_meta(data_root, 'eff', src, dst)
    except Exception:  # noqa: BLE001 - metadata sync must not undo the rename
        pass
    return {
        'old': old,
        'new': clean_new,
        'path': str(dst.resolve()),
        'in_mods': bool(in_mods),
        'state_synced': state_synced,
    }
