"""EFMI EcosystemAdapter implementation."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from studio.ecosystems.base import EcosystemCapabilities, RuntimeStatus
from studio.ecosystems.efmi.library import (
    delete_efmi_mod,
    import_efmi_mod,
    scan_efmi_library,
    set_efmi_mod_enabled,
)
from studio.ecosystems.efmi.runtime import probe_efmi_runtime


class EfmiAdapter:
    id = 'efmi'
    display_name = 'EFMI (XXMI)'

    def capabilities(self) -> EcosystemCapabilities:
        return EcosystemCapabilities(
            can_convert=False,
            requires_blender=False,
            supports_keybinds=False,
            supports_texture_optimize=False,
            supports_options_presets=False,
            supports_direct_launch=True,
            runtime_toggle_mode='launch_mode',
        )

    def probe_runtime(self, ctx: Any) -> RuntimeStatus:
        return probe_efmi_runtime(ctx)

    def toggle_runtime(self, ctx: Any, enabled: bool) -> RuntimeStatus:
        del enabled
        # EFMI has no persistent file toggle: injection happens at game launch via XXMI.
        status = probe_efmi_runtime(ctx)
        status.warnings = list(status.warnings) + ['efmi_toggle_is_launch_mode']
        return status

    def scan_mods(self, ctx: Any, *, force: bool = False) -> dict[str, Any]:
        return scan_efmi_library(ctx, force=force)

    def set_mod_enabled(self, ctx: Any, mod_id: str, enabled: bool, *, in_active_dir: bool = True) -> dict[str, Any]:
        del in_active_dir
        res = set_efmi_mod_enabled(ctx, mod_id, enabled)
        scan = self.scan_mods(ctx, force=False)
        ctx.notify('ecosystem.mods.changed', {'ecosystem': 'efmi', 'scan': scan})
        return {'result': res, 'scan': scan}

    def delete_mod(self, ctx: Any, mod_id: str, *, in_active_dir: bool = True) -> dict[str, Any]:
        del in_active_dir
        deleted = delete_efmi_mod(ctx, mod_id)
        scan = self.scan_mods(ctx, force=False)
        ctx.notify('ecosystem.mods.changed', {'ecosystem': 'efmi', 'scan': scan})
        return {'deleted': deleted, 'scan': scan}

    def import_mod(
        self,
        ctx: Any,
        source_path: Path,
        *,
        overwrite: bool = False,
        move_source: bool = False,
    ) -> dict[str, Any]:
        imported = import_efmi_mod(
            ctx, source_path, overwrite=overwrite, move_source=move_source
        )
        scan = self.scan_mods(ctx, force=False)
        ctx.notify('ecosystem.mods.changed', {'ecosystem': 'efmi', 'scan': scan})
        return {'imported': imported, 'scan': scan}

    def build_convert_command(self, ctx: Any, opts: dict[str, Any]) -> list[str] | None:
        del ctx, opts
        return None

    def describe_for_viewer(self, ctx: Any, target: dict[str, Any]) -> dict[str, Any]:
        from studio.ecosystems.efmi.viewer import describe_efmi_for_viewer
        return describe_efmi_for_viewer(ctx, Path(str(target['path'])))
