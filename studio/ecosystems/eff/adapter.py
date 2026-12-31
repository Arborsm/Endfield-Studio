"""EFF EcosystemAdapter delegating to EFF mod library service, converter command, and viewer."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from studio.core.mod_library.activation import (
    activate_mod_in_library,
    deactivate_mod_to_library,
    delete_eff_mod,
)
from studio.core.mod_library.importer import import_eff_source
from studio.core.mod_library.service import (
    LIBRARY_MUTATION_LOCK,
    resolve_plugin_dir,
    scan_eff_library,
)
from studio.ecosystems.base import EcosystemCapabilities, ModRecord, RuntimeStatus
from studio.ecosystems.eff.convert_cmd import build_convert_command as build_eff_convert_command
from studio.ecosystems.eff.runtime import probe_eff_runtime, toggle_eff_runtime
from studio.viewer.package_descriptor import describe_package


class EffAdapter:
    """Adapter bridging the EFF Format-3 ecosystem into Studio's unified interface."""

    id = 'eff'
    display_name = 'EFF'

    def capabilities(self) -> EcosystemCapabilities:
        return EcosystemCapabilities(
            can_convert=True,
            requires_blender=True,
            supports_keybinds=True,
            supports_texture_optimize=True,
            supports_options_presets=False,
            supports_direct_launch=False,
            runtime_toggle_mode='dll_rename',
        )

    def probe_runtime(self, ctx: Any) -> RuntimeStatus:
        return probe_eff_runtime(ctx)

    def toggle_runtime(self, ctx: Any, enabled: bool) -> RuntimeStatus:
        return toggle_eff_runtime(ctx, enabled)

    def scan_mods(self, ctx: Any, *, force: bool = False) -> dict[str, Any]:
        raw = scan_eff_library(ctx, {'force': force})
        records: list[dict[str, Any]] = []
        for entry in raw.get('entries') or []:
            folder = str(entry.get('folder_name') or '')
            rec = ModRecord(
                id=folder,
                ecosystem='eff',
                name=folder,
                path=str(entry.get('path') or ''),
                enabled=bool(entry.get('active')),
                char_id=str(entry.get('char_id') or ''),
                char_display=str(entry.get('char_display') or ''),
                size_mb=float(entry.get('size_mb') or 0.0),
                preview=entry.get('preview'),
                preview_full=entry.get('previewFull'),
                switch_count=int(entry.get('switch_count') or 0),
                managed=bool(entry.get('managed', True)),
                in_active_dir=bool(entry.get('in_mods', True)),
                imported_at=float(entry.get('imported_at') or 0.0),
                meta={
                    'folder_name': folder,
                    'in_mods': bool(entry.get('in_mods', True)),
                    'export_state': entry.get('export_state'),
                    'export_stale_reason': entry.get('export_stale_reason'),
                    'export_severity': entry.get('export_severity'),
                    'export_studio_version': entry.get('export_studio_version'),
                    'exported_at': entry.get('exported_at'),
                    'imported_at': float(entry.get('imported_at') or 0.0),
                    'imported_at_iso': entry.get('imported_at_iso') or '',
                    'origin': entry.get('origin') or '',
                    'note': entry.get('note') or '',
                    'tags': entry.get('tags') or [],
                    'converter_rev': int(entry.get('converter_rev') or 0),
                    'missed_milestones_count': int(entry.get('missed_milestones_count') or 0),
                    'source_status': entry.get('source_status') or '',
                    'can_reconvert': bool(entry.get('can_reconvert')),
                },
            )
            records.append(rec.to_dict())
        return {
            'ecosystem': 'eff',
            'entries': records,
            'active_count': int(raw.get('active_count') or 0),
            'library_count': int(raw.get('library_count') or 0),
            'conflict_chars': list(raw.get('conflict_chars') or []),
            'conflicts': raw['conflicts'],
            'root_id': raw.get('pluginRootId'),
            'raw': raw,
        }

    def set_mod_enabled(
        self,
        ctx: Any,
        mod_id: str,
        enabled: bool,
        *,
        in_active_dir: bool = True,
        exclusive: bool = True,
    ) -> dict[str, Any]:
        del in_active_dir
        with LIBRARY_MUTATION_LOCK:
            plugin = resolve_plugin_dir(ctx, None)
            if enabled:
                res = activate_mod_in_library(
                    ctx.resource_root,
                    plugin,
                    mod_id,
                    data_root=ctx.data_root,
                    enforce_mutex=exclusive,
                )
            else:
                res = deactivate_mod_to_library(plugin, mod_id, data_root=ctx.data_root)
        scan = self.scan_mods(ctx, force=False)
        ctx.notify('mods.changed', scan.get('raw') or {})
        ctx.notify('ecosystem.mods.changed', {'ecosystem': 'eff', 'scan': scan})
        return {'result': res, 'scan': scan}

    def delete_mod(
        self,
        ctx: Any,
        mod_id: str,
        *,
        in_active_dir: bool = True,
    ) -> dict[str, Any]:
        with LIBRARY_MUTATION_LOCK:
            plugin = resolve_plugin_dir(ctx, None)
            delete_eff_mod(plugin, mod_id, in_active_dir, data_root=ctx.data_root)
        scan = self.scan_mods(ctx, force=False)
        ctx.notify('mods.changed', scan.get('raw') or {})
        ctx.notify('ecosystem.mods.changed', {'ecosystem': 'eff', 'scan': scan})
        return {'deleted': mod_id, 'scan': scan}

    def import_mod(
        self,
        ctx: Any,
        source_path: Path,
        *,
        overwrite: bool = False,
        move_source: bool = False,
    ) -> dict[str, Any]:
        with LIBRARY_MUTATION_LOCK:
            plugin = resolve_plugin_dir(ctx, None)
            imported = import_eff_source(
                source_path,
                plugin,
                overwrite=overwrite,
                move_source=move_source,
                data_root=ctx.data_root,
            )
        scan = self.scan_mods(ctx, force=False)
        ctx.notify('mods.changed', scan.get('raw') or {})
        ctx.notify('ecosystem.mods.changed', {'ecosystem': 'eff', 'scan': scan})
        return {'imported': [str(p) for p in imported], 'scan': scan}

    def build_convert_command(self, ctx: Any, opts: dict[str, Any]) -> list[str] | None:
        return build_eff_convert_command(ctx, opts)

    def describe_for_viewer(self, ctx: Any, target: dict[str, Any]) -> dict[str, Any]:
        del ctx
        pkg_dir = Path(str(target['path'])).resolve()
        model = describe_package(pkg_dir)
        model['ecosystem'] = 'eff'
        model['capabilities'] = {
            'animation': True,
            'expressions': True,
            'saveState': True,
        }
        return model
