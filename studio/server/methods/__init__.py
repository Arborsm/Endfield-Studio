"""RPC method registry: each module exposes ``register(registry)``."""
from __future__ import annotations

from studio.server.methods import ai, app, chars, deps, ecosystem, eff_lod, efmi, env, gamebanana, jobs as jobs_methods, library, logs, profile, queue, settings, texture_perf, textures, viewer, workshop


def build_registry() -> dict:
    registry: dict = {}
    for module in (ai, app, settings, env, deps, chars, efmi, eff_lod, profile, queue, logs, jobs_methods, library, texture_perf, textures, viewer, gamebanana, ecosystem, workshop):
        module.register(registry)
    return registry
