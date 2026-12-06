"""Read EFMI's persisted per-mod toggle/shape state from ``d3dx_user.ini``.

3DMigoto stores ``global persist`` variables in ``<EFMI root>/d3dx_user.ini``
keyed by their namespaced path, for example::

    $\\mods\\rossi\\body_writing\\mod.ini\\pregnant = 0

That file is the live state the user sees in game; the mod's own
``[Constants]`` only supplies the initial value.  Baked shape defaults must use
the live value, otherwise a body converted at "source defaults" can gain a
belly the author's EFMI setup never showed.  Folder names are matched
case-insensitively and tolerate the ``DISABLED `` prefix XXMI adds when a mod is
switched off.
"""
from __future__ import annotations

from pathlib import Path
import re

__all__ = ['read_persisted_user_state']

_DISABLED_RE = re.compile(r'^(?:disabled|disable)\s+', re.IGNORECASE)
_VALUE_RE = re.compile(
    r'^(?P<path>.+?)\s*=\s*(?P<value>[-+]?(?:\d+(?:\.\d*)?|\.\d+))\s*$'
)


def _mod_relative_parts(mod_root: Path) -> list[str] | None:
    parts: list[str] = [mod_root.name]
    for parent in mod_root.parents:
        if parent.name.casefold() == 'mods':
            return [
                _DISABLED_RE.sub('', part).strip().casefold()
                for part in reversed(parts)
            ]
        parts.append(parent.name)
    return None


def read_persisted_user_state(mod_root: Path | str | None) -> dict[str, float]:
    """Return ``{variable: value}`` persisted for one EFMI mod.

    Args:
        mod_root: EFMI mod directory (``.../EFMI/MODS/<author>/<mod>``).

    Returns:
        Leaf variable names (``$`` stripped, lowercase) mapped to their
        persisted numeric value.  Missing or unreadable state yields ``{}``.
    """
    if mod_root is None:
        return {}
    root = Path(mod_root)
    state_path = next(
        (
            parent / 'd3dx_user.ini'
            for parent in list(root.parents)[:4]
            if (parent / 'd3dx_user.ini').is_file()
        ),
        None,
    )
    if state_path is None:
        return {}
    parts = _mod_relative_parts(root)
    if not parts:
        return {}
    try:
        lines = state_path.read_text(
            encoding='utf-8-sig', errors='replace'
        ).splitlines()
    except OSError:
        return {}
    values: dict[str, float] = {}
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith((';', '//', '#')) or not line.startswith('$'):
            continue
        match = _VALUE_RE.match(line[1:])
        if not match:
            continue
        key = match.group('path').replace('\\', '/')
        key = re.sub(r'/+', '/', key).strip('/').casefold()
        head, marker, variable = key.rpartition('/mod.ini/')
        if not marker or not variable:
            continue
        if not re.fullmatch(r'[a-z_][a-z0-9_]*', variable):
            continue
        if not (
            head == 'mods/' + '/'.join(parts)
            or head.endswith('/' + '/'.join(parts))
        ):
            continue
        try:
            values[variable] = float(match.group('value'))
        except ValueError:
            continue
    return values
