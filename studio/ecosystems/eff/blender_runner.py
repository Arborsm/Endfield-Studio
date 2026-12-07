"""Blender & Python stage runner helpers for the EFMI -> EFF conversion pipeline."""
from __future__ import annotations

from collections.abc import Callable
import contextlib
from pathlib import Path
import runpy
import sys
from typing import Any

from studio import platform_compat as pc
from studio.ecosystems.eff.source_gen import run_subprocess
from studio.paths import app_root, data_file, resolve_deps_dir

DEFAULT_BLENDER = Path('C:/Program Files/Blender Foundation/Blender 5.2/blender.exe')


def rel_or_abs(value: str | Path, base: Path | None = None) -> Path:
    """Resolve a path relative to ``base`` (or CWD) unless already absolute."""
    p = Path(str(value)).expanduser()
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
    """Return the default ``addons`` parent directory containing ``EFF_Blender``."""
    bundled = data_file('addon-scripts', 'addons')
    if (bundled / 'EFF_Blender').is_dir():
        return bundled
    return pc.user_blender_scripts_dir() / 'addons'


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

    parent = Path(addon_path).resolve() if addon_path else default_addon_parent()
    if parent.name.lower() == 'eff_blender':
        parent = parent.parent
    if parent.is_dir() and str(parent) not in sys.path:
        sys.path.insert(0, str(parent))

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
) -> None:
    """Execute a pure-Python pipeline stage in-process (when frozen) or via subprocess."""
    print('+', script, *args, flush=True)
    if dry:
        return
    log.parent.mkdir(parents=True, exist_ok=True)
    if getattr(sys, 'frozen', False):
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
