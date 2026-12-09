"""EFF_Blender addon installation and update logic."""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import time

from studio import platform_compat as pc
from studio.deps.progress import emit_progress
from studio.i18n import tr


class AddonMixin:
    def resolve_eff_addon(self, explicit=None):
        if explicit:
            p = self.addon_parent(explicit)
            missing = self.addon_missing_files(p)
            if missing:
                raise RuntimeError(
                    f'--eff-addon is incomplete ({", ".join(missing)} missing): {explicit}'
                )
            if not self.addon_meets_minimum(p):
                raise RuntimeError(
                    f'--eff-addon is too old or has no readable version; need EFF_Blender v0.50.42+: {explicit}'
                )
            self.log(f'EFF_Blender addon: {p}')
            return p.resolve()
        candidates = pc.addon_parent_candidates(self.deps_dir, self.root)
        for candidate in candidates:
            if self.valid_addon_parent(candidate) and self.addon_meets_minimum(candidate):
                self.log(f'EFF_Blender addon: {candidate}')
                return Path(candidate).resolve()
            if self.valid_addon_parent(candidate):
                self.log(f'ignoring outdated EFF_Blender {self.addon_version(candidate) or "unknown"}: {candidate}')
        typed = self.ask_path(tr('deps.prompt.eff_addon_path'))
        if typed and self.valid_addon_parent(typed) and self.addon_meets_minimum(typed):
            return self.addon_parent(typed).resolve()
        feed = self.fetch_continuous_eff_addon()
        revision = str(feed['revision'])
        tag = 'v' + '.'.join(str(int(x)) for x in feed['version'])
        archive = self.download(f'EFF_Blender {tag} continuous {revision[:8]}', str(feed['url']), sha256=str(feed['sha256']))
        addon_dir = self.deps_dir / 'addon-scripts' / 'addons' / 'EFF_Blender'
        self.install_archive('EFF_Blender', archive, addon_dir, '__init__.py')
        (addon_dir / '.version.json').write_text(
            json.dumps({'tag': tag, 'revision': revision, 'channel': 'continuous', 'asset': Path(str(feed['url'])).name, 'installed_at': time.strftime('%Y-%m-%d %H:%M:%S')}, ensure_ascii=False, indent=2),
            encoding='utf-8',
        )
        return addon_dir.parent.resolve()
    def fetch_continuous_eff_addon(self) -> dict:
        """Return the upstream continuous-main feed used by the addon itself."""
        release = self.fetch_json('https://api.github.com/repos/ssice-a/EFF-blender/releases/tags/continuous')
        assets = [a for a in release.get('assets') or [] if a.get('name') == 'eff-blender-update.json']
        if release.get('draft') or len(assets) != 1:
            raise RuntimeError('EFF_Blender continuous update feed is not ready')
        feed = self.fetch_json(str(assets[0].get('browser_download_url') or ''))
        revision = str(feed.get('revision') or '')
        sha256 = str(feed.get('sha256') or '')
        url = str(feed.get('url') or '')
        version = feed.get('version')
        if (feed.get('format') != 'EFF_BLENDER_UPDATE/1' or not re.fullmatch(r'[0-9a-f]{40}', revision)
                or not re.fullmatch(r'[0-9a-f]{64}', sha256)
                or not isinstance(version, list) or len(version) != 3
                or url != 'https://github.com/ssice-a/EFF-blender/releases/download/continuous/EFF_Blender_main-' + revision + '.zip'):
            raise RuntimeError('EFF_Blender continuous update feed is invalid')
        return feed

    def update_eff_addon(self) -> tuple[Path, str]:
        emit_progress(stage='addon', name=tr('deps.progress.query_eff_addon_latest'), percent=5)
        feed = self.fetch_continuous_eff_addon()
        revision = str(feed['revision'])
        tag = 'v' + '.'.join(str(int(x)) for x in feed['version'])
        asset_name = Path(str(feed['url'])).name
        archive = self.download(f'EFF_Blender {tag} continuous {revision[:8]}', str(feed['url']), sha256=str(feed['sha256']))
        install_dir = self.deps_dir / 'addon-scripts' / 'addons' / 'EFF_Blender'
        self.install_archive('EFF_Blender', archive, install_dir, '__init__.py')
        (install_dir / '.version.json').write_text(
            json.dumps({'tag': tag, 'revision': revision, 'channel': 'continuous', 'asset': asset_name, 'installed_at': time.strftime('%Y-%m-%d %H:%M:%S')}, ensure_ascii=False, indent=2),
            encoding='utf-8',
        )
        # Also mirror into Blender's per-user addons dir if already installed
        # there (AppData on Windows, ~/.config/blender on Linux) so Blender
        # picks up the updated version.
        user_addon = pc.user_blender_scripts_dir() / 'addons' / 'EFF_Blender'
        if user_addon.is_dir():
            try:
                shutil.rmtree(user_addon)
                shutil.copytree(install_dir, user_addon)
                self.log(f'mirrored EFF_Blender {tag} -> {user_addon}')
            except OSError as exc:
                self.log(f'warning: could not mirror EFF_Blender to {user_addon}: {exc}')
        # EFF_Blender v0.50.42+ always writes script_version=1 and requires matching
        # shared native tools (eff_author_assets.dll with EFF_ControlProgram_ScriptVersion).
        # Auto-refresh shared_tools when missing or outdated so exports never fail.
        try:
            from studio.deps import native_tools
            existing_tools = self.find_eff_native_tools()
            if existing_tools is None or native_tools.script_version(existing_tools) < 1:
                self.log('EFF_Blender update requires INI v1 shared native tools; refreshing...')
                tools_root = self.eff_resource_root() / 'tools'
                native_tools.cleanup_staging(tools_root)
                native_tools.install_native_tools(
                    tools_root,
                    emit=emit_progress,
                    name=tr('deps.progress.shared_tools_package'),
                    log=self.log,
                )
        except Exception as exc:  # noqa: BLE001 - best-effort sync; addon install itself succeeded
            self.log(f'warning: could not auto-refresh shared native tools: {exc}')
        emit_progress(stage='addon', name=tr('deps.progress.eff_addon_updated', tag=tag), percent=100)
        return install_dir, tag
