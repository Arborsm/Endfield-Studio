"""app.* and fs.roots methods."""
from __future__ import annotations

import sys
from pathlib import Path

from studio.server.context import ServerContext
from studio.version import APP_NAME, APP_VERSION, PACKAGE_NAME

PROTOCOL_VERSION = 1


def register(registry: dict) -> None:

    def app_info(ctx: ServerContext, params):
        return {
            'name': APP_NAME,
            'package': PACKAGE_NAME,
            'version': APP_VERSION,
            'protocolVersion': PROTOCOL_VERSION,
            'python': sys.version.split()[0],
            'frozen': bool(getattr(sys, 'frozen', False)),
            'resourceRoot': str(ctx.resource_root),
            'dataRoot': str(ctx.data_root),
            'roots': ctx.roots.snapshot(),
        }

    def app_shutdown(ctx: ServerContext, params):
        ctx.shutdown_event.set()
        return {'ok': True}


    def fs_roots(ctx: ServerContext, params):
        return {'roots': ctx.roots.snapshot()}


    def app_set_language(ctx: ServerContext, params):
        lang = (params or {}).get('language') if isinstance(params, dict) else None
        if not lang:
            from studio.server.rpc import invalid_params
            raise invalid_params('app.setLanguage requires "language"')
        import os
        raw = str(lang).strip()
        if raw.lower() in {'system', 'auto'}:
            os.environ.pop('EFMI2EFF_LANG', None)
        from studio.i18n import set_language
        resolved = set_language(raw)
        os.environ['EFMI2EFF_LANG'] = resolved
        return {'language': resolved}

    def app_check_updates(ctx: ServerContext, params):
        """Check GitHub releases for Studio/runtime/tool updates.

        Runs the network-bound check inside the method worker; the core
        helper caches results under data_root/work so repeat calls within
        the TTL are cheap."""
        force = bool((params or {}).get('force')) if isinstance(params, dict) else False
        simulate = bool((params or {}).get('simulateUpdate')) if isinstance(params, dict) else False
        settings = ctx.settings()
        try:
            from studio.server.methods.env import probe_env_cached
            env_info = probe_env_cached(
                ctx,
                explicit_game=settings.get('game_dir') or None,
                explicit_blender=settings.get('blender_path') or None,
                explicit_animestudio=settings.get('animestudio_path') or None,
                explicit_addon=settings.get('eff_addon_path') or None,
                explicit_xxmi=settings.get('xxmi_launcher_path') or None,
                explicit_bem_dir=settings.get('bem_dir') or None,
                explicit_be_launcher=settings.get('be_launcher_path') or None,
                force=force and not simulate,
            )
        except (OSError, ValueError, RuntimeError):
            env_info = {}
        from studio.core.update_checker import build_simulated_update_report, check_all_updates
        try:
            report = (
                build_simulated_update_report(env_info=env_info)
                if simulate
                else check_all_updates(ctx.data_root, env_info=env_info, force=force)
            )
        except Exception as exc:  # noqa: BLE001 - Broad catch: RPC boundary returns structured update error
            return {'ok': False, 'error': str(exc)[:200]}
        ignored = settings.get('ignored_updates') or []
        report['ignored'] = ignored if isinstance(ignored, list) else []
        report['seenChangelog'] = settings.get('changelog_seen_version') or ''
        return report

    def app_download_self_update(ctx: ServerContext, params):
        """Download, verify, and optionally launch the Studio transactional installer (or run a safe dry-run)."""
        import hashlib
        import os
        import re
        import subprocess
        import time
        import urllib.request
        from urllib.parse import urlparse
        from studio.server.rpc import invalid_params

        p = params if isinstance(params, dict) else {}
        dry_run = bool(p.get('dryRun'))
        url = str(p.get('url') or '').strip()
        default_installer_name = f'{PACKAGE_NAME}-Installer.exe'
        raw_name = str(p.get('name') or default_installer_name).strip()
        safe_name = re.sub(r'[^A-Za-z0-9._-]', '_', Path(raw_name).name) or default_installer_name
        expected_sha = str(p.get('sha256') or '').strip().lower()
        launch = bool(p.get('launch', True))

        if not dry_run:
            if not url:
                raise invalid_params('app.downloadSelfUpdate requires "url" unless dryRun is true')
            parsed = urlparse(url)
            allowed_hosts = (
                'github.com',
                'objects.githubusercontent.com',
                'release-assets.githubusercontent.com',
            )
            if parsed.scheme != 'https' or not any(
                parsed.netloc.lower() == h or parsed.netloc.lower().endswith('.' + h)
                for h in allowed_hosts
            ):
                raise invalid_params('installer download URL must be a GitHub HTTPS release asset')

        updates_dir = ctx.data_root / 'work' / '_updates'

        def _record_pre_update_version() -> str:
            """Record the currently running version before applying an update.

            Preserves an earlier unseen ``changelog_seen_version`` if one already
            exists so multi-hop upgrades surface every skipped release.
            """
            get_settings = getattr(ctx, 'settings', None)
            merge = getattr(ctx, 'merge_settings', None)
            if not callable(get_settings) or not callable(merge):
                return ''
            try:
                from studio.core.changelog import is_version_newer
                prev = str(get_settings().get('changelog_seen_version') or '').strip()
                if prev and is_version_newer(APP_VERSION, prev):
                    return prev
                merge({'changelog_seen_version': APP_VERSION})
                return APP_VERSION
            except (OSError, ValueError, TypeError):
                return ''

        def _worker(job, emit_progress, emit_log):
            updates_dir.mkdir(parents=True, exist_ok=True)
            if dry_run:
                tmp_path = updates_dir / '_dryrun-installer.bin'
                emit_log(f'[self-update][dry-run] simulating download of {safe_name}')
                hasher = hashlib.sha256()
                total_steps = 12
                chunk = b'ENDFIELD-STUDIO-SELF-UPDATE-DRY-RUN\n' * 1024
                total_bytes = len(chunk) * total_steps
                done_bytes = 0
                try:
                    with tmp_path.open('wb') as fh:
                        for step in range(1, total_steps + 1):
                            if job.cancel_requested:
                                emit_log('[self-update][dry-run] cancelled by user')
                                return {'dryRun': '1'}
                            fh.write(chunk)
                            hasher.update(chunk)
                            done_bytes += len(chunk)
                            pct = int(round((step / total_steps) * 90))
                            emit_progress({
                                'stage': 'download',
                                'name': safe_name,
                                'percent': pct,
                                'done_mb': round(done_bytes / (1024 * 1024), 2),
                                'total_mb': round(total_bytes / (1024 * 1024), 2),
                                'speed_mbps': 42.5,
                                'dryRun': True,
                            })
                            time.sleep(0.08)
                    emit_progress({'stage': 'verify', 'name': safe_name, 'percent': 95, 'dryRun': True})
                    digest = hasher.hexdigest()
                    emit_log(f'[self-update][dry-run] SHA256 verified: {digest[:16]}...')
                    time.sleep(0.12)
                    emit_progress({'stage': 'ready', 'name': safe_name, 'percent': 100, 'dryRun': True})
                    emit_log('[self-update][dry-run] ready (no real binary launched)')
                    return {
                        'dryRun': '1',
                        'installerName': safe_name,
                        'sha256': digest,
                        'launched': '0',
                    }
                finally:
                    try:
                        tmp_path.unlink(missing_ok=True)
                    except OSError:
                        pass

            dest = updates_dir / safe_name
            part = dest.with_suffix(dest.suffix + '.part')
            emit_log(f'[self-update] downloading {safe_name} from {url}')
            req = urllib.request.Request(
                url,
                headers={'User-Agent': f'{PACKAGE_NAME}/{APP_VERSION}'},
            )
            hasher = hashlib.sha256()
            done_bytes = 0
            started_at = time.monotonic()
            last_emit = 0.0
            try:
                with urllib.request.urlopen(req, timeout=30.0) as resp:
                    total_bytes = int(resp.headers.get('Content-Length') or 0)
                    with part.open('wb') as fh:
                        while True:
                            if job.cancel_requested:
                                emit_log('[self-update] download cancelled')
                                return {}
                            buf = resp.read(65536)
                            if not buf:
                                break
                            fh.write(buf)
                            hasher.update(buf)
                            done_bytes += len(buf)
                            now_t = time.monotonic()
                            if now_t - last_emit >= 0.12:
                                last_emit = now_t
                                elapsed = max(0.05, now_t - started_at)
                                speed_mbps = (done_bytes / (1024 * 1024)) / elapsed
                                pct = int(min(92, (done_bytes / total_bytes) * 92)) if total_bytes > 0 else 50
                                emit_progress({
                                    'stage': 'download',
                                    'name': safe_name,
                                    'percent': pct,
                                    'done_mb': round(done_bytes / (1024 * 1024), 2),
                                    'total_mb': round(total_bytes / (1024 * 1024), 2),
                                    'speed_mbps': round(speed_mbps, 2),
                                })
                if job.cancel_requested:
                    return {}
                emit_progress({'stage': 'verify', 'name': safe_name, 'percent': 95})
                actual_sha = hasher.hexdigest().lower()
                if expected_sha and actual_sha != expected_sha:
                    raise RuntimeError(f'SHA256 mismatch: expected {expected_sha[:12]} got {actual_sha[:12]}')
                os.replace(part, dest)
                emit_log(f'[self-update] saved to {dest} (sha256={actual_sha[:16]})')
                recorded_from = _record_pre_update_version()
                if recorded_from:
                    emit_log(f'[self-update] recorded pre-update version: {recorded_from}')
                launched = False
                if launch and sys.platform == 'win32' and dest.suffix.lower() == '.exe':
                    from studio.core.procstream import clean_subprocess_env
                    creation_flags = (
                        getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
                        | getattr(subprocess, 'DETACHED_PROCESS', 0)
                    )
                    subprocess.Popen(
                        [str(dest)],
                        env=clean_subprocess_env(),
                        creationflags=creation_flags,
                        close_fds=True,
                    )
                    launched = True
                    emit_log(f'[self-update] launched installer {dest.name}')
                emit_progress({'stage': 'ready', 'name': safe_name, 'percent': 100})
                return {
                    'installerPath': str(dest),
                    'installerName': safe_name,
                    'sha256': actual_sha,
                    'launched': '1' if launched else '0',
                }
            finally:
                if part.exists():
                    try:
                        part.unlink()
                    except OSError:
                        pass

        job = ctx.jobs.start_callable('self-update', f'Update {safe_name}', _worker)
        return {'jobId': job.id, 'dryRun': dry_run}

    def app_launcher_state(ctx: ServerContext, params):
        """Expose the fixed data root and any legacy portable data for the UI."""
        from studio.paths import is_frozen, resolve_deps_dir
        if ctx.data_root_explicit:
            source = 'env'
        elif is_frozen():
            source = 'default'
        else:
            source = 'source-checkout'
        inherited = {
            'dependencies': resolve_deps_dir(ctx.data_root).is_dir(),
            'work': (ctx.data_root / 'work').is_dir(),
            'inputs': (ctx.data_root / 'inputs').is_dir(),
            'settings': (ctx.data_root / 'work' / 'gui-settings.json').is_file(),
        }
        frozen = is_frozen()
        suggested_data_root = ''
        if frozen:
            # Pre-APPDATA portable releases kept user data beside the executable.
            # Detect that layout only so the UI can explain how to reuse large
            # dependencies individually; the old root itself is never adopted.
            exe_dir = Path(sys.executable).resolve().parent
            markers = ('studio', 'pipeline', 'blender', 'bone_slots.py')
            legacy_markers = ('tools', 'build_bone_slot_map.py')
            portable_layout = any(
                base.joinpath(*markers).is_file() or base.joinpath(*legacy_markers).is_file()
                for base in (exe_dir, exe_dir / '_internal')
            )
            has_legacy_data = any(
                (exe_dir / name).exists()
                for name in ('dependencies', 'inputs', 'outputs', 'work', 'cache', 'reports')
            )
            if portable_layout and has_legacy_data and exe_dir.resolve() != ctx.data_root.resolve():
                suggested_data_root = str(exe_dir)
        return {
            'dataRoot': str(ctx.data_root),
            'source': source,
            'inherited': inherited,
            'frozen': frozen,
            'suggestedDataRoot': suggested_data_root,
        }


    def app_pick_directory(ctx: ServerContext, params):
        """Open a native folder picker without importing Qt."""
        import subprocess
        opts = params if isinstance(params, dict) else {}
        title = str(opts.get('title') or 'Select EFF Package Folder')
        default_dir = ctx.data_root / 'outputs' / 'exports'
        if not default_dir.is_dir():
            default_dir = ctx.data_root
        initial_raw = str(opts.get('initialDir') or '').strip()
        initial = Path(initial_raw) if initial_raw and Path(initial_raw).is_dir() else default_dir
        if sys.platform != 'win32':
            from studio.server import native_shell
            from studio.server.rpc import invalid_params
            try:
                return {'path': native_shell.pick_directory_linux(title, initial)}
            except native_shell.DialogUnavailableError as exc:
                raise invalid_params(str(exc)) from exc
        title = title.replace("'", "''")
        initial_esc = str(initial).replace("'", "''")
        ps_script = (
            "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
            "$d.AutoUpgradeEnabled = $true; "
            "$d.UseDescriptionForTitle = $true; "
            f"$d.Description = '{title}'; "
            f"$d.SelectedPath = '{initial_esc}'; "
            "if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { "
            "[Console]::Write($d.SelectedPath) }"
        )
        cp = subprocess.run(
            ['powershell.exe', '-NoProfile', '-STA', '-Command', ps_script],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=180,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        picked = cp.stdout.decode('utf-8', errors='replace').strip()
        return {'path': picked}

    def app_pick_file(ctx: ServerContext, params):
        """Open a native file picker without importing Qt."""
        import subprocess
        opts = params if isinstance(params, dict) else {}
        title = str(opts.get('title') or 'Select File')
        file_filter = str(opts.get('filter') or 'All files (*.*)|*.*')
        multiple = bool(opts.get('multiple'))
        initial_raw = str(opts.get('initialDir') or '').strip()
        initial = Path(initial_raw) if initial_raw and Path(initial_raw).is_dir() else ctx.data_root
        if sys.platform != 'win32':
            from studio.server import native_shell
            from studio.server.rpc import invalid_params
            try:
                paths = native_shell.pick_file_linux(title, initial, file_filter, multiple)
            except native_shell.DialogUnavailableError as exc:
                raise invalid_params(str(exc)) from exc
            return {'path': paths[0] if paths else '', 'paths': paths}
        title = title.replace("'", "''")
        file_filter = file_filter.replace("'", "''")
        initial_esc = str(initial).replace("'", "''")
        multi_line = "$d.Multiselect = $true; " if multiple else ""
        write_block = (
            "foreach ($f in $d.FileNames) { [Console]::WriteLine($f) }"
            if multiple
            else "[Console]::WriteLine($d.FileName)"
        )
        ps_script = (
            "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$d = New-Object System.Windows.Forms.OpenFileDialog; "
            f"{multi_line}"
            f"$d.Title = '{title}'; "
            f"$d.Filter = '{file_filter}'; "
            f"$d.InitialDirectory = '{initial_esc}'; "
            "if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { "
            f"{write_block} }}"
        )
        cp = subprocess.run(
            ['powershell.exe', '-NoProfile', '-STA', '-Command', ps_script],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=180,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        raw = cp.stdout.decode('utf-8', errors='replace')
        paths = [line.strip() for line in raw.splitlines() if line.strip()]
        return {'path': paths[0] if paths else '', 'paths': paths}

    def app_pick_save_file(ctx: ServerContext, params):
        """Open a native save-file picker without importing Qt."""
        import subprocess
        opts = params if isinstance(params, dict) else {}
        title = str(opts.get('title') or 'Export File')
        file_filter = str(opts.get('filter') or 'All files (*.*)|*.*')
        default_name = str(opts.get('defaultFileName') or opts.get('fileName') or '')
        initial_raw = str(opts.get('initialDir') or '').strip()
        desktop = Path.home() / 'Desktop'
        initial = Path(initial_raw) if initial_raw and Path(initial_raw).is_dir() else (desktop if desktop.is_dir() else ctx.data_root)
        if sys.platform != 'win32':
            from studio.server import native_shell
            from studio.server.rpc import invalid_params
            try:
                picked = native_shell.pick_save_file_linux(title, initial, file_filter, default_name)
            except native_shell.DialogUnavailableError as exc:
                raise invalid_params(str(exc)) from exc
            return {'path': picked}
        title = title.replace("'", "''")
        file_filter = file_filter.replace("'", "''")
        default_name = default_name.replace("'", "''")
        initial_esc = str(initial).replace("'", "''")
        ps_script = (
            "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$d = New-Object System.Windows.Forms.SaveFileDialog; "
            f"$d.Title = '{title}'; "
            f"$d.Filter = '{file_filter}'; "
            f"$d.InitialDirectory = '{initial_esc}'; "
            f"$d.FileName = '{default_name}'; "
            "$d.AddExtension = $true; "
            "$d.OverwritePrompt = $true; "
            "if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { "
            "[Console]::WriteLine($d.FileName) }"
        )
        cp = subprocess.run(
            ['powershell.exe', '-NoProfile', '-STA', '-Command', ps_script],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=180,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        picked = cp.stdout.decode('utf-8', errors='replace').strip().splitlines()
        return {'path': picked[0].strip() if picked else ''}

    def app_open_path(ctx: ServerContext, params):
        """Open a local directory or reveal a file in the desktop file manager."""
        import os
        import subprocess
        from studio.server.rpc import invalid_params
        if not isinstance(params, dict) or not params.get('path'):
            raise invalid_params('app.openPath requires "path"')
        target = Path(str(params['path']).strip())
        if not target.exists():
            target = target.parent
        if not target.exists():
            raise invalid_params(f'path not found: {params.get("path")}')
        resolved = target.resolve()
        if sys.platform == 'win32':
            if resolved.is_file():
                from studio.core.procstream import clean_subprocess_env
                # explorer.exe parses `/select,<path>` itself. A list argument
                # gets quoted as a whole when the path has spaces
                # (`"/select,C:\...\file"`), which explorer rejects; pass the
                # raw command line with only the path quoted.
                subprocess.Popen(
                    f'explorer.exe /select,"{resolved}"',
                    env=clean_subprocess_env(),
                )
            else:
                os.startfile(str(resolved))  # noqa: S606
        else:
            from studio.server import native_shell
            native_shell.open_target(resolved)
        return {'ok': True, 'path': str(resolved)}

    def app_cache_summary(ctx: ServerContext, params):
        from studio.core.cache_manager import cache_summary
        return cache_summary(ctx.data_root)

    def app_clear_cache(ctx: ServerContext, params):
        from studio.core.cache_manager import clear_cache_buckets
        buckets = params.get('buckets') if isinstance(params, dict) else None
        if buckets is not None and not isinstance(buckets, list):
            from studio.server.rpc import invalid_params
            raise invalid_params('app.clearCache "buckets" must be a list of bucket IDs')
        return clear_cache_buckets(ctx.data_root, [str(b) for b in buckets] if buckets else None)

    def app_changelog(ctx: ServerContext, params):
        """Return parsed versioned changelog sections from CHANGELOG.md."""
        del params
        from studio.core.changelog import normalize_version, parse_changelog
        candidates = [
            ctx.resource_root / 'CHANGELOG.md',
            Path(__file__).resolve().parents[3] / 'CHANGELOG.md',
        ]
        meipass = getattr(sys, '_MEIPASS', None)
        if meipass:
            candidates.insert(0, Path(meipass) / 'CHANGELOG.md')
        raw_text = ''
        for path in candidates:
            if path.is_file():
                try:
                    raw_text = path.read_text(encoding='utf-8-sig')
                    break
                except OSError:
                    continue
        sections = []
        for sec in parse_changelog(raw_text):
            if normalize_version(sec.version).lower() in {'unreleased', '未发布'}:
                continue
            if not sec.body.strip():
                continue
            sections.append({
                'version': sec.version,
                'date': sec.date,
                'body': sec.body,
            })
        seen_version = ''
        get_settings = getattr(ctx, 'settings', None)
        if callable(get_settings):
            try:
                seen_version = str(get_settings().get('changelog_seen_version') or '').strip()
            except (OSError, ValueError, TypeError):
                seen_version = ''
        return {
            'currentVersion': APP_VERSION,
            'seenVersion': seen_version,
            'sections': sections,
        }

    registry['app.info'] = app_info
    registry['app.changelog'] = app_changelog
    registry['app.shutdown'] = app_shutdown
    registry['app.setLanguage'] = app_set_language
    registry['app.checkUpdates'] = app_check_updates
    registry['app.downloadSelfUpdate'] = app_download_self_update
    registry['app.launcherState'] = app_launcher_state
    registry['app.pickDirectory'] = app_pick_directory
    registry['app.pickFile'] = app_pick_file
    registry['app.pickSaveFile'] = app_pick_save_file
    registry['app.openPath'] = app_open_path
    registry['app.cacheSummary'] = app_cache_summary
    registry['app.clearCache'] = app_clear_cache
    registry['fs.roots'] = fs_roots
