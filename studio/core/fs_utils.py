"""Windows-resilient filesystem helpers (long paths, retry-safe rmtree, atomic dir moves)."""
from __future__ import annotations

import errno
import ntpath
import os
from pathlib import Path
import secrets
import shutil
import stat
import sys
import time

# Windows error codes commonly triggered transiently during recursive removal
# (antivirus / Search Indexer / Explorer handles or delete-pending races):
#   5   = ERROR_ACCESS_DENIED
#   32  = ERROR_SHARING_VIOLATION
#   145 = ERROR_DIR_NOT_EMPTY
_TRANSIENT_WINERRORS = frozenset({5, 32, 145})
_TRANSIENT_ERRNOS = frozenset({errno.EACCES, errno.EBUSY, errno.ENOTEMPTY, errno.EPERM})
_WIN_LONG_PATH_THRESHOLD = 240


def win_long_path(
    path: Path | str,
    *,
    force: bool = False,
    is_windows: bool | None = None,
) -> str:
    """Return a ``\\\\?\\`` extended-length path on Windows when needed.

    Windows Win32 APIs reject unprefixed paths exceeding ``MAX_PATH`` (260
    characters) unless ``LongPathsEnabled`` is enabled system-wide AND the
    process manifest sets ``longPathAware``. Prefixing normalized absolute
    paths with ``\\\\?\\`` (or ``\\\\?\\UNC\\`` for network shares) lifts the
    limit to ~32,767 characters unconditionally.

    Passing ``force=True`` prefixes even short root directories so that deep
    descendants visited by ``os.walk`` / ``shutil.rmtree`` automatically
    inherit the extended-length prefix.
    """
    raw = os.fspath(path)
    win = (os.name == 'nt') if is_windows is None else is_windows
    if not win or not raw:
        return raw
    if raw.startswith('\\\\?\\'):
        return raw
    if os.name == 'nt' and is_windows is None:
        normalized = os.path.abspath(raw)
    else:
        normalized = ntpath.normpath(raw.replace('/', '\\'))
    if not force and len(normalized) < _WIN_LONG_PATH_THRESHOLD:
        return normalized
    if normalized.startswith('\\\\'):
        return '\\\\?\\UNC\\' + normalized[2:]
    return '\\\\?\\' + normalized


def _is_transient_rmtree_error(exc: BaseException) -> bool:
    if getattr(exc, 'winerror', None) in _TRANSIENT_WINERRORS:
        return True
    if getattr(exc, 'errno', None) in _TRANSIENT_ERRNOS:
        return True
    return False


def _retry_after_chmod(func, failed_path: str, exc: BaseException) -> None:
    """Clear read-only attributes and retry ``func`` once before propagating."""
    try:
        os.chmod(failed_path, stat.S_IWRITE | stat.S_IREAD)
    except OSError:
        raise exc
    func(failed_path)


def safe_rmtree(
    path: Path | str,
    *,
    ignore_errors: bool = False,
    retries: int = 5,
    retry_delay: float = 0.15,
) -> bool:
    """Remove a directory tree reliably on Windows and POSIX.

    - Uses ``\\\\?\\`` extended-length paths on Windows so trees deeper than
      260 characters (e.g. .NET-exported nested prefab trees) are deleted
      instead of silently skipped with ``FileNotFoundError`` -> ``WinError 145``.
    - Clears read-only bits on files/directories before retrying removal.
    - Retries transient lock / ``ERROR_DIR_NOT_EMPTY`` races with linear
      backoff.

    Returns ``True`` when *path* no longer exists on disk.
    """
    rm_target = win_long_path(path, force=True) if os.name == 'nt' else os.fspath(path)
    if not os.path.lexists(rm_target):
        return True

    if os.path.islink(rm_target) or not os.path.isdir(rm_target):
        try:
            os.unlink(rm_target)
            return True
        except OSError as exc:
            try:
                _retry_after_chmod(os.unlink, rm_target, exc)
                return True
            except OSError:
                if ignore_errors:
                    return not os.path.lexists(rm_target)
                raise

    attempts = max(1, int(retries))
    last_err: OSError | None = None

    def _onexc(func, failed_path: str, exc: BaseException) -> None:
        if isinstance(exc, FileNotFoundError):
            return
        _retry_after_chmod(func, failed_path, exc)

    def _onerror(func, failed_path: str, exc_info) -> None:
        _onexc(func, failed_path, exc_info[1])

    rmtree_kwargs = (
        {'onexc': _onexc} if sys.version_info >= (3, 12) else {'onerror': _onerror}
    )

    for attempt in range(attempts):
        if not os.path.lexists(rm_target):
            return True
        try:
            shutil.rmtree(rm_target, **rmtree_kwargs)
            return True
        except FileNotFoundError:
            if not os.path.lexists(rm_target):
                return True
            last_err = FileNotFoundError(rm_target)
        except OSError as exc:
            last_err = exc
            if not os.path.lexists(rm_target):
                return True
            if attempt + 1 < attempts and _is_transient_rmtree_error(exc):
                time.sleep(retry_delay * (attempt + 1))
                continue
            break

    if not os.path.lexists(rm_target):
        return True
    if ignore_errors:
        return False
    assert last_err is not None
    raise last_err


def safe_move_dir(src: Path | str, dst: Path | str) -> Path:
    """Move directory *src* to *dst* without leaving a half-copied *dst* on cross-volume moves."""
    src_path = Path(src)
    dst_path = Path(dst)
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.rename(src_path, dst_path)
        return dst_path
    except OSError:
        pass

    tmp_dst = dst_path.with_name(
        f'.{dst_path.name}.tmp-{os.getpid()}-{secrets.token_hex(4)}'
    )
    try:
        shutil.copytree(src_path, tmp_dst)
        os.rename(tmp_dst, dst_path)
    except BaseException:
        safe_rmtree(tmp_dst, ignore_errors=True)
        raise
    safe_rmtree(src_path, ignore_errors=True)
    return dst_path
