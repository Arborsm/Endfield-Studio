"""Endfield asset index download/update helpers."""
from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import time
import urllib.error

from studio import platform_compat as pc
from studio.deps.constants import EFF_REPO
from studio.deps.progress import emit_progress
from studio.i18n import tr


INDEX_PROGRESS_RE = re.compile(
    r'INDEX-PROGRESS\s+(\d+)/(\d+)\s+parsed=(\d+)\s+reused=(\d+)\s+removed=(\d+)'
)


def run_index_update_streamed(animestudio, game, ws, cwd, log_file=None):
    """Run AnimeStudio --update-eff-index and stream real-time INDEX-PROGRESS events."""
    # AnimeStudio is a Windows build: on Linux it runs through Wine, so both the
    # executable and the path arguments must be translated.
    cmd, child_env = pc.tool_command(
        animestudio, ['--update-eff-index', game, ws], cwd=cwd, needs_display=True,
    )
    started = time.perf_counter()
    last_emit = 0.0
    emit_progress(
        stage='index',
        name=tr('deps.index.scanning'),
        name_key='deps.index.scanning',
        params={},
        percent=0,
        done=0,
        total=0,
        parsed=0,
        reused=0,
        removed=0,
    )
    log_fh = None
    if log_file is not None:
        Path(log_file).parent.mkdir(parents=True, exist_ok=True)
        log_fh = Path(log_file).open('w', encoding='utf-8', errors='replace')
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd),
            env=child_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding='utf-8',
            errors='replace',
            bufsize=1,
        )
        assert proc.stdout is not None
        for line in proc.stdout:
            if log_fh is not None:
                log_fh.write(line)
            m = INDEX_PROGRESS_RE.search(line)
            if m:
                done = int(m.group(1))
                total = int(m.group(2))
                parsed = int(m.group(3))
                reused = int(m.group(4))
                removed = int(m.group(5))
                now = time.perf_counter()
                if now - last_emit >= 0.25 or (total > 0 and done >= total):
                    elapsed = max(0.1, now - started)
                    rate = done / elapsed
                    eta_sec = int((total - done) / rate) if rate > 1.0 and total > done else 0
                    pct = int(done * 100 / total) if total > 0 else 0
                    emit_progress(
                        stage='index',
                        name=tr('deps.index.update'),
                        name_key='deps.index.update',
                        params={},
                        percent=pct,
                        done=done,
                        total=total,
                        parsed=parsed,
                        reused=reused,
                        removed=removed,
                        rate=round(rate, 1),
                        eta_sec=eta_sec,
                    )
                    last_emit = now
            else:
                print(line, end='', flush=True)
        return proc.wait()
    finally:
        if log_fh is not None:
            log_fh.close()
class IndexMixin:
    def find_eff_index_catalog(self):
        api = os.environ.get('EFMI_EFF_RELEASES_API') or f'https://api.github.com/repos/{EFF_REPO}/releases?per_page=10'
        try:
            releases = self.fetch_json(api)
        except (OSError, urllib.error.URLError, ValueError) as exc:
            self.log(f'cannot check EFF index releases: {exc}')
            return None
        for release in releases:
            for asset in release.get('assets') or []:
                if asset.get('name') == 'eff-index-catalog.json' and asset.get('browser_download_url'):
                    return asset['browser_download_url']
        return None
    def download_prebuilt_eff_index(self, skip_versions=()):
        """Download the newest published Endfield index candidate.

        The caller still has to try importing it.  A mismatch is not an error here:
        game content changes frequently, and AnimeStudio validates the payload.
        """
        catalog_url = os.environ.get('EFF_INDEX_CATALOG') or self.find_eff_index_catalog()
        if not catalog_url:
            self.log('no published eff-index-catalog.json found in recent EFF releases')
            return None
        try:
            catalog = self.fetch_json(catalog_url)
        except (OSError, urllib.error.URLError, ValueError) as exc:
            self.log(f'cannot read EFF index catalog: {exc}')
            return None
        indexes = catalog.get('Indexes') or catalog.get('indexes') or []
        if not indexes:
            self.log('EFF index catalog is empty')
            return None
        skipped = {str(value) for value in skip_versions}
        item = indexes[0]
        release = item.get('Release') or item.get('release') or {}
        url = item.get('Url') or item.get('url')
        sha = (release.get('Sha256') or release.get('sha256') or '').lower() or None
        version = release.get('Version') or release.get('version') or 'unknown'
        size_mb = (release.get('Bytes') or 0) / 1048576
        if str(version) in skipped:
            self.log(f'skipping previously rejected Endfield prebuilt index {version}')
            return None
        if not url:
            self.log('EFF index catalog entry has no download URL')
            return None
        archive = self.download(f'Endfield prebuilt index {version} ({size_mb:.0f} MB)', url, sha)
        return archive, version
