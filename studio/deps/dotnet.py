"""One-click .NET 10 runtime installers (Wine prefix Desktop + Linux host CoreCLR)."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import tarfile
import time
import urllib.request
import uuid

from studio import platform_compat as pc
from studio.core.animestudio_runtime import REQUIRED_DOTNET_MAJOR, find_host_dotnet_root
from studio.deps.progress import emit_progress
from studio.i18n import tr

DOTNET10_RELEASES_URL = (
    f'https://builds.dotnet.microsoft.com/dotnet/release-metadata/'
    f'{REQUIRED_DOTNET_MAJOR}.0/releases.json'
)


def resolve_dotnet10_asset(
    metadata: dict,
    *,
    component: str,
    rid: str,
    ext: str,
) -> tuple[str, str, str, str]:
    """Select the newest matching .NET 10 archive from Microsoft's ``releases.json``.

    Returns ``(version, filename, url, sha512_hex)``.
    """
    releases = metadata.get('releases')
    if not isinstance(releases, list) or not releases:
        raise RuntimeError('Microsoft .NET 10 release metadata contains no releases')

    latest = str(metadata.get('latest-release') or '').strip()
    ordered = list(releases)
    if latest:
        ordered.sort(key=lambda r: 0 if str(r.get('release-version') or '') == latest else 1)

    for rel in ordered:
        if not isinstance(rel, dict):
            continue
        comp = rel.get(component)
        if not isinstance(comp, dict):
            continue
        version = str(comp.get('version') or rel.get('release-version') or '').strip()
        files = comp.get('files')
        if not isinstance(files, list):
            continue
        for entry in files:
            if not isinstance(entry, dict):
                continue
            if str(entry.get('rid') or '').lower() != rid.lower():
                continue
            name = str(entry.get('name') or '')
            url = str(entry.get('url') or '').strip()
            if not url or not name.lower().endswith(ext.lower()):
                continue
            sha512 = str(entry.get('hash') or '').strip().lower()
            return version or latest or f'{REQUIRED_DOTNET_MAJOR}.0', name, url, sha512

    raise RuntimeError(
        f'no matching .NET {REQUIRED_DOTNET_MAJOR} {component} asset found for {rid} ({ext})'
    )


def _verify_sha512(path: Path, expected_hex: str, label: str) -> None:
    expected = (expected_hex or '').strip().lower()
    if not expected:
        return
    digest = hashlib.sha512()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    actual = digest.hexdigest().lower()
    if actual != expected:
        path.unlink(missing_ok=True)
        raise RuntimeError(f'{label} sha512 mismatch: expected {expected[:16]}..., got {actual[:16]}...')


def _safe_extract_tar_gz(tar_path: Path, target: Path, name: str = 'archive') -> None:
    target = Path(target).resolve()
    target.mkdir(parents=True, exist_ok=True)
    with tarfile.open(tar_path, 'r:gz') as tf:
        members = tf.getmembers()
        total = max(1, len(members))
        emit_progress(stage='extract', name=name, percent=0, files=total)
        last_emit = 0.0
        for idx, member in enumerate(members, 1):
            dest = (target / member.name).resolve()
            if target != dest and target not in dest.parents:
                raise RuntimeError(f'unsafe tar member: {member.name}')
            if member.issym() or member.islnk():
                link_target = (dest.parent / member.linkname).resolve()
                if target != link_target and target not in link_target.parents:
                    raise RuntimeError(f'unsafe tar symlink: {member.name} -> {member.linkname}')
            if member.isdir():
                dest.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                dest.parent.mkdir(parents=True, exist_ok=True)
                src = tf.extractfile(member)
                if src is not None:
                    with src, dest.open('wb') as out:
                        shutil.copyfileobj(src, out, length=512 * 1024)
                    if member.mode & 0o111:
                        try:
                            dest.chmod(member.mode & 0o777)
                        except OSError:
                            pass
            elif member.issym():
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest.exists() or dest.is_symlink():
                    dest.unlink()
                os.symlink(member.linkname, dest)
            now = time.perf_counter()
            if now - last_emit >= 0.2 or idx == total:
                emit_progress(
                    stage='extract',
                    name=name,
                    percent=int(idx * 100 / total),
                    done_files=idx,
                    total_files=total,
                )
                last_emit = now


def _merge_tree(src: Path, dst: Path) -> None:
    """Merge *src* directory into *dst* preserving existing sibling versions."""
    dst.mkdir(parents=True, exist_ok=True)
    for item in src.rglob('*'):
        rel = item.relative_to(src)
        target = dst / rel
        if item.is_symlink():
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists() or target.is_symlink():
                target.unlink()
            os.symlink(os.readlink(item), target)
        elif item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif item.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target)


def _host_dotnet_rid_and_ext() -> tuple[str, str]:
    machine = platform.machine().lower()
    is_arm64 = machine in ('aarch64', 'arm64')
    if pc.IS_WINDOWS:
        return ('win-arm64' if is_arm64 else 'win-x64'), '.zip'
    if pc.IS_MACOS:
        return ('osx-arm64' if is_arm64 else 'osx-x64'), '.tar.gz'
    return ('linux-arm64' if is_arm64 else 'linux-x64'), '.tar.gz'


class DotnetMixin:
    """Install official Microsoft .NET 10 runtimes for Wine and Linux host."""

    def fetch_dotnet10_metadata(self) -> dict:
        req = urllib.request.Request(
            DOTNET10_RELEASES_URL,
            headers={'User-Agent': 'efmi-to-eff-converter/2.0'},
        )
        with urllib.request.urlopen(req, timeout=30) as response:
            return json.loads(response.read().decode('utf-8'))

    def install_wine_dotnet10(self, explicit_prefix: str | Path | None = None) -> tuple[Path, str]:
        """Install official .NET 10 Windows Desktop + Core runtime into the Wine prefix."""
        prefix = (
            Path(explicit_prefix).expanduser().resolve()
            if explicit_prefix
            else pc.wine_prefix().resolve()
        )
        drive_c = prefix / 'drive_c'
        if not drive_c.is_dir():
            raise RuntimeError(tr('deps.errors.wine_prefix_invalid', prefix=str(prefix)))

        emit_progress(
            stage='dotnet',
            name=tr('deps.progress.query_dotnet10_latest'),
            percent=5,
        )
        metadata = self.fetch_dotnet10_metadata()
        core_ver, _core_name, core_url, core_sha512 = resolve_dotnet10_asset(
            metadata, component='runtime', rid='win-x64', ext='.zip',
        )
        desk_ver, _desk_name, desk_url, desk_sha512 = resolve_dotnet10_asset(
            metadata, component='windowsdesktop', rid='win-x64', ext='.zip',
        )
        version = desk_ver or core_ver

        core_zip = self.download(f'.NET {core_ver} Runtime (win-x64)', core_url, sha256=None)
        _verify_sha512(core_zip, core_sha512, f'.NET {core_ver} Runtime')
        desk_zip = self.download(
            f'.NET {desk_ver} Windows Desktop Runtime (win-x64)',
            desk_url,
            sha256=None,
        )
        _verify_sha512(desk_zip, desk_sha512, f'.NET {desk_ver} Windows Desktop Runtime')

        staging = (
            self.downloads / f'wine_dotnet10_{os.getpid()}_{uuid.uuid4().hex[:8]}.extracting'
        ).resolve()
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True, exist_ok=True)
        try:
            self.safe_extract(core_zip, staging, name=f'.NET {core_ver} Runtime')
            self.safe_extract(desk_zip, staging, name=f'.NET {desk_ver} Desktop Runtime')
            emit_progress(
                stage='dotnet',
                name=tr('deps.progress.deploy_wine_dotnet10', version=version),
                percent=90,
            )
            target = drive_c / 'Program Files' / 'dotnet'
            _merge_tree(staging, target)
            if not (target / 'shared' / 'Microsoft.WindowsDesktop.App').is_dir():
                raise RuntimeError(
                    f'.NET {version} extraction missing shared/Microsoft.WindowsDesktop.App'
                )
            emit_progress(
                stage='dotnet',
                name=tr('deps.progress.wine_dotnet10_ready', version=version),
                percent=100,
            )
            self.log(f'installed Wine .NET {version} Desktop Runtime -> {target}')
            return target, version
        finally:
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)

    def install_host_dotnet10(self) -> tuple[Path, str]:
        """Install official host-platform .NET 10 CoreCLR runtime into ``dependencies/dotnet``."""
        rid, ext = _host_dotnet_rid_and_ext()
        emit_progress(
            stage='dotnet',
            name=tr('deps.progress.query_dotnet10_latest'),
            percent=5,
        )
        metadata = self.fetch_dotnet10_metadata()
        version, _name, url, sha512 = resolve_dotnet10_asset(
            metadata, component='runtime', rid=rid, ext=ext,
        )
        archive = self.download(f'.NET {version} Runtime ({rid})', url, sha256=None)
        _verify_sha512(archive, sha512, f'.NET {version} Runtime ({rid})')

        staging = (
            self.downloads / f'host_dotnet10_{os.getpid()}_{uuid.uuid4().hex[:8]}.extracting'
        ).resolve()
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True, exist_ok=True)
        try:
            if ext == '.zip':
                self.safe_extract(archive, staging, name=f'.NET {version} Runtime')
            else:
                _safe_extract_tar_gz(archive, staging, name=f'.NET {version} Runtime')
            emit_progress(
                stage='dotnet',
                name=tr('deps.progress.deploy_host_dotnet10', version=version),
                percent=90,
            )
            target = (self.deps_dir / 'dotnet').resolve()
            _merge_tree(staging, target)
            dotnet_bin = target / ('dotnet.exe' if pc.IS_WINDOWS else 'dotnet')
            if dotnet_bin.is_file() and not pc.IS_WINDOWS:
                try:
                    dotnet_bin.chmod(0o755)
                except OSError:
                    pass
            if find_host_dotnet_root(deps_dir=self.deps_dir) is None:
                raise RuntimeError(
                    f'installed .NET {version} into {target}, but hostfxr/Microsoft.NETCore.App 10 not detected'
                )
            emit_progress(
                stage='dotnet',
                name=tr('deps.progress.host_dotnet10_ready', version=version),
                percent=100,
            )
            self.log(f'installed host .NET {version} Runtime ({rid}) -> {target}')
            return target, version
        finally:
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)
