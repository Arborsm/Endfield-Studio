"""Runtime installation-layout helpers shared by source and frozen builds.

Three kinds of roots exist:

- ``resource_root()``: read-only program resources (``studio/`` scripts,
  ``locales/``, ``config/``, ``assets/``, bundled docs and plugin files).
- ``data_root()``: writable user data (``dependencies/``, ``inputs/``,
  ``outputs/``, ``work/``). Large download caches live here.
- game plugin directories: resolved from user settings/game detection and
  never derived here.

In a source checkout both roots are the repository root. Frozen builds keep
resources next to the executable, but writable data is fixed to the per-user
application-data directory (``%APPDATA%`` on Windows). Environment/CLI
overrides remain internal development and child-process propagation hooks;
they are not a user-facing data-root migration mechanism.

Cross-process propagation: every entry point that spawns children (CLI, GUI,
backend) must export ``EFMI2EFF_DATA_ROOT`` before spawning, because Python
interpreters embedded in Blender cannot re-derive the frozen layout.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

from studio import platform_compat as _host
from studio.version import LEGACY_PACKAGE_NAME, PACKAGE_NAME

DATA_ROOT_ENV = 'EFMI2EFF_DATA_ROOT'
ALT_DATA_ROOT_ENV = 'ENDFIELD_STUDIO_DATA_ROOT'

_APP_DATA_DIR = PACKAGE_NAME
_LEGACY_APP_DATA_DIR = LEGACY_PACKAGE_NAME
DATA_ROOT_POINTER_FILE = 'data-root.json'
_MIGRATABLE_DATA_DIRS = ('dependencies', 'inputs', 'outputs', 'work')


def _source_root() -> Path:
    return Path(__file__).resolve().parents[1]


def is_frozen() -> bool:
    return getattr(sys, 'frozen', False)


def resource_root() -> Path:
    """Return the read-only program resource root for the current layout."""
    if is_frozen():
        exe_dir = Path(sys.executable).resolve().parent
        for candidate in (exe_dir, exe_dir / '_internal'):
            if (candidate / 'studio' / 'pipeline' / 'blender' / 'bone_slots.py').is_file():
                return candidate
            # Transitional compatibility with pre-restructure release layouts.
            if (candidate / 'tools' / 'build_bone_slot_map.py').is_file():
                return candidate
        return exe_dir
    return _source_root()


def app_root() -> Path:
    """Backwards-compatible alias for :func:`resource_root`.

    New code must pick ``resource_root()`` or ``data_root()`` explicitly;
    this alias only survives so legacy resource lookups keep working during
    the migration.
    """
    return resource_root()



DEPS_DIR_ENV = 'EFMI2EFF_DEPS_DIR'
ALT_DEPS_DIR_ENV = 'ENDFIELD_STUDIO_DEPS_DIR'


def resolve_deps_dir(fallback_root: Path | None = None) -> Path:
    """Effective dependencies directory (blender/animestudio/addon/index caches).

    Resolution order: ``ENDFIELD_STUDIO_DEPS_DIR`` / ``EFMI2EFF_DEPS_DIR``
    non-persistent environment override, then ``<fallback_root or data_root>/dependencies``.
    Per-component paths are configured separately in the persistent settings;
    there is no persisted whole-dependencies-directory override.
    """
    raw = os.environ.get(ALT_DEPS_DIR_ENV) or os.environ.get(DEPS_DIR_ENV)
    if raw and raw.strip():
        return Path(raw.strip()).expanduser().resolve()
    base = Path(fallback_root).resolve() if fallback_root else data_root()
    return (base / 'dependencies').resolve()



def _default_data_base() -> Path:
    """Per-user application-data base used by fresh frozen installations."""
    roaming = (os.environ.get('APPDATA') or '').strip()
    if roaming:
        return Path(roaming)
    if _host.NATIVE_WINDOWS:
        return Path.home() / 'AppData' / 'Roaming'
    # There is no roaming-profile concept on Linux; XDG data is the closest
    # user-owned application-data location.
    return _host.local_app_data_dir()


def default_data_root() -> Path:
    """Return the default writable user-data directory for frozen builds."""
    return (_default_data_base() / _APP_DATA_DIR / 'data').resolve()


def legacy_data_root() -> Path:
    """Return the legacy ``Endfield-EFF-Studio`` roaming data directory."""
    return (_default_data_base() / _LEGACY_APP_DATA_DIR / 'data').resolve()


def data_root_pointer_path() -> Path:
    """Pointer file storing a user-configured custom data root."""
    return (_default_data_base() / _APP_DATA_DIR / DATA_ROOT_POINTER_FILE).resolve()


def read_configured_data_root() -> Path | None:
    """Read the persisted custom data root from ``data-root.json``, if any."""
    pointer = data_root_pointer_path()
    if not pointer.is_file():
        return None
    try:
        raw = json.loads(pointer.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(raw, dict):
        return None
    val = str(raw.get('data_root') or raw.get('dataRoot') or '').strip()
    if not val:
        return None
    return Path(val).expanduser().resolve()


def write_configured_data_root(path: Path | str | None) -> Path:
    """Persist a custom data root (or clear the pointer when reset to default)."""
    pointer = data_root_pointer_path()
    default_root = default_data_root()
    if path is None or not str(path).strip():
        try:
            pointer.unlink(missing_ok=True)
        except OSError:
            pass
        return default_root

    target = Path(str(path).strip()).expanduser().resolve()
    if target == default_root:
        try:
            pointer.unlink(missing_ok=True)
        except OSError:
            pass
        return default_root

    pointer.parent.mkdir(parents=True, exist_ok=True)
    tmp = pointer.with_suffix('.json.tmp')
    tmp.write_text(
        json.dumps({'data_root': str(target)}, ensure_ascii=False, indent=2) + '\n',
        encoding='utf-8',
    )
    os.replace(tmp, pointer)
    return target


def _same_path(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return str(a).casefold() == str(b).casefold()


def migrate_data_root(source: Path, target: Path) -> dict[str, Any]:
    """Non-destructively copy-merge Studio user data from ``source`` into ``target``.

    Existing files in ``target`` are never overwritten so newer settings or
    freshly installed assets stay intact.
    """
    src = Path(source).expanduser().resolve()
    dst = Path(target).expanduser().resolve()
    report: dict[str, Any] = {
        'source': str(src),
        'target': str(dst),
        'copiedFiles': 0,
        'skippedFiles': 0,
        'errors': [],
    }
    if not src.is_dir() or _same_path(src, dst):
        return report
    # Prevent copying a directory into its own descendant.
    try:
        dst.relative_to(src)
        report['errors'].append('target is inside source directory')
        return report
    except ValueError:
        pass

    dst.mkdir(parents=True, exist_ok=True)
    for sub in _MIGRATABLE_DATA_DIRS:
        sub_src = src / sub
        if not sub_src.is_dir():
            continue
        sub_dst = dst / sub
        for dirpath, _dirnames, filenames in os.walk(sub_src):
            rel = Path(dirpath).relative_to(sub_src)
            out_dir = sub_dst / rel
            try:
                out_dir.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                report['errors'].append(f'{out_dir}: {exc}')
                continue
            for name in filenames:
                file_src = Path(dirpath) / name
                file_dst = out_dir / name
                if file_dst.exists():
                    report['skippedFiles'] += 1
                    continue
                try:
                    shutil.copy2(file_src, file_dst)
                    report['copiedFiles'] += 1
                except OSError as exc:
                    report['errors'].append(f'{file_src}: {exc}')
    return report


def data_root() -> Path:
    """Return the writable user-data root.

    Resolution order:

    1. ``EFMI2EFF_DATA_ROOT`` environment variable (also set by ``--data-root``).
       This is retained for development, tests and child-process propagation.
    2. Source checkout: the repository root (identical to resource root).
    3. Configured custom data root in ``%APPDATA%/Endfield-Studio/data-root.json``
       (set via the installer or Studio Preferences).
    4. Default frozen layout: ``%APPDATA%/Endfield-Studio/data`` on Windows
       (XDG data elsewhere).
    5. If the fresh location does not exist yet, inherit the legacy roaming
       ``Endfield-EFF-Studio`` data directory.
    """
    override = (os.environ.get(ALT_DATA_ROOT_ENV) or os.environ.get(DATA_ROOT_ENV, '')).strip()
    if override:
        return Path(override).expanduser().resolve()
    if not is_frozen():
        return _source_root()

    configured = read_configured_data_root()
    if configured is not None:
        return configured

    preferred = default_data_root()
    legacy = legacy_data_root()
    if not preferred.exists() and legacy.exists():
        return legacy
    return preferred


def resource_file(*parts: str) -> Path:
    """Return a file inside the read-only resource tree."""
    return resource_root().joinpath(*parts)


def data_file(*parts: str) -> Path:
    """Return a file inside the writable data tree."""
    return data_root().joinpath(*parts)


def runtime_file(*parts: str) -> Path:
    """Legacy alias for :func:`resource_file`."""
    return resource_file(*parts)


def export_data_root_env() -> Path:
    """Resolve the data root and export it for child processes.

    Blender/CLI children cannot always re-derive the frozen layout, so every
    entry point must call this before spawning them.
    """
    root = data_root()
    os.environ[DATA_ROOT_ENV] = str(root)
    return root
