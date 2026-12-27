"""EFMI / XXMI Launcher runtime and Mods directory discovery."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from studio.core.mod_library.efmi_scan import detect_efmi_mods_dirs
from studio.ecosystems.base import RuntimeStatus, resolve_game_dir


def detect_xxmi_launcher(ctx: Any | None = None, explicit: str | None = None) -> Path | None:
    """Locate ``XXMI Launcher.exe`` from settings, config directories, registry, or standard paths."""
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    if ctx is not None:
        cfg_val = str(ctx.settings().get('xxmi_launcher_path') or '').strip()
        if cfg_val:
            candidates.append(Path(cfg_val).expanduser())
        efmi_dir = str(ctx.settings().get('efmi_mods_dir') or '').strip()
        if efmi_dir:
            p = Path(efmi_dir).expanduser()
            for ancestor in (p.parent, p.parent.parent, p.parent.parent.parent):
                candidates.append(ancestor / 'XXMI Launcher.exe')
                candidates.append(ancestor / 'Resources' / 'Bin' / 'XXMI Launcher.exe')
        # Studio-managed portable XXMI Launcher installation under dependencies/xxmi-launcher
        from studio.paths import resolve_deps_dir
        managed_xxmi = resolve_deps_dir(ctx.data_root) / 'xxmi-launcher'
        candidates.append(managed_xxmi / 'XXMI Launcher.exe')
        candidates.append(managed_xxmi / 'Resources' / 'Bin' / 'XXMI Launcher.exe')

    for env_base in ('APPDATA', 'LOCALAPPDATA', 'USERPROFILE'):
        val = os.environ.get(env_base)
        if val:
            candidates.extend([
                Path(val) / 'XXMI Launcher' / 'XXMI Launcher.exe',
                Path(val) / 'XXMI Launcher' / 'Resources' / 'Bin' / 'XXMI Launcher.exe',
                Path(val) / 'XXMI' / 'XXMI Launcher.exe',
            ])

    if os.name == 'nt':
        try:
            import winreg
            for hive, sub in (
                (winreg.HKEY_CURRENT_USER, r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall'),
                (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall'),
                (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall'),
            ):
                try:
                    with winreg.OpenKey(hive, sub) as ukey:
                        idx = 0
                        while True:
                            try:
                                cn = winreg.EnumKey(ukey, idx)
                                idx += 1
                            except OSError:
                                break
                            try:
                                with winreg.OpenKey(ukey, cn) as ckey:
                                    disp = str(winreg.QueryValueEx(ckey, 'DisplayName')[0])
                                    if 'xxmi' in disp.lower():
                                        loc = str(winreg.QueryValueEx(ckey, 'InstallLocation')[0]).strip().strip('"')
                                        if loc:
                                            candidates.append(Path(loc) / 'XXMI Launcher.exe')
                                            candidates.append(Path(loc) / 'Resources' / 'Bin' / 'XXMI Launcher.exe')
                            except OSError:
                                pass
                except OSError:
                    pass
        except (ImportError, OSError):
            pass

    for drv in 'CDEFGHIJKLMNOPQRSTUVWXYZ':
        if not Path(f'{drv}:/').exists():
            continue
        for rel in (
            'XXMI Launcher/XXMI Launcher.exe',
            'Games/XXMI Launcher/XXMI Launcher.exe',
            'Software/XXMI Launcher/XXMI Launcher.exe',
            'Tools/XXMI Launcher/XXMI Launcher.exe',
        ):
            candidates.append(Path(f'{drv}:/{rel}'))

    for c in candidates:
        try:
            if c.is_file():
                return c.resolve()
            if c.is_dir() and (c / 'XXMI Launcher.exe').is_file():
                return (c / 'XXMI Launcher.exe').resolve()
        except OSError:
            pass
    return None


def resolve_efmi_mods_dir(ctx: Any, explicit: str | None = None) -> Path | None:
    """Resolve the active EFMI Mods directory from explicit arg, settings, or XXMI auto-detection."""
    raw = str(explicit or ctx.settings().get('efmi_mods_dir') or '').strip()
    if raw:
        p = Path(raw).expanduser()
        # A disconnected configured drive must not redirect mutations to another installation.
        return p.resolve() if p.is_dir() else None
    detected = detect_efmi_mods_dirs(ctx.data_root)
    # Check Studio-managed XXMI Launcher EFMI/Mods folder first if present
    from studio.paths import resolve_deps_dir
    managed_mods = (resolve_deps_dir(ctx.data_root) / 'xxmi-launcher' / 'EFMI' / 'Mods').resolve()
    if managed_mods.is_dir():
        return managed_mods
    # Prefer an actual XXMI/EFMI Mods folder over the repo's local inputs/efmi-mods when available.
    fallback = (ctx.data_root / 'inputs' / 'efmi-mods').resolve()
    for d in detected:
        p = Path(d).resolve()
        if p != fallback and p.is_dir():
            return p
    if detected:
        return Path(detected[0]).resolve()
    return None


def read_xxmi_version(launcher_exe: Path | None) -> str:
    if launcher_exe is None:
        return ''
    for cfg in (launcher_exe.parent / 'XXMI Launcher Config.json', launcher_exe.parent.parent / 'XXMI Launcher Config.json'):
        if cfg.is_file():
            try:
                data = json.loads(cfg.read_text(encoding='utf-8-sig', errors='ignore'))
                ver = ((data.get('Launcher') or {}).get('version') or data.get('version') or '')
                if ver:
                    return str(ver)
            except (OSError, ValueError, TypeError):
                pass
    return ''


def probe_efmi_runtime(ctx: Any) -> RuntimeStatus:
    launcher = detect_xxmi_launcher(ctx)
    mods_dir = resolve_efmi_mods_dir(ctx)
    game_dir = resolve_game_dir(ctx)
    installed = launcher is not None or mods_dir is not None
    warnings: list[str] = []
    if mods_dir is None:
        warnings.append('efmi_mods_dir_missing')
    if launcher is None:
        warnings.append('xxmi_launcher_missing')

    return RuntimeStatus(
        ecosystem='efmi',
        installed=installed,
        # EFMI has no persistent DLL toggle; injection happens at launch time.
        enabled=launcher is not None,
        toggle_mode='launch_mode',
        version=read_xxmi_version(launcher),
        root_path=str(mods_dir or ''),
        restart_required=False,
        warnings=warnings,
        details={
            'launcherExe': str(launcher) if launcher else '',
            'modsDir': str(mods_dir) if mods_dir else '',
            'gameExe': str(game_dir / 'Endfield.exe') if (game_dir and (game_dir / 'Endfield.exe').is_file()) else '',
            'detectedDirs': detect_efmi_mods_dirs(ctx.data_root),
            'cliArgs': ['--nogui', '--xxmi', 'EFMI'],
        },
    )

_read_xxmi_version = read_xxmi_version
