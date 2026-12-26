"""Game launch helpers for official Endfield launcher, direct exe fallback, and XXMI/EFMI."""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any

from studio import platform_compat as pc
from studio.ecosystems.base import resolve_game_dir
from studio.ecosystems.efmi.runtime import detect_xxmi_launcher

_OFFICIAL_LAUNCHER_NAMES = ('Launcher.exe', 'launcher.exe')
_LAUNCHER_REG_RE = re.compile(r'gryphlink|hypergryph|鹰角启动器', re.IGNORECASE)


def _find_launcher_in_dir(directory: Path | None) -> Path | None:
    if directory is None:
        return None
    try:
        if directory.is_file() and directory.suffix.lower() == '.exe':
            return directory.resolve()
        if not directory.is_dir():
            return None
        for name in _OFFICIAL_LAUNCHER_NAMES:
            cand = directory / name
            if cand.is_file():
                return cand.resolve()
    except OSError:
        return None
    return None


def detect_official_launcher(ctx: Any, game_dir: Path | None = None) -> Path | None:
    """Locate the official Hypergryph Launcher / GRYPHLINK ``Launcher.exe``.

    Arknights: Endfield enforces a parent-process check against the signed
    official launcher and displays "please launch from the official launcher"
    when ``Endfield.exe`` is spawned directly. Launching the official
    ``Launcher.exe`` avoids that error while preserving EFF proxy DLL loading
    once the user starts the game.
    """
    settings = ctx.settings() if hasattr(ctx, 'settings') and callable(ctx.settings) else {}
    configured = str((settings or {}).get('official_launcher_path') or '').strip()
    if configured:
        hit = _find_launcher_in_dir(Path(configured).expanduser())
        if hit is not None:
            return hit

    resolved_game = game_dir if game_dir is not None else resolve_game_dir(ctx)
    if resolved_game is not None:
        # Standard CN & Global install layout:
        #   <LauncherRoot>/Launcher.exe
        #   <LauncherRoot>/games/EndField Game/Endfield.exe
        #   <LauncherRoot>/games/Arknights Endfield/Endfield.exe
        for probe in (resolved_game.parent.parent, resolved_game.parent, resolved_game):
            hit = _find_launcher_in_dir(probe)
            if hit is not None:
                return hit

    if os.name == 'nt':
        try:
            import winreg

            def _read_reg_str(hkey: Any, val_name: str) -> str:
                try:
                    val, _ = winreg.QueryValueEx(hkey, val_name)
                    return str(val).strip().strip('"') if val else ''
                except OSError:
                    return ''

            for vendor in ('Hypergryph', 'GRYPHLINK'):
                try:
                    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf'Software\{vendor}\Launcher') as lkey:
                        idx = 0
                        while True:
                            try:
                                sub_name = winreg.EnumKey(lkey, idx)
                                idx += 1
                            except OSError:
                                break
                            try:
                                with winreg.OpenKey(lkey, sub_name) as skey:
                                    for vn in ('install_path', 'InstallPath'):
                                        raw = _read_reg_str(skey, vn)
                                        if raw:
                                            hit = _find_launcher_in_dir(Path(raw))
                                            if hit is not None:
                                                return hit
                            except OSError:
                                pass
                except OSError:
                    pass

            uninst_roots = (
                (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall'),
                (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall'),
                (winreg.HKEY_CURRENT_USER, r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall'),
            )
            for hive, sub in uninst_roots:
                try:
                    with winreg.OpenKey(hive, sub) as ukey:
                        idx = 0
                        while True:
                            try:
                                child_name = winreg.EnumKey(ukey, idx)
                                idx += 1
                            except OSError:
                                break
                            try:
                                with winreg.OpenKey(ukey, child_name) as ckey:
                                    disp = _read_reg_str(ckey, 'DisplayName')
                                    loc = _read_reg_str(ckey, 'InstallLocation')
                                    if not (_LAUNCHER_REG_RE.search(disp) or _LAUNCHER_REG_RE.search(loc)):
                                        continue
                                    for raw in (loc, _read_reg_str(ckey, 'DisplayIcon').split(',')[0].strip()):
                                        if raw:
                                            p = Path(raw)
                                            hit = _find_launcher_in_dir(p.parent if p.is_file() else p)
                                            if hit is not None:
                                                return hit
                            except OSError:
                                pass
                except OSError:
                    pass
        except (ImportError, OSError):
            pass

        rel_dirs = (
            'Program Files/Hypergryph Launcher',
            'Program Files/GRYPHLINK',
            'Hypergryph Launcher',
            'GRYPHLINK',
            'Games/Hypergryph Launcher',
            'Games/GRYPHLINK',
        )
        for drive in ('C', 'D', 'E', 'F', 'G'):
            root = Path(f'{drive}:/')
            if not root.exists():
                continue
            for rel in rel_dirs:
                hit = _find_launcher_in_dir(root / rel)
                if hit is not None:
                    return hit
    else:
        for _label, prefix in pc.wine_prefix_roots():
            drive_c = prefix / 'drive_c'
            for rel in ('Program Files/Hypergryph Launcher', 'Program Files/GRYPHLINK'):
                hit = _find_launcher_in_dir(drive_c / rel)
                if hit is not None:
                    return hit

    return None


def _build_launch_plan(ctx: Any, mode: str = 'efmi') -> tuple[list[str], Path, str]:
    """Return ``(argv, cwd, via)`` for launching Endfield."""
    mode_norm = str(mode or 'efmi').strip().lower()
    if mode_norm in ('vanilla', 'launcher'):
        game_dir = resolve_game_dir(ctx)
        official = detect_official_launcher(ctx, game_dir=game_dir)
        if official is not None:
            return [str(official)], official.parent, 'official_launcher'
        if game_dir is None:
            raise ValueError('game directory is not configured')
        exe = game_dir / 'Endfield.exe'
        if not exe.is_file():
            raise FileNotFoundError(f'Endfield.exe not found in {game_dir}')
        return [str(exe)], game_dir, 'direct_exe'

    if mode_norm == 'efmi':
        launcher = detect_xxmi_launcher(ctx)
        if launcher is None or not launcher.is_file():
            raise FileNotFoundError('XXMI Launcher.exe not found; configure xxmi_launcher_path in settings')
        return [str(launcher), '--nogui', '--xxmi', 'EFMI'], launcher.parent, 'xxmi'

    raise ValueError(f'unsupported launch mode for efmi launcher: {mode}')


def build_launch_command(ctx: Any, mode: str = 'efmi') -> tuple[list[str], Path]:
    """Return ``(argv, cwd)`` for launching Endfield (official launcher preferred) or via XXMI EFMI."""
    cmd, cwd, _via = _build_launch_plan(ctx, mode=mode)
    return cmd, cwd


def _spawn_detached(cmd: list[str], cwd: Path) -> int | None:
    from studio.core.procstream import clean_subprocess_env
    try:
        proc = subprocess.Popen(cmd, cwd=str(cwd), env=clean_subprocess_env())
        return proc.pid
    except OSError as exc:
        # Windows official launcher (Hypergryph Launcher / GRYPHLINK) often has an
        # elevation manifest; CreateProcess fails with WinError 740 whereas
        # ShellExecuteW ("open") shows the UAC prompt cleanly.
        if os.name == 'nt' and getattr(exc, 'winerror', None) == 740 and len(cmd) == 1:
            os.startfile(cmd[0])  # type: ignore[attr-defined]
            return None
        raise


def launch_game(ctx: Any, mode: str = 'efmi', *, dry_run: bool = False) -> dict[str, Any]:
    cmd, cwd, via = _build_launch_plan(ctx, mode=mode)
    if dry_run:
        return {'ok': True, 'mode': mode, 'via': via, 'command': cmd, 'cwd': str(cwd), 'dryRun': True}
    pid = _spawn_detached(cmd, cwd)
    result: dict[str, Any] = {'ok': True, 'mode': mode, 'via': via, 'command': cmd, 'cwd': str(cwd)}
    if pid is not None:
        result['pid'] = pid
    return result
