"""Flatten EFMI shape channels into geometry for parts the runtime will not morph.

EFF keeps author morph targets only on meshes it instantiates itself.  When an
exported Part's mesh is identical to the game's own mesh (the common case for a
body mod that only adds shape keys), the runtime reuses the native geometry and
logs ``SHAPE-RUNTIME-BIND ... vertices=0 channels=0``; the authored channels are
never registered, so every slider reads as its zero state.  The ``--bake-shapes``
export option avoids that dead end: it applies each channel at its EFMI default
weight directly to the vertices and removes the channel, so the author's default
silhouette is reproduced by static geometry in both the game and the preview.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping

import numpy as np

__all__ = [
    'bake_shape_positions',
    'resolve_shape_default',
]


def resolve_shape_default(
    variable: str,
    specs: Mapping[str, Mapping[str, object]] | None,
    defaults: Mapping[str, object] | None = None,
    user_state: Mapping[str, object] | None = None,
) -> float | None:
    """Return the EFMI default weight of one shape variable, or ``None``.

    ``specs`` is keyed by the short shape variable (``Boobsize``), matching the
    values stored by ``add_linear_shape_keys``.  ``user_state`` is EFMI's live
    ``d3dx_user.ini`` state and wins over the authored defaults, because that is
    what the user actually sees in game.  A missing or sentinel (``-9999``)
    default means the conversion never learned a value; such a channel cannot be
    baked faithfully and is left untouched.
    """
    name = str(variable or '').strip().lstrip('$').rsplit('\\', 1)[-1]
    if not name:
        return None
    raw = None
    if user_state:
        folded = name.casefold()
        for key, candidate in user_state.items():
            if str(key).strip().casefold() == folded:
                raw = candidate
                break
    spec = (specs or {}).get(name) or {}
    if raw is None:
        raw = spec.get('default_value')
    if raw is None and defaults:
        raw = (defaults or {}).get('$' + name)
    if raw is None:
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(value) or abs(value + 9999.0) <= 1e-3:
        return None
    return value


def bake_shape_positions(
    base: np.ndarray,
    channels: Iterable[tuple[np.ndarray, float]],
) -> np.ndarray:
    """Return ``base`` with every ``(delta, weight)`` channel applied in place."""
    positions = np.array(base, dtype=np.float32, copy=True).reshape((-1, 3))
    for delta, weight in channels:
        values = np.asarray(delta, dtype=np.float32).reshape((-1, 3))
        if values.shape != positions.shape:
            raise ValueError(
                'shape delta shape '
                f'{values.shape} does not match base {positions.shape}'
            )
        if not np.isfinite(float(weight)):
            raise ValueError('shape weight is nonfinite')
        positions += values * float(weight)
    return positions
