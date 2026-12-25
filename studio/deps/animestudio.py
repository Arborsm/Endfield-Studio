"""AnimeStudio installation and update logic."""
from __future__ import annotations

import json
from pathlib import Path
import time

from studio import platform_compat as pc
from studio.deps.constants import (
    ANIMESTUDIO_REPO,
    ANIMESTUDIO_SHA256,
    ANIMESTUDIO_URL,
    ANIMESTUDIO_VERSION,
)
from studio.deps.progress import emit_progress
from studio.i18n import tr


class AnimeStudioMixin:
    def resolve_animestudio(self, explicit=None):
        if explicit:
            if self.valid_animestudio(explicit):
                exe = self.animestudio_exe(explicit)
                self.log(f'AnimeStudio: {exe}')
                return exe
            raise RuntimeError(f'--animestudio is not AnimeStudio.GUI.exe or its directory: {explicit}')
        candidates = pc.animestudio_candidates(self.deps_dir, self.root, ANIMESTUDIO_VERSION)
        for candidate in candidates:
            if self.valid_animestudio(candidate):
                exe = self.animestudio_exe(candidate)
                self.log(f'AnimeStudio: {exe}')
                return exe
        typed = self.ask_path(tr('deps.prompt.animestudio_path'))
        if typed and self.valid_animestudio(typed):
            return self.animestudio_exe(typed)
        archive = self.download('AnimeStudio', ANIMESTUDIO_URL, ANIMESTUDIO_SHA256)
        install = self.deps_dir / 'animestudio'
        self.install_archive('AnimeStudio', archive, install, 'AnimeStudio.GUI.exe')
        return (install / 'AnimeStudio.GUI.exe').resolve()
    def update_animestudio(self) -> tuple[Path, str]:
        emit_progress(stage='animestudio', name=tr('deps.progress.query_animestudio_latest'), percent=5)
        tag, asset_name, url = self.fetch_latest_github_asset(ANIMESTUDIO_REPO, 'net10.0-windows.zip')
        archive = self.download(f'AnimeStudio {tag}', url, sha256=None)
        install_dir = self.deps_dir / 'animestudio'
        self.install_archive('AnimeStudio', archive, install_dir, 'AnimeStudio.GUI.exe')
        (install_dir / '.version.json').write_text(
            json.dumps({'tag': tag, 'asset': asset_name, 'installed_at': time.strftime('%Y-%m-%d %H:%M:%S')}, ensure_ascii=False, indent=2),
            encoding='utf-8',
        )
        emit_progress(stage='animestudio', name=tr('deps.progress.animestudio_updated', tag=tag), percent=100)
        return install_dir / 'AnimeStudio.GUI.exe', tag
