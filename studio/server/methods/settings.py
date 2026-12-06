"""settings.* methods: flat-key JSON store with atomic writes."""
from __future__ import annotations

from pathlib import Path

from studio import paths as studio_paths
from studio.core import settings as core_settings
from studio.server.context import ServerContext
from studio.server.rpc import invalid_params

# Keys the frontend owns; everything else is inherited from the legacy schema.
_KNOWN_KEYS = {
    'theme', 'language', 'mod_dir', 'character', 'install_dir', 'out_dir',
    'lods', 'switches', 'colors', 'ttl', 'physics', 'audit', 'allow_download',
    'efmi_mods_dir', 'max_texture_size', 'library_view_mode',
    'changelog_seen_version', 'ignored_updates', 'game_dir', 'blender_path',
    'animestudio_path', 'eff_addon_path', 'xxmi_launcher_path',
    'bem_dir', 'be_launcher_path',
    'wine_prefix', 'wine_binary',
}


def register(registry: dict) -> None:

    def settings_get(ctx: ServerContext, params):
        return {'settings': ctx.settings()}

    def settings_set(ctx: ServerContext, params):
        if not isinstance(params, dict):
            raise invalid_params('settings.set expects an object')
        patch = params.get('patch')
        if not isinstance(patch, dict):
            raise invalid_params('settings.set requires a "patch" object')
        unknown = sorted(k for k in patch if not str(k).startswith('frontend_') and k not in _KNOWN_KEYS)
        merged = ctx.merge_settings({str(k): v for k, v in patch.items()})
        from studio.server.methods.env import invalidate_probe_cache
        invalidate_probe_cache()
        if any(str(k) in (core_settings.WINE_PREFIX_KEY, core_settings.WINE_BINARY_KEY) for k in patch):
            # The backend itself also calls Wine (deps probes, texconv previews);
            # refresh the process environment so in-process calls and the jobs it
            # spawns switch prefixes immediately, without a restart.
            core_settings.apply_wine_environment(merged)
        result = {'settings': merged}
        if unknown:
            # Unknown keys are still stored (forward compatibility) but the
            # caller is told, so typos do not silently rot in the file.
            result['unknownKeys'] = unknown
        return result

    def settings_get_data_root(ctx: ServerContext, params):
        configured = studio_paths.read_configured_data_root()
        default_root = studio_paths.default_data_root()
        legacy_root = studio_paths.legacy_data_root()
        return {
            'current': str(ctx.data_root),
            'default': str(default_root),
            'configured': str(configured) if configured is not None else '',
            'legacy': str(legacy_root),
            'legacyDetected': legacy_root.is_dir(),
            'isFrozen': studio_paths.is_frozen(),
        }

    def settings_set_data_root(ctx: ServerContext, params):
        if not isinstance(params, dict):
            raise invalid_params('settings.setDataRoot expects an object')
        raw_path = str(params.get('path') or '').strip()
        migrate = bool(params.get('migrate', True))
        migrate_legacy = bool(params.get('migrateLegacy', True))

        if raw_path:
            target = Path(raw_path).expanduser()
            if not target.is_absolute():
                raise invalid_params('data root path must be absolute')
            target = target.resolve()
            if target.exists() and not target.is_dir():
                raise invalid_params('data root path must be a directory')
            try:
                target.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise invalid_params(f'cannot create data root directory: {exc}') from exc
        else:
            target = studio_paths.default_data_root()

        migrations: list[dict] = []
        if migrate_legacy:
            legacy_root = studio_paths.legacy_data_root()
            if legacy_root.is_dir() and legacy_root.resolve() != target.resolve():
                migrations.append(studio_paths.migrate_data_root(legacy_root, target))
        if migrate and ctx.data_root.is_dir() and ctx.data_root.resolve() != target.resolve():
            # Avoid double-migrating when current data_root already is legacy_root.
            if not (migrate_legacy and ctx.data_root.resolve() == studio_paths.legacy_data_root().resolve()):
                migrations.append(studio_paths.migrate_data_root(ctx.data_root, target))

        effective = studio_paths.write_configured_data_root(target if raw_path else None)
        configured = studio_paths.read_configured_data_root()
        return {
            'ok': True,
            'current': str(ctx.data_root),
            'effective': str(effective),
            'default': str(studio_paths.default_data_root()),
            'configured': str(configured) if configured is not None else '',
            'migrations': migrations,
            'restartRequired': effective.resolve() != ctx.data_root.resolve(),
        }

    registry['settings.get'] = settings_get
    registry['settings.set'] = settings_set
    registry['settings.getDataRoot'] = settings_get_data_root
    registry['settings.setDataRoot'] = settings_set_data_root
