"""deps.* methods: probe results plus single-flight, sequential job-ified install actions."""
from __future__ import annotations

import sys
import threading
from pathlib import Path

from studio.deps import native_tools, wine as wine_status_module
from studio.i18n import tr
from studio.paths import resolve_deps_dir
from studio.server.context import ServerContext
from studio.server.methods.env import invalidate_probe_cache, probe_configured_env
from studio.server.rpc import invalid_params

# Component id / action name -> deps CLI action. Supports both short names and full CLI actions.
INSTALL_ACTIONS = {
    'blender': 'install-blender',
    'install-blender': 'install-blender',
    'addon': 'install-addon',
    'install-addon': 'install-addon',
    'update-addon': 'update-addon',
    'animestudio': 'install-animestudio',
    'install-animestudio': 'install-animestudio',
    'update-animestudio': 'update-animestudio',
    'shared-tools': 'install-shared-tools',
    'install-shared-tools': 'install-shared-tools',
    'index': 'download-index',
    'download-index': 'download-index',
    'update-index': 'update-index',
    'import-index': 'import-index',
    'eff-runtime': 'install-eff-runtime',
    'install-eff-runtime': 'install-eff-runtime',
    'uninstall-eff-runtime': 'uninstall-eff-runtime',
    'switcher': 'install-switcher',
    'install-switcher': 'install-switcher',
    'uninstall-switcher': 'uninstall-switcher',
    'bem-tools': 'install-bem-tools',
    'install-bem-tools': 'install-bem-tools',
    'update-bem-tools': 'update-bem-tools',
    'xxmi': 'install-xxmi',
    'install-xxmi': 'install-xxmi',
    'uninstall-xxmi': 'uninstall-xxmi',
    'be-runtime': 'install-be-runtime',
    'install-be-runtime': 'install-be-runtime',
    'wine-dotnet': 'install-wine-dotnet',
    'install-wine-dotnet': 'install-wine-dotnet',
    'host-dotnet': 'install-host-dotnet',
    'install-host-dotnet': 'install-host-dotnet',
}

# Resource lock groups: actions touching the same directory/archive share a single-flight key.
# The first key is the component the action actually installs, not a prerequisite.
# Note that install-shared-tools depends on blender + addon, so it shares their resource locks
# to prevent racing against an in-flight Blender or EFF_Blender download/extraction.
ACTION_RESOURCES: dict[str, tuple[str, ...]] = {
    'install-blender': ('blender',),
    'install-addon': ('eff_addon',),
    'update-addon': ('eff_addon',),
    'install-animestudio': ('animestudio',),
    'update-animestudio': ('animestudio',),
    'install-shared-tools': ('shared_tools', 'blender', 'eff_addon'),
    'download-index': ('eff_index', 'animestudio'),
    'update-index': ('eff_index', 'animestudio'),
    'import-index': ('eff_index', 'animestudio'),
    'install-eff-runtime': ('eff_runtime',),
    'uninstall-eff-runtime': ('eff_runtime',),
    'install-switcher': ('eff_switcher',),
    'uninstall-switcher': ('eff_switcher',),
    'install-bem-tools': ('bem_tools',),
    'update-bem-tools': ('bem_tools',),
    'install-xxmi': ('xxmi_launcher',),
    'uninstall-xxmi': ('xxmi_launcher',),
    'install-be-runtime': ('be_runtime',),
    'install-wine-dotnet': ('wine_dotnet',),
    'install-host-dotnet': ('host_dotnet',),
}

# Sensible sequential installation order for "install everything missing".
INSTALL_ALL_ORDER = ['install-blender', 'install-addon', 'install-animestudio', 'install-shared-tools']

_INFLIGHT_LOCK = threading.Lock()
_INFLIGHT_BY_CTX: dict[int, dict[str, str]] = {}


def _deps_cli_command(ctx: ServerContext, action: str) -> list[str]:
    if getattr(sys, 'frozen', False):
        exe_dir = Path(sys.executable).resolve().parent
        for name in ('efmi2eff-cli.exe', 'efmi-converter-cli.exe', 'efmi2eff-cli', 'efmi-converter-cli'):
            candidate = exe_dir / name
            if candidate.is_file():
                return [str(candidate), '--deps-action', action]
    return [sys.executable, str(ctx.resource_root / 'studio' / 'cli' / 'deps.py'), '--action', action]


def _find_or_reserve_inflight(
    ctx: ServerContext,
    resources: set[str],
    start_fn,
) -> tuple[str, bool]:
    """Single-flight guard per ServerContext + resource group.

    Returns ``(job_id, deduplicated)``. Cleans finished jobs automatically before
    checking for conflicts so only actively running jobs hold locks.
    """
    ctx_key = id(ctx)
    with _INFLIGHT_LOCK:
        active_map = _INFLIGHT_BY_CTX.setdefault(ctx_key, {})
        # Prune completed/cancelled/errored entries
        for rkey in list(active_map):
            existing = ctx.jobs.get(active_map[rkey])
            if existing is None or existing.status != 'running':
                del active_map[rkey]
        # Reuse existing running job if any target resource is already locked
        for rkey in sorted(resources):
            if rkey in active_map:
                return active_map[rkey], True
        job = start_fn()
        for rkey in resources:
            active_map[rkey] = job.id
        return job.id, False


def _verify_installed(ctx: ServerContext, steps: list[str], settings: dict) -> None:
    targets: set[str] = set()
    for step in steps:
        key = ACTION_RESOURCES[step][0]
        if step.startswith('uninstall-'):
            targets.discard(key)
        else:
            targets.add(key)
    failures = []
    if targets & {'wine_dotnet', 'host_dotnet'}:
        status = wine_status_module.wine_status(settings.get('wine_prefix'), deps_dir=resolve_deps_dir(ctx.data_root))
        if 'wine_dotnet' in targets and not status['dotnet10DesktopVersion']:
            failures.append(f'Wine .NET Desktop 10: {status["prefix"]}')
        if 'host_dotnet' in targets and not status['hostDotnet10']:
            failures.append(f'.NET 10: {status["hostDotnetRoot"]}')
        targets.difference_update(('wine_dotnet', 'host_dotnet'))
    if targets:
        # Both caches were invalidated at exit. A concurrent probe started after
        # that boundary can provide the same fresh result without a second scan.
        snapshot = probe_configured_env(ctx, settings, force=False)
        for key in sorted(targets):
            entry = snapshot.get(key) or {}
            if not entry.get('ok'):
                failures.append(f'{entry.get("name") or key}: {entry.get("hint") or entry.get("path") or key}')
    if failures:
        raise RuntimeError(tr('deps.errors.verification_failed', detail='; '.join(failures)))


def register(registry: dict) -> None:

    def deps_list(ctx: ServerContext, params):
        force = isinstance(params, dict) and bool(params.get('force'))
        info = probe_configured_env(ctx, ctx.settings(), force=force)
        missing = [key for key, value in info.items() if isinstance(value, dict) and not value.get('ok', True)]
        return {'deps': info, 'missing': missing}

    def deps_install(ctx: ServerContext, params):
        if not isinstance(params, dict):
            raise invalid_params('deps.install expects an object')
        component = str(params.get('component') or '').strip()
        if component == 'all':
            raw_list = params.get('components')
            if isinstance(raw_list, list) and raw_list:
                steps: list[str] = []
                for item in raw_list:
                    mapped = INSTALL_ACTIONS.get(str(item).strip())
                    if mapped is None:
                        raise invalid_params(f'unknown dependency component: {item!r}', {'known': sorted(INSTALL_ACTIONS)})
                    if mapped not in steps:
                        steps.append(mapped)
            else:
                steps = list(INSTALL_ALL_ORDER)
            resources: set[str] = set()
            for step in steps:
                resources.update(ACTION_RESOURCES.get(step, (step,)))
            job_id, dedup = _find_or_reserve_inflight(
                ctx,
                resources,
                lambda: _start_cli_job(ctx, 'install-all', params, steps=steps),
            )
            return {'jobId': job_id, 'jobIds': [job_id], 'deduplicated': dedup}

        action = INSTALL_ACTIONS.get(component)
        if action is None:
            raise invalid_params(f'unknown dependency component: {component!r}', {'known': sorted(INSTALL_ACTIONS)})
        resources = set(ACTION_RESOURCES.get(action, (action,)))
        job_id, dedup = _find_or_reserve_inflight(
            ctx,
            resources,
            lambda: _start_cli_job(ctx, action, params),
        )
        return {'jobId': job_id, 'deduplicated': dedup}

    def deps_cancel(ctx: ServerContext, params):
        job_id = str((params or {}).get('jobId') or '')
        return {'cancelled': ctx.jobs.cancel(job_id)}

    def deps_wine_status(ctx: ServerContext, params):
        """Report the effective Wine prefix, Wine .NET runtimes, and host .NET 10."""
        prefix = None
        if isinstance(params, dict):
            prefix = params.get('prefix') or None
        settings = ctx.settings()
        status = wine_status_module.wine_status(
            prefix or settings.get('wine_prefix') or None,
            deps_dir=resolve_deps_dir(ctx.data_root),
        )
        status['configured'] = str(settings.get('wine_prefix') or '')
        status['configuredBinary'] = str(settings.get('wine_binary') or '')
        status['summary'] = wine_status_module.describe(status)
        return {'wine': status}

    def deps_ai_rigging_status(ctx: ServerContext, params):
        from studio.deps.ai_rigging import get_ai_rigging_status

        p = params if isinstance(params, dict) else {}
        return get_ai_rigging_status(ctx.data_root, probe_hardware=bool(p.get('probeHardware', True)))

    def deps_ai_rigging_install_runtime(ctx: ServerContext, params):
        from studio.deps.ai_rigging import install_ai_rigging_runtime

        p = params if isinstance(params, dict) else {}
        return install_ai_rigging_runtime(
            ctx.data_root,
            backend=str(p.get('backend') or 'auto'),
            mirror=str(p.get('mirror') or 'auto'),
        )

    def deps_ai_rigging_download_model(ctx: ServerContext, params):
        from studio.deps.ai_rigging import download_ai_rigging_model

        p = params if isinstance(params, dict) else {}
        model_id = str(p.get('modelId') or '').strip()
        if not model_id:
            raise invalid_params('modelId is required')
        return download_ai_rigging_model(
            model_id,
            ctx.data_root,
            mirror=str(p.get('mirror') or 'auto'),
        )

    def deps_ai_rigging_import_model(ctx: ServerContext, params):
        from studio.deps.ai_rigging import import_ai_rigging_model

        p = params if isinstance(params, dict) else {}
        model_id = str(p.get('modelId') or '').strip()
        source_path = str(p.get('sourcePath') or '').strip()
        if not model_id or not source_path:
            raise invalid_params('modelId and sourcePath are required')
        return import_ai_rigging_model(model_id, source_path, ctx.data_root)

    def deps_ai_rigging_remove(ctx: ServerContext, params):
        from studio.deps.ai_rigging import remove_ai_rigging_asset

        p = params if isinstance(params, dict) else {}
        target = str(p.get('target') or '').strip()
        if not target:
            raise invalid_params('target is required')
        return remove_ai_rigging_asset(target, ctx.data_root)

    registry['deps.list'] = deps_list
    registry['deps.install'] = deps_install
    registry['deps.cancel'] = deps_cancel
    registry['deps.wineStatus'] = deps_wine_status
    registry['deps.aiRigging.status'] = deps_ai_rigging_status
    registry['deps.aiRigging.installRuntime'] = deps_ai_rigging_install_runtime
    registry['deps.aiRigging.downloadModel'] = deps_ai_rigging_download_model
    registry['deps.aiRigging.importModel'] = deps_ai_rigging_import_model
    registry['deps.aiRigging.remove'] = deps_ai_rigging_remove


def _start_cli_job(ctx: ServerContext, action: str, params: dict, *, steps: list[str] | None = None):
    settings = ctx.settings()
    cmd = _deps_cli_command(ctx, action)
    cmd.append('--yes')
    cmd += ['--data-root', str(ctx.data_root)]
    if steps:
        cmd += ['--components', ','.join(steps)]
    game = params.get('game') or settings.get('game_dir')
    blender = params.get('blender') or settings.get('blender_path')
    index_file = params.get('indexFile') or params.get('index_file')
    if game:
        cmd += ['--game', str(game)]
    if blender:
        cmd += ['--blender', str(blender)]
    animestudio = params.get('animestudio') or settings.get('animestudio_path')
    eff_addon = params.get('eff_addon') or settings.get('eff_addon_path')
    if animestudio:
        cmd += ['--animestudio', str(animestudio)]
    if eff_addon:
        cmd += ['--eff-addon', str(eff_addon)]
    if index_file:
        cmd += ['--index-file', str(index_file)]
    wine_prefix = params.get('winePrefix') or params.get('wine_prefix') or settings.get('wine_prefix')
    if wine_prefix and action == 'install-wine-dotnet':
        cmd += ['--wine-prefix', str(wine_prefix)]

    def finish(success: bool) -> None:
        # Even cancellation or a later failed step can leave a changed installation.
        native_tools.invalidate_toolchain_cache()
        invalidate_probe_cache()
        if success:
            _verify_installed(ctx, steps or [action], {
                **settings, 'game_dir': game, 'blender_path': blender, 'eff_addon_path': eff_addon,
                'animestudio_path': animestudio, 'wine_prefix': wine_prefix,
            })

    return ctx.jobs.start('deps', cmd, cwd=ctx.resource_root, label=action, on_exit=finish)
