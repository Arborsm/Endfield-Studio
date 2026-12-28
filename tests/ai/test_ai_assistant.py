"""Tests for the in-app Pydantic AI diagnostic assistant, provider presets, and RPCs."""
from __future__ import annotations

import io
import json
import struct
import tempfile
import unittest
from pathlib import Path

from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from studio.ai.assistant import diagnose_mod
from studio.ai.providers import LlmConfig, config_from_settings, list_provider_presets
from studio.server.context import ServerContext
from studio.server.methods import build_registry


def _create_sample_mod(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / 'Buffers').mkdir(exist_ok=True)
    (root / 'Textures').mkdir(exist_ok=True)
    (root / 'Buffers' / 'c2.ib').write_bytes(struct.pack('<6I', 0, 1, 2, 2, 1, 3))
    (root / 'Textures' / 'body_d.dds').write_bytes(b'DDS ' + b'\x00' * 124)
    (root / 'mod.ini').write_text(
        """\
[Constants]
global $object_guid = 1

[TextureOverride_EntryPoint_Component2]
hash = cb71c5cd
match_index_count = 21849
handling = skip
run = CommandList_Draw_C2

[CommandList_Draw_C2]
ib = Resource_IB
vb0 = Resource_Pos
if $unmapped_var == 1
    drawindexed = 6, 0, 0
endif

[Resource_IB]
type = Buffer
format = DXGI_FORMAT_R32_UINT
filename = Buffers/c2.ib

[Resource_Pos]
type = Buffer
stride = 40
filename = Buffers/c2.ib

[Resource_BodyD]
filename = Textures/body_d.dds
""",
        encoding='utf-8',
    )


class AiAssistantTests(unittest.TestCase):
    def test_keyless_provider_needs_more_than_preset_defaults(self):
        from studio.ai.catalog import load_ai_registry_state, load_user_ai_config, save_user_ai_config

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)

            def ollama():
                state = load_ai_registry_state(data_root=root)
                return next(p for p in state['providers'] if p['id'] == 'ollama')

            preset = ollama()
            self.assertTrue(preset['baseUrl'])
            self.assertTrue(preset['models'])
            self.assertFalse(preset['configured'])
            cfg = load_user_ai_config(root)
            cfg['providers']['ollama'] = {'baseUrl': preset['baseUrl']}
            save_user_ai_config(cfg, root)
            self.assertTrue(ollama()['configured'])
            cfg['providers'].clear()
            cfg['roles']['fast'] = {'provider': 'ollama', 'model': preset['defaultModel']}
            save_user_ai_config(cfg, root)
            self.assertTrue(ollama()['configured'])
            cfg['providers']['ollama'] = {'baseUrl': ''}
            save_user_ai_config(cfg, root)
            self.assertFalse(ollama()['configured'])

    def test_provider_presets_include_deepseek_and_common_vendors(self):
        presets = list_provider_presets()
        ids = {p['id'] for p in presets}
        for expected in ('deepseek', 'openai', 'anthropic', 'google', 'openrouter', 'dashscope', 'ollama', 'custom'):
            self.assertIn(expected, ids)
        with tempfile.TemporaryDirectory() as td:
            cfg = config_from_settings(
                {'ai_provider': 'deepseek', 'ai_api_key': 'sk-test'},
                data_root=Path(td),
            )
            self.assertEqual(cfg.provider, 'deepseek')
            self.assertEqual(cfg.model, 'deepseek-chat')
            self.assertEqual(cfg.base_url, 'https://api.deepseek.com')

    def test_diagnose_mod_runs_tools_and_retries_on_validation_error(self):
        with tempfile.TemporaryDirectory() as td:
            mod_root = Path(td) / 'sample_mod'
            _create_sample_mod(mod_root)

            call_state = {'step': 0}

            def _mock_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
                call_state['step'] += 1
                output_tool_name = info.output_tools[0].name
                if call_state['step'] == 1:
                    # Step 1: call read-only context tool.
                    return ModelResponse(
                        parts=[ToolCallPart('get_conversion_context', {})]
                    )
                if call_state['step'] == 2:
                    # Step 2: intentionally emit an invalid EFFMAT key so output_validator triggers ModelRetry!
                    return ModelResponse(
                        parts=[
                            ToolCallPart(
                                output_tool_name,
                                {
                                    'summary': 'Attempt 1 with forbidden EFFMAT key',
                                    'findings': ['Invalid key test'],
                                    'supplement': {
                                        'material_decisions': [
                                            {
                                                'component': 2,
                                                'source_index': 0,
                                                'textures': {'Diffuse': 'Resource_BodyD'},
                                                'material_props': {'linear._BaseMap': 1},
                                            }
                                        ]
                                    },
                                },
                            )
                        ]
                    )
                # Step 3: self-corrected valid supplement after receiving ModelRetry error.
                return ModelResponse(
                    parts=[
                        ToolCallPart(
                            output_tool_name,
                            {
                                'summary': 'Fixed unknown variable and bound Diffuse texture',
                                'findings': ['Added switch domain for $unmapped_var'],
                                'supplement': {
                                    'parse': {
                                        'switch_domains': {
                                            '$unmapped_var': {
                                                'values': [0, 1],
                                                'default': 1,
                                                'label': '部件开关',
                                            }
                                        }
                                    },
                                    'material_decisions': [
                                        {
                                            'component': 2,
                                            'source_index': 0,
                                            'textures': {'Diffuse': 'Resource_BodyD'},
                                            'material_props': {'float._Cutoff': 0.5},
                                        }
                                    ],
                                },
                            },
                        )
                    ]
                )

            events: list[dict] = []
            result = diagnose_mod(
                mod_root,
                LlmConfig(provider='deepseek', api_key='sk-fake', model='deepseek-chat'),
                on_event=events.append,
                model_override=FunctionModel(_mock_model),
            )

            self.assertEqual(call_state['step'], 3)
            self.assertTrue(result['validation']['valid'])
            self.assertEqual(result['validation']['before_after']['unknown_variables']['after'], [])
            self.assertIn('validation_retry', [e['kind'] for e in events])
            self.assertIn('validated', [e['kind'] for e in events])

    def test_rpc_endpoints_providers_context_and_profile_validate(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mod_root = root / 'sample_mod'
            _create_sample_mod(mod_root)
            buf = io.BytesIO()
            ctx = ServerContext(root, root, buf)
            registry = build_registry()

            self.assertIn('ai.providers', registry)
            self.assertIn('ai.testConnection', registry)
            self.assertIn('ai.collectContext', registry)
            self.assertIn('ai.diagnose', registry)
            self.assertIn('profile.validate', registry)

            prov_res = registry['ai.providers'](ctx, None)
            self.assertGreaterEqual(len(prov_res['providers']), 8)

            ctx_res = registry['ai.collectContext'](ctx, {'modDir': str(mod_root)})
            self.assertTrue(ctx_res['gaps']['has_gaps'])
            self.assertIn(
                '$unmapped_var',
                ctx_res['gaps']['branch_and_draw_anomalies']['unknown_condition_variables'],
            )

            val_res = registry['profile.validate'](
                ctx,
                {
                    'modDir': str(mod_root),
                    'supplement': {
                        'parse': {
                            'switch_domains': {
                                '$unmapped_var': {'values': [0, 1], 'default': 1},
                            }
                        }
                    },
                },
            )
            self.assertTrue(val_res['valid'])

    def test_os_keyring_secret_vault_migration_and_env_ref(self):
        import os
        from studio.ai.secrets import (
            delete_provider_secret,
            get_provider_secret,
            keyring_status,
            migrate_legacy_plaintext_key,
            set_provider_secret,
        )

        with tempfile.TemporaryDirectory() as td:
            data_root = Path(td)
            status = keyring_status()
            self.assertIn(status['backend'], ('os-keyring', 'local-vault-fallback'))

            stored = set_provider_secret('test_prov_x', 'sk-secret-12345678', data_root=data_root)
            self.assertTrue(stored['stored'])
            self.assertEqual(stored['masked'], 'sk-s••••5678')

            val, src, _det = get_provider_secret('test_prov_x', data_root=data_root)
            self.assertEqual(val, 'sk-secret-12345678')
            self.assertIn(src, ('keyring', 'vault'))

            # Test $ENV_VAR interpolation syntax (omp style).
            old_env = os.environ.get('UNITTEST_AI_KEY')
            os.environ['UNITTEST_AI_KEY'] = 'sk-from-env-9999'
            try:
                set_provider_secret('test_prov_env', '$UNITTEST_AI_KEY', data_root=data_root)
                val_env, src_env, det_env = get_provider_secret('test_prov_env', data_root=data_root)
                self.assertEqual(val_env, 'sk-from-env-9999')
                self.assertEqual(src_env, 'env')
                self.assertIn('UNITTEST_AI_KEY', det_env)
            finally:
                delete_provider_secret('test_prov_env', data_root=data_root)
                if old_env is None:
                    os.environ.pop('UNITTEST_AI_KEY', None)
                else:
                    os.environ['UNITTEST_AI_KEY'] = old_env

            # Test legacy gui-settings plaintext key migration.
            scrubbed: list[dict] = []
            migrated = migrate_legacy_plaintext_key(
                {'ai_provider': 'test_prov_leg', 'ai_api_key': 'sk-legacy-abcd'},
                scrubbed.append,
                data_root=data_root,
            )
            self.assertTrue(migrated)
            self.assertEqual(scrubbed, [{'ai_api_key': ''}])
            val_leg, _s, _d = get_provider_secret('test_prov_leg', data_root=data_root)
            self.assertEqual(val_leg, 'sk-legacy-abcd')

            delete_provider_secret('test_prov_x', data_root=data_root)
            delete_provider_secret('test_prov_leg', data_root=data_root)

    def test_catalog_genai_prices_omp_import_and_vault_isolation(self):
        from studio.ai.catalog import import_from_omp, load_ai_registry_state
        from studio.ai.secrets import delete_provider_secret

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data_root = root / 'data'
            omp_dir = root / '.omp' / 'agent'
            omp_dir.mkdir(parents=True)
            (omp_dir / 'models.yml').write_text(
                """\
providers:
  my-relay:
    baseUrl: https://relay.example.com/v1
    api: openai-completions
    apiKey: sk-relay-secret-9876
    headers:
      X-Gateway: endfield
    models:
      - id: deepseek-v4-flash
        name: DeepSeek V4.1 Flash (Relay)
        contextWindow: 1000000
        cost:
          input: 0.15
          output: 0.6
""",
                encoding='utf-8',
            )
            (omp_dir / 'config.yml').write_text(
                """\
modelRoles:
  default: my-relay/deepseek-v4-flash:high
""",
                encoding='utf-8',
            )

            try:
                imp = import_from_omp(omp_dir, data_root=data_root)
                self.assertTrue(imp['ok'], msg=imp.get('error'))
                self.assertIn('my-relay', imp['importedProviders'])
                self.assertEqual(imp['importedModels'], 1)
                self.assertEqual(imp['importedRole'], 'my-relay/deepseek-v4-flash:high')

                # Ensure ai-providers.json NEVER stores plaintext API keys!
                raw_cfg = (data_root / 'work' / 'config' / 'ai' / 'ai-providers.json').read_text(encoding='utf-8')
                self.assertNotIn('sk-relay-secret-9876', raw_cfg)

                state = load_ai_registry_state(data_root=data_root)
                self.assertEqual(
                    state['roles']['default'],
                    {'provider': 'my-relay', 'model': 'deepseek-v4-flash', 'effort': 'high'},
                )
                self.assertEqual(state['reasoningEffort'], 'high')
                self.assertGreater(state['genaiPricesCount'], 50)

                relay = next(p for p in state['providers'] if p['id'] == 'my-relay')
                self.assertTrue(relay['hasApiKey'])
                self.assertEqual(relay['apiKeyMasked'], 'sk-r••••9876')
                self.assertEqual(relay['headers'], {'X-Gateway': 'endfield'})

                ds = next(p for p in state['providers'] if p['id'] == 'deepseek')
                self.assertTrue(any('deepseek' in m['id'] for m in ds['models']))

                # Verify RPC surface for catalog / saveProvider / saveRoles / deleteProvider.
                ctx = ServerContext(root, data_root, io.BytesIO())
                registry = build_registry()
                cat = registry['ai.catalog'](ctx, None)
                self.assertIn('keyring', cat)
                saved = registry['ai.saveRoles'](ctx, {'reasoningEffort': 'low'})
                self.assertEqual(saved['catalog']['reasoningEffort'], 'low')
                deleted = registry['ai.deleteProvider'](ctx, {'id': 'my-relay'})
                self.assertFalse(any(p['id'] == 'my-relay' for p in deleted['catalog']['providers']))
            finally:
                delete_provider_secret('my-relay', data_root=data_root)

    def test_per_model_thinking_specs_and_wire_settings(self):
        from studio.ai.catalog import resolve_model_thinking_spec
        from studio.ai.providers import LlmConfig, build_model_settings

        # DeepSeek non-thinking vs V4 effort tiers (off/low/high/max) vs V3.2 toggle vs R1 always-on
        s_chat = resolve_model_thinking_spec('deepseek', 'deepseek', 'deepseek-chat')
        self.assertEqual(s_chat['mode'], 'none')
        self.assertEqual(s_chat['options'], [])

        s_flash = resolve_model_thinking_spec('deepseek', 'deepseek', 'deepseek-flash')
        self.assertEqual(s_flash['mode'], 'effort')
        self.assertEqual(s_flash['options'], ['off', 'low', 'high', 'max'])
        self.assertEqual(s_flash['default'], 'high')
        wire_high = build_model_settings(LlmConfig(provider='deepseek', protocol='deepseek', model='deepseek-flash', reasoning_effort='high'))
        wire_max = build_model_settings(LlmConfig(provider='deepseek', protocol='deepseek', model='deepseek-flash', reasoning_effort='max'))
        wire_off = build_model_settings(LlmConfig(provider='deepseek', protocol='deepseek', model='deepseek-flash', reasoning_effort='off'))
        self.assertEqual(wire_high['extra_body'], {'thinking': {'type': 'enabled'}, 'reasoning_effort': 'high'})
        self.assertNotIn('temperature', wire_high)
        self.assertEqual(wire_max['extra_body'], {'thinking': {'type': 'enabled'}, 'reasoning_effort': 'max'})
        self.assertEqual(wire_off['extra_body'], {'thinking': {'type': 'disabled'}, 'reasoning_effort': 'none'})

        s_v32 = resolve_model_thinking_spec('deepseek', 'deepseek', 'deepseek-v3.2')
        self.assertEqual(s_v32['mode'], 'toggle')
        self.assertEqual(s_v32['options'], ['off', 'on'])

        s_r1 = resolve_model_thinking_spec('deepseek', 'deepseek', 'deepseek-reasoner')
        self.assertEqual(s_r1['mode'], 'always_on')
        self.assertEqual(s_r1['options'], ['on'])
        wire_r1 = build_model_settings(LlmConfig(provider='deepseek', protocol='deepseek', model='deepseek-reasoner', reasoning_effort='high'))
        self.assertNotIn('temperature', wire_r1)
        self.assertNotIn('extra_body', wire_r1)
        self.assertGreaterEqual(wire_r1['max_tokens'], 4096)

        # OpenAI o4-mini vs Claude Sonnet 4.5 vs Gemini 2.5 Flash vs Grok 3 mini
        s_o4 = resolve_model_thinking_spec('openai', 'openai-completions', 'o4-mini')
        self.assertEqual(s_o4['mode'], 'effort')
        self.assertEqual(s_o4['options'], ['low', 'medium', 'high'])
        wire_o4 = build_model_settings(LlmConfig(provider='openai', protocol='openai-completions', model='o4-mini', reasoning_effort='high'))
        self.assertEqual(wire_o4['thinking'], 'high')
        self.assertNotIn('temperature', wire_o4)
        self.assertGreaterEqual(wire_o4['max_tokens'], 4096)

        s_claude = resolve_model_thinking_spec('anthropic', 'anthropic-messages', 'claude-sonnet-4-5')
        self.assertEqual(s_claude['mode'], 'effort')
        self.assertIn('off', s_claude['options'])
        self.assertIn('max', s_claude['options'])

        s_gem = resolve_model_thinking_spec('google', 'google-generative-ai', 'gemini-2.5-flash')
        self.assertEqual(s_gem['mode'], 'effort')
        self.assertIn('minimal', s_gem['options'])
        self.assertIn('off', s_gem['options'])

        s_grok = resolve_model_thinking_spec('xai', 'openai-completions', 'grok-3-mini')
        self.assertEqual(s_grok['options'], ['low', 'high'])

    def test_relay_protocol_and_tool_preferences_survive_provider_edits(self):
        from studio.ai.catalog import import_from_omp, resolve_model_limits
        from studio.ai.providers import build_pydantic_model
        from pydantic_ai.models.openai import OpenAIResponsesModel

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ctx = ServerContext(root, root, io.BytesIO())
            registry = build_registry()
            save = registry['ai.saveProvider']
            model = 'gpt-6.3-astra'
            save(ctx, {'id': 'test-relay', 'protocol': 'openai-completions', 'toolsEnabled': False,
                       'baseUrl': 'https://relay.invalid/v1', 'defaultModel': model,
                       'requiresApiKey': False, 'customModels': [{'id': model}]})
            state = save(ctx, {'id': 'test-relay', 'name': 'Test relay'})['catalog']
            entry = next(p for p in state['providers'] if p['id'] == 'test-relay')
            self.assertFalse(entry['toolsEnabled'])
            thinking = entry['models'][0]['thinking']
            self.assertTrue(thinking['toolsRequireReasoningOff'])
            self.assertNotIn('off', thinking['options'])
            override = {'provider': 'test-relay', 'apiKey': 'test-only'}
            self.assertFalse(config_from_settings({}, override, data_root=root).tools_enabled)
            self.assertTrue(config_from_settings({}, {**override, 'toolsEnabled': True}, data_root=root).tools_enabled)
            self.assertFalse(config_from_settings({}, override, data_root=root).tools_enabled)
            for effort, blocked in [('high', True), ('off', False)]:
                limits = resolve_model_limits('test-relay', 'gpt-5.4', 'openai-completions',
                                              reasoning_effort=effort, data_root=root)
                self.assertEqual(limits['toolsBlockedByReasoning'], blocked)
            omp = root / 'omp'
            omp.mkdir()
            (omp / 'models.yml').write_text(
                'providers:\n  test-relay:\n    api: openai-responses\n    baseUrl: https://relay.invalid/v1\n',
                encoding='utf-8',
            )
            import_from_omp(omp, data_root=root)
            cfg = config_from_settings({}, override, data_root=root)
            self.assertEqual(cfg.protocol, 'openai-responses')
            self.assertIsInstance(build_pydantic_model(cfg, data_root=root), OpenAIResponsesModel)
            self.assertFalse(resolve_model_limits('test-relay', model, cfg.protocol, data_root=root)['toolsBlockedByReasoning'])

    def test_chat_relay_always_reasoning_uses_json_and_validates_without_tools(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from threading import Thread

        requests = []

        class Relay(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                requests.append((self.path, payload))
                proposal = {'summary': 'OK', 'supplement': {}}
                if len(requests) == 1:
                    proposal['supplement'] = {'material_decisions': [
                        {'component': 2, 'source_index': 0, 'material_props': {'linear._BaseMap': 1}},
                    ]}
                chunk = {
                    'id': 'chatcmpl-test', 'object': 'chat.completion.chunk', 'created': 1,
                    'model': payload['model'], 'choices': [{'index': 0, 'finish_reason': 'stop',
                        'delta': {'role': 'assistant', 'content': json.dumps(proposal)}}],
                }
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream')
                self.end_headers()
                self.wfile.write(f'data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n'.encode())

        with tempfile.TemporaryDirectory() as td, HTTPServer(('127.0.0.1', 0), Relay) as relay:
            mod = Path(td) / 'sample'
            _create_sample_mod(mod)
            cfg = LlmConfig(provider='test-relay', model='gpt-6.3-astra', api_key='test-only',
                            base_url=f'http://127.0.0.1:{relay.server_port}/v1', protocol='openai-completions',
                            reasoning_effort='high', tools_enabled=True)
            thread = Thread(target=relay.serve_forever, daemon=True)
            thread.start()
            try:
                result = diagnose_mod(mod, cfg)
            finally:
                relay.shutdown()
                thread.join()
            self.assertEqual(result['summary'], 'OK')
            self.assertTrue(result['validation']['valid'])
            self.assertIn('validation_retry', [event['kind'] for event in result['trace']])
            self.assertEqual(result['contextBudget']['maxTrialConversions'], 0)
            self.assertEqual(len(requests), 2)
            for path, body in requests:
                self.assertEqual(path, '/v1/chat/completions')
                self.assertEqual(body['reasoning_effort'], 'high')
                self.assertNotIn('tools', body)
                self.assertNotIn('tool_choice', body)
                messages = json.dumps(body['messages'])
                self.assertIn('$unmapped_var', messages)
                self.assertNotIn('ALWAYS call', messages)

    def test_disabling_tools_mid_session_keeps_proposal_not_tool_history(self):
        from pydantic_ai.messages import TextPart, ToolReturnPart

        def with_tools(messages, info):
            self.assertIn('get_conversion_context', {t.name for t in info.function_tools})
            return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, {'summary': 'Prior finding'})])

        def without_tools(messages, info):
            self.assertFalse(info.function_tools)
            self.assertFalse(info.output_tools)
            self.assertFalse(any(isinstance(p, (ToolCallPart, ToolReturnPart)) for m in messages for p in m.parts))
            self.assertIn('Prior finding', str(messages))
            self.assertIn('$unmapped_var', str(messages))
            return ModelResponse(parts=[TextPart('{"summary":"Follow-up"}')])

        with tempfile.TemporaryDirectory() as td:
            mod = Path(td) / 'sample'
            _create_sample_mod(mod)
            cfg = LlmConfig(provider='custom', protocol='openai-responses', model='gpt-6.3-astra',
                            api_key='test-only', tools_enabled=True)
            first = diagnose_mod(mod, cfg, model_override=FunctionModel(with_tools))
            cfg.tools_enabled = False
            second = diagnose_mod(mod, cfg, model_override=FunctionModel(without_tools),
                                  session_id=first['sessionId'], followup_question='Check the switch')
            self.assertEqual(second['turnCount'], 2)
            self.assertEqual(second['summary'], 'Follow-up')
            self.assertTrue(second['validation']['valid'])

    def test_diagnose_mod_streams_thinking_deltas_and_returns_thinking_text(self):
        from pydantic_ai.models.function import DeltaThinkingPart, DeltaToolCall

        with tempfile.TemporaryDirectory() as td:
            mod_root = Path(td) / 'stream_mod'
            _create_sample_mod(mod_root)

            async def _stream_mock(messages: list[ModelMessage], info: AgentInfo):
                output_tool_name = info.output_tools[0].name
                yield {0: DeltaThinkingPart(content='Checking component 2... ')}
                yield {0: DeltaThinkingPart(content='all clear.')}
                payload = json.dumps({
                    'summary': 'Streamed diagnosis ok',
                    'findings': ['Verified streaming thinking'],
                    'supplement': {},
                })
                yield {1: DeltaToolCall(name=output_tool_name, json_args=payload)}

            streamed: list[dict] = []
            res = diagnose_mod(
                mod_root,
                LlmConfig(provider='deepseek', model='deepseek-flash', api_key='sk-test'),
                on_stream=streamed.append,
                model_override=FunctionModel(stream_function=_stream_mock),
            )
            self.assertEqual(res['summary'], 'Streamed diagnosis ok')
            self.assertEqual(res['thinking'], 'Checking component 2... all clear.')
            thinking_deltas = ''.join(
                ev.get('delta', '') for ev in streamed if ev.get('kind') == 'thinking'
            )
            self.assertEqual(thinking_deltas, 'Checking component 2... all clear.')

    def test_queue_reconvert_sets_transient_force_out_once(self):
        from studio.server.methods.queue import SessionQueue

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ctx = ServerContext(root, root, io.BytesIO())
            q = SessionQueue(ctx)
            added = q.add([{'modDir': str(root / 'm1'), 'name': 'm1'}])
            qid = added[0]['queueId']
            # Mark as previously finished with error mentioning --force-out.
            q._set_item(qid, status='error', error='ERROR install target is not empty; pass --force-out to replace it')
            retried = q.retry_failed()
            self.assertEqual(retried, 1)
            self.assertTrue(q._items[0].get('_forceOutOnce'))
            self.assertFalse(q._items[0].get('forceOut', False))

    def test_build_ai_context_translates_wine_slot_map_and_enriches_unmodified_matches(self):
        from studio.ai.context import build_ai_context

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mod_root = root / 'rossi_like'
            _create_sample_mod(mod_root)
            (mod_root / 'Textures').mkdir(parents=True, exist_ok=True)
            (mod_root / 'Textures' / 'hair_D.dds').write_bytes(b'DDS ')
            ini_p = mod_root / 'mod.ini'
            ini_p.write_text(
                ini_p.read_text(encoding='utf-8')
                + '\n[Resource_TexHair]\nfilename = Textures/hair_D.dds\n',
                encoding='utf-8',
            )
            slot_map_p = root / 'slot-map.windows.json'
            slot_map_p.write_text(
                json.dumps({
                    'components': {},
                    'texture_sections': {'TextureHair_D': 'Textures/hair_D.dds'},
                }),
                encoding='utf-8',
            )
            # Simulate a Wine Z:\... path recorded inside conversion-report.json on Linux.
            wine_slot_map_str = 'Z:\\' + '\\'.join(slot_map_p.parts[1:])
            report_p = root / 'report.json'
            report_p.write_text(
                json.dumps({
                    'bone_slot_map': wine_slot_map_str,
                    'skipped_unmodified_targets': [
                        {
                            'target_token': 'S_actor_wulfa_hairshadow_01_lod0',
                            'object': 'C4_hairshadow',
                            'official_object': 'MeshS_actor_wulfa_hairshadow_01_lod0',
                            'coverage': 121 / 131,
                        }
                    ],
                    'channel_transfers': [
                        {
                            'object': 'C4_hairshadow',
                            'coverage': 121 / 131,
                            'matches': {'exact': 121, 'corner': 10, 'position': 0, 'unmatched': 0},
                        }
                    ],
                }),
                encoding='utf-8',
            )
            if slot_map_p.drive:
                # Wine's Z: maps to the POSIX root; emulate that mount on Windows.
                from unittest import mock
                with mock.patch('studio.ai.context.platform_compat.to_host_path', return_value=slot_map_p) as translate:
                    ctx = build_ai_context(mod_root, report_path=report_p)
                    translate.assert_any_call(wine_slot_map_str)
            else:
                ctx = build_ai_context(mod_root, report_path=report_p)
            gaps = ctx['actionable_gaps']
            # Resolved texture from the Wine-path slot_map must NOT appear as unresolved.
            unresolved_names = [
                r['resource'] for r in gaps['unresolved_resources']['unresolved_textures']
            ]
            self.assertNotIn('Resource_TexHair', unresolved_names)
            # Enriched skipped_unmodified_targets must show unmatched_vertices=0 and matched_ratio=1.0.
            unmod = gaps['skipped_unmodified_targets']
            self.assertEqual(len(unmod), 1)
            self.assertEqual(unmod[0]['unmatched_vertices'], 0)
            self.assertEqual(unmod[0]['matched_ratio'], 1.0)
            self.assertEqual(unmod[0]['matches']['corner'], 10)

    def test_model_limits_and_history_compactor_preserves_tool_ids_and_thinking(self):
        from pydantic_ai.messages import (
            ModelRequest,
            ModelResponse,
            ThinkingPart,
            ToolCallPart,
            ToolReturnPart,
            UserPromptPart,
        )
        from studio.ai.catalog import resolve_model_limits
        from studio.ai.compaction import (
            build_history_compactor,
            estimate_history_tokens,
        )

        lim_think = resolve_model_limits('deepseek', 'deepseek-flash', 'deepseek', reasoning_effort='high')
        lim_off = resolve_model_limits('deepseek', 'deepseek-flash', 'deepseek', reasoning_effort='off')
        lim_local = resolve_model_limits('ollama', 'qwen2.5-coder:14b', 'openai-completions')
        self.assertGreaterEqual(lim_think['effectiveMaxOutput'], lim_off['effectiveMaxOutput'])
        self.assertEqual(lim_local['contextWindow'], 32768)
        self.assertLessEqual(lim_local['historyBudgetTokens'], lim_local['contextWindow'])

        # Construct a 6-message multi-turn tool history with a large INI dump,
        # duplicate get_conversion_context, and ThinkingPart that must NEVER be stripped.
        big_ini = '[TextureOverride_Component2]\nhash = cb71c5cd\nmatch_index_count = 21849\n' + (
            '; verbose comment padding line about vertices and weights\n' * 120
        ) + 'if $mod_enabled\n    handling = skip\n    run = CommandList_Draw_Component2\nendif\n'
        big_ctx = {
            'mod_name': 'Rossi',
            'resource_names': [f'Resource_Texture{i}' for i in range(120)],
            'actionable_gaps': {
                'has_gaps': False,
                'summary_counts': {'unmapped_components': 0},
                'official_catalog': {'textures': [f'T_{i}' for i in range(100)]},
            },
        }
        messages = [
            ModelRequest(parts=[UserPromptPart(content='Diagnose Rossi')]),
            ModelResponse(parts=[
                ThinkingPart(content='Initial reasoning must survive compaction'),
                ToolCallPart(tool_name='get_conversion_context', args={}, tool_call_id='call_1'),
            ]),
            ModelRequest(parts=[
                ToolReturnPart(tool_name='get_conversion_context', content=big_ctx, tool_call_id='call_1'),
            ]),
            ModelResponse(parts=[
                ToolCallPart(tool_name='read_mod_ini_sections', args={'names': ['TextureOverride_Component2']}, tool_call_id='call_2'),
            ]),
            ModelRequest(parts=[
                ToolReturnPart(
                    tool_name='read_mod_ini_sections',
                    content={'sections': {'TextureOverride_Component2': big_ini}, 'missing': []},
                    tool_call_id='call_2',
                ),
            ]),
            ModelResponse(parts=[
                ToolCallPart(tool_name='get_conversion_context', args={}, tool_call_id='call_3'),
            ]),
            ModelRequest(parts=[
                ToolReturnPart(tool_name='get_conversion_context', content=big_ctx, tool_call_id='call_3'),
            ]),
        ]

        events: list[dict] = []
        compactor = build_history_compactor(
            context_window=8192,
            history_budget_tokens=1500,
            keep_recent_messages=2,
            on_compact=events.append,
        )
        before = estimate_history_tokens(messages)
        compacted = compactor(messages)
        after = estimate_history_tokens(compacted)

        self.assertLess(after, before)
        self.assertEqual(len(compacted), len(messages))
        self.assertEqual(len(events), 1)
        # ThinkingPart must remain intact.
        self.assertIsInstance(compacted[1].parts[0], ThinkingPart)
        self.assertEqual(compacted[1].parts[0].content, 'Initial reasoning must survive compaction')
        # First get_conversion_context superseded cleanly while preserving tool_call_id.
        first_ret = compacted[2].parts[0]
        self.assertEqual(first_ret.tool_call_id, 'call_1')
        self.assertTrue(first_ret.content.get('superseded'))
        # INI return folded to structural skeleton preserving hash/if/run lines and tool_call_id.
        ini_ret = compacted[4].parts[0]
        self.assertEqual(ini_ret.tool_call_id, 'call_2')
        self.assertTrue(ini_ret.content.get('compacted'))
        folded_body = ini_ret.content['sections']['TextureOverride_Component2']
        self.assertIn('hash = cb71c5cd', folded_body)
        self.assertIn('run = CommandList_Draw_Component2', folded_body)

    def test_inspect_conversion_report_slices_and_compaction(self):
        from pydantic_ai.messages import ToolReturnPart
        from studio.ai.compaction import compact_tool_return
        from studio.ai.context import inspect_conversion_report

        with tempfile.TemporaryDirectory() as td:
            rep_path = Path(td) / 'mod-conversion-report.json'
            rep_path.write_text(
                json.dumps({
                    'export': {'meshes': 12, 'materials': 14, 'textures': 8},
                    'hidden_targets': ['MeshS_actor_x_cloth_05_lod0'],
                    'material_assignments': [
                        {
                            'object': 'C1_hat',
                            'component': 1,
                            'target': 'S_actor_x_hair_01_lod0',
                            'material_slot': 0,
                            'source_material': 'M_hair',
                            'exported_material': 'M_hair_C1_hat',
                            'texture_overrides': {'_BaseMap': '/tmp/t046.dds'},
                            'warnings': ['fallback ramp used'],
                        },
                        {
                            'object': 'C0_body',
                            'component': 0,
                            'target': 'S_actor_x_body_01_lod0',
                            'material_slot': 0,
                            'source_material': 'M_body',
                            'exported_material': 'M_body_C0',
                        },
                    ],
                    'bindings': [
                        {
                            'efmi_object': 'C1_hat',
                            'component': 1,
                            'official_target': 'S_actor_x_hair_01_lod0',
                            'vertices': 1200,
                            'triangles': 3222,
                            'materials': ['M_hair_C1_hat'],
                        },
                    ],
                    'channel_transfers': [
                        {
                            'object': 'C4_hairshadow',
                            'coverage': 0.9237,
                            'applied': True,
                            'matches': {'exact': 121, 'corner': 10, 'position': 0, 'unmatched': 0},
                        },
                    ],
                    'derived_copies': [
                        {'kind': 'mpass', 'source': 'C1_hat', 'index': 1, 'object': 'C1_hat__mpass1'},
                    ],
                }),
                encoding='utf-8',
            )

            summary = inspect_conversion_report(rep_path, section='summary')
            self.assertTrue(summary['available'])
            self.assertEqual(summary['export']['meshes'], 12)
            self.assertEqual(summary['available_sections']['materials'], 2)

            mats_hat = inspect_conversion_report(rep_path, section='materials', filter_text='hat')
            self.assertEqual(mats_hat['total_matched'], 1)
            self.assertEqual(mats_hat['items'][0]['texture_overrides']['_BaseMap'], 't046.dds')

            bindings = inspect_conversion_report(rep_path, section='bindings', filter_text='hat')
            self.assertEqual(bindings['total_matched'], 1)
            self.assertEqual(bindings['items'][0]['triangles'], 3222)

            transfers = inspect_conversion_report(rep_path, section='transfers', filter_text='hairshadow')
            self.assertEqual(transfers['items'][0]['matches']['unmatched'], 0)

            derived = inspect_conversion_report(rep_path, section='derived', filter_text='mpass')
            self.assertEqual(len(derived['derived_copies']), 1)

            # Oversized inspect_conversion_report returns must fold cleanly in compaction.
            big_rep_ret = ToolReturnPart(
                tool_name='inspect_conversion_report',
                content={
                    'available': True,
                    'section': 'materials',
                    'filter': '',
                    'total_matched': 30,
                    'items': [
                        {'object': f'C{i}_part', 'target': f'Mesh_{i}', 'warnings': ['long warning text' * 8]}
                        for i in range(30)
                    ],
                },
                tool_call_id='call_rep',
            )
            folded = compact_tool_return(big_rep_ret, aggressive=True)
            self.assertTrue(folded.content.get('compacted'))
            self.assertEqual(len(folded.content['items_sample']), 4)
            self.assertEqual(folded.tool_call_id, 'call_rep')

    def test_usage_cost_ledger_deepseek_balance_and_followup_session(self):
        from unittest import mock

        from studio.ai.assistant import clear_diagnosis_sessions
        from studio.ai.usage import (
            estimate_usage_cost,
            fetch_deepseek_balance,
            get_ai_usage_summary,
            record_ai_usage,
            reset_ai_usage,
        )

        # 1. genai-prices cost estimation + local free model.
        ds_cost = estimate_usage_cost('deepseek', 'deepseek-chat', input_tokens=50_000, output_tokens=2_000)
        self.assertTrue(ds_cost['priced'])
        self.assertGreater(ds_cost['totalCostUsd'], 0.0)
        self.assertGreater(ds_cost['totalCostCny'], ds_cost['totalCostUsd'])
        local_cost = estimate_usage_cost('ollama', 'qwen2.5-coder:14b', input_tokens=10_000, output_tokens=500)
        self.assertTrue(local_cost['priced'])
        self.assertTrue(local_cost['isFree'])
        self.assertEqual(local_cost['totalCostUsd'], 0.0)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # 2. Persistent usage ledger record / summary / reset.
            summary = record_ai_usage(
                root,
                provider='deepseek',
                model='deepseek-chat',
                mod_name='Kay_Mod',
                input_tokens=50_000,
                output_tokens=2_000,
                total_tokens=52_000,
                requests=3,
            )
            self.assertEqual(summary['runs'], 1)
            self.assertEqual(summary['totalTokens'], 52_000)
            self.assertGreater(summary['costUsd'], 0.0)
            self.assertEqual(len(summary['byModel']), 1)
            self.assertEqual(get_ai_usage_summary(root)['runs'], 1)
            cleared = reset_ai_usage(root)
            self.assertEqual(cleared['runs'], 0)
            self.assertEqual(cleared['totalTokens'], 0)

            # 3. Official DeepSeek /user/balance parsing (mocked HTTP response).
            fake_payload = json.dumps({
                'is_available': True,
                'balance_infos': [
                    {
                        'currency': 'CNY',
                        'total_balance': '110.00',
                        'granted_balance': '10.00',
                        'topped_up_balance': '100.00',
                    }
                ],
            }).encode('utf-8')

            class _FakeResp:
                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def read(self):
                    return fake_payload

            with mock.patch('urllib.request.urlopen', return_value=_FakeResp()) as m_open:
                bal = fetch_deepseek_balance(data_root=root, api_key='sk-fake-ds', base_url='https://api.deepseek.com/v1')
                self.assertTrue(bal['ok'])
                self.assertTrue(bal['isAvailable'])
                self.assertEqual(bal['balances'][0]['currency'], 'CNY')
                self.assertEqual(bal['balances'][0]['totalBalance'], '110.00')
                req_obj = m_open.call_args[0][0]
                self.assertEqual(req_obj.full_url, 'https://api.deepseek.com/user/balance')

            # 4. Multi-turn follow-up session reuses prior conversation history.
            clear_diagnosis_sessions()
            mod_root = root / 'followup_mod'
            _create_sample_mod(mod_root)
            seen_msg_counts: list[int] = []

            def _multi_turn_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
                seen_msg_counts.append(len(messages))
                out_tool = info.output_tools[0].name
                turn_label = 'Turn 1' if len(seen_msg_counts) == 1 else 'Turn 2 follow-up'
                return ModelResponse(
                    parts=[
                        ToolCallPart(
                            tool_name=out_tool,
                            args={
                                'summary': f'{turn_label} ok',
                                'findings': [turn_label],
                                'supplement': {},
                            },
                            tool_call_id=f'tc_{len(seen_msg_counts)}',
                        )
                    ]
                )

            cfg = LlmConfig(provider='deepseek', model='deepseek-chat', api_key='sk-test')
            r1 = diagnose_mod(mod_root, cfg, model_override=FunctionModel(_multi_turn_model))
            self.assertTrue(r1.get('sessionId'))
            self.assertEqual(r1.get('turnCount'), 1)
            r2 = diagnose_mod(
                mod_root,
                cfg,
                session_id=r1['sessionId'],
                followup_question='Check hat transparency too',
                model_override=FunctionModel(_multi_turn_model),
            )
            self.assertEqual(r2['sessionId'], r1['sessionId'])
            self.assertEqual(r2['turnCount'], 2)
            self.assertEqual(r2['followupQuestion'], 'Check hat transparency too')
            # Second turn must receive prior conversation history (> first turn message count).
            self.assertGreater(seen_msg_counts[1], seen_msg_counts[0])


if __name__ == '__main__':
    unittest.main()
