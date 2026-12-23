"""Runtime helper for enabling/importing the EFF_Blender addon in headless runs."""
import os

from studio.ecosystems.eff.blender_runner import put_eff_addon_on_path


def ensure_eff_addon():
    import bpy
    path_error: FileNotFoundError | None = None
    explicit_addon = (os.environ.get('EFF_ADDON_DIR') or '').strip()
    try:
        put_eff_addon_on_path(explicit_addon or None)
    except FileNotFoundError as exc:
        if explicit_addon:
            raise RuntimeError(
                'EFF_Blender addon is not importable; install it for Blender 5.2, '
                'or point the EFF_Blender path in Dependencies at the EFF_Blender folder '
                f'(searched: {exc})'
            ) from exc
        path_error = exc
    try:
        import addon_utils

        addon_utils.enable('EFF_Blender')
    except (ImportError, RuntimeError, ValueError):
        pass

    try:
        import EFF_Blender
    except ImportError as exc:
        detail = f' (searched: {path_error})' if path_error is not None else ''
        raise RuntimeError(
            'EFF_Blender addon is not importable; install it for Blender 5.2, '
            'or point the EFF_Blender path in Dependencies at the EFF_Blender folder'
            f'{detail}'
        ) from exc

    def ops_ready() -> bool:
        try:
            return (
                hasattr(bpy.ops, 'eiem')
                and hasattr(bpy.ops.eiem, 'import_package')
                and hasattr(bpy.ops.eiem, 'export_package')
            )
        except (AttributeError, RuntimeError):
            return False

    if not ops_ready():
        try:
            EFF_Blender.register()
        except ValueError:
            # Classes can remain registered while operator visibility is stale.
            # In that case addon_utils.enable() above is the recovery path.
            if not ops_ready():
                raise
    return EFF_Blender
