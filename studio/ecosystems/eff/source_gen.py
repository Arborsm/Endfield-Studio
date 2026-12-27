"""Official ``.eff`` character and weapon source generation and AnimeStudio index verification."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
from typing import Any

from studio import platform_compat as pc
from studio.core.fs_utils import safe_move_dir
from studio.core.fs_utils import safe_rmtree
from studio.core.settings import load_settings
from studio.core.source_versions import write_source_info
from studio.deps.progress import emit_progress
from studio.deps.resolver import DependencyResolver
from studio.deps.resolver import run_index_update_streamed
from studio.i18n import tr
from studio.paths import app_root
from studio.paths import data_root
from studio.paths import resolve_deps_dir

INDEX_VERIFY_TTL_SECONDS = 24 * 3600.0
_INDEX_VERIFY_TTL_SECONDS = INDEX_VERIFY_TTL_SECONDS


def run_subprocess(
    cmd: list[Any],
    log: Path,
    *,
    dry: bool = False,
    env: dict[str, str] | None = None,
    cwd: Path | None = None,
) -> None:
    """Run an external command, teeing output live to stdout + ``log`` and raising on error."""
    print('+', ' '.join(str(x) for x in cmd), flush=True)
    if dry:
        return
    work_cwd = cwd or app_root()
    log.parent.mkdir(parents=True, exist_ok=True)
    run_env = dict(os.environ if env is None else env)
    run_env.setdefault('PYTHONUNBUFFERED', '1')
    run_env.setdefault('PYTHONIOENCODING', 'utf-8')
    with log.open('w', encoding='utf-8', errors='replace') as stream:
        proc = subprocess.Popen(
            [str(x) for x in cmd],
            cwd=work_cwd,
            env=run_env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding='utf-8',
            errors='replace',
            bufsize=1,
        )
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            stream.write(raw_line)
            stripped = raw_line.rstrip('\r\n')
            if stripped:
                try:
                    print(stripped, flush=True)
                except OSError:
                    pass
        returncode = proc.wait()
    text = log.read_text(encoding='utf-8', errors='replace') if log.exists() else ''
    if returncode or 'Traceback (most recent call last)' in text:
        tail = text[-3000:]
        raise RuntimeError(f'command failed ({returncode}): {log}\n{tail}')


def run_windows_tool(
    exe: Path | str,
    args: list[Any],
    log: Path,
    dry: bool = False,
    needs_display: bool = True,
    *,
    cwd: Path | None = None,
) -> None:
    """Run a Windows tool (such as AnimeStudio) natively or through Wine."""
    work_cwd = cwd or app_root()
    cmd, env = pc.tool_command(exe, args, cwd=work_cwd, needs_display=needs_display)
    run_subprocess(cmd, log, dry=dry, env=env, cwd=work_cwd)


def run_with_index_progress(
    cmd: list[Any],
    log: Path,
    progress_file: Path,
    dry: bool = False,
    *,
    cwd: Path | None = None,
) -> None:
    """Run AnimeStudio index update while polling its JSON progress file."""
    if dry:
        run_subprocess(cmd, log, dry=True, cwd=cwd)
        return
    stop_event = threading.Event()

    def poller() -> None:
        last_pct = -1
        while not stop_event.wait(0.8):
            try:
                if not progress_file.is_file():
                    continue
                data = json.loads(progress_file.read_text(encoding='utf-8-sig'))
                done = int(
                    data.get('completed') or data.get('processed') or data.get('current') or 0
                )
                total = int(data.get('total') or data.get('count') or 0)
                pct = int(done * 100 / total) if total > 0 else -1
                if pct != last_pct:
                    emit_progress(
                        stage='index',
                        name=tr('deps.index.build'),
                        name_key='deps.index.build',
                        params={},
                        percent=pct,
                        done=done,
                        total=total,
                    )
                    last_pct = pct
            except (OSError, ValueError, TypeError):
                pass

    thread = threading.Thread(target=poller, daemon=True)
    thread.start()
    try:
        run_subprocess(cmd, log, dry=False, cwd=cwd)
    finally:
        stop_event.set()
        thread.join(timeout=1.0)


def game_exe_fingerprint(game: Path) -> tuple[int, int]:
    """Return ``(mtime_ns, size)`` of ``Endfield.exe`` for index stamp validation."""
    exe = Path(game) / 'Endfield.exe'
    try:
        st = exe.stat()
        return st.st_mtime_ns, st.st_size
    except OSError:
        return 0, 0


_game_exe_fingerprint = game_exe_fingerprint


def index_recently_verified(workspace: Path, game: Path) -> bool:
    """Return True if ``endfield_assets.eidx`` was verified against the unchanged game exe."""
    current_index = workspace / 'index' / 'endfield_assets.eidx'
    stamp_file = workspace / 'index' / '.last-verified.json'
    if not current_index.is_file() or not stamp_file.is_file():
        return False
    try:
        doc = json.loads(stamp_file.read_text(encoding='utf-8'))
        st = current_index.stat()
        exe_mtime, exe_size = game_exe_fingerprint(game)
        return (
            isinstance(doc, dict)
            and doc.get('game') == str(Path(game).resolve())
            and doc.get('mtime_ns') == st.st_mtime_ns
            and doc.get('size') == st.st_size
            and doc.get('exe_mtime_ns') == exe_mtime
            and doc.get('exe_size') == exe_size
            and (time.time() - float(doc.get('verified_at') or 0)) < INDEX_VERIFY_TTL_SECONDS
        )
    except (OSError, ValueError, TypeError):
        return False


_index_recently_verified = index_recently_verified


def record_index_verified(workspace: Path, game: Path) -> None:
    """Persist the verification stamp for ``endfield_assets.eidx``."""
    current_index = workspace / 'index' / 'endfield_assets.eidx'
    stamp_file = workspace / 'index' / '.last-verified.json'
    if not current_index.is_file():
        return
    try:
        st = current_index.stat()
        exe_mtime, exe_size = game_exe_fingerprint(game)
        stamp_file.parent.mkdir(parents=True, exist_ok=True)
        stamp_file.write_text(
            json.dumps(
                {
                    'game': str(Path(game).resolve()),
                    'mtime_ns': st.st_mtime_ns,
                    'size': st.st_size,
                    'exe_mtime_ns': exe_mtime,
                    'exe_size': exe_size,
                    'verified_at': time.time(),
                }
            ),
            encoding='utf-8',
        )
    except OSError:
        pass


_record_index_verified = record_index_verified


def generate_eff_source(
    animestudio: Path | str | None,
    game: Path | str | None,
    prefab: str,
    target: Path | str,
    work: Path | str,
    log: Path | str,
    dry: bool = False,
    regenerate: bool = False,
    workspace: Path | str | None = None,
    resolver: Any = None,
    *,
    root: Path | None = None,
) -> Path:
    """Generate one unpacked official ``.eff`` source package (character or weapon) with AnimeStudio."""
    res_root = root or app_root()
    d_root = data_root()
    log_path = Path(log)
    target_path = Path(target).resolve()
    if (target_path / 'mod.ini').is_file() and not regenerate:
        print('[source] existing', target_path, flush=True)
        return target_path
    if not regenerate and not dry:
        from studio.core.official_sources import find_official_character_source
        from studio.core.official_sources import is_valid_official_package
        from studio.core.official_sources import legacy_hashed_package_path

        legacy = legacy_hashed_package_path(d_root, prefab).resolve()
        if legacy != target_path and is_valid_official_package(legacy):
            try:
                target_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(legacy), str(target_path))
                if legacy.parent.is_dir() and not any(legacy.parent.iterdir()):
                    legacy.parent.rmdir()
                write_source_info(target_path, prefab)
                print('[source] reused legacy viewer package:', target_path, flush=True)
                return target_path
            except OSError:
                pass

        existing_alt = find_official_character_source(
            d_root,
            internal=Path(prefab).stem.removesuffix('_postmodel'),
            resource_root=res_root,
            prefab=prefab,
        )
        if existing_alt is not None and existing_alt.resolve() != target_path:
            try:
                target_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(existing_alt, target_path)
                write_source_info(target_path, prefab)
                print('[source] adopted existing unpacked official source:', existing_alt, flush=True)
                return target_path
            except OSError:
                return existing_alt.resolve()

    if target_path.exists() and not regenerate:
        raise RuntimeError(
            f'source target exists but is not a valid unpacked .eff directory: {target_path}'
        )

    active_resolver = resolver or DependencyResolver(
        d_root, interactive=False, allow_download=False
    )
    saved_cfg = load_settings()
    if not animestudio or not str(animestudio).strip():
        if dry:
            animestudio = Path('AnimeStudio.GUI.exe')
        else:
            animestudio = active_resolver.resolve_animestudio(saved_cfg.get('animestudio_path'))
    if not game or not str(game).strip():
        if dry:
            game = Path('Endfield')
        else:
            game = active_resolver.resolve_game_dir(configured=saved_cfg.get('game_dir'))

    stem = Path(prefab).stem
    ws_path = (
        Path(workspace).resolve()
        if workspace
        else (resolve_deps_dir(d_root) / 'animestudio-workspace').resolve()
    )
    rel_prefab_eff = Path(str(prefab).replace('\\', '/').lstrip('/')).with_suffix('.eff')
    # Auto-heal legacy deeply-nested staging folders left behind by older Studio
    # builds (work/jobs/convert/<long-mod>/source-generation/<stem>/assets/...) that
    # could exceed Windows MAX_PATH (260 chars) and fail subsequent retries with
    # WinError 145.
    legacy_staging = Path(work).resolve() / 'source-generation' / stem
    if not dry and legacy_staging.exists():
        safe_rmtree(legacy_staging, ignore_errors=True)
        try:
            if legacy_staging.parent.is_dir() and not any(legacy_staging.parent.iterdir()):
                legacy_staging.parent.rmdir()
        except OSError:
            pass

    current_index = ws_path / 'index' / 'endfield_assets.eidx'
    rejected_file = ws_path / 'index' / 'rejected-prebuilt-indexes.txt'
    if resolver is not None and not dry and not current_index.is_file():
        try:
            rejected = set(rejected_file.read_text(encoding='utf-8-sig').split())
        except OSError:
            rejected = set()
        downloaded = None
        try:
            downloaded = resolver.download_prebuilt_eff_index(skip_versions=rejected)
        except RuntimeError as exc:
            print('[source] prebuilt index unavailable or declined:', exc, flush=True)
        if downloaded:
            archive, version = downloaded
            import_args = ['--import-eff-index', game, ws_path, archive]
            import_log = log_path.with_name('source-index-import.log')
            try:
                print('[source] trying prebuilt index', version, flush=True)
                emit_progress(
                    stage='index',
                    name=tr('cli.progress.import_prebuilt_index', version=version),
                    percent=30,
                )
                run_windows_tool(animestudio, import_args, import_log, dry, cwd=res_root)
                print('[source] prebuilt index imported', flush=True)
            except RuntimeError:
                print(
                    '[source] prebuilt index does not match current game; '
                    'discarding it and building locally',
                    flush=True,
                )
                try:
                    archive.unlink(missing_ok=True)
                except OSError:
                    pass
                try:
                    rejected_file.parent.mkdir(parents=True, exist_ok=True)
                    with rejected_file.open('a', encoding='utf-8') as stream:
                        stream.write(str(version) + '\n')
                except OSError:
                    pass

    if dry:
        run_subprocess(
            [animestudio, '--update-eff-index', game, ws_path],
            log_path.with_name('source-index-update.log'),
            dry=True,
            cwd=res_root,
        )
    elif regenerate or not index_recently_verified(ws_path, Path(game)):
        print('[source] updating AnimeStudio index in', ws_path, flush=True)
        index_log = log_path.with_name('source-index-update.log')
        rc = run_index_update_streamed(
            animestudio,
            game,
            ws_path,
            res_root,
            log_file=index_log,
        )
        if rc:
            raise RuntimeError(f'AnimeStudio index update failed ({rc}): {index_log}')
        record_index_verified(ws_path, Path(game))
    else:
        print(
            '[source] AnimeStudio index recently verified; skipping redundant index scan',
            flush=True,
        )

    print('[source] generating', target_path, 'from', prefab, flush=True)
    emit_progress(
        stage='source',
        name=tr('cli.progress.export_official_source', stem=stem),
        percent=85,
    )

    if dry:
        dry_staging = Path(tempfile.gettempdir()) / f'eff-src-{stem}'
        export_args = ['--export-eff-prefab', game, ws_path, prefab, dry_staging]
        run_windows_tool(animestudio, export_args, log_path, dry, cwd=res_root)
        return target_path

    # Stage in a short OS temp directory rather than work/jobs/convert/<mod_name>/...
    # so nested prefab paths + asset filenames stay well below Windows MAX_PATH.
    staging = Path(tempfile.mkdtemp(prefix='eff-src-')).resolve()
    inproc_pkg = staging / 'pkg'
    expected = staging / rel_prefab_eff
    try:
        exported_in_process = False
        if pc.NATIVE_WINDOWS:
            try:
                from studio.core.endfield_exporter import endfield_exporter
                exporter = endfield_exporter(Path(animestudio).parent, Path(game), ws_path)
                inproc_pkg.mkdir(parents=True, exist_ok=True)
                exporter.export_prefab_package(prefab, inproc_pkg)
                exported_in_process = (inproc_pkg / 'mod.ini').is_file()
            except Exception as exc:  # noqa: BLE001 - Broad catch: fall back to AnimeStudio CLI
                print(
                    '[source] in-process exporter unavailable, falling back to AnimeStudio CLI:',
                    exc,
                    flush=True,
                )

        if exported_in_process:
            produced = inproc_pkg
        else:
            export_args = ['--export-eff-prefab', game, ws_path, prefab, staging]
            run_windows_tool(animestudio, export_args, log_path, dry, cwd=res_root)
            produced = expected
            if not (produced / 'mod.ini').is_file() and staging.is_dir():
                match = next(
                    (
                        ini.parent
                        for ini in sorted(staging.rglob('mod.ini'))
                        if ini.parent.name.lower() == f'{stem.lower()}.eff'
                    ),
                    None,
                )
                if match is not None:
                    produced = match
        if not (produced / 'mod.ini').is_file():
            raise RuntimeError(
                f'AnimeStudio did not produce expected source package: {produced}'
            )
        target_path.parent.mkdir(parents=True, exist_ok=True)
        if target_path.exists():
            backup = target_path.with_name(
                target_path.name + '.backup-' + time.strftime('%Y%m%d-%H%M%S')
            )
            shutil.move(str(target_path), str(backup))
            print('[source] previous source moved to', backup, flush=True)
        safe_move_dir(produced, target_path)
        try:
            write_source_info(target_path, prefab)
        except OSError as exc:
            print('[source] WARNING failed to write source version marker:', exc, flush=True)
    finally:
        safe_rmtree(staging, ignore_errors=True)
    emit_progress(
        stage='source',
        name=tr('cli.progress.official_source_ready', stem=stem),
        percent=100,
    )
    print('[source] generated', target_path, flush=True)
    return target_path
