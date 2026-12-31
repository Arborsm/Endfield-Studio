"""ecosystem.* RPC methods: unified multi-ecosystem status, runtime toggle, launcher, mods, convert."""
from __future__ import annotations

from pathlib import Path

from studio.core.mod_profiles import character_key
from studio.ecosystems.registry import all_adapters, get_adapter, probe_all_runtimes
from studio.server.context import ServerContext
from studio.server.rpc import invalid_params


def _require_eco(params: object) -> str:
    if not isinstance(params, dict) or not params.get('ecosystem'):
        raise invalid_params('ecosystem parameter is required ("efmi", "eff", or "bem")')
    return str(params['ecosystem']).strip().lower()


def register(registry: dict) -> None:

    def ecosystem_list(ctx: ServerContext, params):
        del ctx, params
        return {
            'ecosystems': [
                {
                    'id': a.id,
                    'displayName': a.display_name,
                    'capabilities': a.capabilities().to_dict(),
                }
                for a in all_adapters()
            ]
        }

    def ecosystem_status(ctx: ServerContext, params):
        if isinstance(params, dict) and params.get('ecosystem'):
            try:
                adapter = get_adapter(str(params['ecosystem']))
            except ValueError as exc:
                raise invalid_params(str(exc)) from exc
            status = adapter.probe_runtime(ctx).to_dict()
            status['capabilities'] = adapter.capabilities().to_dict()
            status['displayName'] = adapter.display_name
            return {'status': status}
        return probe_all_runtimes(ctx)

    def ecosystem_toggle_runtime(ctx: ServerContext, params):
        eco = _require_eco(params)
        if not isinstance(params, dict) or not isinstance(params.get('enabled'), bool):
            raise invalid_params('ecosystem.toggleRuntime requires boolean "enabled"')
        try:
            adapter = get_adapter(eco)
            status = adapter.toggle_runtime(ctx, params['enabled']).to_dict()
        except (ValueError, FileNotFoundError, RuntimeError) as exc:
            raise invalid_params(str(exc)) from exc
        status['capabilities'] = adapter.capabilities().to_dict()
        status['displayName'] = adapter.display_name
        ctx.notify('ecosystem.status.changed', probe_all_runtimes(ctx))
        return {'status': status}

    def ecosystem_launch_game(ctx: ServerContext, params):
        args = params if isinstance(params, dict) else {}
        mode = str(args.get('mode') or 'efmi').strip().lower()
        dry_run = bool(args.get('dryRun'))
        if mode in ('vanilla', 'efmi'):
            from studio.ecosystems.efmi.launcher import launch_game
            try:
                return launch_game(ctx, mode=mode, dry_run=dry_run)
            except (ValueError, FileNotFoundError) as exc:
                raise invalid_params(str(exc)) from exc
        if mode == 'bem':
            import subprocess
            from studio.ecosystems.bem.runtime import detect_be_launcher
            exe = detect_be_launcher(ctx)
            if exe is None:
                raise invalid_params('Better Endfield launcher not found; configure be_launcher_path in settings')
            if dry_run:
                return {'ok': True, 'mode': 'bem', 'command': [str(exe)], 'cwd': str(exe.parent), 'dryRun': True}
            from studio.core.procstream import clean_subprocess_env
            proc = subprocess.Popen([str(exe)], cwd=str(exe.parent), env=clean_subprocess_env())
            return {'ok': True, 'mode': 'bem', 'pid': proc.pid, 'command': [str(exe)], 'cwd': str(exe.parent)}
        raise invalid_params(f'unsupported launch mode: {mode}')

    def ecosystem_mods_scan(ctx: ServerContext, params):
        eco = _require_eco(params)
        force = bool(params.get('force')) if isinstance(params, dict) else False
        try:
            adapter = get_adapter(eco)
            return adapter.scan_mods(ctx, force=force)
        except (ValueError, FileNotFoundError) as exc:
            raise invalid_params(str(exc)) from exc

    def ecosystem_mods_toggle(ctx: ServerContext, params):
        eco = _require_eco(params)
        if not isinstance(params, dict) or not params.get('modId') or not isinstance(params.get('enabled'), bool):
            raise invalid_params('ecosystem.mods.toggle requires "ecosystem", "modId", and boolean "enabled"')
        in_active = bool(params.get('inActiveDir', True))
        exclusive = bool(params.get('exclusive'))
        mod_id = str(params['modId'])
        enabled = params['enabled']
        try:
            adapter = get_adapter(eco)
            if exclusive and enabled and eco != 'bem':
                scan = adapter.scan_mods(ctx, force=False)
                entries = (scan or {}).get('entries') or []
                target = next((e for e in entries if str(e.get('id') or e.get('name') or '') == mod_id), None)
                tchar = character_key(target or {})
                if tchar:
                    if eco == 'eff':
                        from studio.core.mod_library.activation import deactivate_mod_to_library
                        from studio.core.mod_library.service import LIBRARY_MUTATION_LOCK, resolve_plugin_dir

                        with LIBRARY_MUTATION_LOCK:
                            plugin = resolve_plugin_dir(ctx, None)
                            for e in entries:
                                eid = str(e.get('id') or e.get('name') or '')
                                if eid and eid != mod_id and e.get('enabled') and character_key(e) == tchar:
                                    try:
                                        deactivate_mod_to_library(plugin, eid, data_root=ctx.data_root)
                                    except (OSError, ValueError, RuntimeError) as exc:
                                        ctx.log_warning('ecosystem.mods.toggle', f'exclusive disable {eco}/{eid}: {exc}')
                    elif eco == 'efmi':
                        from studio.ecosystems.efmi.library import set_efmi_mod_enabled

                        for e in entries:
                            eid = str(e.get('id') or e.get('name') or '')
                            if eid and eid != mod_id and e.get('enabled') and character_key(e) == tchar:
                                try:
                                    set_efmi_mod_enabled(ctx, eid, False)
                                except (OSError, ValueError, RuntimeError) as exc:
                                    ctx.log_warning('ecosystem.mods.toggle', f'exclusive disable {eco}/{eid}: {exc}')
                    else:
                        for e in entries:
                            eid = str(e.get('id') or e.get('name') or '')
                            if eid and eid != mod_id and e.get('enabled') and character_key(e) == tchar:
                                try:
                                    adapter.set_mod_enabled(ctx, eid, False, in_active_dir=bool(e.get('in_active_dir', True)))
                                except (OSError, ValueError, RuntimeError) as exc:
                                    ctx.log_warning('ecosystem.mods.toggle', f'exclusive disable {eco}/{eid}: {exc}')
            if eco == 'eff':
                return adapter.set_mod_enabled(
                    ctx, mod_id, enabled, in_active_dir=in_active, exclusive=exclusive
                )
            return adapter.set_mod_enabled(ctx, mod_id, enabled, in_active_dir=in_active)
        except (ValueError, FileNotFoundError, RuntimeError) as exc:
            raise invalid_params(str(exc)) from exc

    def ecosystem_mods_delete(ctx: ServerContext, params):
        eco = _require_eco(params)
        if not isinstance(params, dict) or not params.get('modId') or params.get('confirm') is not True:
            raise invalid_params('ecosystem.mods.delete requires "ecosystem", "modId", and "confirm": true')
        in_active = bool(params.get('inActiveDir', True))
        try:
            adapter = get_adapter(eco)
            return adapter.delete_mod(ctx, str(params['modId']), in_active_dir=in_active)
        except (ValueError, FileNotFoundError, RuntimeError) as exc:
            raise invalid_params(str(exc)) from exc

    def ecosystem_mods_import(ctx: ServerContext, params):
        eco = _require_eco(params)
        if not isinstance(params, dict) or not params.get('sourcePath'):
            raise invalid_params('ecosystem.mods.import requires "ecosystem" and "sourcePath"')
        source = Path(str(params['sourcePath']))
        if not source.exists():
            raise invalid_params(f'import source not found: {source}')
        overwrite = bool(params.get('overwrite'))
        try:
            adapter = get_adapter(eco)
            return adapter.import_mod(ctx, source, overwrite=overwrite)
        except (ValueError, FileNotFoundError, RuntimeError) as exc:
            raise invalid_params(str(exc)) from exc

    def ecosystem_bem_save_selection(ctx: ServerContext, params):
        if not isinstance(params, dict) or not params.get('packageId'):
            raise invalid_params('ecosystem.bem.saveSelection requires "packageId"')
        from studio.ecosystems.bem.library import save_bem_mod_selection, scan_bem_library
        res = save_bem_mod_selection(
            ctx,
            str(params['packageId']),
            appearance=params.get('appearance') if isinstance(params.get('appearance'), str) else None,
            options=params.get('options') if isinstance(params.get('options'), str) else None,
            driver_hotkeys=params.get('driverHotkeys') if isinstance(params.get('driverHotkeys'), str) else None,
        )
        scan = scan_bem_library(ctx, force=False)
        ctx.notify('ecosystem.mods.changed', {'ecosystem': 'bem', 'scan': scan})
        return {**res, 'scan': scan}

    def ecosystem_convert(ctx: ServerContext, params):
        eco = _require_eco(params)
        if not isinstance(params, dict):
            raise invalid_params('ecosystem.convert expects an object')
        try:
            adapter = get_adapter(eco)
            cmd = adapter.build_convert_command(ctx, params)
        except ValueError as exc:
            raise invalid_params(str(exc)) from exc
        if cmd is None:
            raise invalid_params(f'ecosystem "{eco}" does not support conversion')
        if params.get('dryRun'):
            return {'command': cmd, 'ecosystem': eco, 'dryRun': True}
        label = Path(str(params.get('modDir') or 'mod')).name
        job_kind = 'bem-convert' if eco == 'bem' else 'convert'
        job = ctx.jobs.start(job_kind, cmd, cwd=ctx.resource_root, label=label)
        return {'jobId': job.id, 'ecosystem': eco}

    def ecosystem_drop(ctx: ServerContext, params):
        """Classify dropped paths across EFF / EFMI / BEM and route according to active ecosystem."""
        if not isinstance(params, dict) or not isinstance(params.get('paths'), list):
            raise invalid_params('ecosystem.drop requires a "paths" list')
        target_eco = str(params.get('ecosystem') or 'eff').strip().lower()
        import shutil
        from studio.core.mod_library.drop import classify_and_prepare_drop, find_staged_root
        staging_root = ctx.data_root / 'inputs' / 'efmi-mods' / '_staging'
        staging_root.mkdir(parents=True, exist_ok=True)
        outcomes = []
        total_paths = len(params['paths'])

        def notify(path: Path, index: int, phase: str, bytes_done: int = 0, bytes_total: int = 0) -> None:
            try:
                ctx.notify('drop.progress', {
                    'path': str(path),
                    'name': path.name,
                    'index': index,
                    'total': total_paths,
                    'phase': phase,
                    'bytesDone': bytes_done,
                    'bytesTotal': bytes_total,
                })
            except Exception:  # noqa: BLE001 - Broad catch: progress notification must never abort drop loop
                pass

        for index, raw in enumerate(params['paths'], 1):
            src_path = Path(str(raw))
            if not src_path.exists():
                outcomes.append({'path': str(raw), 'kind': 'missing'})
                continue
            notify(src_path, index, 'scan')

            def progress(phase: str, done: int, total: int, _src: Path = src_path, _index: int = index) -> None:
                notify(_src, _index, phase, done, total)

            try:
                kind, targets, reason = classify_and_prepare_drop(src_path, staging_root, progress=progress)
            except Exception as exc:  # noqa: BLE001 - Broad catch: isolate per-path drop classification failure
                outcomes.append({'path': str(src_path), 'kind': 'error', 'error': str(exc)[:200]})
                notify(src_path, index, 'error')
                continue

            if kind in ('bem', 'bem_bundle'):
                notify(src_path, index, 'import')
                try:
                    res = get_adapter('bem').import_mod(ctx, src_path)
                    outcomes.append({'path': str(src_path), 'kind': kind, 'imported': res.get('imported', [])})
                except Exception as exc:  # noqa: BLE001 - Broad catch: isolate per-path BEM import failure
                    outcomes.append({'path': str(src_path), 'kind': 'error', 'error': str(exc)[:200]})
            elif kind == 'eff':
                notify(src_path, index, 'import')
                eff_target = targets[0] if targets else src_path
                staged_root = find_staged_root(eff_target, staging_root) if targets else None
                try:
                    res = get_adapter('eff').import_mod(
                        ctx, eff_target, move_source=staged_root is not None
                    )
                    outcomes.append({'path': str(src_path), 'kind': 'eff', 'imported': res.get('imported', [])})
                except Exception as exc:  # noqa: BLE001 - Broad catch: isolate per-path EFF import failure
                    outcomes.append({'path': str(src_path), 'kind': 'error', 'error': str(exc)[:200]})
                finally:
                    if staged_root is not None and staged_root.exists():
                        shutil.rmtree(staged_root, ignore_errors=True)
            elif kind == 'efmi':
                if target_eco == 'efmi':
                    notify(src_path, index, 'import')
                    staged_root = find_staged_root(targets[0], staging_root) if targets else None
                    import_src = staged_root if staged_root is not None else (targets[0] if len(targets) == 1 else src_path)
                    try:
                        res = get_adapter('efmi').import_mod(
                            ctx, import_src, move_source=staged_root is not None
                        )
                        outcomes.append({'path': str(src_path), 'kind': 'efmi_imported', 'imported': res.get('imported', [])})
                    except Exception as exc:  # noqa: BLE001 - Broad catch: isolate per-path EFMI import failure
                        outcomes.append({'path': str(src_path), 'kind': 'error', 'error': str(exc)[:200]})
                    finally:
                        if staged_root is not None and staged_root.exists():
                            shutil.rmtree(staged_root, ignore_errors=True)
                else:
                    outcomes.append({
                        'path': str(src_path),
                        'kind': 'efmi',
                        'staged': [str(t) for t in targets],
                        'targetEcosystem': target_eco,
                    })
            else:
                outcomes.append({'path': str(src_path), 'kind': 'unknown', 'reason': reason or 'not_mod_dir'})
            notify(src_path, index, 'done')

        return {'outcomes': outcomes, 'ecosystem': target_eco}

    registry['ecosystem.list'] = ecosystem_list
    registry['ecosystem.status'] = ecosystem_status
    registry['ecosystem.toggleRuntime'] = ecosystem_toggle_runtime
    registry['ecosystem.launchGame'] = ecosystem_launch_game
    registry['ecosystem.mods.scan'] = ecosystem_mods_scan
    registry['ecosystem.mods.toggle'] = ecosystem_mods_toggle
    registry['ecosystem.mods.delete'] = ecosystem_mods_delete
    registry['ecosystem.mods.import'] = ecosystem_mods_import
    registry['ecosystem.bem.saveSelection'] = ecosystem_bem_save_selection
    registry['ecosystem.convert'] = ecosystem_convert
    registry['ecosystem.drop'] = ecosystem_drop
