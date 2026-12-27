"""env.probe: fast non-downloading dependency/game detection with short-TTL single-flight cache."""
from __future__ import annotations

import copy
import threading
import time
from typing import Any

from studio.deps.native_tools import invalidate_toolchain_cache
from studio.deps.resolver import DependencyResolver
from studio.server.context import ServerContext

_PROBE_TTL_SECONDS = 4.0
_PROBE_LOCK = threading.Lock()
_PROBE_CACHE: dict[tuple[Any, ...], tuple[float, dict[str, Any]]] = {}
_PROBE_GENERATION = 0


def invalidate_probe_cache() -> None:
    global _PROBE_GENERATION
    with _PROBE_LOCK:
        _PROBE_GENERATION += 1
        _PROBE_CACHE.clear()


def probe_env_cached(
    ctx: ServerContext,
    *,
    explicit_game=None,
    explicit_blender=None,
    explicit_animestudio=None,
    explicit_addon=None,
    explicit_xxmi=None,
    explicit_bem_dir=None,
    explicit_be_launcher=None,
    force: bool = False,
) -> dict[str, Any]:
    """Run ``DependencyResolver.probe_all`` with short-TTL deduplication across concurrent startup RPCs."""
    key = (
        str(ctx.data_root),
        explicit_game or '',
        explicit_blender or '',
        explicit_animestudio or '',
        explicit_addon or '',
        explicit_xxmi or '',
        explicit_bem_dir or '',
        explicit_be_launcher or '',
    )
    now = time.monotonic()
    if not force:
        with _PROBE_LOCK:
            cached = _PROBE_CACHE.get(key)
            if cached is not None and (now - cached[0]) < _PROBE_TTL_SECONDS:
                return copy.deepcopy(cached[1])
    with ctx.lock_for('env.probe'):
        if force:
            invalidate_toolchain_cache()
        with _PROBE_LOCK:
            generation = _PROBE_GENERATION
            if not force:
                cached = _PROBE_CACHE.get(key)
                if cached is not None and time.monotonic() - cached[0] < _PROBE_TTL_SECONDS:
                    return copy.deepcopy(cached[1])
        resolver = DependencyResolver(
            ctx.data_root,
            interactive=False,
            assume_yes=False,
            allow_download=False,
            resource_root=ctx.resource_root,
        )
        info = resolver.probe_all(
            explicit_game=explicit_game,
            explicit_blender=explicit_blender,
            explicit_animestudio=explicit_animestudio,
            explicit_addon=explicit_addon,
            explicit_xxmi=explicit_xxmi,
            explicit_bem_dir=explicit_bem_dir,
            explicit_be_launcher=explicit_be_launcher,
        )
        with _PROBE_LOCK:
            # A probe started before a completed install must not repopulate its stale entry.
            if generation == _PROBE_GENERATION:
                _PROBE_CACHE[key] = (time.monotonic(), copy.deepcopy(info))
        return info


def probe_configured_env(ctx: ServerContext, settings: dict, *, force: bool) -> dict[str, Any]:
    """Use one path selection for dependency cards, post-install checks and updates."""
    return probe_env_cached(
        ctx,
        explicit_game=settings.get('game_dir') or None,
        explicit_blender=settings.get('blender_path') or None,
        explicit_animestudio=settings.get('animestudio_path') or None,
        explicit_addon=settings.get('eff_addon_path') or None,
        explicit_xxmi=settings.get('xxmi_launcher_path') or None,
        explicit_bem_dir=settings.get('bem_dir') or None,
        explicit_be_launcher=settings.get('be_launcher_path') or None,
        force=force,
    )


def register(registry: dict) -> None:

    def env_probe(ctx: ServerContext, params):
        params = params if isinstance(params, dict) else {}
        settings = ctx.settings()
        for param, key in (
            ('game', 'game_dir'), ('blender', 'blender_path'), ('animestudio', 'animestudio_path'),
            ('eff_addon', 'eff_addon_path'), ('xxmi', 'xxmi_launcher_path'),
            ('bem_dir', 'bem_dir'), ('be_launcher', 'be_launcher_path'),
        ):
            if params.get(param):
                settings[key] = params[param]
        return {'env': probe_configured_env(ctx, settings, force=bool(params.get('force')))}

    registry['env.probe'] = env_probe
