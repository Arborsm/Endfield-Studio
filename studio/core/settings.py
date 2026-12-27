"""Qt-free persistent settings store shared by GUI, CLI helpers and backend.

The store is a single flat JSON object at ``<data_root>/work/config/gui-settings.json``
inheriting the legacy schema unchanged. Writes are atomic: same-directory
temporary file + replace, so a crash mid-write never corrupts the file.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from studio.paths import Work, data_root, migrate_work_layout


def settings_path() -> Path:
    root = data_root()
    if (root / Work.ROOT / Work.SETTINGS.name).is_file():
        migrate_work_layout(root)
    return root / Work.SETTINGS


def load_settings(path: Path | None = None) -> dict[str, Any]:
    path = path or settings_path()
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding='utf-8-sig'))
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        pass
    return {}


def save_settings(data: dict[str, Any], path: Path | None = None) -> Path:
    path = path or settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(tmp, path)
    return path


def merge_settings(patch: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
    """Shallow-merge ``patch`` into the stored settings and persist.

    Values set to None are treated as deletions, giving callers a removal
    channel without a separate method.
    """
    current = load_settings(path)
    for key, value in patch.items():
        if value is None:
            current.pop(key, None)
        else:
            current[key] = value
    save_settings(current, path)
    return current


# Keys that configure the Wine runtime the conversion tools execute in.
WINE_PREFIX_KEY = 'wine_prefix'
WINE_BINARY_KEY = 'wine_binary'
_APPLIED_ENV: set[str] = set()


def apply_wine_environment(settings: dict[str, Any] | None = None) -> dict[str, str]:
    """Export the configured Wine prefix/binary for this process and children.

    Pass the complete settings map: a missing key means the user removed that
    setting, so a previously applied value is cleared. ``EFMI_WINE_PREFIX``/
    ``EFMI_WINE`` are only cleared when a previous call set them from settings:
    an explicit launcher environment keeps working while no setting exists.
    Child jobs inherit the result through their normal environment.
    """
    values = load_settings() if settings is None else settings
    prefix = str(values.get(WINE_PREFIX_KEY) or '').strip()
    binary = str(values.get(WINE_BINARY_KEY) or '').strip()
    applied: dict[str, str] = {}
    for env_key, value in (('EFMI_WINE_PREFIX', prefix), ('EFMI_WINE', binary)):
        if value:
            exported = str(Path(value).expanduser())
            os.environ[env_key] = exported
            _APPLIED_ENV.add(env_key)
            applied[env_key] = exported
        elif env_key in _APPLIED_ENV:
            os.environ.pop(env_key, None)
            _APPLIED_ENV.discard(env_key)
    return applied
