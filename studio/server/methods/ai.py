"""ai.* RPC methods: multi-provider catalog, OS keyring vault, models.dev sync, omp import, and AI diagnosis."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from studio.paths import Work
from studio.server.context import ServerContext
from studio.server.rpc import invalid_params


def _migrate_if_needed(ctx: ServerContext) -> None:
    try:
        from studio.ai.secrets import migrate_legacy_plaintext_key

        migrate_legacy_plaintext_key(
            ctx.settings(),
            ctx.merge_settings,
            data_root=ctx.data_root,
        )
    except Exception:
        pass


def register(registry: dict) -> None:

    def ai_providers(ctx: ServerContext, params):
        from studio.ai.providers import config_from_settings, list_provider_presets

        _migrate_if_needed(ctx)
        cfg = config_from_settings(ctx.settings(), data_root=ctx.data_root)
        return {
            'providers': list_provider_presets(),
            'current': {
                'provider': cfg.provider,
                'baseUrl': cfg.base_url,
                'model': cfg.model,
                'hasApiKey': bool(cfg.api_key),
                'reasoningEffort': cfg.reasoning_effort,
                'temperature': cfg.temperature,
                'maxRetries': cfg.max_retries,
            },
        }

    def ai_catalog(ctx: ServerContext, params):
        from studio.ai.catalog import load_ai_registry_state

        _migrate_if_needed(ctx)
        p = params if isinstance(params, dict) else {}
        return load_ai_registry_state(
            ctx.settings(),
            data_root=ctx.data_root,
            probe_keyring=bool(p.get('probeKeyring', False)),
        )

    def ai_save_provider(ctx: ServerContext, params):
        from studio.ai.catalog import (
            load_ai_registry_state,
            load_user_ai_config,
            save_user_ai_config,
        )
        from studio.ai.secrets import delete_provider_secret, set_provider_secret

        if not isinstance(params, dict) or not str(params.get('id') or '').strip():
            raise invalid_params('ai.saveProvider requires "id"')
        pid = str(params['id']).strip().lower()
        with ctx.lock_for('ai-config'):
            cfg = load_user_ai_config(ctx.data_root)
            entry = dict(cfg['providers'].get(pid) or {})
            if 'name' in params and params['name'] is not None:
                entry['name'] = str(params['name']).strip() or pid
            if 'protocol' in params and params['protocol']:
                entry['protocol'] = str(params['protocol']).strip()
            if 'toolsEnabled' in params:
                if not isinstance(params['toolsEnabled'], bool):
                    raise invalid_params('toolsEnabled must be a boolean')
                entry['toolsEnabled'] = params['toolsEnabled']
            if 'baseUrl' in params:
                entry['baseUrl'] = str(params['baseUrl'] or '').strip()
            if 'defaultModel' in params:
                entry['defaultModel'] = str(params['defaultModel'] or '').strip()
            if 'envVar' in params:
                entry['envVar'] = str(params['envVar'] or '').strip()
            if 'requiresApiKey' in params and params['requiresApiKey'] is not None:
                entry['requiresApiKey'] = bool(params['requiresApiKey'])
            if 'authMode' in params and str(params.get('authMode') or '').strip().lower() in ('account', 'api_key'):
                entry['authMode'] = str(params['authMode']).strip().lower()
            if 'headers' in params and isinstance(params['headers'], dict):
                entry['headers'] = {
                    str(k).strip(): str(v).strip()
                    for k, v in params['headers'].items()
                    if str(k).strip()
                }
            if 'customModels' in params and isinstance(params['customModels'], list):
                entry['customModels'] = [
                    dict(m) for m in params['customModels'] if isinstance(m, dict) and m.get('id')
                ]
            if params.get('isCustom'):
                entry['custom'] = True
            cfg['providers'][pid] = entry
            save_user_ai_config(cfg, ctx.data_root)

            secret_info = None
            if params.get('clearApiKey'):
                delete_provider_secret(pid, data_root=ctx.data_root)
                secret_info = {'stored': False, 'masked': ''}
            elif isinstance(params.get('apiKey'), str) and params['apiKey'].strip():
                secret_info = set_provider_secret(
                    pid, params['apiKey'].strip(), data_root=ctx.data_root
                )

        state = load_ai_registry_state(ctx.settings(), data_root=ctx.data_root)
        return {'ok': True, 'secret': secret_info, 'catalog': state}

    def ai_delete_provider(ctx: ServerContext, params):
        from studio.ai.catalog import (
            load_ai_registry_state,
            load_user_ai_config,
            save_user_ai_config,
        )
        from studio.ai.secrets import delete_provider_secret

        if not isinstance(params, dict) or not str(params.get('id') or '').strip():
            raise invalid_params('ai.deleteProvider requires "id"')
        pid = str(params['id']).strip().lower()
        with ctx.lock_for('ai-config'):
            cfg = load_user_ai_config(ctx.data_root)
            cfg['providers'].pop(pid, None)
            delete_provider_secret(pid, data_root=ctx.data_root)
            if (cfg['roles'].get('default') or {}).get('provider') == pid:
                cfg['roles']['default'] = {'provider': 'deepseek', 'model': 'deepseek-chat'}
            if (cfg['roles'].get('fast') or {}).get('provider') == pid:
                cfg['roles']['fast'] = {'provider': '', 'model': ''}
            save_user_ai_config(cfg, ctx.data_root)
        return {'ok': True, 'catalog': load_ai_registry_state(ctx.settings(), data_root=ctx.data_root)}

    def ai_save_roles(ctx: ServerContext, params):
        from studio.ai.catalog import (
            load_ai_registry_state,
            load_user_ai_config,
            save_user_ai_config,
        )

        if not isinstance(params, dict):
            raise invalid_params('ai.saveRoles expects an object')
        with ctx.lock_for('ai-config'):
            cfg = load_user_ai_config(ctx.data_root)
            roles = params.get('roles')
            if isinstance(roles, dict):
                for rname in ('default', 'fast'):
                    if isinstance(roles.get(rname), dict):
                        prev = dict(cfg['roles'].get(rname) or {})
                        prev['provider'] = str(roles[rname].get('provider') or '').strip().lower()
                        prev['model'] = str(roles[rname].get('model') or '').strip()
                        if 'effort' in roles[rname]:
                            prev['effort'] = str(roles[rname].get('effort') or '').strip().lower()
                        cfg['roles'][rname] = prev
            if params.get('reasoningEffort') in ('', 'off', 'on', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'):
                cfg['reasoningEffort'] = str(params['reasoningEffort'])
                if isinstance(cfg['roles'].get('default'), dict):
                    cfg['roles']['default']['effort'] = str(params['reasoningEffort'])
            if isinstance(params.get('temperature'), (int, float)):
                cfg['temperature'] = max(0.0, min(2.0, float(params['temperature'])))
            if isinstance(params.get('maxRetries'), int):
                cfg['maxRetries'] = max(1, min(6, int(params['maxRetries'])))
            save_user_ai_config(cfg, ctx.data_root)
        return {'ok': True, 'catalog': load_ai_registry_state(ctx.settings(), data_root=ctx.data_root)}

    def ai_sync_models_dev(ctx: ServerContext, params):
        from studio.ai.catalog import load_ai_registry_state, sync_models_dev

        res = sync_models_dev(ctx.data_root)
        return {
            **res,
            'catalog': load_ai_registry_state(ctx.settings(), data_root=ctx.data_root),
        }

    def ai_fetch_models(ctx: ServerContext, params):
        from studio.ai.catalog import fetch_remote_models, load_ai_registry_state

        if not isinstance(params, dict) or not str(params.get('id') or '').strip():
            raise invalid_params('ai.fetchModels requires "id"')
        pid = str(params['id']).strip().lower()
        res = fetch_remote_models(
            pid,
            base_url=str(params.get('baseUrl') or ''),
            protocol=str(params.get('protocol') or ''),
            api_key=str(params.get('apiKey') or ''),
            headers=params.get('headers') if isinstance(params.get('headers'), dict) else None,
            data_root=ctx.data_root,
        )
        return {
            **res,
            'catalog': load_ai_registry_state(ctx.settings(), data_root=ctx.data_root),
        }

    def ai_import_omp(ctx: ServerContext, params):
        from studio.ai.catalog import import_from_omp, load_ai_registry_state

        omp_dir = (params or {}).get('ompDir') if isinstance(params, dict) else None
        with ctx.lock_for('ai-config'):
            res = import_from_omp(omp_dir, data_root=ctx.data_root)
        return {
            **res,
            'catalog': load_ai_registry_state(ctx.settings(), data_root=ctx.data_root),
        }

    def ai_test_connection(ctx: ServerContext, params):
        from studio.ai.providers import config_from_settings, test_connection

        _migrate_if_needed(ctx)
        override = params if isinstance(params, dict) else {}
        cfg = config_from_settings(ctx.settings(), override, data_root=ctx.data_root)
        return test_connection(cfg, data_root=ctx.data_root)

    def ai_collect_context(ctx: ServerContext, params):
        from studio.ai.context import build_ai_context

        if not isinstance(params, dict) or not params.get('modDir'):
            raise invalid_params('ai.collectContext requires "modDir"')
        mod_path = Path(str(params['modDir']))
        report_path = params.get('reportPath')
        if not mod_path.is_dir():
            # Graceful fallback when a previously-finished dropped archive's staging
            # directory was already cleaned: surface any gaps recorded in reportPath
            # and signal modDirMissing so the UI can let the user re-select the source.
            report_gaps: dict[str, Any] | None = None
            if report_path and Path(str(report_path)).is_file():
                try:
                    rep = json.loads(Path(str(report_path)).read_text(encoding='utf-8-sig'))
                    if isinstance(rep, dict):
                        if isinstance(rep.get('actionable_gaps'), dict) and rep['actionable_gaps']:
                            report_gaps = rep['actionable_gaps']
                        else:
                            unmapped = list(rep.get('skipped_unmapped_components') or ())
                            unmod = list(rep.get('skipped_unmodified_targets') or ())
                            counts = {
                                'unmapped_components': len(unmapped),
                                'skipped_unmodified_targets': len(unmod),
                                'unknown_condition_variables': 0,
                                'always_hidden_draws': 0,
                                'uncovered_switch_components': 0,
                                'orphan_ini_draw_sections': 0,
                                'unresolved_textures': 0,
                                'downgraded_effects': 0,
                            }
                            report_gaps = {
                                'has_gaps': len(unmapped) > 0,
                                'summary_counts': counts,
                                'unmapped_components': [{'component_id': c} for c in unmapped],
                                'skipped_unmodified_targets': unmod,
                                'branch_and_draw_anomalies': {
                                    'unknown_condition_variables': [],
                                    'always_hidden_draws': [],
                                    'uncovered_switch_states': [],
                                    'orphan_ini_draw_sections': [],
                                    'dropped_shader_variants': [],
                                },
                                'unresolved_resources': {
                                    'unresolved_textures': [],
                                    'unused_buffers': [],
                                    'texture_warnings': [],
                                },
                                'downgraded_effects': [],
                            }
                except (OSError, ValueError):
                    report_gaps = None
            return {
                'modDir': str(mod_path),
                'modDirMissing': True,
                'officialPackage': '',
                'existingProfile': {},
                'gaps': report_gaps,
            }
        bundle = build_ai_context(
            mod_path,
            character=params.get('character'),
            official_package=params.get('officialPackage'),
            report_path=report_path,
            slot_map_path=params.get('slotMapPath'),
        )
        return {
            'modDir': bundle['mod_root'],
            'modDirMissing': False,
            'officialPackage': bundle['official_package'],
            'existingProfile': bundle['existing_profile'],
            'gaps': bundle['actionable_gaps'],
        }

    def ai_external_clis(ctx: ServerContext, _params):
        from studio.ai.external_cli import detect_external_clis

        settings = ctx.settings()
        raw_limits = settings.get('ai_diagnose_limits')
        saved_limits = dict(raw_limits) if isinstance(raw_limits, dict) else {}
        return {
            'clis': detect_external_clis(),
            'saved': {
                'mode': str(settings.get('ai_diagnose_mode') or 'api'),
                'cliId': str(settings.get('ai_external_cli_id') or ''),
                'model': str(settings.get('ai_external_cli_model') or ''),
                'customCommand': str(settings.get('ai_external_cli_command') or ''),
                'limits': saved_limits,
            },
        }

    def ai_diagnose(ctx: ServerContext, params):
        from studio.ai.external_cli import diagnose_mod_external_cli
        from studio.ai.providers import config_from_settings
        from studio.ai.usage import record_ai_usage
        from studio.core.characters import mod_stem

        _migrate_if_needed(ctx)
        if not isinstance(params, dict) or not params.get('modDir'):
            raise invalid_params('ai.diagnose requires "modDir"')
        mod_path = Path(str(params['modDir']))
        if not mod_path.is_dir():
            raise invalid_params(f'mod directory not found: {mod_path}')
        ext_cli = params.get('externalCli') if isinstance(params.get('externalCli'), dict) else None
        ext_cli_id = str(ext_cli.get('id') or '').strip().lower() if ext_cli else ''
        cfg = (
            config_from_settings(
                ctx.settings(),
                params.get('llm') if isinstance(params.get('llm'), dict) else None,
                data_root=ctx.data_root,
            )
            if not ext_cli_id
            else None
        )
        character = params.get('character')
        official_package = params.get('officialPackage')
        report_path = params.get('reportPath')
        slot_map_path = params.get('slotMapPath')
        user_note = str(params.get('userNote') or '')
        session_id = str(params.get('sessionId') or '')
        followup_question = str(params.get('followupQuestion') or '')
        language = str(params.get('language') or ctx.settings().get('language') or 'zh')
        cur_settings = ctx.settings()
        saved_limits = cur_settings.get('ai_diagnose_limits')
        limits_override: dict[str, Any] = dict(saved_limits) if isinstance(saved_limits, dict) else {}
        if isinstance(params.get('limits'), dict):
            limits_override.update(params['limits'])

        def _worker(job, emit_progress, emit_log) -> dict[str, str]:
            step_counter = {'n': 0}
            stream_buf: dict[str, Any] = {
                'thinking': [],
                'text': [],
                'last_flush': 0.0,
                'thinking_chars': 0,
                'last_prog_chars': 0,
            }

            def _flush_stream(force: bool = False) -> None:
                now = time.monotonic()
                if not force and (now - stream_buf['last_flush']) < 0.06:
                    return
                if stream_buf['thinking']:
                    chunk = ''.join(stream_buf['thinking'])
                    stream_buf['thinking'].clear()
                    ctx.notify('ai.stream', {
                        'jobId': job.id,
                        'kind': 'thinking',
                        'delta': chunk,
                    })
                if stream_buf['text']:
                    chunk = ''.join(stream_buf['text'])
                    stream_buf['text'].clear()
                    ctx.notify('ai.stream', {
                        'jobId': job.id,
                        'kind': 'text',
                        'delta': chunk,
                    })
                stream_buf['last_flush'] = now

            def _on_stream(ev: dict[str, Any]) -> None:
                kind = str(ev.get('kind') or '')
                if kind == 'thinking':
                    delta = str(ev.get('delta') or '')
                    if not delta:
                        return
                    stream_buf['thinking'].append(delta)
                    stream_buf['thinking_chars'] += len(delta)
                    _flush_stream(force=False)
                    if stream_buf['thinking_chars'] - stream_buf['last_prog_chars'] >= 120:
                        stream_buf['last_prog_chars'] = stream_buf['thinking_chars']
                        emit_progress({
                            'stage': 'ai_diagnose',
                            'step': 'thinking',
                            'name': f'Reasoning... ({stream_buf["thinking_chars"]} chars)',
                            'percent': min(88, 18 + step_counter['n'] * 10),
                        })
                elif kind == 'text':
                    delta = str(ev.get('delta') or '')
                    if not delta:
                        return
                    stream_buf['text'].append(delta)
                    _flush_stream(force=False)
                elif kind == 'tool_start':
                    _flush_stream(force=True)
                    tname = str(ev.get('toolName') or '')
                    if tname:
                        ctx.notify('ai.stream', {
                            'jobId': job.id,
                            'kind': 'tool_start',
                            'toolName': tname,
                        })
                elif kind == 'turn_start':
                    _flush_stream(force=True)
                    ctx.notify('ai.stream', {
                        'jobId': job.id,
                        'kind': 'turn_start',
                        'turn': int(ev.get('turn') or 1),
                    })

            def _on_event(ev: dict[str, Any]) -> None:
                _flush_stream(force=True)
                step_counter['n'] += 1
                msg = str(ev.get('message') or '')
                kind = str(ev.get('kind') or 'step')
                emit_log(f'[AI:{kind}] {msg}')
                emit_progress({
                    'stage': 'ai_diagnose',
                    'step': kind,
                    'name': msg,
                    'percent': min(92, 10 + step_counter['n'] * 12),
                })

            if ext_cli_id:
                result = diagnose_mod_external_cli(
                    mod_path,
                    ext_cli_id,
                    model=str(ext_cli.get('model') or ''),
                    custom_command=str(ext_cli.get('customCommand') or ''),
                    timeout_sec=int(ext_cli.get('timeoutSec') or 300),
                    character=character,
                    official_package=official_package,
                    report_path=report_path,
                    slot_map_path=slot_map_path,
                    user_note=user_note,
                    session_id=session_id,
                    followup_question=followup_question,
                    language=language,
                    on_event=_on_event,
                    on_stream=_on_stream,
                    cancel_check=lambda: bool(job.cancel_requested),
                )
            else:
                assert cfg is not None
                from studio.ai.assistant import diagnose_mod

                result = diagnose_mod(
                    mod_path,
                    cfg,
                    character=character,
                    official_package=official_package,
                    report_path=report_path,
                    slot_map_path=slot_map_path,
                    user_note=user_note,
                    session_id=session_id,
                    followup_question=followup_question,
                    language=language,
                    limits_override=limits_override or None,
                    settings=cur_settings,
                    resource_root=ctx.resource_root,
                    on_event=_on_event,
                    on_stream=_on_stream,
                    cancel_check=lambda: bool(job.cancel_requested),
                )
            _flush_stream(force=True)
            usage_meta = result.get('usage') if isinstance(result.get('usage'), dict) else {}
            if usage_meta and cfg is not None:
                try:
                    record_ai_usage(
                        ctx.data_root,
                        provider=str(result.get('provider') or cfg.provider),
                        model=str(result.get('model') or cfg.model),
                        mod_name=mod_path.name,
                        kind='followup' if followup_question else 'diagnose',
                        input_tokens=int(usage_meta.get('inputTokens', 0) or 0),
                        output_tokens=int(usage_meta.get('outputTokens', 0) or 0),
                        cache_read_tokens=int(usage_meta.get('cacheReadTokens', 0) or 0),
                        total_tokens=int(usage_meta.get('totalTokens', 0) or 0),
                        requests=int(usage_meta.get('requests', 0) or 0),
                        cost={
                            'totalCostUsd': usage_meta.get('costUsd', 0.0),
                            'totalCostCny': usage_meta.get('costCny', 0.0),
                            'priced': usage_meta.get('priced', False),
                        },
                    )
                except Exception:
                    pass
            out_dir = ctx.data_root / Work.DIAGNOSE
            out_dir.mkdir(parents=True, exist_ok=True)
            out_file = out_dir / f'{mod_stem(mod_path)}-proposal.json'
            encoded = json.dumps(result, ensure_ascii=False, indent=2)
            out_file.write_text(encoded, encoding='utf-8')
            emit_progress({
                'stage': 'ai_diagnose',
                'step': 'done',
                'name': 'AI diagnosis complete',
                'percent': 100,
            })
            return {
                'proposalPath': str(out_file),
                'resultJson': encoded,
            }

        job = ctx.jobs.start_callable(
            'ai-diagnose',
            f'AI Diagnose: {mod_path.name}',
            _worker,
        )
        return {'jobId': job.id}

    def ai_usage(ctx: ServerContext, _params):
        from studio.ai.usage import get_ai_usage_summary

        return get_ai_usage_summary(ctx.data_root)

    def ai_reset_usage(ctx: ServerContext, _params):
        from studio.ai.usage import reset_ai_usage

        return reset_ai_usage(ctx.data_root)

    def ai_deepseek_balance(ctx: ServerContext, params):
        from studio.ai.usage import fetch_deepseek_balance

        _migrate_if_needed(ctx)
        p = params if isinstance(params, dict) else {}
        return fetch_deepseek_balance(
            data_root=ctx.data_root,
            api_key=str(p.get('apiKey') or ''),
            base_url=str(p.get('baseUrl') or ''),
        )

    def _emit_ds_account(ctx: ServerContext, snapshot: dict[str, Any]) -> None:
        try:
            ctx.notify('ai.deepseekAccount', snapshot)
        except Exception:
            pass

    def ai_deepseek_account_status(ctx: ServerContext, params):
        from studio.ai.deepseek_account import get_deepseek_account_status

        _migrate_if_needed(ctx)
        p = params if isinstance(params, dict) else {}
        locale = str(p.get('locale') or ctx.settings().get('language') or 'zh_CN')
        return get_deepseek_account_status(
            data_root=ctx.data_root,
            fetch_details=bool(p.get('fetchDetails', False)),
            force_refresh=bool(p.get('forceRefresh', False)),
            locale=locale,
        )

    def ai_deepseek_account_sign_in(ctx: ServerContext, params):
        from studio.ai.catalog import load_user_ai_config, save_user_ai_config
        from studio.ai.deepseek_account import (
            fetch_deepseek_account_models,
            get_deepseek_account_status,
            start_deepseek_sign_in,
        )

        _migrate_if_needed(ctx)
        p = params if isinstance(params, dict) else {}
        locale = str(p.get('locale') or ctx.settings().get('language') or 'zh_CN')
        open_browser = bool(p.get('openBrowser', True))

        def _on_signed_in() -> None:
            with ctx.lock_for('ai-config'):
                cfg = load_user_ai_config(ctx.data_root)
                ds_entry = dict(cfg['providers'].get('deepseek') or {})
                ds_entry['authMode'] = 'account'
                acc_models = fetch_deepseek_account_models(data_root=ctx.data_root)
                if acc_models.get('ok') and acc_models.get('models'):
                    ds_entry['remoteModels'] = list(acc_models['models'])
                cfg['providers']['deepseek'] = ds_entry
                # Ensure default role points to a usable DeepSeek account model if currently on deepseek.
                def_role = dict(cfg['roles'].get('default') or {})
                if not def_role.get('provider') or def_role.get('provider') == 'deepseek':
                    available_ids = [m['id'] for m in (ds_entry.get('remoteModels') or []) if isinstance(m, dict) and m.get('id')]
                    if available_ids and def_role.get('model') not in available_ids:
                        def_role['provider'] = 'deepseek'
                        def_role['model'] = 'deepseek-flash' if 'deepseek-flash' in available_ids else available_ids[0]
                        cfg['roles']['default'] = def_role
                save_user_ai_config(cfg, ctx.data_root)
            # Hydrate profile & wallets right after sign-in so the push event carries full details.
            status_full = get_deepseek_account_status(
                data_root=ctx.data_root,
                fetch_details=True,
                force_refresh=True,
                locale=locale,
            )
            _emit_ds_account(ctx, status_full)

        return start_deepseek_sign_in(
            data_root=ctx.data_root,
            locale=locale,
            open_browser=open_browser,
            on_update=lambda snap: _emit_ds_account(ctx, snap),
            on_signed_in=_on_signed_in,
        )

    def ai_deepseek_account_cancel_sign_in(ctx: ServerContext, params):
        from studio.ai.deepseek_account import cancel_deepseek_sign_in

        p = params if isinstance(params, dict) else {}
        return cancel_deepseek_sign_in(
            attempt_id=str(p.get('attemptId') or ''),
            data_root=ctx.data_root,
            on_update=lambda snap: _emit_ds_account(ctx, snap),
        )

    def ai_deepseek_account_sign_out(ctx: ServerContext, params):
        from studio.ai.catalog import (
            load_ai_registry_state,
            load_user_ai_config,
            save_user_ai_config,
        )
        from studio.ai.deepseek_account import sign_out_deepseek_account

        p = params if isinstance(params, dict) else {}
        locale = str(p.get('locale') or ctx.settings().get('language') or 'zh_CN')
        status = sign_out_deepseek_account(
            data_root=ctx.data_root,
            locale=locale,
            on_update=lambda snap: _emit_ds_account(ctx, snap),
        )
        with ctx.lock_for('ai-config'):
            cfg = load_user_ai_config(ctx.data_root)
            ds_entry = dict(cfg['providers'].get('deepseek') or {})
            if ds_entry.get('authMode') == 'account':
                ds_entry['authMode'] = 'api_key'
                cfg['providers']['deepseek'] = ds_entry
                save_user_ai_config(cfg, ctx.data_root)
        return {
            **status,
            'catalog': load_ai_registry_state(ctx.settings(), data_root=ctx.data_root),
        }

    registry['ai.providers'] = ai_providers
    registry['ai.catalog'] = ai_catalog
    registry['ai.saveProvider'] = ai_save_provider
    registry['ai.deleteProvider'] = ai_delete_provider
    registry['ai.saveRoles'] = ai_save_roles
    registry['ai.syncModelsDev'] = ai_sync_models_dev
    registry['ai.fetchModels'] = ai_fetch_models
    registry['ai.importOmp'] = ai_import_omp
    registry['ai.testConnection'] = ai_test_connection
    registry['ai.collectContext'] = ai_collect_context
    registry['ai.externalClis'] = ai_external_clis
    registry['ai.diagnose'] = ai_diagnose
    registry['ai.usage'] = ai_usage
    registry['ai.resetUsage'] = ai_reset_usage
    registry['ai.deepseekBalance'] = ai_deepseek_balance
    registry['ai.deepseekAccountStatus'] = ai_deepseek_account_status
    registry['ai.deepseekAccountSignIn'] = ai_deepseek_account_sign_in
    registry['ai.deepseekAccountCancelSignIn'] = ai_deepseek_account_cancel_sign_in
    registry['ai.deepseekAccountSignOut'] = ai_deepseek_account_sign_out
