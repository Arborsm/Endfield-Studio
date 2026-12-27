"""BEM-Tools (BemConverter.exe + catalog/) resolution and auto-download mixin."""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import time

from studio.deps.constants import BEM_TOOLS_REPO, BEM_TOOLS_VERSION, BEM_TOOLS_WIN64_SHA256
from studio.deps.progress import emit_progress
from studio.paths import Work

#: Release assets are named ``BEM-Tools-<version>-<platform>.zip``; the GitHub
#: release tag itself is the BEM framework version (e.g. v4.4.4), NOT the
#: BEM-Tools version (e.g. 1.7.5).
_BEM_TOOLS_WIN64_ASSET_RE = re.compile(r'^BEM-Tools-(\d+(?:\.\d+)*)-win-x64\.zip$', re.IGNORECASE)
_BEM_TOOLS_ANY_ASSET_RE = re.compile(r'^BEM-Tools-(\d+(?:\.\d+)*)-', re.IGNORECASE)


def bem_tools_version_from_asset(asset_name: str) -> str:
    """Return the BEM-Tools version embedded in a release asset name ('' if unknown)."""
    name = str(asset_name or '')
    match = _BEM_TOOLS_WIN64_ASSET_RE.match(name) or _BEM_TOOLS_ANY_ASSET_RE.match(name)
    return match.group(1) if match else ''


class BemToolsMixin:
    def bem_tools_dir(self) -> Path:
        return (self.deps_dir / 'bem-tools').resolve()

    def find_bem_tools(self, explicit=None) -> tuple[Path | None, Path | None, str]:
        """Return ``(converter_exe_or_None, catalog_dir_or_None, version_str)``."""
        candidates: list[Path] = []
        if explicit:
            p = Path(str(explicit)).expanduser()
            candidates.append(p.parent if p.is_file() else p)
        candidates.append(self.bem_tools_dir())
        # Dev checkout fallback (work/research/better-endfield/tools/CustomModel has catalog/*.json)
        candidates.append((self.root / Work.BEM_CHECKOUT / 'tools' / 'CustomModel').resolve())

        found_exe: Path | None = None
        found_catalog: Path | None = None
        version = ''

        for base in candidates:
            if not base.is_dir():
                continue
            base_exe: Path | None = None
            for exe_name in ('BemConverter.exe', 'BemTools.exe'):
                for probe in (base / exe_name, *base.glob(f'*/{exe_name}')):
                    if probe.is_file():
                        base_exe = probe.resolve()
                        break
                if base_exe is not None:
                    break
            base_catalog: Path | None = None
            for cat_probe in (base / 'catalog', *base.glob('*/catalog')):
                if cat_probe.is_dir() and any(cat_probe.glob('*.json')):
                    base_catalog = cat_probe.resolve()
                    break
            if found_exe is None and base_exe is not None:
                found_exe = base_exe
            if found_catalog is None and base_catalog is not None:
                found_catalog = base_catalog
            ver_file = base / '.version.json'
            if (base_exe is not None or base_catalog is not None) and not version and ver_file.is_file():
                try:
                    data = json.loads(ver_file.read_text(encoding='utf-8-sig'))
                    version = str(data.get('version') or data.get('tag') or '')
                except (OSError, ValueError, TypeError):
                    pass
        if (found_exe or found_catalog) and not version:
            version = BEM_TOOLS_VERSION
        return found_exe, found_catalog, version

    def fetch_latest_bem_tools_info(self) -> dict:
        """Metadata for the latest BEM-Tools asset (version comes from the asset name)."""
        return self.fetch_latest_github_asset_info(BEM_TOOLS_REPO, 'win-x64.zip', prefix='BEM-Tools-')

    def fetch_latest_bem_tools_release(self) -> tuple[str, str, str]:
        """Return ``(bem_tools_version, asset_name, download_url)``.

        The first element is the BEM-Tools version parsed from the asset name,
        never the BEM framework release tag.
        """
        info = self.fetch_latest_bem_tools_info()
        self._bem_tools_release_info = info
        asset_name = str(info.get('asset_name') or '')
        version = bem_tools_version_from_asset(asset_name) or BEM_TOOLS_VERSION
        return version, asset_name, str(info.get('url') or '')

    def install_bem_tools(self, explicit=None) -> tuple[Path, str]:
        if explicit:
            exe, cat, ver = self.find_bem_tools(explicit)
            if exe or cat:
                return (exe or cat), (ver or BEM_TOOLS_VERSION)
        emit_progress(stage='bem_tools', name='Querying latest BEM-Tools release', percent=5)
        self._bem_tools_release_info = None
        result = self.fetch_latest_bem_tools_release()
        version, asset_name, url = str(result[0]), str(result[1]), str(result[2])
        # Always prefer the version encoded in the asset name (BEM-Tools-1.7.5-...);
        # it is the authoritative BEM-Tools version, while the release tag is
        # the BEM framework version.
        asset_version = bem_tools_version_from_asset(asset_name)
        if asset_version:
            version = asset_version
        label_version = version if version.startswith('v') else f'v{version}'
        info = getattr(self, '_bem_tools_release_info', None) or {}
        release_tag = str(info.get('tag') or '')
        # Prefer the SHA256 digest GitHub advertises for the release asset; the
        # same BEM-Tools version is rebuilt across framework releases with
        # different bytes, so the hardcoded fallback only covers mocked/offline
        # callers that do not provide asset metadata.
        digest = str(info.get('digest') or '').strip().lower()
        if not digest and asset_name.lower() == f'bem-tools-{BEM_TOOLS_VERSION}-win-x64.zip'.lower():
            digest = BEM_TOOLS_WIN64_SHA256.lower()
        self.log(f'latest BEM-Tools release: {label_version} ({asset_name})')
        archive = self.download(f'BEM-Tools {label_version}', url, sha256=digest or None)

        dest = self.bem_tools_dir()
        staging = (self.downloads / f'bem_tools_{version}.extracting').resolve()
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True, exist_ok=True)
        try:
            self.safe_extract(archive, staging, name=f'BEM-Tools {version}')
            # Locate root containing BemConverter.exe or catalog/
            pkg_root = staging
            exe_hits = [p for p in staging.rglob('BemConverter.exe') if p.is_file()]
            if exe_hits:
                pkg_root = exe_hits[0].parent
            else:
                cat_hits = [p for p in staging.rglob('catalog') if p.is_dir() and any(p.glob('*.json'))]
                if cat_hits:
                    pkg_root = cat_hits[0].parent

            emit_progress(stage='bem_tools', name=f'Installing BEM-Tools {version}', percent=90)
            if dest.exists():
                shutil.rmtree(dest)
            dest.mkdir(parents=True, exist_ok=True)
            for item in pkg_root.iterdir():
                target = dest / item.name
                if item.is_dir():
                    shutil.copytree(item, target)
                else:
                    shutil.copy2(item, target)

            (dest / '.version.json').write_text(
                json.dumps({
                    'version': version,
                    'tag': version,
                    'release': release_tag,
                    'asset': asset_name,
                    'installed_at': time.strftime('%Y-%m-%d %H:%M:%S'),
                }, ensure_ascii=False, indent=2),
                encoding='utf-8',
            )
            emit_progress(stage='bem_tools', name=f'BEM-Tools {version} ready', percent=100)
            exe, cat, _ = self.find_bem_tools()
            return (exe or cat or dest), version
        finally:
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)
