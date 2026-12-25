"""EFF_Blender addon installation and update logic."""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import time

from studio import platform_compat as pc
from studio.deps.constants import (
    EFF_ADDON_CONTINUOUS_URL,
    EFF_ADDON_INI_SCRIPT_VERSION,
    EFF_ADDON_REPO,
    EFF_ADDON_REVISION,
    EFF_ADDON_SHA256,
    EFF_ADDON_URL,
    EFF_ADDON_VERSION,
    EFF_MIN_NATIVE_TOOLS_VERSION,
)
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
                    f'--eff-addon is too old or has no readable version; need EFF_Blender v{EFF_ADDON_VERSION}+: {explicit}'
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
        addon_parent = self.deps_dir / 'addon-scripts' / 'addons'
        self.download_pinned_eff_addon(addon_parent / 'EFF_Blender')
        return addon_parent.resolve()

    def download_pinned_eff_addon(self, addon_dir: Path) -> tuple[str, str]:
        """Download and install the pinned EFF_Blender build into *addon_dir*.

        Downloads directly from the immutable release archive ``EFF_ADDON_URL``
        (falling back to ``EFF_ADDON_CONTINUOUS_URL`` if the release URL fails),
        strictly verified by ``EFF_ADDON_SHA256``. Does not consult the mutable
        continuous feed so upstream commits never break pinned installs.
        Returns ``(revision, tag)``.
        """
        revision = EFF_ADDON_REVISION
        tag = f'v{EFF_ADDON_VERSION}'
        label = f'EFF_Blender {tag} ({revision[:8]})'
        used_url = EFF_ADDON_URL
        try:
            archive = self.download(label, EFF_ADDON_URL, sha256=EFF_ADDON_SHA256)
        except Exception as primary_exc:  # noqa: BLE001 - fall back to continuous mirror on transfer/HTTP failure
            if (
                not getattr(self, 'allow_download', True)
                or 'download declined' in str(primary_exc).lower()
                or not EFF_ADDON_CONTINUOUS_URL
                or EFF_ADDON_CONTINUOUS_URL == EFF_ADDON_URL
            ):
                raise
            self.log(f'EFF_Blender release archive failed ({primary_exc}); falling back to continuous mirror')
            used_url = EFF_ADDON_CONTINUOUS_URL
            archive = self.download(label, EFF_ADDON_CONTINUOUS_URL, sha256=EFF_ADDON_SHA256)
        self.install_archive('EFF_Blender', archive, addon_dir, '__init__.py')
        (addon_dir / '.version.json').write_text(
            json.dumps(
                {
                    'tag': tag,
                    'revision': revision,
                    'channel': 'release',
                    'asset': Path(used_url).name,
                    'installed_at': time.strftime('%Y-%m-%d %H:%M:%S'),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding='utf-8',
        )
        return revision, tag

    def fetch_continuous_eff_addon(self) -> dict:
        """Return the upstream continuous-main feed used by the addon itself."""
        release = self.fetch_json(f'https://api.github.com/repos/{EFF_ADDON_REPO}/releases/tags/continuous')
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
                or url != f'https://github.com/{EFF_ADDON_REPO}/releases/download/continuous/EFF_Blender_main-{revision}.zip'):
            raise RuntimeError('EFF_Blender continuous update feed is invalid')
        return feed

    def update_eff_addon(self) -> tuple[Path, str]:
        emit_progress(stage='addon', name=tr('deps.progress.query_eff_addon_latest'), percent=5)
        install_dir = self.deps_dir / 'addon-scripts' / 'addons' / 'EFF_Blender'
        revision, tag = self.download_pinned_eff_addon(install_dir)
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
        # EFF_Blender writes script_version=LATEST_INI_SCRIPT_VERSION and the shared
        # tools must support at least that (eff_author_assets.dll
        # EFF_ControlProgram_ScriptVersion). Auto-refresh shared_tools when missing or
        # outdated so exports never fail. A pack whose version is unknown (None:
        # not loadable on this host) is kept and only reported.
        try:
            from studio.deps import native_tools
            existing_tools = self.find_eff_native_tools()
            tools_version = native_tools.script_version(existing_tools)
            tools_release = native_tools.installed_release(existing_tools.parent) if existing_tools else ''
            sv_outdated = tools_version is not None and tools_version < EFF_ADDON_INI_SCRIPT_VERSION
            rel_outdated = native_tools.release_is_older_than(tools_release, EFF_MIN_NATIVE_TOOLS_VERSION)
            if existing_tools is None or sv_outdated or rel_outdated:
                self.log(
                    f'EFF_Blender update requires INI v{EFF_ADDON_INI_SCRIPT_VERSION} / '
                    f'{EFF_MIN_NATIVE_TOOLS_VERSION}+ shared native tools; refreshing...'
                )
                tools_root = self.eff_resource_root() / 'tools'
                native_tools.cleanup_staging(tools_root)
                native_tools.install_native_tools(
                    tools_root,
                    emit=emit_progress,
                    name=tr('deps.progress.shared_tools_package'),
                    log=self.log,
                )
            elif tools_version is None:
                self.log(f'shared native tools INI version is unknown (not loadable on this host): {existing_tools}')
        except Exception as exc:  # noqa: BLE001 - best-effort sync; addon install itself succeeded
            self.log(f'warning: could not auto-refresh shared native tools: {exc}')
        emit_progress(stage='addon', name=tr('deps.progress.eff_addon_updated', tag=tag), percent=100)
        return install_dir, tag
