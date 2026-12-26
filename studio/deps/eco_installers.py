"""XXMI Launcher (EFMI) and Better Endfield Next (BEM) installers & detection mixin."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import time
import urllib.error

from studio.deps.constants import BE_RUNTIME_REPO, XXMI_REPO
from studio.deps.progress import emit_progress


def query_windows_uninstall_app(keywords: tuple[str, ...]) -> tuple[Path | None, str]:
    """Query Windows Uninstall registry keys for ``(install_dir, display_version)``."""
    if os.name != 'nt':
        return None, ''
    try:
        import winreg
    except ImportError:
        return None, ''
    hives = (
        (winreg.HKEY_CURRENT_USER, r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall'),
        (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall'),
        (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall'),
    )
    for hive, sub in hives:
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
                            disp = str(winreg.QueryValueEx(ckey, 'DisplayName')[0]).lower()
                            if not any(kw in disp for kw in keywords):
                                continue
                            loc = ''
                            ver = ''
                            try:
                                loc = str(winreg.QueryValueEx(ckey, 'InstallLocation')[0]).strip().strip('"')
                            except OSError:
                                pass
                            try:
                                ver = str(winreg.QueryValueEx(ckey, 'DisplayVersion')[0]).strip()
                            except OSError:
                                pass
                            return (Path(loc) if loc else None), ver
                    except OSError:
                        pass
        except OSError:
            pass
    return None, ''


class EcoInstallersMixin:
    # ------------------------------------------------------------------
    # XXMI Launcher (EFMI)
    # ------------------------------------------------------------------
    def xxmi_launcher_dir(self) -> Path:
        return (self.deps_dir / 'xxmi-launcher').resolve()

    def find_xxmi_launcher(self, explicit: str | None = None) -> tuple[Path | None, str, bool]:
        """Return ``(exe_path_or_None, version_str, is_studio_managed)``."""
        from studio.ecosystems.efmi.runtime import detect_xxmi_launcher, read_xxmi_version

        managed_dir = self.xxmi_launcher_dir()
        managed_exe: Path | None = None
        for probe in (managed_dir / 'XXMI Launcher.exe', managed_dir / 'Resources' / 'Bin' / 'XXMI Launcher.exe'):
            if probe.is_file():
                managed_exe = probe.resolve()
                break

        exe: Path | None = None
        if explicit:
            p = Path(str(explicit)).expanduser()
            if p.is_file():
                exe = p.resolve()
            elif p.is_dir():
                for probe in (p / 'XXMI Launcher.exe', p / 'Resources' / 'Bin' / 'XXMI Launcher.exe'):
                    if probe.is_file():
                        exe = probe.resolve()
                        break
        if exe is None and managed_exe is not None:
            exe = managed_exe
        if exe is None:
            exe = detect_xxmi_launcher(None, explicit=None)

        if exe is None:
            return None, '', False

        is_managed = False
        try:
            exe.resolve().relative_to(managed_dir)
            is_managed = True
        except ValueError:
            is_managed = False

        ver = ''
        for ver_file in (exe.parent / '.version.json', exe.parent.parent / '.version.json', managed_dir / '.version.json'):
            if ver_file.is_file():
                try:
                    data = json.loads(ver_file.read_text(encoding='utf-8-sig'))
                    ver = str(data.get('tag') or data.get('version') or '')
                    if ver:
                        break
                except (OSError, ValueError, TypeError):
                    pass
        if not ver:
            ver = read_xxmi_version(exe)
        if not ver:
            _loc, reg_ver = query_windows_uninstall_app(('xxmi',))
            ver = reg_ver
        return exe, ver, is_managed

    def fetch_latest_xxmi_release(self) -> tuple[str, str, str]:
        try:
            return self.fetch_latest_github_asset(XXMI_REPO, '.zip', prefix='XXMI-Launcher-Portable')
        except (OSError, RuntimeError, urllib.error.URLError, ValueError):
            return self.fetch_latest_github_asset(XXMI_REPO, '.zip')

    def install_xxmi_launcher(self) -> tuple[Path, str]:
        emit_progress(stage='xxmi_launcher', name='Querying latest XXMI Launcher release', percent=5)
        tag, asset_name, url = self.fetch_latest_xxmi_release()
        self.log(f'latest XXMI Launcher release: {tag} ({asset_name})')
        archive = self.download(f'XXMI Launcher {tag}', url, sha256=None)

        dest = self.xxmi_launcher_dir()
        staging = (self.downloads / f'xxmi_launcher_{tag}.extracting').resolve()
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True, exist_ok=True)
        try:
            self.safe_extract(archive, staging, name=f'XXMI Launcher {tag}')
            pkg_root = staging
            exe_hits = [p for p in staging.rglob('XXMI Launcher.exe') if p.is_file()]
            if exe_hits:
                cand = exe_hits[0]
                if cand.parent.name.lower() == 'bin' and cand.parent.parent.name.lower() == 'resources':
                    pkg_root = cand.parent.parent.parent
                else:
                    pkg_root = cand.parent

            emit_progress(stage='xxmi_launcher', name=f'Installing XXMI Launcher {tag}', percent=85)
            dest.mkdir(parents=True, exist_ok=True)
            preserve_rel = {'xxmi launcher config.json', 'efmi/d3dx_user.ini'}
            for src in pkg_root.rglob('*'):
                if not src.is_file():
                    continue
                rel = src.relative_to(pkg_root)
                rel_low = rel.as_posix().lower()
                dst = dest / rel
                if (rel_low in preserve_rel or rel_low.startswith('efmi/mods/')) and dst.exists():
                    continue
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)

            (dest / 'EFMI' / 'Mods').mkdir(parents=True, exist_ok=True)
            (dest / '.version.json').write_text(
                json.dumps({
                    'tag': tag,
                    'asset': asset_name,
                    'installed_at': time.strftime('%Y-%m-%d %H:%M:%S'),
                }, ensure_ascii=False, indent=2),
                encoding='utf-8',
            )
            emit_progress(stage='xxmi_launcher', name=f'XXMI Launcher {tag} ready', percent=100)
            exe, _v, _m = self.find_xxmi_launcher()
            return (exe or dest), tag
        finally:
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)

    def uninstall_xxmi_launcher(self) -> bool:
        dest = self.xxmi_launcher_dir()
        if not dest.is_dir():
            return False
        emit_progress(stage='xxmi_launcher', name='Removing Studio-managed XXMI Launcher', percent=50)
        shutil.rmtree(dest)
        emit_progress(stage='xxmi_launcher', name='XXMI Launcher removed', percent=100)
        return True

    # ------------------------------------------------------------------
    # Better Endfield Next (BEM Runtime / App)
    # ------------------------------------------------------------------
    def be_meta_dir(self) -> Path:
        return (self.deps_dir / 'better-endfield').resolve()

    def find_be_runtime(
        self,
        explicit_bem_dir: str | None = None,
        explicit_launcher: str | None = None,
    ) -> tuple[Path | None, str, bool]:
        """Return ``(launcher_or_root_path, version_str, installed)``."""
        from studio.ecosystems.bem.runtime import detect_be_launcher, detect_bem_roots

        launcher: Path | None = None
        if explicit_launcher:
            p = Path(str(explicit_launcher)).expanduser()
            if p.is_file():
                launcher = p.resolve()
        if launcher is None:
            launcher = detect_be_launcher(None)

        bem_roots = detect_bem_roots(None, explicit=explicit_bem_dir)
        reg_loc, reg_ver = query_windows_uninstall_app(('better endfield', 'betterendfield'))
        if launcher is None and reg_loc and reg_loc.is_dir():
            for name in ('BetterEndfieldNext.exe', 'BetterEndfield.exe', 'Better Endfield.exe'):
                cand = reg_loc / name
                if cand.is_file():
                    launcher = cand.resolve()
                    break

        installed = launcher is not None or bool(bem_roots) or (reg_loc is not None and reg_loc.is_dir())
        primary_path = launcher or (bem_roots[0] if bem_roots else reg_loc)

        ver = reg_ver
        if not ver:
            ver_file = self.be_meta_dir() / '.version.json'
            if ver_file.is_file():
                try:
                    data = json.loads(ver_file.read_text(encoding='utf-8-sig'))
                    ver = str(data.get('tag') or data.get('version') or '')
                except (OSError, ValueError, TypeError):
                    pass
        if ver and not ver.startswith('v'):
            ver = 'v' + ver
        return primary_path, ver, installed

    def fetch_latest_be_runtime_release(self) -> tuple[str, str, str]:
        return self.fetch_latest_github_asset(BE_RUNTIME_REPO, 'Setup.exe', prefix='BetterEndfieldNext-')

    def install_be_runtime(self) -> tuple[Path, str]:
        emit_progress(stage='be_runtime', name='Querying latest Better Endfield Next release', percent=5)
        tag, asset_name, url = self.fetch_latest_be_runtime_release()
        self.log(f'latest Better Endfield Next release: {tag} ({asset_name})')
        installer = self.download(f'Better Endfield Next {tag}', url, sha256=None)

        head = installer.read_bytes()[:2]
        if head != b'MZ':
            raise RuntimeError(f'Downloaded Better Endfield installer is not a valid Windows executable: {installer.name}')

        emit_progress(stage='be_runtime', name=f'Launching {asset_name} (complete installation in installer window)', percent=85)
        self.log(f'launching official installer: {installer}')
        from studio.core.procstream import clean_subprocess_env
        cp = subprocess.run([str(installer)], env=clean_subprocess_env(), check=False)
        if cp.returncode != 0:
            raise RuntimeError(f'Better Endfield installer exited with code {cp.returncode}')

        meta_dir = self.be_meta_dir()
        meta_dir.mkdir(parents=True, exist_ok=True)
        (meta_dir / '.version.json').write_text(
            json.dumps({
                'tag': tag,
                'asset': asset_name,
                'installer': str(installer),
                'installed_at': time.strftime('%Y-%m-%d %H:%M:%S'),
            }, ensure_ascii=False, indent=2),
            encoding='utf-8',
        )
        emit_progress(stage='be_runtime', name=f'Better Endfield Next {tag} installed', percent=100)
        found, _v, _inst = self.find_be_runtime()
        return (found or installer), tag

_query_windows_uninstall_app = query_windows_uninstall_app
