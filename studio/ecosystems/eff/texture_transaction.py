"""Disk-backed transactions for EFF texture optimization.

The optimizer is allowed to rewrite only a small, well-defined slice of an
exported Format 3 package: DDS textures, ``.effres`` meshes, material resources,
``mod.ini``, ``.studio-tex-opt.json`` and ``.studio-tex-audit/*.png`` overlays.
This module gives that work a safe, recoverable home:

* :class:`TextureTransaction` copies the package to an isolated writable stage
  (never hard links), optionally replacing optimized files with their prior
  originals from ``.studio-tex-backup``.
* :meth:`TextureTransaction.commit` journals and atomically installs only the
  changed optimization files.  A failed commit restores the live package from
  the journal; if that recovery itself fails, the journal and backup are kept
  for the next attempt.
* :func:`revert_transaction` restores the backed-up originals and removes files
  that the transaction created.
* :func:`clear_transaction_backup` discards backups without touching live files.
* :func:`has_transaction_backup` distinguishes the manifest-backed transaction
  backup from the older, manifest-less ``.studio-tex-backup`` layout.

Safety rules:

* ``state.ini`` is copied to the stage but is never installed, deleted or
  backed up.  The active manifest is ``mod.ini`` for an enabled package and
  ``mod.ini.off`` for a disabled one; commits rebind onto that live alias and
  never change the enabled/disabled state.
* Symlinks, junctions and hard-linked live targets are rejected rather than
  followed or replaced.
* ``.studio-tex-backup``, ``.orig_textures_backup``, journals and other hidden
  caches are never copied into the stage.  Audit overlays are the exception:
  newly generated overlays in the stage are committed, while old overlays are
  never copied into the stage.
* A host-level advisory lock makes concurrent transactions for the same
  package fail with :class:`TextureTransactionBusy` instead of interleaving.
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from studio.pipeline.efmi.vanilla_base import _read_ini

__all__ = [
    'AUDIT_DIR',
    'JOURNAL_DIR',
    'LEGACY_BACKUP_DIR',
    'TEX_BACKUP_DIR',
    'TEX_OPT_META_FILE',
    'TRANSACTION_MANIFEST_NAME',
    'ConcurrentModificationError',
    'TextureBackupError',
    'TextureTransaction',
    'TextureTransactionBusy',
    'TextureTransactionError',
    'TextureTransactionRecoveryError',
    'TextureTransactionRollbackError',
    'UnsafePackageError',
    'clear_transaction_backup',
    'has_transaction_backup',
    'revert_transaction',
]

TEX_BACKUP_DIR = '.studio-tex-backup'
LEGACY_BACKUP_DIR = '.orig_textures_backup'
JOURNAL_DIR = '.studio-tex-journal'
AUDIT_DIR = '.studio-tex-audit'
TEX_OPT_META_FILE = '.studio-tex-opt.json'
TRANSACTION_MANIFEST_NAME = '.txn-manifest.json'

_VERSION = 1
_TEXTURE_SUFFIXES = frozenset({'.dds', '.png', '.jpg', '.jpeg', '.tga', '.bmp'})
_MESH_SUFFIXES = frozenset({'.effres', '.effmesh', '.mesh'})
_MATERIAL_SUFFIXES = frozenset({'.mat', '.material'})
_TEXTURE_DIRS = frozenset({'textures'})
_MESH_DIRS = frozenset({'meshes'})
_MATERIAL_DIRS = frozenset({'materials'})
_STAGE_EXCLUDED_PARTS = frozenset({
    TEX_BACKUP_DIR,
    LEGACY_BACKUP_DIR,
    JOURNAL_DIR,
    AUDIT_DIR,
    '.studio-workshop-backup',
    '_studio_backups',
    'mod_library',
    'disabled_mods',
    '__pycache__',
})
_STAGE_EXCLUDED_FILES = frozenset({
    '.auto-lod-backup.ini',
    '.auto-lod.json',
    'Thumbs.db',
    '.DS_Store',
})
_SCAN_EXCLUDED_PARTS = _STAGE_EXCLUDED_PARTS - {AUDIT_DIR}
_STAGE_EXCLUDED_PARTS_FOLDED = frozenset(part.casefold() for part in _STAGE_EXCLUDED_PARTS)
_STAGE_EXCLUDED_FILES_FOLDED = frozenset(part.casefold() for part in _STAGE_EXCLUDED_FILES)
_SCAN_EXCLUDED_PARTS_FOLDED = frozenset(part.casefold() for part in _SCAN_EXCLUDED_PARTS)
_AUDIT_DIR_FOLDED = AUDIT_DIR.casefold()
_WINDOWS_RESERVED = frozenset({
    'con', 'prn', 'aux', 'nul',
    *(f'com{i}' for i in range(1, 10)),
    *(f'lpt{i}' for i in range(1, 10)),
})
_LOCK_DIR_NAME = 'endfield-studio-texture-locks'


class TextureTransactionError(RuntimeError):
    """Base class for transaction failures."""


class TextureTransactionBusy(TextureTransactionError):
    """Another process already owns the transaction lock for this package."""


class UnsafePackageError(TextureTransactionError):
    """The package contains a link, path trick or unsupported filesystem entry."""


class ConcurrentModificationError(TextureTransactionError):
    """A live optimization file changed while the transaction was open."""


class TextureBackupError(TextureTransactionError):
    """A backup or its manifest is missing, malformed or unsafe."""


class TextureTransactionRecoveryError(TextureTransactionError):
    """A pending journal could not be recovered."""


class TextureTransactionRollbackError(TextureTransactionError):
    """A failed commit could not be rolled back; the journal was kept."""


@dataclass(frozen=True)
class _FileToken:
    size: int
    mtime_ns: int
    ctime_ns: int
    mode: int
    nlink: int


@dataclass(frozen=True)
class _StageToken:
    ino: int
    size: int
    mtime_ns: int
    ctime_ns: int
    mode: int
    nlink: int


@dataclass
class _Manifest:
    originals: dict[str, dict[str, Any]] = field(default_factory=dict)
    created: set[str] = field(default_factory=set)
    generated: set[str] = field(default_factory=set)
    created_at: str = ''
    updated_at: str = ''
    raw: bytes | None = None


@dataclass(frozen=True)
class _Operation:
    rel: str
    action: str  # 'install' | 'delete'
    source_rel: str | None = None  # stage file to install; defaults to ``rel``


@dataclass(frozen=True)
class _JournalEntry:
    rel: str
    action: str
    prev: str
    prev_present: bool
    source_rel: str | None = None


@dataclass
class _BackupPrep:
    backup_enabled: bool = False
    backup_dir_existed: bool = False
    manifest_existed: bool = False
    manifest_before: bytes | None = None
    manifest_touched: bool = False
    new_backup_rels: set[str] = field(default_factory=set)


def _now() -> str:
    return time.strftime('%Y-%m-%d %H:%M:%S')


def _is_link_info(info: os.stat_result) -> bool:
    if stat.S_ISLNK(info.st_mode):
        return True
    reparse = getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0)
    return bool(getattr(info, 'st_file_attributes', 0) & reparse)


def _lstat_or_none(path: Path) -> os.stat_result | None:
    try:
        return path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as exc:
        if exc.errno in (2, 20):  # ENOENT / ENOTDIR
            return None
        raise


def _resolve_root(root: Path | str) -> Path:
    path = Path(root)
    info = _lstat_or_none(path)
    if info is None:
        raise FileNotFoundError(f'Package directory not found: {path}')
    if _is_link_info(info) or not stat.S_ISDIR(info.st_mode):
        raise UnsafePackageError(f'Package root must be a real directory: {path}')
    return path.resolve(strict=True)


def _safe_rel(rel: str | PurePosixPath) -> PurePosixPath:
    """Normalise an in-package relative path or reject it as a path trick."""
    raw = rel.as_posix() if isinstance(rel, PurePosixPath) else str(rel)
    if not raw or raw.startswith(('/', '\\')) or '\\' in raw or ':' in raw or '\x00' in raw:
        raise UnsafePackageError(f'Unsafe package path: {raw!r}')
    if any(ord(char) < 32 for char in raw):
        raise UnsafePackageError(f'Control character in package path: {raw!r}')
    raw_parts = raw.split('/')
    if any(part in ('', '.', '..') for part in raw_parts):
        raise UnsafePackageError(f'Unsafe package path: {raw!r}')
    if any(part.endswith((' ', '.')) for part in raw_parts):
        raise UnsafePackageError(f'Unsafe package path component: {raw!r}')
    parts = PurePosixPath(raw).parts
    if len(parts) != len(raw_parts):
        raise UnsafePackageError(f'Unsafe package path: {raw!r}')
    for part in parts:
        folded = part.casefold()
        if folded in _STAGE_EXCLUDED_PARTS and folded != AUDIT_DIR:
            raise UnsafePackageError(f'Reserved backup path component: {raw!r}')
        if folded.split('.')[0] in _WINDOWS_RESERVED:
            raise UnsafePackageError(f'Reserved device name in package path: {raw!r}')
    return PurePosixPath(*parts)


def _rel_text(rel: str | PurePosixPath) -> str:
    return _safe_rel(rel).as_posix()


def _file_token(info: os.stat_result) -> _FileToken:
    return _FileToken(
        size=int(info.st_size),
        mtime_ns=int(info.st_mtime_ns),
        ctime_ns=int(info.st_ctime_ns),
        mode=int(stat.S_IMODE(info.st_mode)),
        nlink=int(info.st_nlink),
    )


def _stage_token(info: os.stat_result) -> _StageToken:
    return _StageToken(
        ino=int(info.st_ino),
        size=int(info.st_size),
        mtime_ns=int(info.st_mtime_ns),
        ctime_ns=int(info.st_ctime_ns),
        mode=int(stat.S_IMODE(info.st_mode)),
        nlink=int(info.st_nlink),
    )


def _is_audit_rel(rel: str | PurePosixPath) -> bool:
    text = rel.as_posix() if isinstance(rel, PurePosixPath) else str(rel)
    parts = text.split('/')
    return (
        len(parts) > 1
        and parts[0].casefold() == _AUDIT_DIR_FOLDED
        and text.lower().endswith('.png')
    )


def _is_metadata_rel(rel: str) -> bool:
    return rel == TEX_OPT_META_FILE or rel == 'state.ini'


_MANIFEST_RELS = ('mod.ini', 'mod.ini.off')


def _live_manifest_rel(root: Path) -> str | None:
    """The enabled/disabled manifest selected by ``mod.ini`` then ``mod.ini.off``."""
    for name in _MANIFEST_RELS:
        info = _lstat_or_none(root / name)
        if info is not None and not _is_link_info(info) and stat.S_ISREG(info.st_mode):
            return name
    return None


def _other_manifest_rel(rel: str | None) -> str | None:
    if rel == 'mod.ini':
        return 'mod.ini.off'
    if rel == 'mod.ini.off':
        return 'mod.ini'
    return None


def _manifest_target_rel(root: Path, rel: str) -> str:
    """Map a backed-up manifest name onto the package's current live alias."""
    if rel not in _MANIFEST_RELS:
        return rel
    return _live_manifest_rel(root) or rel


def _preferred_manifest_rel(root: Path, available: set[str]) -> str | None:
    """Choose one backed-up manifest, preferring the package's current alias."""
    active = _live_manifest_rel(root)
    if active in available:
        return active
    alternate = _other_manifest_rel(active)
    if alternate in available:
        return alternate
    return next((name for name in _MANIFEST_RELS if name in available), None)


def _counts_for_revert(rel: str) -> bool:
    """Whether a restored path is gameplay content, not metadata or audit."""
    if rel == 'state.ini' or rel == TEX_OPT_META_FILE or _is_audit_rel(rel):
        return False
    path = PurePosixPath(rel)
    suffix = path.suffix.lower()
    if rel in _MANIFEST_RELS or suffix in {
        '.dds', '.effres', '.effmesh', '.mesh', '.mat', '.material',
    }:
        return True
    if len(path.parts) > 1 and path.parts[0].casefold() in _MATERIAL_DIRS:
        return True
    if suffix == '.ini':
        return True
    return False


def _declared_paths(root: Path) -> set[str]:
    """Read local asset paths declared by the active manifest so custom folders work."""
    ini = root / (_live_manifest_rel(root) or 'mod.ini')
    info = _lstat_or_none(ini)
    if info is None or _is_link_info(info) or not stat.S_ISREG(info.st_mode):
        return set()
    try:
        _, sections, _ = _read_ini(ini)
    except OSError:
        return set()
    paths: set[str] = set()
    for section in sections:
        keys: tuple[str, ...]
        if section.name.startswith('Texture'):
            keys = ('dds', 'path')
        elif section.name.startswith(('Mesh', 'Material')):
            keys = ('path',)
        else:
            continue
        for key in keys:
            prefix = f'{key}='
            for line in section.lines:
                stripped = line.strip()
                if not stripped.startswith(prefix):
                    continue
                value = stripped[len(prefix):].strip().replace('\\', '/')
                try:
                    rel = _safe_rel(value)
                except UnsafePackageError:
                    continue
                suffix = rel.suffix.lower()
                if (
                    suffix in _TEXTURE_SUFFIXES | _MESH_SUFFIXES | _MATERIAL_SUFFIXES
                    or (len(rel.parts) > 1 and rel.parts[0].casefold() in
                        _TEXTURE_DIRS | _MESH_DIRS | _MATERIAL_DIRS)
                ):
                    paths.add(rel.as_posix().casefold())
    return paths


def _is_managed_rel(rel: str, declared: set[str]) -> bool:
    if rel in _MANIFEST_RELS or rel == TEX_OPT_META_FILE:
        return True
    path = PurePosixPath(rel)
    if _is_audit_rel(path):
        return True
    if rel.casefold() in declared:
        return True
    suffix = path.suffix.lower()
    first = path.parts[0].casefold() if len(path.parts) > 1 else ''
    if suffix == '.dds':
        return True
    if first in _TEXTURE_DIRS and suffix in _TEXTURE_SUFFIXES:
        return True
    if first in _MESH_DIRS and suffix in _MESH_SUFFIXES:
        return True
    if first in _MATERIAL_DIRS and not path.name.startswith('.'):
        return True
    if suffix in _MATERIAL_SUFFIXES:
        return True
    return False


def _scan_skip(rel: PurePosixPath) -> bool:
    parts = rel.parts
    if not parts:
        return False
    first = parts[0]
    if first.casefold() in _SCAN_EXCLUDED_PARTS_FOLDED:
        return True
    if first.casefold() == _AUDIT_DIR_FOLDED:
        return any(
            part.startswith('.')
            or part.casefold() in _STAGE_EXCLUDED_FILES_FOLDED
            or part.casefold() in _STAGE_EXCLUDED_PARTS_FOLDED
            for part in parts[1:]
        )
    if first == TEX_OPT_META_FILE:
        return len(parts) > 1
    return any(
        part.startswith('.')
        or part.casefold() in _STAGE_EXCLUDED_FILES_FOLDED
        or part.casefold() in _STAGE_EXCLUDED_PARTS_FOLDED
        for part in parts
    )


def _stage_copy_allowed(rel: PurePosixPath) -> bool:
    if rel.as_posix() == TEX_OPT_META_FILE:
        return True
    for part in rel.parts:
        folded = part.casefold()
        if folded in _STAGE_EXCLUDED_PARTS_FOLDED or folded in _STAGE_EXCLUDED_FILES_FOLDED:
            return False
        if part.startswith('.'):
            return False
    return True


def _assert_no_link_between(base: Path, rel: PurePosixPath) -> None:
    current = base
    for part in rel.parts:
        current = current / part
        info = _lstat_or_none(current)
        if info is None:
            return
        if _is_link_info(info):
            raise UnsafePackageError(f'Linked package path is not safe: {current}')


def _ensure_dir_safe(
    base: Path, rel: PurePosixPath, created_out: list[PurePosixPath] | None = None,
) -> list[PurePosixPath]:
    """Create ``rel`` under ``base`` without following any existing link."""
    created = created_out if created_out is not None else []
    current = base
    for index, part in enumerate(rel.parts, 1):
        current = current / part
        info = _lstat_or_none(current)
        if info is None:
            current.mkdir()
            created.append(PurePosixPath(*rel.parts[:index]))
            continue
        if _is_link_info(info):
            raise UnsafePackageError(f'Linked package directory is not safe: {current}')
        if not stat.S_ISDIR(info.st_mode):
            raise UnsafePackageError(f'Expected a directory: {current}')
    return created


def _ensure_real_directory(path: Path) -> os.stat_result:
    info = _lstat_or_none(path)
    if info is None:
        path.mkdir(parents=True)
        info = path.lstat()
    if _is_link_info(info) or not stat.S_ISDIR(info.st_mode):
        raise UnsafePackageError(f'Expected a real directory: {path}')
    return info


def _copy_regular_writable(src: Path, dst: Path) -> _StageToken:
    info = src.lstat()
    if _is_link_info(info) or not stat.S_ISREG(info.st_mode):
        raise UnsafePackageError(f'Expected a regular file: {src}')
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    mode = stat.S_IMODE(info.st_mode) | stat.S_IWUSR
    os.chmod(dst, mode)
    os.utime(dst, ns=(int(info.st_atime_ns), int(info.st_mtime_ns)))
    return _stage_token(dst.lstat())


def _copy_tree(src: Path, dst: Path) -> dict[str, _StageToken]:
    """Copy a complete visible package tree without following links."""
    info = dst.lstat() if dst.exists() else None
    if info is None:
        dst.mkdir()
        os.chmod(dst, stat.S_IRWXU)
    copied_tokens: dict[str, _StageToken] = {}

    def walk(source: Path, target: Path, rel_dir: PurePosixPath) -> None:
        with os.scandir(source) as entries:
            for entry in entries:
                name = entry.name
                rel = rel_dir / name if rel_dir.parts else PurePosixPath(name)
                if not _stage_copy_allowed(rel):
                    continue
                entry_info = entry.stat(follow_symlinks=False)
                if _is_link_info(entry_info):
                    raise UnsafePackageError(f'Package contains a link: {source / name}')
                if entry.is_dir(follow_symlinks=False):
                    child = target / name
                    child.mkdir()
                    mode = int(stat.S_IMODE(entry_info.st_mode))
                    os.chmod(child, mode | stat.S_IRWXU)
                    walk(source / name, child, rel)
                elif entry.is_file(follow_symlinks=False):
                    copied_tokens[rel.as_posix()] = _copy_regular_writable(source / name, target / name)
                else:
                    raise UnsafePackageError(f'Unsupported package entry: {source / name}')

    walk(src, dst, PurePosixPath())
    return copied_tokens


def _create_stage(root: Path) -> tuple[Path, Path]:
    root_device = root.stat().st_dev
    parent: Path | None = None
    for base in (root.parent, root):
        try:
            if base.stat().st_dev != root_device:
                continue
            parent = Path(tempfile.mkdtemp(prefix='.studio-tex-stage-', dir=str(base)))
            break
        except OSError:
            continue
    if parent is None:
        raise TextureTransactionError(f'Cannot create a writable stage next to {root}')
    stage = parent / root.name
    try:
        stage.mkdir()
        os.chmod(stage, stat.S_IRWXU)
    except BaseException:
        _discard_tree(parent)
        raise
    return parent, stage


def _replace_path(src: Path, dst: Path) -> None:
    try:
        os.replace(src, dst)
    except PermissionError:
        info = _lstat_or_none(dst)
        if info is not None and not _is_link_info(info) and stat.S_ISREG(info.st_mode):
            os.chmod(dst, stat.S_IWRITE | stat.S_IREAD)
        os.replace(src, dst)


def _force_unlink(path: Path) -> None:
    try:
        path.unlink()
    except PermissionError:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        path.unlink()


def _force_rmdir(path: Path) -> None:
    try:
        path.rmdir()
    except PermissionError:
        os.chmod(path, stat.S_IRWXU)
        path.rmdir()


def _discard_tree(path: Path) -> None:
    try:
        info = path.lstat()
    except OSError:
        return
    if _is_link_info(info):
        try:
            path.unlink()
        except OSError:
            pass
        return
    if not stat.S_ISDIR(info.st_mode):
        try:
            _force_unlink(path)
        except OSError:
            pass
        return
    try:
        os.chmod(path, stat.S_IRWXU)
    except OSError:
        pass

    def walk(directory: Path) -> None:
        try:
            with os.scandir(directory) as entries:
                items = list(entries)
        except OSError:
            return
        for entry in items:
            entry_path = directory / entry.name
            try:
                entry_info = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if _is_link_info(entry_info):
                try:
                    entry_path.unlink()
                except OSError:
                    pass
            elif entry.is_dir(follow_symlinks=False):
                walk(entry_path)
                try:
                    _force_rmdir(entry_path)
                except OSError:
                    pass
            else:
                try:
                    _force_unlink(entry_path)
                except OSError:
                    pass

    walk(path)
    try:
        _force_rmdir(path)
    except OSError:
        pass


class _PackageLock:
    """Advisory host-wide lock keyed by the resolved package path."""

    def __init__(self, root: Path) -> None:
        self._root = root
        self._file: Any = None

    def __enter__(self) -> _PackageLock:
        import hashlib

        lock_dir = Path(tempfile.gettempdir()) / _LOCK_DIR_NAME
        lock_dir.mkdir(parents=True, exist_ok=True)
        key = hashlib.sha256(os.path.normcase(str(self._root)).encode('utf-8')).hexdigest()[:32]
        path = lock_dir / f'{key}.lock'
        handle = path.open('a+b')
        try:
            if os.name == 'nt':
                import msvcrt

                handle.seek(0)
                if path.stat().st_size == 0:
                    handle.write(b'\0')
                    handle.flush()
                    handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (OSError, BlockingIOError) as exc:
            handle.close()
            raise TextureTransactionBusy(
                f'Another texture transaction is active for {self._root}'
            ) from exc
        self._file = handle
        return self

    def __exit__(self, *_exc: object) -> bool:
        handle = self._file
        self._file = None
        if handle is None:
            return False
        try:
            if os.name == 'nt':
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()
        return False


def _scan_managed_files(
    root: Path, *, require_single_link: bool, include_inactive_manifest: bool = False,
) -> dict[str, Path]:
    """Return managed files without following links; reject unsafe targets."""
    declared = _declared_paths(root)
    active_manifest = _live_manifest_rel(root)
    found: dict[str, Path] = {}

    def walk(directory: Path, rel_dir: PurePosixPath) -> None:
        with os.scandir(directory) as entries:
            for entry in entries:
                name = entry.name
                rel = rel_dir / name if rel_dir.parts else PurePosixPath(name)
                if _scan_skip(rel):
                    continue
                # Windows DirEntry.stat reports zero links even for regular files.
                info = os.lstat(entry.path)
                managed = _is_managed_rel(rel.as_posix(), declared)
                if (
                    rel.as_posix() in _MANIFEST_RELS
                    and not include_inactive_manifest
                    and rel.as_posix() != active_manifest
                ):
                    managed = False
                if _is_link_info(info):
                    raise UnsafePackageError(f'Unsafe linked package path: {directory / name}')
                if stat.S_ISDIR(info.st_mode):
                    walk(directory / name, rel)
                    continue
                if not stat.S_ISREG(info.st_mode):
                    if managed:
                        raise UnsafePackageError(f'Unsupported package entry: {directory / name}')
                    continue
                if not managed:
                    continue
                if require_single_link and int(info.st_nlink) != 1:
                    raise UnsafePackageError(
                        f'Hard-linked optimization file is not safe: {directory / name}'
                    )
                found[rel.as_posix()] = directory / name

    walk(root, PurePosixPath())
    return found


def _managed_snapshot_with_paths(
    root: Path,
) -> tuple[dict[str, _FileToken], dict[str, Path]]:
    # Include both manifest aliases so a concurrent edit cannot be mistaken for
    # a rebind source; the commit planner still acts only on the live alias.
    files = _scan_managed_files(
        root, require_single_link=True, include_inactive_manifest=True,
    )
    snapshot: dict[str, _FileToken] = {}
    for rel, path in files.items():
        info = path.lstat()
        if _is_link_info(info) or not stat.S_ISREG(info.st_mode):
            raise UnsafePackageError(f'Unsafe optimization file: {path}')
        snapshot[rel] = _file_token(info)
    return snapshot, files


def _managed_snapshot(root: Path) -> dict[str, _FileToken]:
    snapshot, _files = _managed_snapshot_with_paths(root)
    return snapshot


def _manifest_path(root: Path) -> Path:
    return root / TEX_BACKUP_DIR / TRANSACTION_MANIFEST_NAME


def _manifest_to_dict(manifest: _Manifest) -> dict[str, Any]:
    return {
        'version': _VERSION,
        'createdAt': manifest.created_at,
        'updatedAt': manifest.updated_at,
        'originals': manifest.originals,
        'created': sorted(manifest.created),
        'generated': sorted(manifest.generated),
    }


def _manifest_from_dict(data: dict[str, Any]) -> _Manifest:
    if data.get('version') != _VERSION:
        raise TextureBackupError('Unsupported texture transaction manifest version')

    raw_originals = data.get('originals')
    if not isinstance(raw_originals, dict):
        raise TextureBackupError('Texture transaction manifest has no originals map')
    originals: dict[str, dict[str, Any]] = {}
    for rel, record in raw_originals.items():
        clean = _rel_text(rel)
        if not isinstance(record, dict):
            raise TextureBackupError(f'Invalid backup record for {clean}')
        originals[clean] = {
            'size': int(record.get('size') or 0),
            'mode': int(record.get('mode') or 0),
            'mtimeNs': int(record.get('mtimeNs') or 0),
        }

    def rel_set(key: str) -> set[str]:
        value = data.get(key) or []
        if not isinstance(value, list):
            raise TextureBackupError(f'Invalid {key} list in texture transaction manifest')
        return {_rel_text(item) for item in value}

    created = rel_set('created')
    generated = rel_set('generated')
    created.difference_update(originals)
    return _Manifest(
        originals=originals,
        created=created,
        generated=generated,
        created_at=str(data.get('createdAt') or ''),
        updated_at=str(data.get('updatedAt') or ''),
    )


def _load_manifest(root: Path) -> _Manifest | None:
    path = _manifest_path(root)
    info = _lstat_or_none(path)
    if info is None:
        return None
    _assert_no_link_between(root, PurePosixPath(TEX_BACKUP_DIR, TRANSACTION_MANIFEST_NAME))
    if _is_link_info(info) or not stat.S_ISREG(info.st_mode):
        raise TextureBackupError(f'Invalid texture transaction manifest: {path}')
    try:
        raw = path.read_bytes()
        data = json.loads(raw.decode('utf-8'))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise TextureBackupError(f'Cannot read texture transaction manifest: {path}') from exc
    if not isinstance(data, dict):
        raise TextureBackupError(f'Invalid texture transaction manifest: {path}')
    manifest = _manifest_from_dict(data)
    manifest.raw = raw
    return manifest


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f'.{path.name}.', suffix='.tmp', dir=str(path.parent))
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        _replace_path(temp, path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def _write_manifest(root: Path, manifest: _Manifest) -> None:
    backup_dir = root / TEX_BACKUP_DIR
    _ensure_dir_safe(root, PurePosixPath(TEX_BACKUP_DIR))
    _ensure_real_directory(backup_dir)
    manifest.updated_at = _now()
    data = json.dumps(
        _manifest_to_dict(manifest), ensure_ascii=False, indent=2, sort_keys=True,
    ).encode('utf-8') + b'\n'
    _atomic_write_bytes(_manifest_path(root), data)


def _iter_backup_regular_files(backup_dir: Path, *, skip_manifest: bool = True) -> dict[str, Path]:
    _ensure_real_directory(backup_dir)
    found: dict[str, Path] = {}

    def walk(directory: Path, rel_dir: PurePosixPath) -> None:
        with os.scandir(directory) as entries:
            for entry in entries:
                rel = rel_dir / entry.name if rel_dir.parts else PurePosixPath(entry.name)
                if skip_manifest and rel.as_posix() == TRANSACTION_MANIFEST_NAME:
                    continue
                info = entry.stat(follow_symlinks=False)
                if _is_link_info(info):
                    raise TextureBackupError(f'Backup contains a link: {directory / entry.name}')
                if entry.is_dir(follow_symlinks=False):
                    walk(directory / entry.name, rel)
                elif entry.is_file(follow_symlinks=False):
                    found[_safe_rel(rel).as_posix()] = directory / entry.name
                else:
                    raise TextureBackupError(
                        f'Backup contains an unsupported entry: {directory / entry.name}'
                    )

    walk(backup_dir, PurePosixPath())
    return found


def _record_for(path: Path) -> dict[str, Any]:
    info = path.lstat()
    return {
        'size': int(info.st_size),
        'mode': int(stat.S_IMODE(info.st_mode)),
        'mtimeNs': int(info.st_mtime_ns),
    }


def _copy_to_path(src: Path, dst: Path, *, writable: bool = False) -> None:
    """Atomically copy ``src`` over ``dst`` after checking the destination."""
    if dst.exists():
        old_info = dst.lstat()
        if _is_link_info(old_info) or not stat.S_ISREG(old_info.st_mode):
            raise UnsafePackageError(f'Unsafe destination file: {dst}')
    src_info = src.lstat()
    if _is_link_info(src_info) or not stat.S_ISREG(src_info.st_mode):
        raise UnsafePackageError(f'Unsafe source file: {src}')
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix='.studio-tex-copy-', dir=str(dst.parent))
    os.close(fd)
    temp = Path(temp_name)
    try:
        shutil.copy2(src, temp)
        mode = stat.S_IMODE(src_info.st_mode)
        if writable:
            mode |= stat.S_IWUSR
        os.chmod(temp, mode)
        os.utime(temp, ns=(int(src_info.st_atime_ns), int(src_info.st_mtime_ns)))
        _replace_path(temp, dst)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def _copy_backup_to_stage(
    backup_dir: Path,
    stage: Path,
    rel: str,
    *,
    target_rel: str | None = None,
    expected_size: int = 0,
) -> None:
    clean = _safe_rel(rel)
    target = _safe_rel(target_rel or rel)
    _assert_no_link_between(backup_dir, clean.parent)
    src = backup_dir / clean
    info = _lstat_or_none(src)
    if info is None:
        raise TextureBackupError(f'Backup file missing: {src}')
    if _is_link_info(info) or not stat.S_ISREG(info.st_mode):
        raise TextureBackupError(f'Invalid backup file: {src}')
    if expected_size and int(info.st_size) != expected_size:
        raise TextureBackupError(f'Backup file size changed: {src}')
    _assert_no_link_between(stage, target.parent)
    _copy_to_path(src, stage / target, writable=True)


def _remove_stage_path(stage: Path, rel: str) -> None:
    clean = _safe_rel(rel)
    _assert_no_link_between(stage, clean.parent)
    path = stage / clean
    info = _lstat_or_none(path)
    if info is None:
        return
    if _is_link_info(info) or not stat.S_ISREG(info.st_mode):
        raise UnsafePackageError(f'Unsafe staged path: {path}')
    _force_unlink(path)


def _apply_restore_original(root: Path, stage: Path) -> None:
    manifest = _load_manifest(root)
    backup_dir = root / TEX_BACKUP_DIR
    if manifest is None:
        info = _lstat_or_none(backup_dir)
        if info is None:
            return
        if _is_link_info(info) or not stat.S_ISDIR(info.st_mode):
            raise TextureBackupError(f'Invalid texture backup directory: {backup_dir}')
        files = _iter_backup_regular_files(backup_dir)
        manifest_choice = _preferred_manifest_rel(
            root, {rel for rel in files if rel in _MANIFEST_RELS}
        )
        for rel in sorted(files):
            if _is_audit_rel(rel) or rel == 'state.ini':
                continue
            if rel in _MANIFEST_RELS:
                if rel != manifest_choice:
                    continue
                _copy_backup_to_stage(
                    backup_dir, stage, rel, target_rel=_manifest_target_rel(root, rel),
                )
                continue
            _copy_backup_to_stage(backup_dir, stage, rel)
        return

    manifest_choice = _preferred_manifest_rel(
        root, {rel for rel in manifest.originals if rel in _MANIFEST_RELS}
    )
    for rel in sorted(manifest.originals):
        if rel == 'state.ini' or _is_audit_rel(rel):
            continue
        if rel in _MANIFEST_RELS and rel != manifest_choice:
            continue
        clean = _safe_rel(rel)
        _assert_no_link_between(backup_dir, clean.parent)
        src = backup_dir / clean
        src_info = _lstat_or_none(src)
        if src_info is None or not stat.S_ISREG(src_info.st_mode) or _is_link_info(src_info):
            if _is_metadata_rel(rel):
                continue
            raise TextureBackupError(f'Backup file missing for original: {src}')
        record = manifest.originals[rel]
        _copy_backup_to_stage(
            backup_dir,
            stage,
            rel,
            target_rel=_manifest_target_rel(root, rel),
            expected_size=int(record.get('size') or 0),
        )
    for rel in sorted(manifest.created):
        if rel == 'state.ini' or _is_audit_rel(rel):
            continue
        if rel in _MANIFEST_RELS:
            if rel != _manifest_target_rel(root, rel):
                _remove_stage_path(stage, rel)
            continue
        _remove_stage_path(stage, rel)
    for rel in sorted(manifest.generated - manifest.created - set(manifest.originals)):
        if rel == 'state.ini' or _is_audit_rel(rel):
            continue
        if rel in _MANIFEST_RELS:
            if rel != _manifest_target_rel(root, rel):
                _remove_stage_path(stage, rel)
            continue
        _remove_stage_path(stage, rel)


def _same_stage_and_live(stage_path: Path, live_path: Path) -> bool:
    try:
        stage_info = stage_path.lstat()
        live_info = live_path.lstat()
    except OSError:
        return False
    if _is_link_info(stage_info) or _is_link_info(live_info):
        return False
    if not stat.S_ISREG(stage_info.st_mode) or not stat.S_ISREG(live_info.st_mode):
        return False
    if int(stage_info.st_size) != int(live_info.st_size):
        return False
    # A re-encoded DDS can keep its byte length and a copied source timestamp.
    return _same_contents(stage_path, live_path)


def _same_contents(stage_path: Path, live_path: Path) -> bool:
    try:
        stage_info = stage_path.lstat()
        live_info = live_path.lstat()
    except OSError:
        return False
    if _is_link_info(stage_info) or _is_link_info(live_info):
        return False
    if not stat.S_ISREG(stage_info.st_mode) or not stat.S_ISREG(live_info.st_mode):
        return False
    if int(stage_info.st_size) != int(live_info.st_size):
        return False
    with stage_path.open('rb') as left, live_path.open('rb') as right:
        while True:
            a = left.read(65536)
            b = right.read(65536)
            if a != b:
                return False
            if not a:
                return True


def _choose_manifest_source(root: Path, stage: Path, live_rel: str | None) -> str | None:
    """Pick the stage manifest to rebind onto the live enabled/disabled alias."""
    if live_rel is None:
        return None
    alternate = _other_manifest_rel(live_rel)
    stage_dir = stage
    stage_has_active = _regular_file(stage_dir / live_rel)
    stage_has_alternate = bool(alternate) and _regular_file(stage_dir / alternate)
    active_changed = stage_has_active and not _same_stage_and_live(
        stage_dir / live_rel, root / live_rel
    )
    alternate_changed = False
    if stage_has_alternate and alternate is not None:
        live_alternate = root / alternate
        alternate_changed = (
            not _regular_file(live_alternate)
            or not _same_stage_and_live(stage_dir / alternate, live_alternate)
        )
    if active_changed:
        return live_rel
    if alternate_changed:
        return alternate
    if stage_has_active:
        return live_rel
    if stage_has_alternate:
        return alternate
    return None


def _regular_file(path: Path) -> bool:
    info = _lstat_or_none(path)
    return bool(info is not None and not _is_link_info(info) and stat.S_ISREG(info.st_mode))


def _stage_file_untouched(
    rel: str,
    stage_path: Path,
    staged_tokens: dict[str, _StageToken] | None,
) -> bool:
    if not staged_tokens:
        return False
    expected = staged_tokens.get(rel)
    if expected is None:
        return False
    try:
        info = stage_path.lstat()
    except OSError:
        return False
    if _is_link_info(info) or not stat.S_ISREG(info.st_mode):
        return False
    return _stage_token(info) == expected


def _plan_operations(
    root: Path,
    stage: Path,
    prior: _Manifest | None,
    *,
    live_files_all: dict[str, Path] | None = None,
    staged_tokens: dict[str, _StageToken] | None = None,
) -> list[_Operation]:
    stage_files = _scan_managed_files(
        stage, require_single_link=True, include_inactive_manifest=True
    )
    live_manifest = _live_manifest_rel(root)
    if live_files_all is not None:
        live_files = {
            rel: path for rel, path in live_files_all.items()
            if rel not in _MANIFEST_RELS or rel == live_manifest
        }
    else:
        live_files = _scan_managed_files(root, require_single_link=True)
    declared = _declared_paths(stage) | _declared_paths(root)
    ops: dict[str, _Operation] = {}
    manifest_source = _choose_manifest_source(root, stage, live_manifest)
    if live_manifest is not None and manifest_source is not None:
        stage_manifest = stage / manifest_source
        live_manifest_path = root / live_manifest
        if not _same_contents(stage_manifest, live_manifest_path):
            ops[live_manifest] = _Operation(
                live_manifest, 'install', source_rel=manifest_source,
            )

    for rel in sorted(set(stage_files) | set(live_files)):
        if rel == 'state.ini' or rel in _MANIFEST_RELS:
            continue
        if not _is_managed_rel(rel, declared):
            continue
        stage_path = stage_files.get(rel)
        live_path = live_files.get(rel)
        audit = _is_audit_rel(rel)
        if stage_path is not None:
            if live_path is None:
                ops[rel] = _Operation(rel, 'install')
            elif not _stage_file_untouched(rel, stage_path, staged_tokens) and not _same_stage_and_live(stage_path, live_path):
                ops[rel] = _Operation(rel, 'install')
        elif live_path is not None:
            if not audit or (prior is not None and rel in prior.generated):
                ops[rel] = _Operation(rel, 'delete')

    if not ops:
        return []

    if prior is not None:
        for rel in sorted(prior.generated):
            if rel in ops or rel in stage_files:
                continue
            if rel == 'state.ini' or rel in _MANIFEST_RELS or rel not in live_files:
                continue
            try:
                clean = _safe_rel(rel)
            except UnsafePackageError:
                continue
            if not _is_managed_rel(clean.as_posix(), declared):
                continue
            ops[clean.as_posix()] = _Operation(clean.as_posix(), 'delete')

    return [ops[rel] for rel in sorted(ops)]


def _journal_dir(root: Path) -> Path:
    return root / JOURNAL_DIR


def _journal_file(root: Path) -> Path:
    return _journal_dir(root) / 'journal.json'


def _write_journal(root: Path, payload: dict[str, Any]) -> None:
    jdir = _journal_dir(root)
    _ensure_dir_safe(root, PurePosixPath(JOURNAL_DIR))
    _ensure_real_directory(jdir)
    data = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True).encode('utf-8') + b'\n'
    _atomic_write_bytes(_journal_file(root), data)


def _read_journal(root: Path) -> dict[str, Any] | None:
    path = _journal_file(root)
    info = _lstat_or_none(path)
    if info is None:
        return None
    if _is_link_info(info) or not stat.S_ISREG(info.st_mode):
        raise TextureTransactionRecoveryError(f'Invalid transaction journal: {path}')
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise TextureTransactionRecoveryError(f'Cannot read transaction journal: {path}') from exc
    if not isinstance(data, dict):
        raise TextureTransactionRecoveryError(f'Invalid transaction journal: {path}')
    return data


def _journal_entries(data: dict[str, Any]) -> list[_JournalEntry]:
    raw_entries = data.get('entries')
    if not isinstance(raw_entries, list):
        raise TextureTransactionRecoveryError('Transaction journal has no entries')
    entries: list[_JournalEntry] = []
    for item in raw_entries:
        if not isinstance(item, dict):
            raise TextureTransactionRecoveryError('Invalid transaction journal entry')
        action = str(item.get('action') or '')
        if action not in ('install', 'delete'):
            raise TextureTransactionRecoveryError('Invalid transaction journal action')
        source = item.get('source')
        entries.append(_JournalEntry(
            rel=_rel_text(str(item.get('rel') or '')),
            action=action,
            prev=_rel_text(str(item.get('prev') or '')),
            prev_present=bool(item.get('prevPresent')),
            source_rel=_rel_text(str(source)) if source else None,
        ))
    return entries


def _normalise_created_dirs(data: dict[str, Any]) -> list[PurePosixPath]:
    raw = data.get('createdDirs') or []
    if not isinstance(raw, list):
        raise TextureTransactionRecoveryError('Invalid transaction journal createdDirs')
    return [_safe_rel(item) for item in raw]


def _remove_created_dirs(root: Path, dirs: list[PurePosixPath]) -> None:
    for rel in sorted(dirs, key=lambda item: len(item.parts), reverse=True):
        try:
            _assert_no_link_between(root, rel)
            _force_rmdir(root / rel)
        except (OSError, UnsafePackageError):
            pass


def _restore_manifest_after_rollback(
    root: Path, *, manifest_existed: bool, manifest_before: bytes | None,
) -> None:
    _assert_no_link_between(
        root, PurePosixPath(TEX_BACKUP_DIR, TRANSACTION_MANIFEST_NAME)
    )
    path = _manifest_path(root)
    if manifest_existed:
        if manifest_before is None:
            raise TextureTransactionRecoveryError('Journal lost the prior manifest bytes')
        _atomic_write_bytes(path, manifest_before)
        return
    info = _lstat_or_none(path)
    if info is None:
        return
    if _is_link_info(info) or not stat.S_ISREG(info.st_mode):
        raise TextureTransactionRecoveryError(f'Unsafe manifest path: {path}')
    _force_unlink(path)


def _prune_empty_dirs(base: Path, rel_dirs: set[PurePosixPath]) -> None:
    for rel in sorted(rel_dirs, key=lambda item: len(item.parts), reverse=True):
        try:
            _assert_no_link_between(base, rel)
            _force_rmdir(base / rel)
        except (OSError, UnsafePackageError):
            pass


def _remove_new_backups(root: Path, rels: list[str], *, backup_dir_existed: bool) -> None:
    _assert_no_link_between(root, PurePosixPath(TEX_BACKUP_DIR))
    backup_dir = root / TEX_BACKUP_DIR
    parents: set[PurePosixPath] = set()
    for rel in rels:
        clean = _safe_rel(rel)
        _assert_no_link_between(backup_dir, clean.parent)
        path = backup_dir / clean
        info = _lstat_or_none(path)
        if info is None:
            continue
        if _is_link_info(info) or not stat.S_ISREG(info.st_mode):
            raise TextureTransactionRecoveryError(f'Unsafe backup path: {path}')
        _force_unlink(path)
        parents.update(clean.parents)
    _prune_empty_dirs(backup_dir, {rel for rel in parents if rel.parts and rel.as_posix() != '.'})
    if backup_dir_existed:
        return
    info = _lstat_or_none(backup_dir)
    if info is None:
        return
    if _is_link_info(info) or not stat.S_ISDIR(info.st_mode):
        raise TextureTransactionRecoveryError(f'Unsafe backup directory: {backup_dir}')
    try:
        _force_rmdir(backup_dir)
    except OSError:
        pass


def _rollback_operation(root: Path, jdir: Path, entry: _JournalEntry) -> None:
    clean = _safe_rel(entry.rel)
    _assert_no_link_between(root, clean.parent)
    target = root / clean
    prev = jdir / _safe_rel(entry.prev)
    target_info = _lstat_or_none(target)
    prev_info = _lstat_or_none(prev)
    if entry.prev_present:
        if prev_info is None:
            # This operation was already rolled back (or never applied).
            return
        if _is_link_info(prev_info) or not stat.S_ISREG(prev_info.st_mode):
            raise TextureTransactionRecoveryError(f'Unsafe journal rollback file: {prev}')
        if target_info is not None:
            if _is_link_info(target_info) or not stat.S_ISREG(target_info.st_mode):
                raise TextureTransactionRecoveryError(f'Unsafe rollback target: {target}')
            _force_unlink(target)
        _ensure_dir_safe(root, clean.parent)
        os.replace(prev, target)
        return
    if target_info is None:
        return
    if _is_link_info(target_info) or not stat.S_ISREG(target_info.st_mode):
        raise TextureTransactionRecoveryError(f'Unsafe rollback target: {target}')
    _force_unlink(target)


def _rollback_operations(root: Path, jdir: Path, entries: list[_JournalEntry]) -> None:
    for entry in reversed(entries):
        _rollback_operation(root, jdir, entry)


def _apply_operation(
    root: Path, stage: Path, jdir: Path, entry: _JournalEntry, live_token: _FileToken | None,
) -> None:
    clean = _safe_rel(entry.rel)
    _assert_no_link_between(root, clean.parent)
    target = root / clean
    prev = jdir / _safe_rel(entry.prev)
    _ensure_dir_safe(jdir, _safe_rel(entry.prev).parent)
    target_info = _lstat_or_none(target)

    if entry.action == 'install':
        stage_rel = _safe_rel(entry.source_rel or entry.rel)
        _assert_no_link_between(stage, stage_rel.parent)
        stage_path = stage / stage_rel
        stage_info = _lstat_or_none(stage_path)
        if stage_info is None or _is_link_info(stage_info) or not stat.S_ISREG(stage_info.st_mode):
            raise UnsafePackageError(f'Staged file disappeared or is unsafe: {stage_path}')
        if bool(target_info is not None) != entry.prev_present:
            raise ConcurrentModificationError(f'Live file changed during commit: {target}')
        if target_info is not None:
            if _is_link_info(target_info) or not stat.S_ISREG(target_info.st_mode):
                raise UnsafePackageError(f'Unsafe live target: {target}')
            if int(target_info.st_nlink) != 1:
                raise UnsafePackageError(f'Hard-linked live target: {target}')
            if live_token is None or _file_token(target_info) != live_token:
                raise ConcurrentModificationError(f'Live file changed during commit: {target}')
        mode = live_token.mode if live_token is not None else stat.S_IMODE(stage_info.st_mode)
        os.chmod(stage_path, mode)
        if target_info is not None:
            os.replace(target, prev)
        elif _lstat_or_none(target) is not None:
            raise ConcurrentModificationError(f'Live file appeared during commit: {target}')
        os.replace(stage_path, target)
        return

    if target_info is None:
        raise ConcurrentModificationError(f'Live file disappeared during commit: {target}')
    if _is_link_info(target_info) or not stat.S_ISREG(target_info.st_mode):
        raise UnsafePackageError(f'Unsafe live target: {target}')
    if int(target_info.st_nlink) != 1:
        raise UnsafePackageError(f'Hard-linked live target: {target}')
    if live_token is None or _file_token(target_info) != live_token:
        raise ConcurrentModificationError(f'Live file changed during commit: {target}')
    os.replace(target, prev)


def _apply_operations(
    root: Path,
    stage: Path,
    jdir: Path,
    entries: list[_JournalEntry],
    live_tokens: dict[str, _FileToken],
) -> None:
    for entry in entries:
        _apply_operation(root, stage, jdir, entry, live_tokens.get(entry.rel))


def _cleanup_after_recovery(root: Path, data: dict[str, Any]) -> None:
    if data.get('manifestTouched'):
        _restore_manifest_after_rollback(
            root,
            manifest_existed=bool(data.get('manifestExisted')),
            manifest_before=(
                (_journal_dir(root) / 'manifest.before').read_bytes()
                if data.get('manifestExisted') else None
            ),
        )
    _remove_new_backups(
        root,
        [str(item) for item in data.get('newBackupRels') or []],
        backup_dir_existed=bool(data.get('backupDirExisted')),
    )
    _remove_created_dirs(root, _normalise_created_dirs(data))


def _recover_journal_locked(root: Path) -> bool:
    jdir = _journal_dir(root)
    info = _lstat_or_none(jdir)
    if info is None:
        return False
    if _is_link_info(info) or not stat.S_ISDIR(info.st_mode):
        raise TextureTransactionRecoveryError(f'Unsafe transaction journal: {jdir}')
    data = _read_journal(root)
    if data is None:
        prev_dir = jdir / 'prev'
        if prev_dir.is_dir() and any(prev_dir.iterdir()):
            raise TextureTransactionRecoveryError(
                f'Transaction journal is incomplete but holds rollback files: {jdir}'
            )
        _discard_tree(jdir)
        return True
    status = str(data.get('status') or '')
    if status in ('committed', 'rolled_back'):
        _discard_tree(jdir)
        return True
    if status != 'installing':
        raise TextureTransactionRecoveryError(f'Unknown transaction journal state: {status!r}')
    entries = _journal_entries(data)
    try:
        _rollback_operations(root, jdir, entries)
        _cleanup_after_recovery(root, data)
        data['status'] = 'rolled_back'
        _write_journal(root, data)
    except BaseException as exc:
        raise TextureTransactionRecoveryError(
            f'Could not recover the pending texture transaction. Journal kept at {jdir}'
        ) from exc
    _discard_tree(jdir)
    return True


def _migrate_manifest_alias(
    manifest: _Manifest, rel: str, backup_dir: Path, prep: _BackupPrep,
) -> None:
    """Move a backed-up original when a package is toggled enabled/disabled."""
    if rel not in _MANIFEST_RELS:
        return
    alternate = _other_manifest_rel(rel)
    if alternate is None:
        return
    if rel not in manifest.originals and alternate in manifest.originals:
        old = backup_dir / alternate
        new = backup_dir / rel
        old_info = _lstat_or_none(old)
        if old_info is None or _is_link_info(old_info) or not stat.S_ISREG(old_info.st_mode):
            raise TextureBackupError(f'Backup file missing for original: {old}')
        expected = int(manifest.originals[alternate].get('size') or 0)
        if expected and int(old_info.st_size) != expected:
            raise TextureBackupError(f'Backup file size changed: {old}')
        _ensure_dir_safe(backup_dir, PurePosixPath(rel).parent)
        _copy_to_path(old, new)
        prep.new_backup_rels.add(rel)
        manifest.originals[rel] = _record_for(new)
        manifest.originals.pop(alternate, None)
        prep.manifest_touched = True
    if alternate in manifest.created and rel not in manifest.originals:
        manifest.created.discard(alternate)
        manifest.created.add(rel)
        prep.manifest_touched = True
    if alternate in manifest.generated:
        manifest.generated.discard(alternate)
        manifest.generated.add(rel)
        prep.manifest_touched = True


def _prepare_backup(
    root: Path,
    ops: list[_Operation],
    prior: _Manifest | None,
    *,
    enabled: bool,
    prep: _BackupPrep | None = None,
) -> _BackupPrep:
    if prep is None:
        prep = _BackupPrep()
    if not enabled:
        return prep
    prep.backup_enabled = True
    backup_dir = root / TEX_BACKUP_DIR
    info = _lstat_or_none(backup_dir)
    prep.backup_dir_existed = info is not None
    if info is not None:
        if _is_link_info(info) or not stat.S_ISDIR(info.st_mode):
            raise TextureBackupError(f'Invalid texture backup directory: {backup_dir}')
    else:
        _ensure_dir_safe(root, PurePosixPath(TEX_BACKUP_DIR))

    manifest = prior
    if manifest is None:
        manifest = _Manifest(created_at=_now())
        if prep.backup_dir_existed:
            for rel, path in _iter_backup_regular_files(backup_dir).items():
                manifest.originals[rel] = _record_for(path)
            prep.manifest_touched = bool(manifest.originals)
    else:
        prep.manifest_existed = True
        prep.manifest_before = manifest.raw
        manifest = _Manifest(
            originals=dict(manifest.originals),
            created=set(manifest.created),
            generated=set(manifest.generated),
            created_at=manifest.created_at or _now(),
            updated_at=manifest.updated_at,
            raw=manifest.raw,
        )

    for op in ops:
        rel = op.rel
        _migrate_manifest_alias(manifest, rel, backup_dir, prep)
        if rel in manifest.originals:
            clean = _safe_rel(rel)
            _assert_no_link_between(backup_dir, clean.parent)
            backup_file = backup_dir / clean
            backup_info = _lstat_or_none(backup_file)
            if (
                backup_info is None
                or _is_link_info(backup_info)
                or not stat.S_ISREG(backup_info.st_mode)
            ) and not (_is_metadata_rel(rel) or _is_audit_rel(rel)):
                raise TextureBackupError(f'Backup file missing for original: {backup_file}')
            expected = int(manifest.originals[rel].get('size') or 0)
            if (
                expected and backup_info is not None
                and int(backup_info.st_size) != expected
                and not (_is_metadata_rel(rel) or _is_audit_rel(rel))
            ):
                raise TextureBackupError(f'Backup file size changed: {backup_file}')
        if rel in manifest.originals or rel in manifest.created:
            if op.action == 'install':
                manifest.generated.add(rel)
            else:
                manifest.generated.discard(rel)
            continue
        live = root / _safe_rel(rel)
        live_info = _lstat_or_none(live)
        if live_info is not None:
            if _is_link_info(live_info) or not stat.S_ISREG(live_info.st_mode):
                raise UnsafePackageError(f'Unsafe live file for backup: {live}')
            if int(live_info.st_nlink) != 1:
                raise UnsafePackageError(f'Hard-linked live file for backup: {live}')
            clean = _safe_rel(rel)
            dst = backup_dir / clean
            _assert_no_link_between(backup_dir, clean.parent)
            dst_info = _lstat_or_none(dst)
            if dst_info is not None:
                if _is_link_info(dst_info) or not stat.S_ISREG(dst_info.st_mode):
                    raise TextureBackupError(f'Invalid backup destination: {dst}')
                manifest.originals[rel] = _record_for(dst)
            else:
                _ensure_dir_safe(backup_dir, clean.parent)
                _copy_to_path(live, dst)
                prep.new_backup_rels.add(rel)
                manifest.originals[rel] = _record_for(dst)
        else:
            manifest.created.add(rel)
            manifest.generated.add(rel)
    manifest.updated_at = _now()
    _write_manifest(root, manifest)
    prep.manifest_touched = True
    return prep


def _remove_empty_backup_dir(root: Path, prep: _BackupPrep) -> None:
    if not prep.backup_enabled or prep.backup_dir_existed:
        return
    _assert_no_link_between(root, PurePosixPath(TEX_BACKUP_DIR))
    backup_dir = root / TEX_BACKUP_DIR
    info = _lstat_or_none(backup_dir)
    if info is None:
        return
    if _is_link_info(info) or not stat.S_ISDIR(info.st_mode):
        raise TextureTransactionRecoveryError(f'Unsafe backup directory: {backup_dir}')
    try:
        _force_rmdir(backup_dir)
    except OSError:
        pass


def _restore_prior_manifest(root: Path, prep: _BackupPrep) -> None:
    if prep.manifest_touched:
        _restore_manifest_after_rollback(
            root,
            manifest_existed=prep.manifest_existed,
            manifest_before=prep.manifest_before,
        )
    if prep.new_backup_rels:
        _remove_new_backups(
            root,
            sorted(prep.new_backup_rels),
            backup_dir_existed=prep.backup_dir_existed,
        )
    _remove_empty_backup_dir(root, prep)


class TextureTransaction:
    """Context manager staging one texture optimization run.

    The stage is a complete, writable copy of the visible package (excluding
    backup/hidden artifacts).  Run the optimizer against :attr:`stage`, then
    call :meth:`commit` to install the managed changes and build a revertible
    backup.  Leaving the context discards uncommitted work.
    """

    def __init__(self, root: Path | str, *, backup: bool, restore_original: bool) -> None:
        self._root_arg = Path(root)
        self.backup = bool(backup)
        self.restore_original = bool(restore_original)
        self._root: Path | None = None
        self._stage: Path | None = None
        self._stage_parent: Path | None = None
        self._lock: _PackageLock | None = None
        self._snapshot: dict[str, _FileToken] | None = None
        self._staged_tokens: dict[str, _StageToken] | None = None
        self._backup_token: _FileToken | None = None
        self._entered = False
        self._committed = False

    @property
    def stage(self) -> Path:
        if self._stage is None:
            raise RuntimeError('TextureTransaction has not been entered')
        return self._stage

    @property
    def root(self) -> Path:
        if self._root is None:
            raise RuntimeError('TextureTransaction has not been entered')
        return self._root

    def __enter__(self) -> TextureTransaction:
        if self._entered:
            raise RuntimeError('TextureTransaction is already active')
        root = _resolve_root(self._root_arg)
        lock = _PackageLock(root)
        lock.__enter__()
        stage_parent: Path | None = None
        try:
            _recover_journal_locked(root)
            baseline = _managed_snapshot(root)
            manifest_info = _lstat_or_none(_manifest_path(root))
            backup_token = _file_token(manifest_info) if manifest_info is not None else None
            if manifest_info is not None and (
                _is_link_info(manifest_info) or not stat.S_ISREG(manifest_info.st_mode)
            ):
                raise TextureBackupError(
                    f'Invalid texture transaction manifest: {_manifest_path(root)}'
                )
            stage_parent, stage = _create_stage(root)
            staged_tokens = _copy_tree(root, stage)
            current = _managed_snapshot(root)
            if current != baseline:
                raise ConcurrentModificationError(
                    f'Optimization files changed while staging {root}'
                )
            manifest_info = _lstat_or_none(_manifest_path(root))
            current_token = _file_token(manifest_info) if manifest_info is not None else None
            if current_token != backup_token:
                raise ConcurrentModificationError(
                    f'Texture backup changed while staging {root}'
                )
            if self.restore_original:
                _apply_restore_original(root, stage)
                # Restored files differ from the initial live copy; force full comparison.
                staged_tokens = {}
        except BaseException:
            if stage_parent is not None:
                _discard_tree(stage_parent)
            lock.__exit__(None, None, None)
            raise
        self._root = root
        self._stage = stage
        self._stage_parent = stage_parent
        self._lock = lock
        self._snapshot = current
        self._staged_tokens = staged_tokens
        self._backup_token = current_token
        self._entered = True
        return self

    def __exit__(self, *_exc: object) -> bool:
        try:
            if self._stage_parent is not None:
                _discard_tree(self._stage_parent)
        finally:
            self._stage_parent = None
            self._stage = None
            if self._lock is not None:
                self._lock.__exit__(None, None, None)
                self._lock = None
            self._entered = False
        return False

    def commit(self) -> dict[str, Any]:
        if not self._entered or self._root is None or self._stage is None:
            raise RuntimeError('TextureTransaction must be entered before commit')
        if self._committed:
            raise RuntimeError('TextureTransaction has already been committed')
        root = self._root
        stage = self._stage
        current, live_files = _managed_snapshot_with_paths(root)
        if self._snapshot is None or current != self._snapshot:
            raise ConcurrentModificationError(
                f'Optimization files changed during transaction: {root}'
            )
        manifest_info = _lstat_or_none(_manifest_path(root))
        current_token = _file_token(manifest_info) if manifest_info is not None else None
        if current_token != self._backup_token:
            raise ConcurrentModificationError(f'Texture backup changed during transaction: {root}')

        prior = _load_manifest(root)
        ops = _plan_operations(
            root,
            stage,
            prior,
            live_files_all=live_files,
            staged_tokens=self._staged_tokens,
        )
        if not ops:
            self._committed = True
            return {
                'changed': False,
                'installed': 0,
                'deleted': 0,
                'backedUp': 0,
                'backup': None,
            }

        created_dirs: list[PurePosixPath] = []
        prep = _BackupPrep()
        entries: list[_JournalEntry] = []
        jdir = _journal_dir(root)
        applied = False
        try:
            for op in ops:
                if op.action != 'install':
                    continue
                clean = _safe_rel(op.rel)
                _assert_no_link_between(root, clean.parent)
                _ensure_dir_safe(root, clean.parent, created_dirs)
            _prepare_backup(root, ops, prior, enabled=self.backup, prep=prep)
            for index, op in enumerate(ops):
                entries.append(_JournalEntry(
                    rel=op.rel,
                    action=op.action,
                    prev=f'prev/{index:06d}',
                    prev_present=op.rel in self._snapshot,
                    source_rel=op.source_rel,
                ))
            payload = {
                'version': _VERSION,
                'status': 'installing',
                'root': str(root),
                'stage': str(stage),
                'createdAt': _now(),
                'entries': [
                    {
                        'rel': entry.rel,
                        'action': entry.action,
                        'prev': entry.prev,
                        'prevPresent': entry.prev_present,
                        'source': entry.source_rel,
                    }
                    for entry in entries
                ],
                'createdDirs': [rel.as_posix() for rel in created_dirs],
                'manifestTouched': prep.manifest_touched,
                'manifestExisted': prep.manifest_existed,
                'newBackupRels': sorted(prep.new_backup_rels),
                'backupDirExisted': prep.backup_dir_existed,
            }
            _ensure_dir_safe(root, PurePosixPath(JOURNAL_DIR))
            if prep.manifest_touched and prep.manifest_existed and prep.manifest_before is not None:
                _atomic_write_bytes(jdir / 'manifest.before', prep.manifest_before)
            _write_journal(root, payload)
            if _managed_snapshot(root) != self._snapshot:
                raise ConcurrentModificationError(
                    f'Optimization files changed while committing: {root}'
                )
            applied = True
            _apply_operations(root, stage, jdir, entries, self._snapshot)
            payload['status'] = 'committed'
            _write_journal(root, payload)
        except BaseException as exc:
            if applied:
                try:
                    _rollback_operations(root, jdir, entries)
                    _restore_prior_manifest(root, prep)
                    _remove_created_dirs(root, created_dirs)
                    if _lstat_or_none(jdir) is not None:
                        payload['status'] = 'rolled_back'
                        _write_journal(root, payload)
                        _discard_tree(jdir)
                except BaseException as rollback_exc:
                    raise TextureTransactionRollbackError(
                        f'Texture commit failed and rollback failed. Journal kept at {jdir}'
                    ) from rollback_exc
            else:
                try:
                    _restore_prior_manifest(root, prep)
                    _remove_created_dirs(root, created_dirs)
                    _discard_tree(jdir)
                except (OSError, TextureTransactionError):
                    pass
            raise

        cleanup_warning = ''
        try:
            _discard_tree(jdir)
        except OSError as exc:  # pragma: no cover - defensive, cleanup is best effort
            cleanup_warning = str(exc)
        self._committed = True
        result = {
            'changed': True,
            'installed': sum(1 for op in ops if op.action == 'install'),
            'deleted': sum(1 for op in ops if op.action == 'delete'),
            'backedUp': len(prep.new_backup_rels),
            'backup': str(root / TEX_BACKUP_DIR) if self.backup and prep.manifest_touched else None,
        }
        if cleanup_warning:
            result['cleanupWarning'] = cleanup_warning
        return result


def _restore_original_file(root: Path, rel: str, src: Path, record: dict[str, Any]) -> None:
    clean = _safe_rel(rel)
    _assert_no_link_between(root, clean.parent)
    target = root / clean
    target_info = _lstat_or_none(target)
    if target_info is not None:
        if _is_link_info(target_info) or not stat.S_ISREG(target_info.st_mode):
            raise UnsafePackageError(f'Unsafe revert target: {target}')
        if int(target_info.st_nlink) != 1:
            raise UnsafePackageError(f'Hard-linked revert target: {target}')
    src_info = src.lstat()
    if _is_link_info(src_info) or not stat.S_ISREG(src_info.st_mode):
        raise TextureBackupError(f'Invalid backup file: {src}')
    expected_size = int(record.get('size') or 0)
    if expected_size and int(src_info.st_size) != expected_size:
        raise TextureBackupError(f'Backup file size changed: {src}')
    _ensure_dir_safe(root, clean.parent)
    fd, temp_name = tempfile.mkstemp(prefix='.studio-tex-restore-', dir=str(target.parent))
    os.close(fd)
    temp = Path(temp_name)
    try:
        shutil.copyfile(src, temp)
        mode = int(record.get('mode') or stat.S_IMODE(src_info.st_mode))
        os.chmod(temp, mode)
        mtime_ns = int(record.get('mtimeNs') or 0)
        if mtime_ns:
            os.utime(temp, ns=(time.time_ns(), mtime_ns))
        _replace_path(temp, target)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def _safe_unlink_file(root: Path, rel: str) -> bool:
    clean = _safe_rel(rel)
    _assert_no_link_between(root, clean.parent)
    target = root / clean
    info = _lstat_or_none(target)
    if info is None:
        return False
    if _is_link_info(info) or not stat.S_ISREG(info.st_mode):
        raise UnsafePackageError(f'Unsafe file to remove: {target}')
    if int(info.st_nlink) != 1:
        raise UnsafePackageError(f'Hard-linked file to remove: {target}')
    _force_unlink(target)
    return True


def _revert_manifest(root: Path, manifest: _Manifest, backup_dir: Path) -> int:
    backup_info = _lstat_or_none(backup_dir)
    if backup_info is None:
        raise TextureBackupError(f'Texture backup directory missing: {backup_dir}')
    if _is_link_info(backup_info) or not stat.S_ISDIR(backup_info.st_mode):
        raise TextureBackupError(f'Invalid texture backup directory: {backup_dir}')

    restored = 0
    manifest_choice = _preferred_manifest_rel(
        root, {rel for rel in manifest.originals if rel in _MANIFEST_RELS}
    )
    for rel in sorted(manifest.originals):
        if rel == 'state.ini':
            continue
        if rel in _MANIFEST_RELS and rel != manifest_choice:
            continue
        clean = _safe_rel(rel)
        _assert_no_link_between(backup_dir, clean.parent)
        src = backup_dir / clean
        src_info = _lstat_or_none(src)
        if src_info is None:
            if _is_metadata_rel(rel) or _is_audit_rel(rel):
                continue
            raise TextureBackupError(f'Backup file missing for original: {src}')
        if _is_link_info(src_info) or not stat.S_ISREG(src_info.st_mode):
            raise TextureBackupError(f'Invalid backup file: {src}')
        target = _manifest_target_rel(root, clean.as_posix())
        _restore_original_file(root, target, src, manifest.originals[rel])
        if _counts_for_revert(target):
            restored += 1

    for rel in sorted(manifest.created):
        if rel in manifest.originals or rel == 'state.ini':
            continue
        if rel in _MANIFEST_RELS:
            if rel != _manifest_target_rel(root, rel):
                _safe_unlink_file(root, rel)
            continue
        _safe_unlink_file(root, rel)

    _discard_tree(backup_dir)
    return restored


def _revert_legacy(root: Path, backup_dir: Path) -> int:
    restored = 0
    files = _iter_backup_regular_files(backup_dir)
    manifest_choice = _preferred_manifest_rel(
        root, {rel for rel in files if rel in _MANIFEST_RELS}
    )
    for rel in sorted(files):
        if rel == 'state.ini':
            continue
        if rel in _MANIFEST_RELS and rel != manifest_choice:
            continue
        target = _manifest_target_rel(root, rel)
        _restore_original_file(root, target, files[rel], _record_for(files[rel]))
        if _counts_for_revert(target):
            restored += 1
    meta = root / TEX_OPT_META_FILE
    info = _lstat_or_none(meta)
    if info is not None:
        if _is_link_info(info) or not stat.S_ISREG(info.st_mode):
            raise UnsafePackageError(f'Unsafe optimization metadata path: {meta}')
        _force_unlink(meta)
    _discard_tree(backup_dir)
    return restored


def revert_transaction(root: Path | str) -> int:
    """Restore originals from a new or legacy ``.studio-tex-backup``.

    Returns the number of restored mesh/material/DDS/INI files.  Metadata
    (``.studio-tex-opt.json``) and audit overlays are restored or removed as
    needed but are not counted.  The backup is removed only after every restore
    succeeds, so a failure leaves it available for a retry.
    """
    resolved = _resolve_root(root)
    with _PackageLock(resolved):
        recovered = _recover_journal_locked(resolved)
        backup_dir = resolved / TEX_BACKUP_DIR
        manifest = _load_manifest(resolved)
        if manifest is None:
            info = _lstat_or_none(backup_dir)
            if info is None:
                if recovered:
                    return 0
                raise FileNotFoundError(f'No texture backup found in {resolved}')
            if _is_link_info(info) or not stat.S_ISDIR(info.st_mode):
                raise TextureBackupError(f'Invalid texture backup directory: {backup_dir}')
            return _revert_legacy(resolved, backup_dir)
        return _revert_manifest(resolved, manifest, backup_dir)


def has_transaction_backup(root: Path | str) -> bool:
    """Whether a manifest-backed transaction backup or journal is present.

    Unsafe or linked backups report ``True`` so callers route to the safe
    :func:`revert_transaction` (which raises a precise error) instead of the
    older, link-following revert fallback.
    """
    try:
        resolved = _resolve_root(root)
    except (OSError, UnsafePackageError):
        return False
    journal = _lstat_or_none(_journal_dir(resolved))
    if journal is not None:
        return True
    backup_info = _lstat_or_none(resolved / TEX_BACKUP_DIR)
    if backup_info is not None and (
        _is_link_info(backup_info) or not stat.S_ISDIR(backup_info.st_mode)
    ):
        return True
    try:
        _assert_no_link_between(
            resolved, PurePosixPath(TEX_BACKUP_DIR, TRANSACTION_MANIFEST_NAME)
        )
    except UnsafePackageError:
        return True
    return _lstat_or_none(_manifest_path(resolved)) is not None


def _rmtree_bytes(path: Path) -> int:
    info = _lstat_or_none(path)
    if info is None:
        return 0
    if _is_link_info(info):
        raise UnsafePackageError(f'Refusing to follow a linked backup path: {path}')
    if not stat.S_ISDIR(info.st_mode):
        raise UnsafePackageError(f'Expected a backup directory: {path}')
    total = 0

    def walk(directory: Path) -> None:
        nonlocal total
        try:
            os.chmod(directory, stat.S_IRWXU)
        except OSError:
            pass
        with os.scandir(directory) as entries:
            for entry in entries:
                entry_info = entry.stat(follow_symlinks=False)
                entry_path = directory / entry.name
                if _is_link_info(entry_info):
                    entry_path.unlink()
                elif entry.is_dir(follow_symlinks=False):
                    walk(entry_path)
                    _force_rmdir(entry_path)
                elif entry.is_file(follow_symlinks=False):
                    total += int(entry_info.st_size)
                    _force_unlink(entry_path)
                else:
                    _force_unlink(entry_path)

    walk(path)
    _force_rmdir(path)
    return total


def clear_transaction_backup(root: Path | str) -> int:
    """Delete transaction and legacy texture backups, returning bytes freed.

    Both the manifest-backed/legacy ``.studio-tex-backup`` and the older
    ``.orig_textures_backup`` are removed under the same package lock.  A
    pending journal blocks the operation because deleting its backup would make
    recovery impossible; call :func:`revert_transaction` first.
    """
    resolved = _resolve_root(root)
    with _PackageLock(resolved):
        jdir = _journal_dir(resolved)
        jinfo = _lstat_or_none(jdir)
        if jinfo is not None:
            if _is_link_info(jinfo) or not stat.S_ISDIR(jinfo.st_mode):
                raise TextureTransactionError(f'Unsafe transaction journal path: {jdir}')
            try:
                journal = _read_journal(resolved)
            except TextureTransactionError as exc:
                raise TextureTransactionError(
                    f'A texture transaction journal is pending in {resolved}; '
                    'revert it before clearing'
                ) from exc
            if journal is not None and journal.get('status') not in ('committed', 'rolled_back'):
                raise TextureTransactionError(
                    f'A texture transaction journal is pending in {resolved}; '
                    'revert it before clearing'
                )
            if journal is None:
                prev_dir = jdir / 'prev'
                prev_info = _lstat_or_none(prev_dir)
                if prev_info is not None and (
                    _is_link_info(prev_info) or not stat.S_ISDIR(prev_info.st_mode)
                    or any(prev_dir.iterdir())
                ):
                    raise TextureTransactionError(
                        f'An incomplete transaction journal is pending in {resolved}; '
                        'revert it before clearing'
                    )
            _discard_tree(jdir)
            if _lstat_or_none(jdir) is not None:
                raise TextureTransactionError(
                    f'Could not remove the completed journal at {jdir}'
                )
        targets: list[Path] = []
        for name in (TEX_BACKUP_DIR, LEGACY_BACKUP_DIR):
            path = resolved / name
            info = _lstat_or_none(path)
            if info is None:
                continue
            if _is_link_info(info) or not stat.S_ISDIR(info.st_mode):
                raise UnsafePackageError(f'Refusing to clear an unsafe backup path: {path}')
            targets.append(path)
        return sum(_rmtree_bytes(path) for path in targets)
