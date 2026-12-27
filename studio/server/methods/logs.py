"""logs.* methods: enumerate/read conversion logs and export diagnostics."""
from __future__ import annotations

import datetime
import json
import platform
import re
import sys
import zipfile
from pathlib import Path

from studio.deps.resolver import DependencyResolver
from studio.paths import Work
from studio.server.context import ServerContext
from studio.server.rpc import invalid_params
from studio.version import APP_NAME, APP_VERSION, SWITCHER_VERSION

_MAX_READ_BYTES = 2 * 1024 * 1024
_RECENT_CONVERT_DIRS = 3
_RECENT_REPORTS = 6


def _logs_root(ctx: ServerContext) -> Path:
    return ctx.data_root / Work.CONVERT


def _arc_component(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', '_', str(name)).strip().strip('.')
    return cleaned or 'unnamed'


def _console_text(params: dict) -> str:
    text = str(params.get('consoleText') or '')
    return text if not text or text.endswith('\n') else text + '\n'


def _destination(params: dict, suffix: str) -> Path:
    raw = str((params or {}).get('destination') or '').strip()
    if not raw:
        raise invalid_params(f'destination is required for {suffix} export')
    dest = Path(raw).expanduser()
    if not dest.is_absolute():
        raise invalid_params('export destination must be an absolute path')
    if not dest.suffix:
        dest = dest.with_suffix(suffix)
    if dest.suffix.lower() != suffix.lower():
        raise invalid_params(f'export destination must use the {suffix} extension')
    if not dest.parent.is_dir():
        raise invalid_params(f'export destination directory does not exist: {dest.parent}')
    return dest


def _console_log_header(ctx: ServerContext) -> str:
    lines = [
        f'{APP_NAME} session log',
        f'version: {APP_VERSION}',
        f'switcher: {SWITCHER_VERSION}',
        f'exported: {datetime.datetime.now().isoformat(timespec="seconds")}',
        f'platform: {platform.platform()}',
        f'python: {sys.version.split()[0]}',
        f'backend: {"frozen" if getattr(sys, "frozen", False) else "source"}',
        f'resource_root: {ctx.resource_root}',
        f'data_root: {ctx.data_root}',
        '-' * 72,
        '',
    ]
    return '\n'.join(lines)


def write_console_log(ctx: ServerContext, dest: Path, console_text: str) -> dict:
    data = _console_log_header(ctx) + _console_text({'consoleText': console_text})
    dest.write_text(data, encoding='utf-8', newline='')
    return {'path': str(dest), 'bytes': dest.stat().st_size, 'lines': len(data.splitlines())}


def _environment_snapshot(ctx: ServerContext) -> dict:
    try:
        resolver = DependencyResolver(ctx.data_root, interactive=False, assume_yes=False, allow_download=False)
        env_info = resolver.probe_all(
            explicit_game=ctx.settings().get('game_dir') or None,
            explicit_blender=ctx.settings().get('blender_path') or None,
            explicit_animestudio=ctx.settings().get('animestudio_path') or None,
            explicit_addon=ctx.settings().get('eff_addon_path') or None,
        )
    except Exception as exc:  # noqa: BLE001 - Broad catch: diagnostics archive must still be written
        env_info = {'probe_error': str(exc)}
    return {
        'app_name': APP_NAME,
        'app_version': APP_VERSION,
        'switcher_version': SWITCHER_VERSION,
        'exported_at': datetime.datetime.now().isoformat(timespec='seconds'),
        'platform': platform.platform(),
        'python': sys.version,
        'frozen': bool(getattr(sys, 'frozen', False)),
        'resource_root': str(ctx.resource_root),
        'data_root': str(ctx.data_root),
        'settings': ctx.settings(),
        'jobs': ctx.jobs.list_jobs(),
        'env_info': env_info,
    }


def write_diagnostic_zip(ctx: ServerContext, dest: Path, console_text: str) -> dict:
    """Write the portable diagnostic package.

    The console buffer comes from the frontend because that is the session log
    the user is looking at. Backend-side environment, recent stage logs,
    reports, and game plugin logs are collected fresh at export time.
    """
    files: list[str] = []

    def add_text(arcname: str, text: str) -> None:
        zf.writestr(arcname, text)
        files.append(arcname)

    def add_file(path: Path, arcname: str) -> None:
        zf.write(path, arcname)
        files.append(arcname)

    with zipfile.ZipFile(dest, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        console = _console_text({'consoleText': console_text}) or '(empty)\n'
        add_text('studio_console.log', console)
        snapshot = _environment_snapshot(ctx)
        add_text('env_summary.json', json.dumps(snapshot, ensure_ascii=False, indent=2, default=str) + '\n')

        convert_root = _logs_root(ctx)
        convert_included = 0
        if convert_root.is_dir():
            convert_dirs = [p for p in convert_root.iterdir() if p.is_dir()]
            convert_dirs.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True)
            for index, conv_dir in enumerate(convert_dirs[:_RECENT_CONVERT_DIRS], 1):
                safe_dir = _arc_component(conv_dir.name)
                candidates = []
                stage_dir = conv_dir / 'logs'
                if stage_dir.is_dir():
                    candidates.extend(sorted(stage_dir.glob('*.log')))
                rerun = conv_dir / 'rerun.log'
                if rerun.is_file():
                    candidates.append(rerun)
                for log_path in candidates:
                    if log_path.is_file():
                        add_file(log_path, f'convert_logs/{index:02d}-{safe_dir}/{_arc_component(log_path.name)}')
                        convert_included += 1
        if not convert_included:
            add_text('convert_logs/README.txt', 'No conversion stage logs were found under work/jobs/convert.\n')

        report_root = ctx.data_root / 'outputs' / 'reports'
        report_included = 0
        if report_root.is_dir():
            reports = [p for p in report_root.glob('*.json') if p.is_file()]
            reports.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            for report in reports[:_RECENT_REPORTS]:
                add_file(report, f'reports/{_arc_component(report.name)}')
                report_included += 1
        if not report_included:
            add_text('reports/README.txt', 'No JSON audit/conversion reports were found under outputs/reports.\n')

        game_included = 0
        game_dir_raw = str(ctx.settings().get('game_dir') or '').strip()
        if not game_dir_raw:
            env_info = snapshot.get('env_info')
            detected_game = env_info.get('game_dir') if isinstance(env_info, dict) else None
            if isinstance(detected_game, dict) and detected_game.get('ok') and detected_game.get('path'):
                game_dir_raw = str(detected_game['path']).strip()
        game_notes: list[str] = []
        if game_dir_raw:
            game_dir = Path(game_dir_raw).expanduser()
            if game_dir.is_dir():
                for rel in (
                    'plugin/eff_log.txt',
                    'plugin/eff_mod_switcher_log.txt',
                    # Legacy names used by early prototypes/builds.
                    'plugin/eff.log',
                    'plugin/eff_mod_switcher.log',
                    'eff.log',
                ):
                    log_path = game_dir / rel
                    if log_path.is_file():
                        add_file(log_path, f'game_logs/{_arc_component(rel)}')
                        game_included += 1
                if not game_included:
                    game_notes.append(f'No known EFF plugin log files were found in {game_dir}.\n')
            else:
                game_notes.append(f'Configured game directory does not exist: {game_dir}\n')
        else:
            game_notes.append('No game directory is configured in Studio settings.\n')
        if game_notes:
            add_text('game_logs/README.txt', ''.join(game_notes))

        manifest = {
            'generated_at': snapshot['exported_at'],
            'file_count': len(files) + 1,
            'files': files,
            'sources': {
                'console': 'frontend session buffer (unfiltered)',
                'environment': 'fresh env.probe-style dependency snapshot',
                'conversion_logs': f'up to {_RECENT_CONVERT_DIRS} most recent work/jobs/convert runs',
                'reports': f'up to {_RECENT_REPORTS} most recent outputs/reports JSON files',
                'game_logs': 'EFF runtime/switcher logs from the configured game directory when present',
            },
        }
        zf.writestr('diagnostic_manifest.json', json.dumps(manifest, ensure_ascii=False, indent=2) + '\n')
        files.append('diagnostic_manifest.json')
    return {'path': str(dest), 'bytes': dest.stat().st_size, 'fileCount': len(files), 'files': files}


def register(registry: dict) -> None:

    def logs_list(ctx: ServerContext, params):
        root = _logs_root(ctx)
        entries = []
        if root.is_dir():
            for child in sorted(root.iterdir(), key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True):
                if not child.is_dir():
                    continue
                log_dir = child / 'logs'
                files = []
                if log_dir.is_dir():
                    files = [
                        {'name': f.name, 'size': f.stat().st_size, 'mtime': f.stat().st_mtime}
                        for f in sorted(log_dir.glob('*.log'))
                        if f.is_file()
                    ][:40]
                ref = ctx.roots.ref('data', *Work.CONVERT.parts, child.name)
                entries.append({'name': child.name, 'path': str(child), 'logs': files, 'ref': ref})
                if len(entries) >= 30:
                    break
        return {'entries': entries}

    def logs_read(ctx: ServerContext, params):
        if not isinstance(params, dict):
            raise invalid_params('logs.read expects an object')
        rel = params.get('relativePath')
        if not rel:
            raise invalid_params('logs.read requires "relativePath" under work/jobs/convert')
        base = _logs_root(ctx).resolve()
        candidate = (base / str(rel)).resolve()
        try:
            candidate.relative_to(base)
        except ValueError:
            raise invalid_params('path escapes the conversion logs root')
        if not candidate.is_file():
            raise invalid_params(f'log file not found: {rel}')
        size = candidate.stat().st_size
        with candidate.open('rb') as stream:
            if size > _MAX_READ_BYTES:
                stream.seek(size - _MAX_READ_BYTES)
                data = stream.read()
                truncated = True
            else:
                data = stream.read()
                truncated = False
        return {
            'path': str(candidate),
            'size': size,
            'truncated': truncated,
            'text': data.decode('utf-8', 'replace'),
        }

    def logs_export(ctx: ServerContext, params):
        if not isinstance(params, dict):
            raise invalid_params('logs.export expects an object')
        dest = _destination(params, '.log')
        return write_console_log(ctx, dest, str(params.get('consoleText') or ''))

    def logs_export_diagnostic(ctx: ServerContext, params):
        if not isinstance(params, dict):
            raise invalid_params('logs.exportDiagnostic expects an object')
        dest = _destination(params, '.zip')
        return write_diagnostic_zip(ctx, dest, str(params.get('consoleText') or ''))

    registry['logs.list'] = logs_list
    registry['logs.read'] = logs_read
    registry['logs.export'] = logs_export
    registry['logs.exportDiagnostic'] = logs_export_diagnostic
