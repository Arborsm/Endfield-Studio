"""profile.* methods: per-mod conversion profile read/write/validate."""
from __future__ import annotations

from pathlib import Path

from studio.ai.context import resolve_official_package_for_mod
from studio.core.characters import load_mod_profile, mod_profile_path, save_mod_profile
from studio.pipeline.supplement import validate_supplement
from studio.server.context import ServerContext
from studio.server.rpc import invalid_params


def register(registry: dict) -> None:

    def profile_get(ctx: ServerContext, params):
        mod_dir = (params or {}).get('modDir') if isinstance(params, dict) else None
        if not mod_dir:
            raise invalid_params('profile.get requires "modDir"')
        mod_path = Path(str(mod_dir))
        profile, chosen = load_mod_profile(None, mod_path)
        return {
            'profile': profile,
            'sourcePath': str(chosen) if chosen else '',
            'savePath': str(mod_profile_path(None, mod_path)),
        }

    def profile_save(ctx: ServerContext, params):
        if not isinstance(params, dict):
            raise invalid_params('profile.save expects an object')
        mod_dir = params.get('modDir')
        profile = params.get('profile')
        if not mod_dir or not isinstance(profile, dict):
            raise invalid_params('profile.save requires "modDir" and a "profile" object')
        mod_path = Path(str(mod_dir))
        if not mod_path.is_dir():
            raise invalid_params(f'mod directory not found: {mod_path}')
        with ctx.lock_for(f'profile:{mod_path}'):
            path = save_mod_profile(None, mod_path, profile)
        return {'ok': True, 'path': str(path)}

    def profile_validate(ctx: ServerContext, params):
        if not isinstance(params, dict):
            raise invalid_params('profile.validate expects an object')
        mod_dir = params.get('modDir')
        payload = params.get('profile') if isinstance(params.get('profile'), dict) else params.get('supplement')
        if not mod_dir or not isinstance(payload, dict):
            raise invalid_params('profile.validate requires "modDir" and "profile" or "supplement"')
        mod_path = Path(str(mod_dir))
        if not mod_path.is_dir():
            raise invalid_params(f'mod directory not found: {mod_path}')
        official_pkg = resolve_official_package_for_mod(
            mod_path,
            character=params.get('character'),
            official_package=params.get('officialPackage'),
        )
        return validate_supplement(mod_path, payload, official_package=official_pkg)

    registry['profile.get'] = profile_get
    registry['profile.save'] = profile_save
    registry['profile.validate'] = profile_validate
