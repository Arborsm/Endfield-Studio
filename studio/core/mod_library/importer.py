"""EFF and EFMI archive/directory import helpers with multi-backend extraction."""
from __future__ import annotations

from collections.abc import Callable
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import zipfile

from studio.core.mod_library.scanner import find_preview_in_dir
from studio.core.mod_library.scanner import set_folder_inis_live
from studio.i18n import tr

_FILE_ATTRIBUTE_REPARSE_POINT = 0x400
_DRIVE_OR_ROOT_RE = re.compile(r'^(?:[A-Za-z]:|[\\/])')
_ZIP_UNIX_SYMLINK_MODE = 0o120000
_ZIP_UNIX_FILETYPE_MASK = 0o170000


def _iter_7z_candidates(*, require_rar: bool = False) -> list[Path]:
    """Return existing 7-Zip executables in preference order.

    Standalone ``7za.exe`` lacks ``Formats/Rar.dll`` and cannot extract RAR5
    archives, so full ``7z`` binaries are always preferred first and ``7za`` is
    omitted when ``require_rar`` is True.
    """
    raw_candidates: list[str | Path | None] = [
        shutil.which('7z'),
        r'C:\Program Files\7-Zip\7z.exe',
        r'C:\Program Files (x86)\7-Zip\7z.exe',
    ]
    local_app = os.environ.get('LOCALAPPDATA')
    if local_app:
        raw_candidates.extend([
            Path(local_app) / 'Programs' / '7-Zip' / '7z.exe',
            Path(local_app) / 'Microsoft' / 'WinGet' / 'Links' / '7z.exe',
        ])
    if not require_rar:
        raw_candidates.append(shutil.which('7za'))

    seen: set[str] = set()
    found: list[Path] = []
    for cand in raw_candidates:
        if not cand:
            continue
        p = Path(cand)
        if not p.is_file():
            continue
        resolved = p.resolve()
        key = os.path.normcase(str(resolved))
        if key in seen:
            continue
        seen.add(key)
        found.append(resolved)
    return found


def find_7z() -> str | None:
    """Locate an external 7-Zip executable if installed."""
    cands = _iter_7z_candidates(require_rar=False)
    return str(cands[0]) if cands else None


def _iter_tar_candidates() -> list[Path]:
    """Locate bsdtar / system tar binaries capable of multi-format archive extraction.

    On Windows 10 (1803+) and Windows 11, ``System32\\tar.exe`` is libarchive
    ``bsdtar`` with native RAR4/RAR5, 7z, ZIP, and TAR support. Prefer it ahead
    of ``PATH`` entries so Git-for-Windows GNU ``tar.exe`` does not shadow it.
    """
    raw_candidates: list[str | Path | None] = []
    if os.name == 'nt':
        sys_root = os.environ.get('SystemRoot') or r'C:\Windows'
        raw_candidates.append(Path(sys_root) / 'System32' / 'tar.exe')
    raw_candidates.extend([
        shutil.which('bsdtar'),
        shutil.which('tar'),
    ])
    seen: set[str] = set()
    found: list[Path] = []
    for cand in raw_candidates:
        if not cand:
            continue
        p = Path(cand)
        if not p.is_file():
            continue
        resolved = p.resolve()
        key = os.path.normcase(str(resolved))
        if key in seen:
            continue
        seen.add(key)
        found.append(resolved)
    return found


def _iter_unrar_candidates() -> list[tuple[str, Path]]:
    """Locate UnRAR, WinRAR, or unar binaries as additional RAR extraction backends."""
    raw_candidates: list[tuple[str, str | Path | None]] = [
        ('unrar', shutil.which('unrar')),
        ('unrar', shutil.which('UnRAR')),
        ('unrar', r'C:\Program Files\WinRAR\UnRAR.exe'),
        ('unrar', r'C:\Program Files (x86)\WinRAR\UnRAR.exe'),
        ('winrar', shutil.which('winrar')),
        ('winrar', r'C:\Program Files\WinRAR\WinRAR.exe'),
        ('winrar', r'C:\Program Files (x86)\WinRAR\WinRAR.exe'),
        ('unar', shutil.which('unar')),
    ]
    seen: set[str] = set()
    found: list[tuple[str, Path]] = []
    for kind, cand in raw_candidates:
        if not cand:
            continue
        p = Path(cand)
        if not p.is_file():
            continue
        resolved = p.resolve()
        key = os.path.normcase(str(resolved))
        if key in seen:
            continue
        seen.add(key)
        found.append((kind, resolved))
    return found


def unique_dest(parent: Path, name: str) -> Path:
    """Return an unused destination path under ``parent`` for ``name``."""
    dst = parent / name
    if not dst.exists():
        return dst
    for n in range(2, 200):
        cand = parent / f'{name}_{n}'
        if not cand.exists():
            return cand
    raise RuntimeError(tr('library.errors.unique_dest', name=name))


def _assert_safe_member(target_dir: Path, member: str) -> None:
    """Reject path traversal, drive letters, UNC roots, and ADS colons in archive members."""
    raw = str(member or '')
    if '\x00' in raw:
        raise RuntimeError(tr('library.errors.unsafe_archive_path', member=member))
    cleaned = raw.replace('\\', '/')
    while cleaned.startswith('./'):
        cleaned = cleaned[2:]
    if _DRIVE_OR_ROOT_RE.match(cleaned) or ':' in cleaned:
        raise RuntimeError(tr('library.errors.unsafe_archive_path', member=member))
    parts = [p for p in cleaned.split('/') if p and p != '.']
    if any(p == '..' for p in parts):
        raise RuntimeError(tr('library.errors.unsafe_archive_path', member=member))
    root_resolved = target_dir.resolve()
    dest = (root_resolved / Path(*parts)).resolve() if parts else root_resolved
    if root_resolved != dest and root_resolved not in dest.parents:
        raise RuntimeError(tr('library.errors.unsafe_archive_path', member=member))


def _is_reparse_or_symlink(entry_path: Path) -> bool:
    """Return True if ``entry_path`` is a symlink, junction, or Windows reparse point."""
    try:
        if entry_path.is_symlink():
            return True
        if hasattr(entry_path, 'is_junction') and entry_path.is_junction():
            return True
        st = os.lstat(entry_path)
    except OSError:
        return True
    if stat.S_ISLNK(st.st_mode):
        return True
    file_attrs = int(getattr(st, 'st_file_attributes', 0) or 0)
    if file_attrs & _FILE_ATTRIBUTE_REPARSE_POINT:
        return True
    return False


def _validate_extracted_tree_with_bytes(staging_dir: Path) -> tuple[int, int]:
    """Audit an extracted staging directory for traversal, symlinks, and reparse points.

    Returns ``(entry_count, total_file_bytes)`` in a single directory walk.
    """
    root_resolved = staging_dir.resolve()
    if _is_reparse_or_symlink(staging_dir):
        raise RuntimeError(tr('library.errors.unsafe_archive_path', member=str(staging_dir)))

    entry_count = 0
    total_bytes = 0
    stack = [staging_dir]
    while stack:
        cur = stack.pop()
        with os.scandir(cur) as it:
            for entry in it:
                entry_path = Path(entry.path)
                rel_display = entry_path.relative_to(staging_dir).as_posix()
                if ':' in entry.name or entry.name in ('..', '.'):
                    raise RuntimeError(tr('library.errors.unsafe_archive_path', member=rel_display))
                if _is_reparse_or_symlink(entry_path):
                    raise RuntimeError(tr('library.errors.unsafe_archive_path', member=rel_display))
                resolved = entry_path.resolve()
                if resolved != root_resolved and root_resolved not in resolved.parents:
                    raise RuntimeError(tr('library.errors.unsafe_archive_path', member=rel_display))
                entry_count += 1
                if entry.is_dir(follow_symlinks=False):
                    stack.append(entry_path)
                elif entry.is_file(follow_symlinks=False):
                    try:
                        total_bytes += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        pass
    return entry_count, total_bytes


def _validate_extracted_tree(staging_dir: Path) -> int:
    """Audit an extracted staging directory for traversal, symlinks, and reparse points.

    Returns the number of extracted filesystem entries (files + directories).
    """
    count, _total_bytes = _validate_extracted_tree_with_bytes(staging_dir)
    return count


def _move_staged_tree(staging_dir: Path, target_dir: Path) -> None:
    """Move validated entries from ``staging_dir`` into ``target_dir``."""
    target_dir.mkdir(parents=True, exist_ok=True)
    for child in sorted(staging_dir.iterdir(), key=lambda p: p.name):
        dst = target_dir / child.name
        if not dst.exists():
            shutil.move(str(child), str(dst))
        elif child.is_dir() and dst.is_dir():
            _move_staged_tree(child, dst)
            shutil.rmtree(child, ignore_errors=True)
        else:
            if dst.is_dir():
                shutil.rmtree(dst)
            else:
                dst.unlink()
            shutil.move(str(child), str(dst))


def _dir_bytes(base: Path) -> int:
    total = 0
    stack = [base]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            try:
                                total += entry.stat(follow_symlinks=False).st_size
                            except OSError:
                                pass
                    except OSError:
                        pass
        except OSError:
            pass
    return total


def _poll_dir_growth(
    target_dir: Path,
    total_bytes: int,
    progress: Callable[[int, int], None],
    stop: threading.Event,
) -> None:
    while not stop.wait(0.15):
        done = _dir_bytes(target_dir)
        if stop.is_set():
            return
        progress(done, total_bytes)


def _run_watched_command(
    cmd: list[str],
    stage_dir: Path,
    progress: Callable[[int, int], None] | None,
    total_bytes: int = 0,
) -> subprocess.CompletedProcess[str]:
    """Run an external extractor command while optionally polling directory byte growth."""
    if progress is None:
        return subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding='utf-8',
            errors='replace',
            check=False,
        )
    stop = threading.Event()
    watcher = threading.Thread(
        target=_poll_dir_growth,
        args=(stage_dir, total_bytes, progress, stop),
        daemon=True,
    )
    watcher.start()
    try:
        cp = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding='utf-8',
            errors='replace',
            check=False,
        )
    finally:
        stop.set()
        watcher.join(timeout=2)
    return cp


def _extract_zip_py(
    archive_path: Path,
    target_dir: Path,
    progress: Callable[[int, int], None] | None = None,
) -> bool:
    """Extract ``.zip`` via stdlib ``zipfile`` into an isolated validated staging directory.

    Returns False only when the archive uses an unsupported compression method
    (such as Deflate64 or LZMA) so external extractors can handle it. Security
    or corrupt-zip errors raise immediately.
    """
    target_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.extract_zip_', dir=target_dir) as td:
        stage_dir = Path(td)
        try:
            with zipfile.ZipFile(archive_path) as zf:
                members = zf.infolist()
                for member in members:
                    _assert_safe_member(stage_dir, member.filename)
                    unix_mode = (member.external_attr >> 16) & _ZIP_UNIX_FILETYPE_MASK
                    if unix_mode == _ZIP_UNIX_SYMLINK_MODE:
                        raise RuntimeError(
                            tr('library.errors.unsafe_archive_path', member=member.filename)
                        )
                total = sum(m.file_size for m in members)
                done = 0
                for member in members:
                    zf.extract(member, stage_dir)
                    done += member.file_size
                    if progress:
                        progress(done, total)
        except NotImplementedError:
            return False
        _validate_extracted_tree(stage_dir)
        _move_staged_tree(stage_dir, target_dir)
    return True


def _extract_7z_py(
    archive_path: Path,
    target_dir: Path,
    progress: Callable[[int, int], None] | None = None,
) -> bool:
    """Extract ``.7z`` with bundled ``py7zr`` into a validated staging directory."""
    try:
        import py7zr
    except ImportError:
        return False
    target_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.extract_7z_', dir=target_dir) as td:
        stage_dir = Path(td)
        try:
            with py7zr.SevenZipFile(archive_path) as zf:
                names = zf.getnames()
                for name in names:
                    _assert_safe_member(stage_dir, name)
                total_bytes = 0
                if progress:
                    try:
                        total_bytes = sum(
                            i.uncompressed for i in zf.list() if not i.is_directory
                        )
                    except (OSError, AttributeError, TypeError, ValueError):
                        total_bytes = 0
                if progress and total_bytes:
                    stop = threading.Event()
                    watcher = threading.Thread(
                        target=_poll_dir_growth,
                        args=(stage_dir, total_bytes, progress, stop),
                        daemon=True,
                    )
                    watcher.start()
                    try:
                        zf.extractall(path=stage_dir)
                    finally:
                        stop.set()
                        watcher.join(timeout=2)
                    progress(total_bytes, total_bytes)
                else:
                    zf.extractall(path=stage_dir)
            _validate_extracted_tree(stage_dir)
            _move_staged_tree(stage_dir, target_dir)
        except RuntimeError:
            raise
        except Exception:  # noqa: BLE001 - Broad catch: fall back to external 7z/tar binary
            return False
    return True


def _try_external_backend(
    cmd: list[str],
    target_dir: Path,
    *,
    expect_non_empty: bool,
    progress: Callable[[int, int], None] | None,
    precheck_members: list[str] | None = None,
) -> tuple[bool, int, str]:
    """Run one external extraction backend into an isolated staging directory.

    Validates member names and the extracted directory tree before moving files
    into ``target_dir``. Raises ``RuntimeError`` immediately on any path-safety
    violation so callers never fall back past a malicious archive.
    """
    target_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.extract_ext_', dir=target_dir) as td:
        stage_dir = Path(td)
        if precheck_members is not None:
            for member in precheck_members:
                _assert_safe_member(stage_dir, member)
        stage_str = str(stage_dir)
        stage_sep_str = stage_str + os.sep
        bound_cmd = [
            tok.replace('{STAGE_SEP}', stage_sep_str).replace('{STAGE}', stage_str)
            for tok in cmd
        ]
        try:
            cp = _run_watched_command(bound_cmd, stage_dir, progress)
        except OSError as exc:
            return False, -1, str(exc)
        if cp.returncode != 0:
            return False, cp.returncode, cp.stdout or ''
        count, extracted_bytes = _validate_extracted_tree_with_bytes(stage_dir)
        if expect_non_empty and count == 0:
            return False, 1, (cp.stdout or '') + '\nArchive extraction produced 0 files.'
        _move_staged_tree(stage_dir, target_dir)
        if progress:
            progress(extracted_bytes, extracted_bytes)
        return True, 0, ''


def _list_tar_members(tar_exe: Path, archive_path: Path) -> tuple[bool, list[str], int, str]:
    """List archive members with ``tar -tf`` prior to extraction."""
    try:
        cp = subprocess.run(
            [str(tar_exe), '-tf', str(archive_path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding='utf-8',
            errors='replace',
            check=False,
        )
    except OSError as exc:
        return False, [], -1, str(exc)
    if cp.returncode != 0:
        return False, [], cp.returncode, (cp.stderr or cp.stdout or '')
    members = [line.rstrip('\r\n') for line in (cp.stdout or '').splitlines() if line.strip()]
    return True, members, 0, ''


def safe_extract_archive(
    archive_path: Path,
    target_dir: Path,
    progress: Callable[[int, int], None] | None = None,
) -> None:
    """Extract an archive safely, optionally reporting ``progress(done_bytes, total_bytes)``.

    Supports ``.zip``, ``.7z``, ``.rar``, ``.tar``, ``.gz``, and ``.tgz`` across
    pure-Python extractors (``zipfile``, ``py7zr``) and multi-backend system
    extractors (``7z``, Windows ``System32\\tar.exe`` / ``bsdtar``, ``UnRAR`` /
    ``WinRAR`` / ``unar``), enforcing path-traversal, drive-letter, and
    symlink/reparse-point validation in an isolated staging directory.
    """
    archive_path = Path(archive_path)
    target_dir = Path(target_dir)
    ext = archive_path.suffix.lower()
    if ext not in ('.zip', '.7z', '.rar', '.tar', '.gz', '.tgz'):
        raise RuntimeError(tr('library.errors.unsupported_archive', ext=ext))

    if ext == '.zip' and _extract_zip_py(archive_path, target_dir, progress=progress):
        return

    try:
        expect_non_empty = archive_path.stat().st_size > 0
    except OSError:
        expect_non_empty = True

    attempted = False
    last_code = 1
    last_output = ''

    # 1. Native multithreaded 7-Zip backends first (much faster than single-threaded py7zr).
    for seven_z in _iter_7z_candidates(require_rar=(ext == '.rar')):
        attempted = True
        ok, code, out = _try_external_backend(
            [str(seven_z), 'x', '-y', '-o{STAGE}', str(archive_path)],
            target_dir,
            expect_non_empty=expect_non_empty,
            progress=progress,
        )
        if ok:
            return
        last_code, last_output = code, out

    # 1b. Pure-Python py7zr fallback for .7z when native 7z is unavailable or fails.
    if ext == '.7z' and _extract_7z_py(archive_path, target_dir, progress=progress):
        return

    # 2. System bsdtar / Windows System32\tar.exe (libarchive supports RAR4/RAR5, 7z, ZIP, TAR).
    for tar_exe in _iter_tar_candidates():
        listed, members, lcode, lout = _list_tar_members(tar_exe, archive_path)
        if not listed:
            attempted = True
            last_code, last_output = lcode, lout
            continue
        attempted = True
        ok, code, out = _try_external_backend(
            [str(tar_exe), '-xf', str(archive_path), '-C', '{STAGE}'],
            target_dir,
            expect_non_empty=expect_non_empty and bool(members),
            progress=progress,
            precheck_members=members,
        )
        if ok:
            return
        last_code, last_output = code, out

    # 3. Dedicated RAR extractors (UnRAR.exe, WinRAR.exe, unar).
    if ext == '.rar':
        for kind, rar_exe in _iter_unrar_candidates():
            attempted = True
            if kind == 'unrar':
                cmd = [str(rar_exe), 'x', '-y', '-idq', '-o+', str(archive_path), '{STAGE_SEP}']
            elif kind == 'winrar':
                cmd = [
                    str(rar_exe),
                    'x',
                    '-ibck',
                    '-y',
                    '-o+',
                    str(archive_path),
                    '{STAGE_SEP}',
                ]
            else:
                cmd = [str(rar_exe), '-f', '-q', '-o', '{STAGE}', str(archive_path)]
            ok, code, out = _try_external_backend(
                cmd,
                target_dir,
                expect_non_empty=expect_non_empty,
                progress=progress,
            )
            if ok:
                return
            last_code, last_output = code, out

    if attempted:
        raise RuntimeError(
            tr(
                'library.errors.sevenz_failed',
                code=last_code,
                output=(last_output or '')[-400:],
            )
        )
    raise RuntimeError(tr('library.errors.unsupported_archive', ext=ext))


def discover_eff_packages_in_tree(base: Path) -> list[Path]:
    """Find EFF package root directories (directories containing mod.ini or mod.ini.off)."""
    roots: list[Path] = []
    for p in sorted(base.rglob('*')):
        if not p.is_file() or p.name.lower() not in ('mod.ini', 'mod.ini.off'):
            continue
        pkg_dir = p.parent
        # Verify it looks like an EFF package (Format 3 or target.path / [Mod]), not an EFMI mod
        try:
            txt = p.read_text(encoding='utf-8', errors='ignore')[:4096]
        except OSError:
            continue
        if '[Mod]' not in txt and 'target.path=' not in txt and 'format=' not in txt:
            continue
        if not any(r == pkg_dir or r in pkg_dir.parents for r in roots):
            roots.append(pkg_dir)
    return roots


def import_eff_source(
    src_path: Path,
    plugin_dir: Path,
    overwrite: bool = False,
    *,
    move_source: bool = False,
    data_root: Path | None = None,
    origin: str = 'imported',
) -> list[Path]:
    """Import an EFF mod folder or archive (.zip/.7z/.rar) into ``<plugin_dir>/mod_library/``."""
    src = Path(src_path).resolve()
    lib_dir = Path(plugin_dir).resolve() / 'mod_library'
    lib_dir.mkdir(parents=True, exist_ok=True)

    def _copy_sibling_preview(pkg: Path, dst: Path, tree_root: Path) -> None:
        if find_preview_in_dir(dst):
            return
        if pkg != tree_root and pkg.parent != tree_root:
            sib_prev = find_preview_in_dir(pkg.parent)
            if sib_prev:
                shutil.copy2(sib_prev, dst / f'preview{sib_prev.suffix.lower()}')
                return
        if pkg != tree_root:
            sib_prev = find_preview_in_dir(tree_root)
            if sib_prev:
                shutil.copy2(sib_prev, dst / f'preview{sib_prev.suffix.lower()}')

    imported: list[Path] = []
    if src.is_file():
        # Extract into a same-volume temporary directory inside lib_dir so moving
        # the extracted package is an O(1) rename instead of a cross-volume copy.
        with tempfile.TemporaryDirectory(prefix='.eff_import_', dir=lib_dir) as td:
            staging = Path(td)
            safe_extract_archive(src, staging)
            pkgs = discover_eff_packages_in_tree(staging)
            if not pkgs:
                raise RuntimeError(tr('library.errors.archive_no_eff', name=src.name))
            for pkg in pkgs:
                name = src.stem if pkg == staging else pkg.name
                dst = (lib_dir / name) if overwrite else unique_dest(lib_dir, name)
                if overwrite and dst.exists():
                    shutil.rmtree(dst)
                if pkg == staging:
                    _move_staged_tree(staging, dst)
                else:
                    shutil.move(str(pkg), str(dst))
                    _copy_sibling_preview(pkg, dst, staging)
                (dst / '.studio-staged').unlink(missing_ok=True)
                set_folder_inis_live(dst, make_live=False)
                if data_root is not None:
                    from studio.core.mod_library.meta_store import record_mod_import
                    record_mod_import(data_root, 'eff', dst, origin=origin)
                imported.append(dst)
        return imported

    if src.is_dir():
        pkgs = discover_eff_packages_in_tree(src)
        if not pkgs:
            raise RuntimeError(tr('library.errors.directory_no_eff', name=src.name))
        for pkg in pkgs:
            name = src.name if pkg == src else pkg.name
            dst = (lib_dir / name) if overwrite else unique_dest(lib_dir, name)
            if overwrite and dst.exists():
                shutil.rmtree(dst)
            if move_source:
                sib_prev = None
                if pkg != src:
                    if pkg.parent != src:
                        sib_prev = find_preview_in_dir(pkg.parent)
                    if sib_prev is None:
                        sib_prev = find_preview_in_dir(src)
                shutil.move(str(pkg), str(dst))
                if sib_prev is not None and not find_preview_in_dir(dst) and sib_prev.is_file():
                    shutil.copy2(sib_prev, dst / f'preview{sib_prev.suffix.lower()}')
                (dst / '.studio-staged').unlink(missing_ok=True)
            else:
                shutil.copytree(pkg, dst)
                _copy_sibling_preview(pkg, dst, src)
                (dst / '.studio-staged').unlink(missing_ok=True)
            set_folder_inis_live(dst, make_live=False)
            if data_root is not None:
                from studio.core.mod_library.meta_store import record_mod_import
                record_mod_import(data_root, 'eff', dst, origin=origin)
            imported.append(dst)
        if move_source and src.exists():
            shutil.rmtree(src, ignore_errors=True)
        return imported

    raise RuntimeError(tr('library.errors.path_missing', path=src))


_find_7z = find_7z
_unique_dest = unique_dest
_safe_extract_archive = safe_extract_archive
_discover_eff_packages_in_tree = discover_eff_packages_in_tree
