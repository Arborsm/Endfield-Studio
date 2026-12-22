"""BEM-Tools (BemConverter.exe + catalog/) resolution and auto-download mixin."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import time

from studio.deps.constants import BEM_TOOLS_REPO, BEM_TOOLS_VERSION, BEM_TOOLS_WIN64_SHA256
from studio.deps.progress import emit_progress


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
        # Dev checkout fallback (work/better-endfield/tools/CustomModel has catalog/*.json)
        candidates.append((self.root / 'work' / 'better-endfield' / 'tools' / 'CustomModel').resolve())

        found_exe: Path | None = None
        found_catalog: Path | None = None
        version = ''

        for base in candidates:
            if not base.is_dir():
                continue
            for exe_name in ('BemConverter.exe', 'BemTools.exe'):
                for probe in (base / exe_name, *base.glob(f'*/{exe_name}')):
                    if probe.is_file() and found_exe is None:
                        found_exe = probe.resolve()
                        break
            for cat_probe in (base / 'catalog', *base.glob('*/catalog')):
                if cat_probe.is_dir() and any(cat_probe.glob('*.json')) and found_catalog is None:
                    found_catalog = cat_probe.resolve()
                    break
            ver_file = base / '.version.json'
            if ver_file.is_file() and not version:
                try:
                    data = json.loads(ver_file.read_text(encoding='utf-8-sig'))
                    version = str(data.get('tag') or data.get('version') or '')
                except (OSError, ValueError, TypeError):
                    pass
        if (found_exe or found_catalog) and not version:
            version = BEM_TOOLS_VERSION
        return found_exe, found_catalog, version

    def fetch_latest_bem_tools_release(self) -> tuple[str, str, str]:
        return self.fetch_latest_github_asset(BEM_TOOLS_REPO, 'win-x64.zip', prefix='BEM-Tools-')

    def install_bem_tools(self, explicit=None) -> tuple[Path, str]:
        if explicit:
            exe, cat, ver = self.find_bem_tools(explicit)
            if exe or cat:
                return (exe or cat), (ver or BEM_TOOLS_VERSION)
        emit_progress(stage='bem_tools', name='Querying latest BEM-Tools release', percent=5)
        tag, asset_name, url = self.fetch_latest_bem_tools_release()
        self.log(f'latest BEM-Tools release: {tag} ({asset_name})')
        expected_sha = (
            BEM_TOOLS_WIN64_SHA256
            if BEM_TOOLS_WIN64_SHA256
            and asset_name.lower() == f'bem-tools-{BEM_TOOLS_VERSION}-win-x64.zip'.lower()
            else None
        )
        archive = self.download(f'BEM-Tools {tag}', url, sha256=expected_sha)

        dest = self.bem_tools_dir()
        staging = (self.downloads / f'bem_tools_{tag}.extracting').resolve()
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True, exist_ok=True)
        try:
            self.safe_extract(archive, staging, name=f'BEM-Tools {tag}')
            # Locate root containing BemConverter.exe or catalog/
            pkg_root = staging
            exe_hits = [p for p in staging.rglob('BemConverter.exe') if p.is_file()]
            if exe_hits:
                pkg_root = exe_hits[0].parent
            else:
                cat_hits = [p for p in staging.rglob('catalog') if p.is_dir() and any(p.glob('*.json'))]
                if cat_hits:
                    pkg_root = cat_hits[0].parent

            emit_progress(stage='bem_tools', name=f'Installing BEM-Tools {tag}', percent=90)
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
                    'tag': tag,
                    'asset': asset_name,
                    'installed_at': time.strftime('%Y-%m-%d %H:%M:%S'),
                }, ensure_ascii=False, indent=2),
                encoding='utf-8',
            )
            emit_progress(stage='bem_tools', name=f'BEM-Tools {tag} ready', percent=100)
            exe, cat, _ = self.find_bem_tools()
            return (exe or cat or dest), tag
        finally:
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)
