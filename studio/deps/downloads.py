"""Generic download, checksum, archive, and GitHub release helpers."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import time
import urllib.request
import uuid
import zipfile

from studio.deps.progress import emit_progress
from studio.i18n import tr


class DownloadMixin:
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
        digest = hashlib.sha256()
        started = time.perf_counter()
        last_emit = 0.0
        tmp_part = self.downloads / f'{archive.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.part'
        req = urllib.request.Request(url, headers={'User-Agent': 'efmi-to-eff-converter/2.0'})
        try:
            with urllib.request.urlopen(req, timeout=60) as response, tmp_part.open('wb') as out:
                total = int(response.headers.get('content-length') or 0)
                done = 0
                next_report = 25 * 1024 * 1024
                emit_progress(stage='download', name=name, done_mb=0.0, total_mb=round(total / 1048576, 1), percent=0, speed_mbps=0.0)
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
                        speed = (done / 1048576) / elapsed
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
            actual = digest.hexdigest()
            if sha256 and actual.lower() != sha256.lower():
                tmp_part.unlink(missing_ok=True)
                raise RuntimeError(f'{name} download sha256 mismatch: expected {sha256}, got {actual}')
            os.replace(tmp_part, archive)
        except Exception:  # noqa: BLE001 - Broad catch: clean partial download before re-raising
            tmp_part.unlink(missing_ok=True)
            raise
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
    def fetch_latest_github_asset(self, repo: str, suffix: str, prefix: str = '') -> tuple[str, str, str]:
        """Return (tag_name, asset_name, download_url) for latest GitHub release asset matching prefix/suffix."""
        api_url = f'https://api.github.com/repos/{repo}/releases/latest'
        req = urllib.request.Request(
            api_url,
            headers={'User-Agent': 'Endfield-Studio/1.0.0', 'Accept': 'application/vnd.github+json'},
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode('utf-8', errors='replace'))
        tag = str(data.get('tag_name') or '').strip()
        for asset in data.get('assets') or []:
            name = str(asset.get('name') or '')
            url = str(asset.get('browser_download_url') or '')
            if (
                name.lower().endswith(suffix.lower())
                and (not prefix or name.lower().startswith(prefix.lower()))
                and url
            ):
                return tag or 'latest', name, url
        raise RuntimeError(tr('deps.errors.github_asset_missing', repo=repo, suffix=suffix))
