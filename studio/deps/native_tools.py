"""EFF shared native tools: install, upgrade, local reuse and progress.

The EFF_Blender addon can install the shared native tools itself
(``ensure_native_tools``), but its downloader is a single un-retried
``urlopen`` that reports nothing and restarts from zero after any stall, and it
can only run inside Blender. The Studio therefore owns a host-side installer:

* ``install_native_tools``: fetch the latest manifest, resume/retry the ~93 MB
  archive with progress events, verify size + SHA256, extract with the addon's
  layout rules, and write the ``tools/current.json`` receipt. The addon then
  sees an up-to-date installation and never downloads again.
* ``legacy_toolchains``: reuse a nativepack another Studio data root already has
  (no download at all).
* ``DownloadProgress``/``cleanup_staging``: progress and cleanup for the addon's
  own installer, used as a fallback when the host download fails.

Environment overrides for offline/CI packaging:

* ``EFMI2EFF_NATIVE_TOOLS_ARCHIVE``: local ``native-tools.zip`` to install from.
* ``EFMI2EFF_NATIVE_TOOLS_SHA256``: expected SHA256 of that archive (required
  when the manifest cannot be fetched).
* ``EFMI2EFF_NATIVE_TOOLS_MANIFEST``: manifest URL or local JSON path.
"""
from __future__ import annotations

import hashlib
import http.client
import ctypes
import json
import os
import re
import shutil
import tempfile
import threading
import time
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Iterable
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from studio import platform_compat as pc
from studio.deps.constants import EFF_MIN_NATIVE_TOOLS_VERSION, EFF_REPO
from studio.version import LEGACY_PACKAGE_NAME, PACKAGE_NAME
from studio.versioning import is_newer_version

TOOLS_API = f'https://api.github.com/repos/{EFF_REPO}/releases/latest'
TOOLS_ASSET = 'eff-native-tools.json'
TOOLS_DIRECT = f'https://github.com/{EFF_REPO}/releases/latest/download/{TOOLS_ASSET}'
TOOLS_FORMAT = 'EFF_SHARED_NATIVE_TOOLS/3'
TOOLS_INSTALL_FORMAT = 'EFF_SHARED_NATIVE_TOOLS_INSTALL/3'
NATIVE_TOOL_FILES = ('eff_author_assets.dll', 'eff_author_core.dll', 'texconv.exe')
#: Directory prefix the addon uses for its download staging area.
STAGING_PREFIX = '.eff-native-tools-'
ARCHIVE_NAME = 'native-tools.zip'
MAX_TOOLS_BYTES = 512 * 1024 * 1024
#: Zip layout and required members, mirroring the addon's own validator.
ARCHIVE_ROOT = 'EFF_Native_Tools'
REQUIRED_MEMBERS = (
    'nativepack/eff_author_assets.dll',
    'nativepack/eff_author_core.dll',
    'nativepack/texconv.exe',
    'nativepack/THIRD_PARTY_NOTICES',
    'vendor/PIL/__init__.py',
    'vendor/PIL/_imaging.cp311-win_amd64.pyd',
    'vendor/PIL/_imaging.cp313-win_amd64.pyd',
    'vendor/PIL/_version.py',
    'vendor/PIL/Image.py',
)
ARCHIVE_ENV = 'EFMI2EFF_NATIVE_TOOLS_ARCHIVE'
SHA_ENV = 'EFMI2EFF_NATIVE_TOOLS_SHA256'
MANIFEST_ENV = 'EFMI2EFF_NATIVE_TOOLS_MANIFEST'
LOCAL_TOOLS_ONLY_ENV = 'EFMI2EFF_LOCAL_TOOLS_ONLY'

#: Cap the legacy scan so a dependency probe never walks a huge home directory.
_SCAN_ENTRY_LIMIT = 200
#: Reuse the scan result for this many seconds (deps probes run per page load).
_SCAN_TTL = 60.0
_SCAN_CACHE: tuple[float, list[tuple[str, Path]]] | None = None
_SCAN_LOCK = threading.Lock()


def invalidate_toolchain_cache() -> None:
    global _SCAN_CACHE
    with _SCAN_LOCK:
        _SCAN_CACHE = None


def is_nativepack_dir(path: Path | str | None) -> bool:
    """True when *path* contains a complete ``nativepack/`` tool set."""
    if not path:
        return False
    candidate = Path(path)
    return all((candidate / 'nativepack' / name).is_file() for name in NATIVE_TOOL_FILES)


_SCRIPT_VERSION_SYMBOL = b'EFF_ControlProgram_ScriptVersion'

def _query_script_version(dll: Path) -> int:
    """Ask ``EFF_ControlProgram_ScriptVersion`` for the INI script version it supports.

    Raises when the DLL cannot be loaded or does not export the symbol. Only
    Windows can load it; it loads through ``LoadLibraryW`` and always releases
    the handle afterwards so an in-place tools upgrade is never blocked by this
    probe.
    """
    if os.name != 'nt':
        raise OSError('eff_author_assets.dll can only be loaded on Windows')
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.LoadLibraryW.argtypes = [ctypes.c_wchar_p]
    kernel32.LoadLibraryW.restype = ctypes.c_void_p
    kernel32.GetProcAddress.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    kernel32.GetProcAddress.restype = ctypes.c_void_p
    kernel32.FreeLibrary.argtypes = [ctypes.c_void_p]
    handle = kernel32.LoadLibraryW(str(dll))
    if not handle:
        raise OSError(ctypes.FormatError(ctypes.get_last_error()))
    try:
        symbol = kernel32.GetProcAddress(handle, _SCRIPT_VERSION_SYMBOL)
        if not symbol:
            raise AttributeError(_SCRIPT_VERSION_SYMBOL.decode('ascii'))
        return _invoke_script_version(ctypes.CFUNCTYPE(ctypes.c_uint)(symbol))
    finally:
        kernel32.FreeLibrary(handle)

def _invoke_script_version(function: Any) -> int:
    function.argtypes = []
    function.restype = ctypes.c_uint
    return int(function())

def script_version(tools_dir: Path | str | None) -> int | None:
    """Return the INI script version supported by ``eff_author_assets.dll``.

    Loads the DLL and calls ``EFF_ControlProgram_ScriptVersion`` (1, 2, 3, ...)
    for the real capability. ``0`` means there is no tools directory or no
    readable DLL, or it has no such export. ``None`` means the version is
    unknown: the DLL could not be loaded or called on this host but does export
    the symbol, which does not tell which version it returns. Never raises.
    """
    if not tools_dir:
        return 0
    dll = (Path(tools_dir) / 'nativepack' / 'eff_author_assets.dll').resolve()
    try:
        return _query_script_version(dll)
    except Exception:  # noqa: BLE001 - any load/call failure leaves the version unknown
        pass
    try:
        has_export = _SCRIPT_VERSION_SYMBOL in dll.read_bytes()
    except OSError:
        return 0
    return None if has_export else 0

def installed_tools(resources_root: Path | str | None) -> Path | None:
    """Return the tools directory installed under one ``eff-resources`` root."""
    if not resources_root:
        return None
    root = Path(resources_root) / 'tools'
    try:
        receipt = json.loads((root / 'current.json').read_text(encoding='utf-8-sig'))
        digest = str(receipt.get('sha256') or '')
    except (OSError, ValueError, TypeError):
        digest = ''
    candidates = [root / digest] if digest else []
    try:
        directories = [entry for entry in root.iterdir() if entry.is_dir()]
    except OSError:
        directories = []

    def _mtime(entry: Path) -> float:
        try:
            return entry.stat().st_mtime
        except OSError:
            return 0.0

    candidates.extend(sorted(directories, key=_mtime, reverse=True))
    for candidate in candidates:
        if is_nativepack_dir(candidate):
            return candidate.resolve()
    return None


def _data_roots() -> list[Path]:
    """Known Studio data roots worth inspecting for an existing toolchain."""
    roots: list[Path] = []
    bases = [Path.home() / 'Games', Path.home() / 'games', pc.local_app_data_dir()]
    for base in bases:
        try:
            children = sorted(base.iterdir())[:_SCAN_ENTRY_LIMIT]
        except OSError:
            continue
        for child in children:
            if child.is_dir():
                roots.append(child)
    # APPDATA/XDG data roots are nested one level below the application config
    # directory (<base>/<app>/data), so the generic child scan above cannot see
    # them as data roots.
    for base in (pc.roaming_app_data_dir(), pc.local_app_data_dir()):
        for app_dir in (PACKAGE_NAME, LEGACY_PACKAGE_NAME):
            roots.append(base / app_dir / 'data')
    deduped: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        key = str(root)
        if key not in seen:
            seen.add(key)
            deduped.append(root)
    return deduped


def legacy_toolchains(roots: Iterable[Path] | Path | str | None = None) -> list[tuple[str, Path]]:
    """Prebuilt shared-tool directories from other Studio data roots.

    Returns ``(label, tools_dir)`` pairs, newest first. Only complete
    ``nativepack`` directories are returned.
    """
    global _SCAN_CACHE
    if roots is not None:
        return _scan_toolchains([Path(roots)] if isinstance(roots, (str, os.PathLike)) else roots)
    if os.environ.get(LOCAL_TOOLS_ONLY_ENV) == '1':
        return []
    with _SCAN_LOCK:
        if _SCAN_CACHE is None or time.monotonic() - _SCAN_CACHE[0] >= _SCAN_TTL:
            results = _scan_toolchains(_data_roots())
            _SCAN_CACHE = (time.monotonic(), results)
        return list(_SCAN_CACHE[1])


def _scan_toolchains(roots: Iterable[Path]) -> list[tuple[str, Path]]:
    found: list[tuple[float, str, Path]] = []
    for root in roots:
        tools = installed_tools(Path(root) / 'dependencies' / 'eff-resources')
        if tools is None:
            continue
        try:
            stamp = tools.stat().st_mtime
        except OSError:
            stamp = 0.0
        found.append((stamp, str(Path(root)), tools))
    found.sort(key=lambda item: item[0], reverse=True)
    return [(label, tools) for _stamp, label, tools in found]


def _read_manifest_url(url: str, timeout: float, accept: str = 'application/json') -> Any:
    request = Request(url, headers={'Accept': accept, 'User-Agent': 'EFF-Shared-Tools/1'})
    with urlopen(request, timeout=timeout) as response:
        return json.loads(response.read(1024 * 1024 + 1).decode('utf-8-sig'))


def latest_manifest(timeout: float = 20.0) -> dict[str, Any] | None:
    """Fetch the current shared-tools manifest (best effort).

    Returns ``{'url', 'bytes', 'sha256', 'framework', 'api_url'}`` or ``None``
    when the release is unreachable or the payload is not a supported tools
    manifest. ``EFMI2EFF_NATIVE_TOOLS_MANIFEST`` overrides the source with a
    manifest URL or a local JSON file (offline/CI packaging).
    """
    override = (os.environ.get(MANIFEST_ENV) or '').strip()
    framework = ''
    release_assets: list[dict[str, Any]] = []
    try:
        if override:
            if override.startswith(('http://', 'https://')):
                manifest = _read_manifest_url(override, timeout)
            else:
                manifest = json.loads(Path(override).expanduser().read_text(encoding='utf-8-sig'))
        else:
            request = Request(TOOLS_API, headers={
                'Accept': 'application/vnd.github+json',
                'User-Agent': 'EFF-Shared-Tools/1',
            })
            with urlopen(request, timeout=timeout) as response:
                release = json.loads(response.read(4 * 1024 * 1024 + 1).decode('utf-8-sig'))
            release_assets = [item for item in release.get('assets') or () if isinstance(item, dict)]
            assets = [item for item in release_assets if item.get('name') == TOOLS_ASSET]
            if release.get('draft') or len(assets) != 1:
                return None
            framework = str(release.get('tag_name') or '')
            manifest_asset = assets[0]
            # github.com/releases/download/... is unreachable on some networks;
            # the API asset endpoint serves the same JSON with an octet-stream
            # Accept header, so try it first and keep the browser URL as fallback.
            candidates: list[tuple[str, str]] = []
            asset_api_url = str(manifest_asset.get('url') or '').strip()
            browser_url = str(manifest_asset.get('browser_download_url') or '').strip()
            if asset_api_url:
                candidates.append((asset_api_url, 'application/octet-stream'))
            if browser_url and browser_url != asset_api_url:
                candidates.append((browser_url, 'application/json'))
            manifest = None
            for candidate_url, accept in candidates:
                try:
                    manifest = _read_manifest_url(candidate_url, timeout, accept)
                    break
                except (OSError, ValueError, TypeError):
                    manifest = None
            if manifest is None:
                return None
    except OSError:
        # The release API can be rate-limited even when GitHub downloads work.
        if override:
            return None
        try:
            manifest = _read_manifest_url(TOOLS_DIRECT, timeout)
        except (OSError, ValueError, TypeError):
            return None
    except (ValueError, TypeError, AttributeError):
        return None
    if not isinstance(manifest, dict) or manifest.get('format') != TOOLS_FORMAT:
        return None
    try:
        total = int(manifest.get('bytes'))
    except (TypeError, ValueError):
        return None
    if not 0 < total <= MAX_TOOLS_BYTES:
        return None
    digest = str(manifest.get('sha256') or '').lower()
    if len(digest) != 64:
        return None
    manifest_url = str(manifest.get('url') or '')
    api_url = ''
    if release_assets and manifest_url:
        archive_name = PurePosixPath(manifest_url.split('?', 1)[0]).name
        for item in release_assets:
            if str(item.get('name') or '') == archive_name:
                api_url = str(item.get('url') or '').strip()
                break
    result: dict[str, Any] = {
        'url': manifest_url,
        'bytes': total,
        'sha256': digest,
        'framework': framework or str(manifest.get('framework') or manifest.get('release') or ''),
    }
    if api_url:
        result['api_url'] = api_url
    return result


def cleanup_staging(tools_root: Path | str, max_age: float = 3600.0) -> int:
    """Remove staging directories abandoned by earlier attempts.

    A cancelled or crashed install leaves ``.eff-native-tools-*`` behind; the
    addon always creates a fresh one. Only directories older than *max_age*
    seconds are removed so a concurrent install is never disturbed.
    """
    root = Path(tools_root)
    removed = 0
    if not root.is_dir():
        return 0
    deadline = time.time() - max_age
    try:
        entries = list(root.iterdir())
    except OSError:
        return 0
    for entry in entries:
        if not entry.is_dir() or not entry.name.startswith(STAGING_PREFIX):
            continue
        try:
            if entry.stat().st_mtime > deadline:
                continue
        except OSError:
            continue
        shutil.rmtree(entry, ignore_errors=True)
        removed += 1
    return removed


def staging_archive_bytes(tools_root: Path | str) -> int:
    """Bytes written so far into the addon's staging archive (0 when absent)."""
    root = Path(tools_root)
    total = 0
    try:
        entries = list(root.glob(f'{STAGING_PREFIX}*'))
    except OSError:
        return 0
    for entry in entries:
        archive = entry / ARCHIVE_NAME
        try:
            total += archive.stat().st_size
        except OSError:
            continue
    return total


class DownloadProgress:
    """Emit ``[PROGRESS]`` updates while the addon downloads the tool package.

    ``emit`` receives keyword arguments identical to
    :func:`studio.deps.progress.emit_progress`. The watcher is silent until a
    staging archive appears, so a cached install never shows a fake download.
    """

    def __init__(
        self,
        tools_root: Path | str,
        emit: Callable[..., None],
        *,
        name: str = 'EFF shared native tools',
        interval: float = 0.4,
        min_interval: float = 0.35,
        stall_after: float = 90.0,
        on_stall: Callable[[], None] | None = None,
    ) -> None:
        self.tools_root = Path(tools_root)
        self.emit = emit
        self.name = name
        self.interval = interval
        self.min_interval = min_interval
        self.stall_after = stall_after
        self.on_stall = on_stall
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._manifest: dict[str, Any] | None = None
        self._manifest_loaded = False
        self._last_emit = 0.0
        self._stall_reported = False

    # -- lifecycle ------------------------------------------------------
    def start(self) -> 'DownloadProgress':
        self._thread = threading.Thread(target=self._run, name='shared-tools-progress', daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def __enter__(self) -> 'DownloadProgress':
        return self.start()

    def __exit__(self, *_exc: object) -> None:
        self.stop()

    # -- worker ---------------------------------------------------------
    def _load_manifest(self) -> None:
        if not self._manifest_loaded:
            self._manifest_loaded = True
            self._manifest = latest_manifest()

    def _run(self) -> None:
        last_size = 0
        last_change = time.monotonic()
        while not self._stop.wait(self.interval):
            size = staging_archive_bytes(self.tools_root)
            if size <= 0:
                continue
            self._load_manifest()
            total = int(self._manifest['bytes']) if self._manifest else 0
            now = time.perf_counter()
            if now - self._last_emit < self.min_interval:
                continue
            self._last_emit = now
            done_mb = size / 1048576.0
            if total:
                percent = max(0, min(99, int(size * 100 / total)))
                total_mb = total / 1048576.0
                text = f'{self.name} {done_mb:.1f}/{total_mb:.1f} MB'
                self.emit(
                    stage='shared_tools', name=text, name_key='deps.progress.downloading_shared_tools',
                    params={'done': round(done_mb, 1), 'total': round(total_mb, 1)},
                    percent=percent, done=size, total=total,
                )
            else:
                text = f'{self.name} {done_mb:.1f} MB'
                self.emit(
                    stage='shared_tools', name=text, name_key='deps.progress.downloading_shared_tools',
                    params={'done': round(done_mb, 1), 'total': 0},
                    percent=-1, done=size, total=0,
                )
            if size != last_size:
                last_size = size
                last_change = time.monotonic()
                self._stall_reported = False
            elif not self._stall_reported and time.monotonic() - last_change >= self.stall_after:
                self._stall_reported = True
                if self.on_stall is not None:
                    try:
                        self.on_stall()
                    except Exception:  # noqa: BLE001 - Broad catch: user stall callback must not crash monitor thread
                        pass


# ---------------------------------------------------------------------------
# host-side installer
# ---------------------------------------------------------------------------

class NativeToolsError(RuntimeError):
    """Raised when the shared-tools package cannot be fetched or installed."""


def _sha256_file(path: Path, chunk: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        while True:
            block = stream.read(chunk)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def _progress_text(name: str, done: int, total: int | None) -> str:
    done_mb = done / 1048576.0
    if total:
        return f'{name} {done_mb:.1f}/{total / 1048576.0:.1f} MB'
    return f'{name} {done_mb:.1f} MB'


def _emit_progress(emit: Callable[..., None] | None, name: str, done: int, total: int | None) -> None:
    if emit is None:
        return
    payload: dict[str, Any] = {
        'stage': 'shared_tools',
        'name': _progress_text(name, done, total),
        'name_key': 'deps.progress.downloading_shared_tools',
        'params': {
            'done': round(done / 1048576.0, 1),
            'total': round(total / 1048576.0, 1) if total else 0,
        },
        'percent': max(0, min(99, int(done * 100 / total))) if total else -1,
    }
    if total:
        payload['done'] = done
        payload['total'] = total
    emit(**payload)


def download_archive(
    url: str,
    destination: Path,
    total_bytes: int | None,
    *,
    api_url: str = '',
    emit: Callable[..., None] | None = None,
    name: str = 'EFF shared tools package',
    timeout: float = 30.0,
    max_retries: int = 6,
    chunk: int = 1024 * 1024,
    log: Callable[[str], None] | None = None,
) -> Path:
    """Download *url* to *destination*, resuming with HTTP Range on failures.

    GitHub release assets advertise ``accept-ranges: bytes``; a stalled or
    interrupted transfer therefore only costs the bytes already written instead
    of restarting the whole ~93 MB package (the addon's installer has no
    resume). When the GitHub API asset endpoint (*api_url*) is known it is tried
    first, because ``github.com/releases/download/...`` can be unreachable on
    some networks while ``api.github.com`` still serves the same bytes.
    """
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    candidates: list[str] = []
    if api_url and api_url != url:
        candidates.append(api_url)
    candidates.append(url)
    attempt = 0
    candidate_index = 0
    while True:
        request_url = candidates[candidate_index]
        offset = destination.stat().st_size if destination.exists() else 0
        if total_bytes and offset > total_bytes:
            destination.unlink(missing_ok=True)
            offset = 0
        if total_bytes and offset == total_bytes:
            return destination
        headers = {'User-Agent': 'EFF-Shared-Tools/1', 'Accept': 'application/octet-stream'}
        if offset:
            headers['Range'] = f'bytes={offset}-'
        failure: Exception
        try:
            request = Request(request_url, headers=headers)
            with urlopen(request, timeout=timeout) as response:
                status = getattr(response, 'status', 200)
                if offset and status != 206:
                    # Server ignored the range: restart from the beginning.
                    destination.unlink(missing_ok=True)
                    offset = 0
                with destination.open('ab' if offset else 'wb') as output:
                    while True:
                        block = response.read(chunk)
                        if not block:
                            break
                        output.write(block)
                        offset += len(block)
                        if total_bytes and offset > total_bytes:
                            raise NativeToolsError('shared-tools package is larger than the release manifest')
                        _emit_progress(emit, name, offset, total_bytes)
            size = destination.stat().st_size
            if total_bytes and size != total_bytes:
                failure = NativeToolsError(f'incomplete download ({size}/{total_bytes} bytes)')
            else:
                return destination
        except HTTPError as exc:
            if exc.code == 416 and total_bytes and offset == total_bytes:
                return destination
            failure = exc
            if candidate_index + 1 < len(candidates):
                candidate_index += 1
                continue
        except (OSError, http.client.HTTPException) as exc:
            failure = exc
            if candidate_index + 1 < len(candidates):
                candidate_index += 1
                continue
        attempt += 1
        if attempt > max_retries:
            raise NativeToolsError(
                f'downloading the EFF shared-tools package failed after {max_retries} retries: {failure}'
            ) from failure
        wait = min(30.0, float(2 ** (attempt - 1)))
        if log is not None:
            log(f'[deps] shared-tools download interrupted ({failure}); retry {attempt}/{max_retries} in {wait:.0f}s')
        time.sleep(wait)
        if len(candidates) > 1:
            candidate_index = (candidate_index + 1) % len(candidates)


def extract_archive(archive: Path, destination: Path, *, max_total_bytes: int = 1024 * 1024 * 1024) -> None:
    """Extract a shared-tools archive with the addon's layout and safety rules."""
    archive = Path(archive)
    destination = Path(destination)
    required = set(REQUIRED_MEMBERS)
    found: set[str] = set()
    total = 0
    with zipfile.ZipFile(archive) as package:
        damaged = package.testzip()
        if damaged:
            raise NativeToolsError(f'EFF shared-tools archive is corrupted: {damaged}')
        for member in package.infolist():
            raw_name = member.filename
            relative = PurePosixPath(raw_name)
            if (relative.is_absolute() or '..' in relative.parts or ':' in raw_name
                    or '\\' in raw_name or not relative.parts or relative.parts[0] != ARCHIVE_ROOT):
                raise NativeToolsError(f'EFF shared-tools archive contains an unsafe path: {raw_name}')
            parts = relative.parts[1:]
            if not parts or parts[0] not in ('nativepack', 'vendor') or member.is_dir():
                continue
            relative_name = '/'.join(parts)
            if not (relative_name.startswith('vendor/PIL/') or relative_name in required):
                continue
            total += max(0, member.file_size)
            if total > max_total_bytes:
                raise NativeToolsError('EFF shared-tools archive is larger than expected')
            target = destination.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with package.open(member) as source, target.open('wb') as output:
                shutil.copyfileobj(source, output, 1024 * 1024)
            if relative_name in required:
                found.add(relative_name)
    missing = required - found
    if missing:
        raise NativeToolsError('EFF shared-tools archive is missing: ' + ', '.join(sorted(missing)))


def installed_release(tools_root: Path | str) -> str:
    """The framework tag recorded by the last successful install ('' if none)."""
    receipt = _read_receipt(Path(tools_root))
    return str(receipt.get('release') or '')


def release_is_older_than(release: str | None, minimum: str = EFF_MIN_NATIVE_TOOLS_VERSION) -> bool:
    """True when *release* is a known version strictly older than *minimum*.

    Empty, ``'unknown'``, or non-numeric release values (such as offline packs
    without a ``current.json`` receipt) return ``False`` so they do not falsely
    fail validation when ``script_version`` is acceptable.
    """
    raw = str(release or '').strip()
    if not raw or raw.lower() == 'unknown' or not re.search(r'\d', raw):
        return False
    return is_newer_version(raw, minimum)


def _read_receipt(tools_root: Path) -> dict[str, Any]:
    try:
        value = json.loads((Path(tools_root) / 'current.json').read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def _valid_install(tools_root: Path, sha: str) -> Path | None:
    if not sha:
        return None
    receipt = _read_receipt(tools_root)
    if str(receipt.get('format') or '') != TOOLS_INSTALL_FORMAT:
        return None
    if str(receipt.get('sha256') or '').lower() != sha.lower():
        return None
    candidate = tools_root / sha
    if not is_nativepack_dir(candidate):
        return None
    if not (candidate / 'vendor' / 'PIL' / 'Image.py').is_file():
        return None
    return candidate.resolve()


def install_native_tools(
    tools_root: Path | str,
    *,
    manifest: dict[str, Any] | None = None,
    emit: Callable[..., None] | None = None,
    name: str = 'EFF shared tools package',
    timeout: float = 30.0,
    max_retries: int = 6,
    log: Callable[[str], None] | None = None,
) -> Path:
    """Install or update the shared native tools under *tools_root*.

    Downloads the archive on the host (resumable, retried, with progress),
    verifies size + SHA256, extracts it with the addon's layout rules and writes
    the ``current.json`` receipt the addon checks. Returns the tools directory.
    """
    tools_root = Path(tools_root)
    tools_root.mkdir(parents=True, exist_ok=True)
    archive_env = (os.environ.get(ARCHIVE_ENV) or '').strip()
    sha_env = (os.environ.get(SHA_ENV) or '').strip().lower()
    if manifest is None:
        manifest = latest_manifest()
    if manifest is None:
        # Offline: an already-valid install is still usable, exactly like the
        # addon's ensure_native_tools which treats a failed manifest lookup as
        # "keep what is installed".
        current_sha = str(_read_receipt(tools_root).get('sha256') or '')
        installed_offline = _valid_install(tools_root, current_sha)
        if installed_offline is not None:
            if log is not None:
                log(
                    '[deps] shared-tools manifest unavailable; keeping the existing '
                    f'installation at {installed_offline}'
                )
            if emit is not None:
                emit(
                    stage='shared_tools', name=f'{name} 100%', name_key='deps.progress.shared_tools_ready',
                    params={'path': str(installed_offline)}, percent=100,
                )
            return installed_offline
    expected_sha = str((manifest or {}).get('sha256') or sha_env).lower()
    expected_bytes = int((manifest or {}).get('bytes') or 0) or None
    if manifest is None and not archive_env:
        raise NativeToolsError(
            'cannot fetch the EFF shared-tools manifest; check the network or set '
            f'{ARCHIVE_ENV} + {SHA_ENV} for an offline install'
        )
    if manifest is None and not expected_sha:
        raise NativeToolsError(f'offline install requires {SHA_ENV}')
    installed = _valid_install(tools_root, expected_sha)
    if installed is not None:
        _emit_progress(emit, name, expected_bytes or 0, expected_bytes)
        if emit is not None:
            emit(
                stage='shared_tools', name=f'{name} 100%', name_key='deps.progress.shared_tools_ready',
                params={'path': str(installed)}, percent=100,
            )
        return installed
    offline_archive = Path(archive_env).expanduser() if archive_env else None
    if offline_archive is not None:
        if not offline_archive.is_file():
            raise NativeToolsError(f'{ARCHIVE_ENV} does not point at a file: {offline_archive}')
        if not expected_bytes:
            expected_bytes = offline_archive.stat().st_size
    staging = Path(tempfile.mkdtemp(prefix=STAGING_PREFIX, dir=tools_root))
    try:
        _emit_progress(emit, name, 0, expected_bytes)
        if offline_archive is not None:
            archive = offline_archive
        else:
            archive = staging / ARCHIVE_NAME
            assert manifest is not None
            download_archive(
                str(manifest['url']), archive, expected_bytes,
                api_url=str(manifest.get('api_url') or ''),
                emit=emit, name=name, timeout=timeout, max_retries=max_retries, log=log,
            )
        size = archive.stat().st_size
        if expected_bytes and size != expected_bytes:
            raise NativeToolsError(f'shared-tools package size mismatch ({size}/{expected_bytes})')
        digest = _sha256_file(archive)
        if expected_sha and digest != expected_sha:
            raise NativeToolsError('shared-tools package SHA256 mismatch')
        payload = staging / 'payload'
        payload.mkdir()
        extract_archive(archive, payload)
        destination = tools_root / digest
        if destination.exists():
            shutil.rmtree(destination)
        os.replace(payload, destination)
        receipt = {
            'format': TOOLS_INSTALL_FORMAT,
            'sha256': digest,
            'release': str((manifest or {}).get('framework') or ''),
        }
        temporary = tools_root / f'current.{os.getpid()}.tmp'
        temporary.write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
        os.replace(temporary, tools_root / 'current.json')
        if emit is not None:
            emit(
                stage='shared_tools', name=f'{name} 100%', name_key='deps.progress.shared_tools_ready',
                params={'path': str(destination)}, percent=100,
            )
        return destination.resolve()
    finally:
        shutil.rmtree(staging, ignore_errors=True)
