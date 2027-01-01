"""Runtime helper for enabling/importing the EFF_Blender addon in headless runs."""
import atexit
import os
import shutil
import tempfile
from pathlib import Path

from studio.ecosystems.eff.blender_runner import put_eff_addon_on_path

_IMPORT_ALIAS_CACHE: dict[Path, Path] = {}
_IMPORT_ALIAS_CLEANUPS: list[Path] = []
_IMPORT_ALIAS_SKIP_DIRS = frozenset({'.studio-workshop-backup', '__pycache__'})


def _cleanup_import_aliases() -> None:
    while _IMPORT_ALIAS_CLEANUPS:
        alias = _IMPORT_ALIAS_CLEANUPS.pop()
        shutil.rmtree(alias, ignore_errors=True)
    _IMPORT_ALIAS_CACHE.clear()


atexit.register(_cleanup_import_aliases)


def _prepare_importable_eff_dir(directory: str | os.PathLike[str]) -> str:
    """Return a directory containing ``mod.ini`` for ``EFF_Blender``.

    Library-disabled EFF packages store their manifest as ``mod.ini.off`` so
    the game runtime ignores them, while upstream ``EFF_Blender`` hardcodes
    ``mod.ini`` during import and ``author_format3`` checks that every resolved
    resource path stays inside the import root (ruling out symlinks/junctions
    to outside directories). Build a non-destructive hardlink/copy view whose
    lifetime lasts until Blender exits so the original package is never mutated.
    """
    src = Path(directory)
    if (src / 'mod.ini').is_file() or not (src / 'mod.ini.off').is_file():
        return str(directory)

    resolved = src.resolve()
    cached = _IMPORT_ALIAS_CACHE.get(resolved)
    if cached is not None and (cached / 'mod.ini').is_file():
        return str(cached)

    base_env = (os.environ.get('EFF_STUDIO_IMPORT_VIEW_ROOT') or '').strip()
    base_dir = Path(base_env) if base_env else None
    if base_dir is not None:
        base_dir.mkdir(parents=True, exist_ok=True)
        alias_root = Path(tempfile.mkdtemp(prefix='eff_import_view_', dir=str(base_dir)))
    else:
        alias_root = Path(tempfile.mkdtemp(prefix='eff_import_view_'))

    try:
        for walk_root, dirs, files in os.walk(resolved):
            dirs[:] = [d for d in dirs if d not in _IMPORT_ALIAS_SKIP_DIRS]
            rel = Path(walk_root).relative_to(resolved)
            out_dir = alias_root / rel
            out_dir.mkdir(parents=True, exist_ok=True)
            for fn in files:
                s_file = Path(walk_root) / fn
                if rel == Path('.') and fn == 'mod.ini.off':
                    shutil.copy2(s_file, out_dir / 'mod.ini')
                    continue
                d_file = out_dir / fn
                try:
                    os.link(s_file, d_file)
                except OSError:
                    shutil.copy2(s_file, d_file)
    except Exception:
        shutil.rmtree(alias_root, ignore_errors=True)
        raise

    _IMPORT_ALIAS_CACHE[resolved] = alias_root
    _IMPORT_ALIAS_CLEANUPS.append(alias_root)
    return str(alias_root)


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


def import_eff_package(
    directory: str | os.PathLike[str],
    *,
    clean: bool = False,
    include_physics: bool = False,
    include_face: bool = False,
):
    """Call ``bpy.ops.eiem.import_package`` with ``include_face`` when supported.

    EFF_Blender >= 0.50.44 (``2ec4001``) defaults ``include_face=True`` and builds
    a live Face Rig plus optional ``eiem_face_picker`` Armature whenever an
    EFFSOURCE package ships ``face/avatar.json`` or ``face/presets.json``.
    Headless conversion, audit, and auto-rig pipelines do not need face-rig
    widgets and expect only the character deformation armature.
    """
    import bpy

    op = bpy.ops.eiem.import_package
    import_dir = _prepare_importable_eff_dir(directory)
    kwargs: dict[str, object] = {
        'directory': import_dir,
        'clean': bool(clean),
        'include_physics': bool(include_physics),
    }
    try:
        props = op.get_rna_type().properties
        if 'include_face' in props:
            kwargs['include_face'] = bool(include_face)
    except (AttributeError, RuntimeError, TypeError):
        pass
    return op(**kwargs)


def is_rig_armature(obj) -> bool:
    """Return True for a character/mod skeleton Armature (excluding face-picker rigs)."""
    if getattr(obj, 'type', None) != 'ARMATURE':
        return False
    try:
        if obj.get('eiem_face_picker'):
            return False
    except (AttributeError, TypeError):
        pass
    return True


def scene_rig_armatures(bpy_module=None) -> list:
    """Return all non-face-picker Armature objects in ``bpy.data.objects``."""
    if bpy_module is None:
        import bpy as bpy_module
    return [o for o in bpy_module.data.objects if is_rig_armature(o)]
