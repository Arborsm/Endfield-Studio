"""BEM EcosystemAdapter implementation."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from studio.ecosystems.base import EcosystemCapabilities, RuntimeStatus
from studio.ecosystems.bem.library import (
    delete_bem_mod,
    import_bem_source,
    scan_bem_library,
    set_bem_mod_enabled,
)
from studio.ecosystems.bem.runtime import probe_bem_runtime, toggle_bem_runtime


def build_bem_convert_command(ctx: Any, opts: dict[str, Any]) -> list[str]:
    """Build the pure-Python BEM conversion CLI worker command."""
    mod_dir = str(opts.get('modDir') or '').strip()
    if not mod_dir:
        raise ValueError('bem convert requires "modDir"')
    if getattr(sys, 'frozen', False):
        cmd = [sys.executable, '--bem-convert-worker', '--mod', mod_dir]
    else:
        cli = ctx.resource_root / 'studio' / 'cli' / 'convert_bem.py'
        cmd = [sys.executable, str(cli), '--mod', mod_dir]
    if opts.get('character'):
        cmd += ['--character', str(opts['character'])]
    if opts.get('out'):
        cmd += ['--out', str(opts['out'])]
    bem_name = opts.get('bemName') or opts.get('name')
    if bem_name:
        cmd += ['--name', str(bem_name)]
    bem_author = opts.get('bemAuthor') or opts.get('author')
    if bem_author:
        cmd += ['--author', str(bem_author)]
    if opts.get('deploy'):
        cmd.append('--deploy')
    if opts.get('autoEnable'):
        cmd.append('--auto-enable')
    if opts.get('staticOnly'):
        cmd.append('--static-only')
    if opts.get('bemDir'):
        cmd += ['--bem-dir', str(opts['bemDir'])]
    if opts.get('bemTools'):
        cmd += ['--bem-tools', str(opts['bemTools'])]
    if opts.get('allowDownload') is False:
        cmd.append('--no-download')
    if opts.get('dryRun'):
        cmd.append('--dry-run')
    return cmd


class BemAdapter:
    id = 'bem'
    display_name = 'BEM (Better Endfield)'

    def capabilities(self) -> EcosystemCapabilities:
        return EcosystemCapabilities(
            can_convert=True,
            requires_blender=False,
            supports_keybinds=False,
            supports_texture_optimize=False,
            supports_options_presets=True,
            supports_direct_launch=False,
            runtime_toggle_mode='proxy_and_ini',
        )

    def probe_runtime(self, ctx: Any) -> RuntimeStatus:
        return probe_bem_runtime(ctx)

    def toggle_runtime(self, ctx: Any, enabled: bool) -> RuntimeStatus:
        return toggle_bem_runtime(ctx, enabled)

    def scan_mods(self, ctx: Any, *, force: bool = False) -> dict[str, Any]:
        return scan_bem_library(ctx, force=force)

    def set_mod_enabled(self, ctx: Any, mod_id: str, enabled: bool, *, in_active_dir: bool = True) -> dict[str, Any]:
        del in_active_dir
        res = set_bem_mod_enabled(ctx, mod_id, enabled)
        scan = self.scan_mods(ctx, force=False)
        ctx.notify('ecosystem.mods.changed', {'ecosystem': 'bem', 'scan': scan})
        return {'result': res, 'scan': scan}

    def delete_mod(self, ctx: Any, mod_id: str, *, in_active_dir: bool = True) -> dict[str, Any]:
        del in_active_dir
        deleted = delete_bem_mod(ctx, mod_id)
        scan = self.scan_mods(ctx, force=False)
        ctx.notify('ecosystem.mods.changed', {'ecosystem': 'bem', 'scan': scan})
        return {'deleted': deleted, 'scan': scan}

    def import_mod(self, ctx: Any, source_path: Path, *, overwrite: bool = False) -> dict[str, Any]:
        imported = import_bem_source(ctx, source_path, overwrite=overwrite)
        scan = self.scan_mods(ctx, force=False)
        ctx.notify('ecosystem.mods.changed', {'ecosystem': 'bem', 'scan': scan})
        return {'imported': imported, 'scan': scan}

    def build_convert_command(self, ctx: Any, opts: dict[str, Any]) -> list[str] | None:
        return build_bem_convert_command(ctx, opts)

    def describe_for_viewer(self, ctx: Any, target: dict[str, Any]) -> dict[str, Any]:
        from studio.ecosystems.bem.viewer import describe_bem_for_viewer
        return describe_bem_for_viewer(ctx, Path(str(target['path'])))
