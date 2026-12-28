"""Generic download, checksum, archive, and GitHub release helpers."""
from __future__ import annotations

import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile

from studio.deps.github_routes import asset_mirrors
from studio.deps.progress import emit_progress
from studio.i18n import tr
from studio.version import APP_VERSION, PACKAGE_NAME


class DownloadMixin:
    _GITHUB_RELEASE_PATH_RE = re.compile(r'^/([^/]+)/([^/]+)/releases/download/([^/]+)/(.+)$')

    @staticmethod
    def _is_github_asset_api_url(url: str) -> bool:
        try:
            parsed = urllib.parse.urlparse(url)
        except ValueError:
            return False
        return parsed.netloc.lower() == 'api.github.com' and '/releases/assets/' in parsed.path

    def _github_asset_api_url(self, url: str) -> str:
        """Resolve a github.com release download URL to its API asset endpoint.

        ``github.com/<owner>/<repo>/releases/download/...`` is unreachable on
        some networks while ``api.github.com`` still works. The API asset
        endpoint serves the same bytes with ``Accept: application/octet-stream``
        and supports Range requests, so it is used as the primary download
        source with the browser URL kept as fallback.
        """
        cache = self.__dict__.setdefault('_github_asset_api_cache', {})
        if url in cache:
            return cache[url]
        result = ''
        try:
            parsed = urllib.parse.urlparse(url)
        except ValueError:
            parsed = None
        if parsed is not None and parsed.netloc.lower() == 'github.com':
            match = self._GITHUB_RELEASE_PATH_RE.match(parsed.path)
            if match:
                owner, repo, tag, raw_asset_name = match.groups()
                asset_name = urllib.parse.unquote(raw_asset_name)
                api_url = (
                    f'https://api.github.com/repos/{owner}/{repo}/releases/tags/'
                    f'{urllib.parse.quote(tag, safe="")}'
                )
                try:
                    request = urllib.request.Request(api_url, headers={
                        'User-Agent': f'{PACKAGE_NAME}/{APP_VERSION}',
                        'Accept': 'application/vnd.github+json',
                    })
                    with urllib.request.urlopen(request, timeout=15) as response:
                        release = json.loads(response.read(4 * 1024 * 1024).decode('utf-8', errors='replace'))
                    for asset in release.get('assets') or []:
                        if str(asset.get('name') or '') == asset_name:
                            candidate = str(asset.get('url') or '').strip()
                            if candidate:
                                result = candidate
                                break
                except (OSError, ValueError, TypeError, AttributeError):
                    result = ''
        cache[url] = result
        return result

    def download(self, name, url, sha256=None):
        if not self.allow_download:
            raise RuntimeError(f'{name} missing and downloads are disabled (--no-download)')
        if not self.confirm(tr('deps.prompt.download_missing', name=name, url=url), default=False):
            raise RuntimeError(f'{name} missing; download declined')
        self.downloads.mkdir(parents=True, exist_ok=True)
        archive = self.downloads / Path(url).name
        if archive.is_file() and sha256:
            digest = hashlib.sha256()
            with archive.open('rb') as existing:
                for block in iter(lambda: existing.read(1024 * 1024), b''):
                    digest.update(block)
            if digest.hexdigest().lower() == sha256.lower():
                self.log(f'reusing verified download {archive}')
                return archive
        self.log(f'downloading {name}: {url}')
        # A stable .part name lets an interrupted transfer (the Blender zip is
        # ~400 MB) resume with an HTTP Range request instead of starting over.
        tmp_part = self.downloads / f'{archive.name}.part'
        candidates: list[str] = []
        api_url = self._github_asset_api_url(url)
        if api_url and api_url != url:
            candidates.append(api_url)
        candidates.append(url)
        mirrors = asset_mirrors(url, sha256)
        candidates.extend(mirrors)
        max_retries = 6
        attempt = 0
        candidate_index = 0
        actual = ''
        while True:
            request_url = candidates[candidate_index]
            digest = hashlib.sha256()
            started = time.perf_counter()
            last_emit = 0.0
            offset = tmp_part.stat().st_size if tmp_part.is_file() else 0
            if offset and sha256:
                with tmp_part.open('rb') as existing:
                    for block in iter(lambda: existing.read(1024 * 1024), b''):
                        digest.update(block)
                if digest.hexdigest().lower() == sha256.lower():
                    actual = digest.hexdigest()
                    os.replace(tmp_part, archive)
                    break
                digest = hashlib.sha256()
            headers = {'User-Agent': 'efmi-to-eff-converter/2.0'}
            if self._is_github_asset_api_url(request_url):
                headers['Accept'] = 'application/octet-stream'
            if offset:
                headers['Range'] = f'bytes={offset}-'
            try:
                req = urllib.request.Request(request_url, headers=headers)
                with urllib.request.urlopen(req, timeout=12 if mirrors else 60) as response:
                    content_range = (response.headers.get('content-range') or '').strip()
                    resumed = (
                        offset > 0
                        and getattr(response, 'status', None) == 206
                        and (not content_range or content_range.lower().startswith(f'bytes {offset}-'))
                    )
                    if not resumed:
                        offset = 0
                    elif offset:
                        with tmp_part.open('rb') as existing:
                            for block in iter(lambda: existing.read(1024 * 1024), b''):
                                digest.update(block)
                    length = int(response.headers.get('content-length') or 0)
                    total = (offset + length) if resumed else length
                    done = offset
                    next_report = ((done // (25 * 1024 * 1024)) + 1) * 25 * 1024 * 1024
                    emit_progress(stage='download', name=name, done_mb=round(done / 1048576, 1), total_mb=round(total / 1048576, 1), percent=int(done * 100 / total) if total else 0, speed_mbps=0.0)
                    with tmp_part.open('ab' if resumed else 'wb') as out:
                        while True:
                            chunk = response.read(512 * 1024)
                            if not chunk:
                                break
                            out.write(chunk)
                            digest.update(chunk)
                            done += len(chunk)
                            now = time.perf_counter()
                            if now - last_emit >= 0.25 or (total and done >= total):
                                elapsed = max(0.05, now - started)
                                speed = ((done - offset) / 1048576) / elapsed
                                pct = int(done * 100 / total) if total else -1
                                emit_progress(
                                    stage='download',
                                    name=name,
                                    done_mb=round(done / 1048576, 1),
                                    total_mb=round(total / 1048576, 1),
                                    percent=pct,
                                    speed_mbps=round(speed, 2),
                                )
                                last_emit = now
                            if done >= next_report:
                                if total:
                                    self.log(f'{name} download {done / 1048576:.1f}/{total / 1048576:.1f} MB')
                                else:
                                    self.log(f'{name} download {done / 1048576:.1f} MB')
                                next_report += 25 * 1024 * 1024
                if total and done < total:
                    raise ConnectionError(f'incomplete download ({done}/{total} bytes)')
                actual = digest.hexdigest()
                if sha256 and actual.lower() != sha256.lower():
                    tmp_part.unlink(missing_ok=True)
                    if request_url in mirrors and candidate_index + 1 < len(candidates):
                        candidate_index += 1
                        continue
                    raise RuntimeError(f'{name} download sha256 mismatch: expected {sha256}, got {actual}')
                os.replace(tmp_part, archive)
                break
            except urllib.error.HTTPError as exc:
                if (exc.code == 429 or exc.code >= 500) and candidate_index + 1 < len(candidates):
                    candidate_index += 1
                    continue
                if exc.code in (401, 403, 404, 410):
                    if candidate_index + 1 < len(candidates):
                        candidate_index += 1
                        continue
                    tmp_part.unlink(missing_ok=True)
                    raise RuntimeError(
                        tr('deps.errors.download_not_available', name=name, code=exc.code, url=request_url)
                    ) from exc
                if exc.code == 416:
                    # Stale or over-length .part file: discard so the retry starts at byte 0.
                    tmp_part.unlink(missing_ok=True)
                failure = exc
            except (OSError, http.client.HTTPException) as exc:
                # OSError covers URLError, socket timeouts and connection resets.
                failure = exc
                if candidate_index + 1 < len(candidates):
                    candidate_index += 1
                    continue
            attempt += 1
            if attempt > max_retries:
                raise RuntimeError(
                    tr('deps.errors.download_failed', name=name, attempts=max_retries, error=failure, url=request_url)
                ) from failure
            wait = min(30.0, float(2 ** (attempt - 1)))
            self.log(tr('deps.warnings.download_retry', name=name, error=failure, attempt=attempt, attempts=max_retries, wait=f'{wait:.0f}'))
            time.sleep(wait)
            if len(candidates) > 1:
                candidate_index = (candidate_index + 1) % len(candidates)
        emit_progress(stage='download_done', name=name, percent=100, sha256=actual)
        self.log(f'downloaded {archive} sha256={actual}')
        return archive
    @staticmethod
    def safe_extract(zip_path, target, name='archive'):
        target = Path(target).resolve()
        with zipfile.ZipFile(zip_path) as zf:
            members = zf.infolist()
            total = max(1, len(members))
            emit_progress(stage='extract', name=name, percent=0, files=total)
            last_emit = 0.0
            for idx, member in enumerate(members, 1):
                dest = (target / member.filename).resolve()
                if target != dest and target not in dest.parents:
                    raise RuntimeError(f'unsafe zip member: {member.filename}')
                zf.extract(member, target)
                now = time.perf_counter()
                if now - last_emit >= 0.2 or idx == total:
                    emit_progress(stage='extract', name=name, percent=int(idx * 100 / total), done_files=idx, total_files=total)
                    last_emit = now
    def install_archive(self, name, archive, install_dir, marker_file):
        install_dir = Path(install_dir).resolve()
        staging = install_dir.parent / f'{install_dir.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.extracting'
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True, exist_ok=True)
        backup = None
        try:
            self.safe_extract(archive, staging, name=name)
            if name == 'EFF_Blender':
                markers = [p for p in staging.rglob('__init__.py') if p.parent.name == 'EFF_Blender']
                if not markers:
                    raise RuntimeError(f'{name} archive does not contain EFF_Blender/__init__.py')
                source = markers[0].parent
            else:
                markers = list(staging.rglob(marker_file))
                if not markers:
                    raise RuntimeError(f'{name} archive does not contain {marker_file}')
                source = markers[0].parent

            # The extracted source and destination are siblings on the same
            # volume, so rename is atomic and avoids the old second full-copy
            # phase. Interruption can therefore leave either the old install
            # or the complete new install, never a half-copied tree that later
            # passes the shallow blender.exe probe.
            install_dir.parent.mkdir(parents=True, exist_ok=True)
            if install_dir.exists():
                backup = install_dir.parent / f'{install_dir.name}.replaced-{os.getpid()}-{time.time_ns()}'
                install_dir.rename(backup)
            try:
                source.rename(install_dir)
            except Exception:  # noqa: BLE001 - Broad catch: rollback backup before re-raising
                if backup is not None and backup.exists() and not install_dir.exists():
                    try:
                        backup.rename(install_dir)
                    except OSError as rollback_exc:
                        self.log(f'warning: could not restore previous {name} install {backup}: {rollback_exc}')
                raise
            if backup is not None and backup.exists():
                try:
                    shutil.rmtree(backup)
                except OSError as exc:
                    self.log(f'warning: could not remove previous {name} backup {backup}: {exc}')
            self.log(f'installed {name} -> {install_dir}')
        finally:
            if staging.exists():
                shutil.rmtree(staging)
        return install_dir
    @staticmethod
    def fetch_json(url):
        request = urllib.request.Request(url, headers={'User-Agent': 'efmi-to-eff-converter/1.0'})
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode('utf-8'))
    def fetch_latest_github_asset_info(self, repo: str, suffix: str, prefix: str = '') -> dict:
        """Return metadata for the latest GitHub release asset matching prefix/suffix.

        The result carries both the browser download URL and the GitHub API
        asset endpoint (plus the release-provided SHA256 digest when present).
        """
        api_url = f'https://api.github.com/repos/{repo}/releases/latest'
        req = urllib.request.Request(
            api_url,
            headers={'User-Agent': f'{PACKAGE_NAME}/{APP_VERSION}', 'Accept': 'application/vnd.github+json'},
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode('utf-8', errors='replace'))
        tag = str(data.get('tag_name') or '').strip()
        for asset in data.get('assets') or []:
            name = str(asset.get('name') or '')
            browser_url = str(asset.get('browser_download_url') or '')
            asset_api_url = str(asset.get('url') or '')
            if (
                name.lower().endswith(suffix.lower())
                and (not prefix or name.lower().startswith(prefix.lower()))
                and (browser_url or asset_api_url)
            ):
                digest = str(asset.get('digest') or '').strip().lower()
                if digest.startswith('sha256:'):
                    digest = digest.split(':', 1)[1].strip()
                return {
                    'tag': tag or 'latest',
                    'asset_name': name,
                    'url': browser_url or asset_api_url,
                    'api_url': asset_api_url,
                    'digest': digest,
                    'size': int(asset.get('size') or 0),
                }
        raise RuntimeError(tr('deps.errors.github_asset_missing', repo=repo, suffix=suffix))

    def fetch_latest_github_asset(self, repo: str, suffix: str, prefix: str = '') -> tuple[str, str, str]:
        """Return (tag_name, asset_name, download_url) for latest GitHub release asset matching prefix/suffix."""
        info = self.fetch_latest_github_asset_info(repo, suffix, prefix)
        url = str(info.get('url') or '')
        api_url = str(info.get('api_url') or '')
        if url and api_url:
            cache = self.__dict__.setdefault('_github_asset_api_cache', {})
            cache[url] = api_url
        return str(info.get('tag') or 'latest'), str(info.get('asset_name') or ''), url
