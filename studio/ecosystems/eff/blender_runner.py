"""Blender & Python stage runner helpers for the EFMI -> EFF conversion pipeline."""
from __future__ import annotations

from collections.abc import Callable
import contextlib
import os
from pathlib import Path
import runpy
import sys
from typing import Any

from studio import platform_compat as pc
from studio.ecosystems.eff.source_gen import run_subprocess
from studio.paths import app_root, resolve_deps_dir

DEFAULT_BLENDER = Path('C:/Program Files/Blender Foundation/Blender 5.2/blender.exe')


def rel_or_abs(value: str | Path, base: Path | None = None) -> Path:
    """Resolve a path relative to ``base`` (or CWD) unless already absolute."""
    raw = str(value).strip()
    if not pc.NATIVE_WINDOWS and pc.is_windows_drive_path(raw):
        roots: list[Path] = [base or Path.cwd(), app_root()]
        try:
            from studio.core.settings import load_settings
            from studio.paths import data_root

            roots.append(data_root())
            saved_game = str(load_settings().get('game_dir') or '').strip()
            if saved_game:
                roots.append(Path(saved_game).expanduser())
        except (ImportError, OSError, TypeError, ValueError):
            pass
        resolved = pc.resolve_host_path(raw, fallback_roots=roots)
        if resolved is not None:
            return resolved
        raise ValueError(
            f'Windows path cannot be used directly on this platform: {raw!r}. '
            'Update the path (for example install_dir / --install) to a local Linux path.'
        )
    p = Path(raw).expanduser()
    if p.is_absolute():
        return p
    return ((base or Path.cwd()) / p).resolve()


def normalize_switch_variable(value: str) -> str:
    """Ensure an EFMI/EFF variable token begins with ``$``."""
    text = str(value).strip()
    return text if text.startswith('$') else '$' + text


def parse_switch_assignments(
    values: list[str] | None,
    field: str,
) -> dict[str, dict[str, str]]:
    """Parse repeatable ``$var=value`` CLI assignments into override dictionaries."""
    result: dict[str, dict[str, str]] = {}
    for item in values or []:
        if '=' not in item:
            raise SystemExit(f'invalid switch override {item!r}; expected $variable=value')
        variable, value = item.split('=', 1)
        variable = normalize_switch_variable(variable)
        result.setdefault(variable, {})[field] = value.strip()
    return result


def default_addon_parent() -> Path:
    """Return the first ``addons`` parent directory that contains ``EFF_Blender``."""
    deps = resolve_deps_dir()
    for addon_dir in pc.eff_addon_dir_candidates(deps, app_root()):
        if (addon_dir / '__init__.py').is_file():
            return addon_dir.parent
    return deps / 'addon-scripts' / 'addons'


def default_blender(root: Path | None = None) -> Path:
    """Best-guess Blender executable for dry runs and ``bpy-module`` mode."""
    for candidate in pc.blender_candidates(resolve_deps_dir(), root or app_root()):
        if candidate.is_file():
            return candidate
    return DEFAULT_BLENDER


def blender_scripts_root(addon_path: str | Path | None = None) -> Path | None:
    """Derive ``BLENDER_USER_SCRIPTS`` from an ``EFF_Blender`` or ``addons`` directory."""
    parent = Path(addon_path).resolve() if addon_path else default_addon_parent()
    if parent.name.lower() == 'eff_blender':
        parent = parent.parent
    if parent.name.lower() == 'addons':
        return parent.parent
    if (parent / 'addons' / 'EFF_Blender').is_dir():
        return parent
    return None


def addon_parent_dir(addon_path: str | Path | None = None) -> Path:
    """Return the directory to put on ``sys.path`` so ``import EFF_Blender`` works.

    *addon_path* may be the ``EFF_Blender`` directory itself or any parent of
    it (an ``addons`` dir, a Blender ``scripts`` dir, or a custom location).
    """
    path = Path(addon_path).resolve() if addon_path else default_addon_parent()
    if path.name.lower() == 'eff_blender' and (path / '__init__.py').is_file():
        return path.parent
    if (path / 'EFF_Blender' / '__init__.py').is_file():
        return path
    # A Blender ``scripts`` directory (or any parent of an add-on directory):
    # look one level down in the directories Blender itself scans.
    for child in ('addons', 'addons_core'):
        candidate = path / child
        if (candidate / 'EFF_Blender' / '__init__.py').is_file():
            return candidate
    raise FileNotFoundError(
        f'no EFF_Blender add-on found in {path} (or its addons / addons_core subdirectory)'
    )


def put_eff_addon_on_path(addon_path: str | Path | None = None) -> Path:
    """Make the add-on at *addon_path* (or ``EFF_ADDON_DIR``) importable.

    Blender only discovers ``addons`` directories on its own; an add-on the
    user copied elsewhere (for example a Blender ``addons_core`` directory, or
    a custom path chosen in the dependency page) is put on ``sys.path``
    explicitly so the running export uses exactly the copy the dependency page
    validated.
    """
    configured = addon_path or os.environ.get('EFF_ADDON_DIR') or None
    parent = addon_parent_dir(configured)
    if str(parent) not in sys.path:
        sys.path.insert(0, str(parent))
    return parent


def load_bpy_with_eff(addon_path: str | Path | None = None):
    """Import ``bpy`` in-process and ensure ``EFF_Blender`` operators are registered."""
    try:
        import bpy
    except ImportError as exc:
        raise RuntimeError(
            'bpy module is not installed in this Python environment; '
            'use the project .venv or install bpy==5.2.5'
        ) from exc

    def ops_ready() -> bool:
        try:
            return (
                hasattr(bpy.ops, 'eiem')
                and hasattr(bpy.ops.eiem, 'import_package')
                and hasattr(bpy.ops.eiem, 'export_package')
            )
        except AttributeError:
            return False

    parent = put_eff_addon_on_path(addon_path)

    try:
        import addon_utils

        addon_utils.enable('EFF_Blender')
    except Exception:  # noqa: BLE001 - Broad catch: fall back to direct register()
        pass
    if ops_ready():
        return bpy

    import EFF_Blender
    EFF_Blender.register()
    return bpy


class _TeeTextStream:
    """Write text simultaneously to a stage log file and the parent stdout."""

    def __init__(self, file_stream: Any, mirror_stream: Any) -> None:
        self._file = file_stream
        self._mirror = mirror_stream

    def write(self, data: str) -> int:
        written = self._file.write(data)
        try:
            self._mirror.write(data)
            if '\n' in data:
                self._mirror.flush()
        except OSError:
            pass
        return written

    def flush(self) -> None:
        self._file.flush()
        try:
            self._mirror.flush()
        except OSError:
            pass


def run_python_stage(
    script: Path,
    args: list[Any],
    log: Path,
    *,
    dry: bool = False,
    root: Path | None = None,
    expose_disk_pkg: Callable[[], None] | None = None,
    in_process: bool | None = None,
) -> None:
    """Execute a pure-Python pipeline stage in-process (when requested/frozen) or via subprocess."""
    print('+', script, *args, flush=True)
    if dry:
        return
    log.parent.mkdir(parents=True, exist_ok=True)
    run_inline = getattr(sys, 'frozen', False) if in_process is None else bool(in_process)
    if run_inline:
        old_argv = sys.argv[:]
        if expose_disk_pkg is not None:
            expose_disk_pkg()
        try:
            sys.argv = [str(script), *[str(x) for x in args]]
            with log.open('w', encoding='utf-8', errors='replace') as stream:
                tee = _TeeTextStream(stream, sys.stdout)
                with contextlib.redirect_stdout(tee), contextlib.redirect_stderr(tee):
                    runpy.run_path(str(script), run_name='__main__')
        except SystemExit as exc:
            if int(exc.code or 0):
                raise RuntimeError(f'python stage failed ({exc.code}): {log}') from exc
        finally:
            sys.argv = old_argv
        return
    run_subprocess([sys.executable, script, *args], log, dry=dry, cwd=root)


def run_blender_stage(
    script: Path,
    args: list[Any],
    log: Path,
    backend: str,
    blender: Path,
    *,
    dry: bool = False,
    blend: Path | None = None,
    factory: bool = False,
    addon_path: str | Path | None = None,
    bridge: pc.BlenderBridge | None = None,
    root: Path | None = None,
    expose_disk_pkg: Callable[[], None] | None = None,
) -> None:
    """Execute a Blender Python script via ``blender.exe`` or in-process ``bpy``."""
    display = [script, *args]
    print('+', ' '.join(str(x) for x in display), flush=True)
    if dry:
        return
    res_root = root or app_root()
    if backend == 'blender-exe':
        bridge = bridge or pc.BlenderBridge(blender)
        if not bridge.export_capable:
            raise RuntimeError(pc.export_backend_error(blender))
        cmd, env = bridge.command(script, args, blend=blend, factory=factory, cwd=res_root)
        run_subprocess(cmd, log, dry=dry, env=env, cwd=res_root)
        return

    log.parent.mkdir(parents=True, exist_ok=True)
    old_argv = sys.argv[:]
    if expose_disk_pkg is not None:
        expose_disk_pkg()
    try:
        with log.open('w', encoding='utf-8', errors='replace') as stream:
            tee = _TeeTextStream(stream, sys.stdout)
            with contextlib.redirect_stdout(tee), contextlib.redirect_stderr(tee):
                bpy = load_bpy_with_eff(addon_path)
                if factory:
                    bpy.ops.wm.read_factory_settings(use_empty=True)
                elif blend is not None:
                    bpy.ops.wm.open_mainfile(filepath=str(blend))
                load_bpy_with_eff(addon_path)
                sys.argv = ['blender', '--python', str(script), '--', *[str(x) for x in args]]
                runpy.run_path(str(script), run_name='__main__')
    except SystemExit as exc:
        if int(exc.code or 0):
            raise RuntimeError(f'bpy stage failed ({exc.code}): {log}') from exc
    finally:
        sys.argv = old_argv
