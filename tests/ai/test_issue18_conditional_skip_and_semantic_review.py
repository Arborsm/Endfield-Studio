"""Regression tests for Issue #18 follow-up items:

1. Conditional entry-point ``run`` -> ``handling = skip`` propagation
   (``component_scan.py`` / ``parser.py`` / ``draw_plan.py``).
2. Meta-control switch classification (``$swapvar_toggle_30`` menu batch keys).
3. Supplement v2 ``vanilla_fallback_conditions``, schema alignment, and
   namespace-qualified variable normalization.
4. Semantic ``validate_supplement()`` simulation diff and
   ``default_state_empty_target`` warning.
5. Conditional 1-round LLM semantic self-review in both in-app ``assistant.py``
   and ``external_cli.py``.
6. POSIX forward-slash ZIP packaging helper (``scripts/build/make_zip.py``).
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

from tests import _bootstrap  # noqa: F401

from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from studio.ai.assistant import (
    ComponentPatchSpec,
    EmissionSpec,
    MaterialDecisionSpec,
    OpacitySpec,
    TransparencySpec,
    clear_diagnosis_sessions,
    diagnose_mod,
)
from studio.ai.context import build_ai_context, inspect_conversion_report
from studio.ai.external_cli import clear_external_cli_sessions, diagnose_mod_external_cli
from studio.ai.providers import LlmConfig
from studio.pipeline.efmi.draw_plan import build_draw_plan
from studio.pipeline.efmi.model import ParsedMod
from studio.pipeline.efmi.parser import parse_mod
from studio.pipeline.efmi.switch_states import classify_meta_control_switches
from studio.pipeline.supplement import apply_parse_supplement, validate_supplement


def _write_conditional_entry_mod(root: Path) -> None:
    """Create a minimal EFMI mod mirroring the Zhuang Fangyi Issue #18 layout."""
    (root / 'Meshes').mkdir(parents=True, exist_ok=True)
    # 6 R32_UINT indices (2 triangles)
    (root / 'Meshes' / 'hair.ib').write_bytes(b'\x00\x00\x00\x00' * 6)
    (root / 'Meshes' / 'body.ib').write_bytes(b'\x00\x00\x00\x00' * 6)

    (root / 'master.ini').write_text(
        '\n'.join([
            'namespace = Zhuangfangyi\\Master',
            '',
            '[Constants]',
            'global persist $draw_short_hair = 0',
            'global persist $draw_coat = 1',
            'global persist $swapvar_toggle_30 = 0',
            'global $mod_enabled = 1',
            '',
            '[Key_ShortHair]',
            'key = CTRL COMMA',
            'type = cycle',
            '$draw_short_hair = 0, 1',
            '',
            '[Key_Coat]',
            'key = CTRL PERIOD',
            'type = cycle',
            '$draw_coat = 0, 1',
            '',
            '[Key_MenuAllToggle]',
            'key = CTRL SLASH',
            'type = cycle',
            '$swapvar_toggle_30 = 0, 1',
            '',
            '[CommandList_MenuAllToggle]',
            'if $swapvar_toggle_30 == 1',
            '    $draw_short_hair = 1',
            '    $draw_coat = 1',
            'endif',
        ]) + '\n',
        encoding='utf-8',
    )

    (root / 'mod.ini').write_text(
        '\n'.join([
            '[Constants]',
            'global $mod_enabled = 1',
            '',
            '[CommandList_Component_DrawInstances]',
            'handling = skip',
            'run = CommandList\\EFMIv1\\DrawCustom',
            '',
            '[TextureOverride_EntryPoint_Component0]',
            'hash = aaaaaaaa',
            'match_index_count = 6',
            'if $mod_enabled && DRAW_TYPE == 4',
            '    $\\EFMIv1\\component_id = 0',
            '    CommandList\\EFMIv1\\Callback_Component_DrawCustom = ref CommandList_Draw_Component0',
            '    run = CommandList_Component_DrawInstances',
            'endif',
            '',
            '[TextureOverride_EntryPoint_Component1]',
            'hash = bbbbbbbb',
            'match_index_count = 6',
            'if $mod_enabled && DRAW_TYPE == 4 && $\\Zhuangfangyi\\Master\\draw_short_hair == 1',
            '    $\\EFMIv1\\component_id = 1',
            '    CommandList\\EFMIv1\\Callback_Component_DrawCustom = ref CommandList_Draw_Component1',
            '    run = CommandList_Component_DrawInstances',
            'endif',
            '',
            '[CommandList_Draw_Component0]',
            'ib = Resource_BodyIB',
            'if $\\Zhuangfangyi\\Master\\draw_coat == 1',
            '    ; [mesh:BodyCoat] [vertex_count:4]',
            '    drawindexed = 6, 0, 0',
            'endif',
            '',
            '[CommandList_Draw_Component1]',
            'ib = Resource_HairIB',
            '; [mesh:ShortHair] [vertex_count:4]',
            'drawindexed = 6, 0, 0',
            '',
            '[Resource_BodyIB]',
            'type = Buffer',
            'format = DXGI_FORMAT_R32_UINT',
            'filename = Meshes/body.ib',
            '',
            '[Resource_HairIB]',
            'type = Buffer',
            'format = DXGI_FORMAT_R32_UINT',
            'filename = Meshes/hair.ib',
        ]) + '\n',
        encoding='utf-8',
    )


def _write_unconditional_entry_with_unused_switch_mod(root: Path) -> None:
    """Create a mod where Component 1 is unconditionally taken_over and has an unmapped switch."""
    (root / 'Meshes').mkdir(parents=True, exist_ok=True)
    (root / 'Meshes' / 'hair.ib').write_bytes(b'\x00\x00\x00\x00' * 6)

    (root / 'master.ini').write_text(
        '\n'.join([
            'namespace = Zhuangfangyi\\Master',
            '',
            '[Constants]',
            'global persist $draw_short_hair = 0',
            'global $mod_enabled = 1',
            '',
            '[Key_ShortHair]',
            'key = CTRL COMMA',
            'type = cycle',
            '$draw_short_hair = 0, 1',
        ]) + '\n',
        encoding='utf-8',
    )

    (root / 'mod.ini').write_text(
        '\n'.join([
            '[Constants]',
            'global $mod_enabled = 1',
            '',
            '[CommandList_Component_DrawInstances]',
            'handling = skip',
            'run = CommandList\\EFMIv1\\DrawCustom',
            '',
            '[TextureOverride_EntryPoint_Component1]',
            'hash = bbbbbbbb',
            'match_index_count = 6',
            'if $mod_enabled && DRAW_TYPE == 4',
            '    $\\EFMIv1\\component_id = 1',
            '    CommandList\\EFMIv1\\Callback_Component_DrawCustom = ref CommandList_Draw_Component1',
            '    run = CommandList_Component_DrawInstances',
            'endif',
            '',
            '[CommandList_Draw_Component1]',
            'ib = Resource_HairIB',
            '; [mesh:ShortHair] [vertex_count:4]',
            'drawindexed = 6, 0, 0',
            '',
            '[Resource_HairIB]',
            'type = Buffer',
            'format = DXGI_FORMAT_R32_UINT',
            'filename = Meshes/hair.ib',
        ]) + '\n',
        encoding='utf-8',
    )


class Issue18FollowUpTests(unittest.TestCase):
    def setUp(self) -> None:
        clear_diagnosis_sessions()
        clear_external_cli_sessions()

    def test_conditional_entry_run_skip_propagates_guard_and_vanilla_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mod_dir = Path(tmp) / 'zhuangfy_mod'
            mod_dir.mkdir()
            _write_conditional_entry_mod(mod_dir)

            parsed = parse_mod(mod_dir, apply_supplement=False)
            # Component 0 has only runtime guards ($mod_enabled && DRAW_TYPE == 4) -> taken_over=True.
            comp0 = parsed.components[0]
            self.assertTrue(comp0.taken_over)
            self.assertEqual(comp0.vanilla_fallback_conditions, [])

            # Component 1 wraps run=CommandList_Component_DrawInstances in draw_short_hair == 1.
            comp1 = parsed.components[1]
            self.assertFalse(comp1.taken_over)
            self.assertEqual(
                comp1.vanilla_fallback_conditions,
                ['!($\\Zhuangfangyi\\Master\\draw_short_hair == 1)'],
            )
            self.assertEqual(len(comp1.draws), 1)
            self.assertIn('$\\Zhuangfangyi\\Master\\draw_short_hair == 1', comp1.draws[0].conditions)

            # DrawPlan enumerates $draw_short_hair: default (0) hides custom short hair,
            # toggled (1) shows custom short hair.
            plan = build_draw_plan(parsed)
            c1_plan = plan.components[1]
            self.assertEqual(len(c1_plan.states[plan.default_state_key]), 0)
            toggled_states = [
                draws for k, draws in c1_plan.states.items() if 'draw_short_hair=1' in k
            ]
            self.assertTrue(toggled_states)
            self.assertTrue(all(len(d) == 1 for d in toggled_states))

            # The declaration names are namespace-local, but the draw-facing ids
            # keep the full spelling used by the conditions.
            self.assertIn('$\\Zhuangfangyi\\Master\\draw_short_hair', parsed.key_swaps)
            self.assertIn('$\\Zhuangfangyi\\Master\\draw_coat', parsed.key_swaps)
            # Meta-control switch ($swapvar_toggle_30) is classified separately, not unmapped.
            meta = classify_meta_control_switches(parsed)
            self.assertIn('$swapvar_toggle_30', meta)
            self.assertIn(
                '$\\Zhuangfangyi\\Master\\draw_short_hair',
                meta['$swapvar_toggle_30'],
            )
            self.assertIn(
                '$\\Zhuangfangyi\\Master\\draw_coat',
                meta['$swapvar_toggle_30'],
            )
            self.assertNotIn('$draw_short_hair', meta['$swapvar_toggle_30'])

            # AI context surfaces vanilla_fallback_conditions, meta_control_switches, and 0 unmapped.
            ctx = build_ai_context(mod_dir)
            c1_ctx = next(c for c in ctx['components'] if c['component_id'] == 1)
            self.assertEqual(
                c1_ctx.get('vanilla_fallback_conditions'),
                ['!($\\Zhuangfangyi\\Master\\draw_short_hair == 1)'],
            )
            anomalies = ctx['actionable_gaps']['branch_and_draw_anomalies']
            self.assertEqual(anomalies['switches_unmapped'], [])
            self.assertIn('$swapvar_toggle_30', anomalies['meta_control_switches'])

    def test_supplement_namespace_normalization_vanilla_fallback_and_semantic_warning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mod_dir = Path(tmp) / 'uncond_mod'
            mod_dir.mkdir()
            _write_unconditional_entry_with_unused_switch_mod(mod_dir)

            # Patch 1: uses namespace-qualified variable WITHOUT vanilla_fallback_conditions.
            incomplete_sup = {
                'parse': {
                    'switch_domains': {
                        '$\\Zhuangfangyi\\Master\\draw_short_hair': {'values': [0, 1], 'default': 0},
                    },
                    'patch_draws': [
                        {
                            'match': {'component': 1, 'draw_index': 0},
                            'add_conditions': ['$\\Zhuangfangyi\\Master\\draw_short_hair == 1'],
                        }
                    ],
                }
            }
            val1 = validate_supplement(mod_dir, incomplete_sup)
            self.assertTrue(val1['valid'])
            # Namespace-qualified variable was canonicalized to $draw_short_hair (keeping CTRL COMMA).
            self.assertEqual(val1['before_after']['switches_unmapped']['before'], ['$draw_short_hair'])
            self.assertEqual(val1['before_after']['switches_unmapped']['after'], [])
            added_sw = val1['simulation_diff']['added_switches']
            self.assertEqual(len(added_sw), 1)
            self.assertEqual(added_sw[0]['variable'], '$draw_short_hair')
            self.assertEqual(added_sw[0]['key'], 'CTRL COMMA')
            self.assertFalse(added_sw[0]['fallback_hotkey'])
            # Semantic validator catches that Component 1 has 0 default visible draws & no vanilla fallback.
            codes1 = [w['code'] for w in val1['semantic_warnings']]
            self.assertIn('default_state_empty_target', codes1)
            c1_diff = val1['simulation_diff']['affected_components'][0]
            self.assertEqual(c1_diff['default_draws_before'], 1)
            self.assertEqual(c1_diff['default_draws_after'], 0)
            self.assertFalse(c1_diff['vanilla_fallback_active_in_default'])

            # Patch 2: adds vanilla_fallback_conditions -> auto-clears taken_over and clears warning.
            complete_sup = {
                'parse': {
                    'component_patches': {
                        '1': {
                            'vanilla_fallback_conditions': [
                                '!($\\Zhuangfangyi\\Master\\draw_short_hair == 1)'
                            ],
                        }
                    },
                    'patch_draws': [
                        {
                            'match': {'component': 1, 'draw_index': 0},
                            'add_conditions': ['$\\Zhuangfangyi\\Master\\draw_short_hair == 1'],
                        }
                    ],
                }
            }
            val2 = validate_supplement(mod_dir, complete_sup)
            self.assertTrue(val2['valid'])
            codes2 = [w['code'] for w in val2['semantic_warnings']]
            self.assertNotIn('default_state_empty_target', codes2)
            c1_diff2 = val2['simulation_diff']['affected_components'][0]
            self.assertFalse(c1_diff2['taken_over'])
            self.assertTrue(c1_diff2['vanilla_fallback_active_in_default'])
            self.assertEqual(
                c1_diff2['vanilla_fallback_conditions'],
                ['!($draw_short_hair == 1)'],
            )

    def test_supplement_switch_lookup_keeps_namespaces_apart(self) -> None:
        style_a = '$\\A\\style'
        style_b = '$\\B\\style'
        entry_a = {
            'section': 'Key_StyleA',
            'key': 'CTRL A',
            'type': 'cycle',
            'condition': '',
            'values': [0, 1],
        }
        parsed = ParsedMod(
            root=Path('.'),
            ini_path=Path('mod.ini'),
            pre_kv={},
            sections=[],
            resources={},
            components={},
            defaults={style_a: 0},
            key_swaps={style_a: dict(entry_a)},
            switch_aliases={
                style_a.casefold(): style_a,
                '$style': style_a,
            },
        )

        # A supplement may name the same tail in another namespace; that is a
        # separate control and must not overwrite the known switch.
        apply_parse_supplement(
            parsed,
            {'switch_domains': {style_b: [0, 1, 2]}},
        )
        self.assertEqual(parsed.key_swaps[style_a], entry_a)
        self.assertIn(style_b, parsed.key_swaps)
        self.assertNotEqual(parsed.key_swaps[style_b].get('key'), 'CTRL A')
        self.assertEqual(parsed.key_swaps[style_b]['values'], [0, 1, 2])
        self.assertEqual(parsed.defaults[style_b], 0)
        self.assertEqual(parsed.defaults[style_a], 0)

        # Legacy short spellings still resolve to the single qualified owner.
        apply_parse_supplement(
            parsed,
            {'switch_domains': {'$style': {'values': [0, 1], 'default': 1}}},
        )
        self.assertNotIn('$style', parsed.key_swaps)
        self.assertEqual(parsed.key_swaps[style_a]['key'], 'CTRL A')
        self.assertEqual(parsed.defaults[style_a], 1)

        # Two owners make the short spelling ambiguous: keep it as its own
        # control instead of picking one namespace.
        ambiguous = ParsedMod(
            root=Path('.'),
            ini_path=Path('mod.ini'),
            pre_kv={},
            sections=[],
            resources={},
            components={},
            defaults={style_a: 0, style_b: 1},
            key_swaps={
                style_a: dict(entry_a),
                style_b: dict(entry_a, section='Key_StyleB', key='CTRL B'),
            },
            switch_aliases={
                style_a.casefold(): style_a,
                style_b.casefold(): style_b,
            },
        )
        apply_parse_supplement(
            ambiguous,
            {'switch_domains': {'$style': [0, 1]}},
        )
        self.assertIn('$style', ambiguous.key_swaps)
        self.assertEqual(ambiguous.key_swaps[style_a], entry_a)
        self.assertEqual(ambiguous.key_swaps[style_b]['key'], 'CTRL B')
        self.assertEqual(ambiguous.defaults[style_a], 0)
        self.assertEqual(ambiguous.defaults[style_b], 1)

    def test_pydantic_schema_exposes_vanilla_fallback_and_material_specs(self) -> None:
        cp = ComponentPatchSpec(
            texture_only_passthrough=False,
            vanilla_fallback_conditions=['!($draw_short_hair == 1)'],
        )
        self.assertEqual(cp.vanilla_fallback_conditions, ['!($draw_short_hair == 1)'])
        md = MaterialDecisionSpec(
            component=1,
            opacity=OpacitySpec(kind='constant', alpha=0.5),
            emission=EmissionSpec(kind='custom', brightness=1.2),
            transparency=TransparencySpec(
                mode='alpha_test',
                threshold=0.5,
                mask_resource='ResourceMask',
                mask_channel=0,
            ),
        )
        self.assertEqual(md.transparency.mask_resource, 'ResourceMask')
        self.assertEqual(md.opacity.alpha, 0.5)
        self.assertEqual(md.emission.brightness, 1.2)

    def test_in_app_assistant_triggers_single_semantic_review_and_repairs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mod_dir = Path(tmp) / 'uncond_mod'
            mod_dir.mkdir()
            _write_unconditional_entry_with_unused_switch_mod(mod_dir)

            calls = {'n': 0, 'saw_review_feedback': False}

            def fake_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
                calls['n'] += 1
                final_tool = info.output_tools[0].name
                if calls['n'] == 1:
                    # First attempt omits vanilla_fallback_conditions -> triggers semantic review.
                    return ModelResponse(
                        parts=[
                            ToolCallPart(
                                tool_name=final_tool,
                                args={
                                    'summary': 'Initial patch without vanilla fallback',
                                    'findings': ['Added draw_short_hair condition'],
                                    'supplement': {
                                        'parse': {
                                            'patch_draws': [
                                                {
                                                    'match': {'component': 1, 'draw_index': 0},
                                                    'add_conditions': ['$draw_short_hair == 1'],
                                                }
                                            ]
                                        }
                                    },
                                },
                                tool_call_id='final_1',
                            )
                        ]
                    )
                # Verify the retry message includes simulation_diff and default_state_empty_target.
                last_msg_text = str(messages[-1])
                if 'default_state_empty_target' in last_msg_text and 'simulation_diff' in last_msg_text:
                    calls['saw_review_feedback'] = True
                return ModelResponse(
                    parts=[
                        ToolCallPart(
                            tool_name=final_tool,
                            args={
                                'summary': 'Repaired patch with vanilla_fallback_conditions',
                                'findings': ['Added vanilla fallback for default state'],
                                'supplement': {
                                    'parse': {
                                        'component_patches': {
                                            '1': {
                                                'vanilla_fallback_conditions': [
                                                    '!($draw_short_hair == 1)'
                                                ]
                                            }
                                        },
                                        'patch_draws': [
                                            {
                                                'match': {'component': 1, 'draw_index': 0},
                                                'add_conditions': ['$draw_short_hair == 1'],
                                            }
                                        ],
                                    }
                                },
                            },
                            tool_call_id='final_2',
                        )
                    ]
                )

            result = diagnose_mod(
                mod_dir,
                LlmConfig(provider='openai', model='gpt-5.2'),
                model_override=FunctionModel(fake_model),
            )
            self.assertEqual(calls['n'], 2)
            self.assertTrue(calls['saw_review_feedback'])
            self.assertTrue(result['validation']['valid'])
            self.assertEqual(result['validation']['semantic_warnings'], [])
            self.assertTrue(any(ev['kind'] == 'semantic_review' for ev in result['trace']))

    def test_external_cli_runs_single_repair_pass_on_semantic_warning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mod_dir = root / 'uncond_mod'
            mod_dir.mkdir()
            _write_unconditional_entry_with_unused_switch_mod(mod_dir)

            # Mock custom CLI script: first pass emits incomplete patch, second pass fixes it
            # when it detects the deterministic review feedback block in the prompt.
            mock_cli = root / 'mock_cli.py'
            mock_cli.write_text(
                '\n'.join([
                    'import json, sys',
                    'prompt = sys.stdin.read()',
                    'if "Deterministic Validation & Simulation Feedback" in prompt:',
                    '    out = {',
                    '        "summary": "Fixed with vanilla fallback",',
                    '        "findings": ["Added vanilla_fallback_conditions after review"],',
                    '        "supplement": {',
                    '            "parse": {',
                    '                "component_patches": {"1": {"vanilla_fallback_conditions": ["!($draw_short_hair == 1)"]}},',
                    '                "patch_draws": [{"match": {"component": 1, "draw_index": 0}, "add_conditions": ["$draw_short_hair == 1"]}],',
                    '            }',
                    '        },',
                    '    }',
                    'else:',
                    '    out = {',
                    '        "summary": "Initial incomplete patch",',
                    '        "findings": ["Gated short hair draw"],',
                    '        "supplement": {',
                    '            "parse": {',
                    '                "patch_draws": [{"match": {"component": 1, "draw_index": 0}, "add_conditions": ["$draw_short_hair == 1"]}],',
                    '            }',
                    '        },',
                    '    }',
                    'print(json.dumps(out))',
                ]) + '\n',
                encoding='utf-8',
            )

            cmd = f'"{sys.executable}" "{mock_cli}"'
            res = diagnose_mod_external_cli(
                mod_dir,
                'custom',
                custom_command=cmd,
                timeout_sec=60,
            )
            self.assertTrue(res['validation']['valid'])
            self.assertEqual(res['externalCli']['repairRounds'], 1)
            self.assertEqual(res['validation']['semantic_warnings'], [])
            self.assertIn('vanilla_fallback_conditions', res['supplement']['parse']['component_patches']['1'])

    def test_inspect_conversion_report_summary_includes_switches_unmapped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rep = Path(tmp) / 'conversion-report.json'
            rep.write_text(
                json.dumps({
                    'export': {'exported': True},
                    'switches_unmapped': ['$draw_short_hair'],
                    'meta_control_switches': {'$swapvar_toggle_30': ['$draw_short_hair']},
                }),
                encoding='utf-8',
            )
            summary = inspect_conversion_report(rep, section='summary')
            self.assertEqual(summary['switches_unmapped'], ['$draw_short_hair'])
            self.assertEqual(summary['meta_control_switches'], {'$swapvar_toggle_30': ['$draw_short_hair']})

    def test_make_zip_writes_posix_forward_slashes_only(self) -> None:
        from scripts.build.make_zip import create_posix_zip

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / 'pkg'
            (src / 'sub' / 'deep').mkdir(parents=True)
            (src / 'top.txt').write_text('hello', encoding='utf-8')
            (src / 'sub' / 'deep' / 'nested.bin').write_bytes(b'\x01\x02\x03')
            dest = root / 'out.zip'

            n = create_posix_zip(src, dest)
            self.assertEqual(n, 2)
            with zipfile.ZipFile(dest, 'r') as zf:
                names = zf.namelist()
            self.assertEqual(names, ['sub/deep/nested.bin', 'top.txt'])
            self.assertTrue(all('\\' not in name for name in names))

    def test_upgraded_model_limits_defaults_and_overrides(self) -> None:
        from studio.ai.catalog import resolve_model_limits

        lim = resolve_model_limits('deepseek', 'deepseek-chat', 'deepseek')
        self.assertEqual(lim['requestLimit'], 60)
        self.assertEqual(lim['toolCallsLimit'], 120)
        self.assertEqual(lim['totalTokensLimit'], 0)
        self.assertEqual(lim['maxTrialConversions'], 2)

        custom = resolve_model_limits(
            'deepseek',
            'deepseek-flash',
            'deepseek',
            reasoning_effort='high',
            overrides={
                'maxRequests': 0,
                'maxToolCalls': 200,
                'totalTokensLimit': 3_000_000,
                'maxOutputTokens': 40_000,
                'historyBudgetTokens': 90_000,
                'maxTrialConversions': 9,  # clamped to 5
            },
        )
        self.assertEqual(custom['requestLimit'], 0)
        self.assertEqual(custom['toolCallsLimit'], 200)
        self.assertEqual(custom['totalTokensLimit'], 3_000_000)
        self.assertEqual(custom['effectiveMaxOutput'], 40_000)
        self.assertEqual(custom['historyBudgetTokens'], 90_000)
        self.assertEqual(custom['maxTrialConversions'], 5)

    def test_audit_exported_mod_ini_defaults_flags_empty_replace_targets(self) -> None:
        from studio.ai.trial_convert import audit_exported_mod_ini_defaults

        with tempfile.TemporaryDirectory() as tmp:
            pkg = Path(tmp)
            (pkg / 'mod.ini').write_text(
                '\n'.join([
                    '[Constants]',
                    'global $sw_hair = 0',
                    '',
                    '[Part_ShortHair]',
                    'condition = $sw_hair == 1',
                    '',
                    '[Part_Body]',
                    '',
                    '[Replace_Hair]',
                    'target = S_actor_hair_01_lod0',
                    'parts = Part_ShortHair',
                    '',
                    '[Replace_Body]',
                    'target = S_actor_body_01_lod0',
                    'parts = Part_Body',
                    '',
                    '[Replace_HiddenAcc]',
                    'target = S_actor_acc_01_lod0',
                    'handling = skip',
                ]) + '\n',
                encoding='utf-8',
            )
            audit = audit_exported_mod_ini_defaults(pkg)
            self.assertTrue(audit['available'])
            self.assertEqual(audit['replace_count'], 3)
            self.assertEqual(audit['empty_default_targets'], ['S_actor_hair_01_lod0'])

    def test_trial_conversion_tool_quota_gate_and_disable_when_zero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mod_dir = Path(tmp) / 'uncond_mod'
            mod_dir.mkdir()
            _write_unconditional_entry_with_unused_switch_mod(mod_dir)

            # 1. When max_trial_conversions=0, run_trial_conversion is not registered.
            seen_tools: list[str] = []

            def model_zero(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
                seen_tools.extend(t.name for t in info.function_tools)
                final_tool = info.output_tools[0].name
                return ModelResponse(
                    parts=[
                        ToolCallPart(
                            tool_name=final_tool,
                            args={'summary': 'Clean', 'findings': [], 'supplement': {}},
                            tool_call_id='final_zero',
                        )
                    ]
                )

            res_zero = diagnose_mod(
                mod_dir,
                LlmConfig(provider='openai', model='gpt-5.2'),
                max_trial_conversions=0,
                model_override=FunctionModel(model_zero),
            )
            self.assertNotIn('run_trial_conversion', seen_tools)
            self.assertIn('simulate_slot_map', seen_tools)
            self.assertEqual(res_zero['contextBudget']['maxTrialConversions'], 0)

            # 2. When max_trial_conversions=1:
            #    - Invalid supplement does NOT consume quota.
            #    - Valid supplement runs sandbox converter + sets trial report path + consumes 1/1.
            #    - Second valid call returns quota_exhausted=True.
            runner_calls = {'n': 0}

            def fake_runner(argv: list[str], tmp_dir: Path) -> tuple[int, str]:
                runner_calls['n'] += 1
                self.assertIn('--lods', argv)
                self.assertIn('--no-studio-panel', argv)
                pkg_dir = tmp_dir / 'out' / 'trial-pkg'
                pkg_dir.mkdir(parents=True, exist_ok=True)
                (pkg_dir / 'mod.ini').write_text(
                    '[Constants]\nglobal $sw_hair = 0\n\n'
                    '[Part_VanillaHair]\ncondition = $sw_hair == 0\n\n'
                    '[Part_ShortHair]\ncondition = $sw_hair == 1\n\n'
                    '[Replace_Hair]\ntarget = S_actor_hair_01_lod0\n'
                    'parts = Part_VanillaHair, Part_ShortHair\n',
                    encoding='utf-8',
                )
                (tmp_dir / 'reports' / 'conversion-report.json').write_text(
                    json.dumps({
                        'export': {'exported': True},
                        'switches': [{'variable': '$draw_short_hair', 'key': 'CTRL COMMA', 'default': 0, 'values': [0, 1]}],
                        'switches_unmapped': [],
                        'derived_copies': [{'kind': 'vanilla_fallback', 'component': 1, 'object': 'C1_vanilla_fallback_0_hair'}],
                        'material_assignments': [],
                    }),
                    encoding='utf-8',
                )
                return 0, 'TRIAL_OK\n'

            step = {'n': 0}
            tool_returns: list[str] = []
            valid_sup_args = {
                'supplement': {
                    'parse': {
                        'component_patches': {
                            '1': {'vanilla_fallback_conditions': ['!($draw_short_hair == 1)']}
                        },
                        'patch_draws': [
                            {
                                'match': {'component': 1, 'draw_index': 0},
                                'add_conditions': ['$draw_short_hair == 1'],
                            }
                        ],
                    }
                }
            }

            def model_trial(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
                step['n'] += 1
                if step['n'] > 1:
                    tool_returns.append(str(messages[-1]))
                if step['n'] == 1:
                    # Invalid supplement (non-existent section) -> must NOT consume trial quota.
                    return ModelResponse(
                        parts=[
                            ToolCallPart(
                                tool_name='run_trial_conversion',
                                args={'supplement': {'parse': {'extra_entry_runs': [{'component': 1, 'section': 'NoSuchSection'}]}}},
                                tool_call_id='tc_invalid',
                            )
                        ]
                    )
                if step['n'] == 2:
                    # Valid supplement -> runs fake_runner and consumes 1/1.
                    return ModelResponse(
                        parts=[
                            ToolCallPart(
                                tool_name='run_trial_conversion',
                                args=valid_sup_args,
                                tool_call_id='tc_valid_1',
                            )
                        ]
                    )
                if step['n'] == 3:
                    # Second attempt -> quota exhausted.
                    return ModelResponse(
                        parts=[
                            ToolCallPart(
                                tool_name='run_trial_conversion',
                                args=valid_sup_args,
                                tool_call_id='tc_valid_2',
                            )
                        ]
                    )
                final_tool = info.output_tools[0].name
                return ModelResponse(
                    parts=[
                        ToolCallPart(
                            tool_name=final_tool,
                            args={
                                'summary': 'Verified with sandbox trial conversion',
                                'findings': ['Vanilla fallback confirmed in exported mod.ini'],
                                'supplement': valid_sup_args['supplement'],
                            },
                            tool_call_id='final_trial',
                        )
                    ]
                )

            res_trial = diagnose_mod(
                mod_dir,
                LlmConfig(provider='openai', model='gpt-5.2'),
                max_trial_conversions=1,
                model_override=FunctionModel(model_trial),
                trial_runner_override=fake_runner,
            )
            self.assertEqual(runner_calls['n'], 1)
            self.assertEqual(res_trial['contextBudget']['trialConversionsUsed'], 1)
            self.assertEqual(res_trial['contextBudget']['maxTrialConversions'], 1)
            self.assertIn('quota_consumed', tool_returns[0])
            self.assertIn('S_actor_hair_01_lod0', tool_returns[1])
            self.assertIn('quota_exhausted', tool_returns[2])
            self.assertTrue(res_trial['validation']['valid'])

    def test_catalog_sorts_newest_first_and_flags_pre_2026_legacy_models(self) -> None:
        from studio.ai.catalog import _infer_model_release_date, _is_legacy_model, load_ai_registry_state

        self.assertEqual(_infer_model_release_date('claude-opus-4-6'), '2026-02-17')
        self.assertEqual(_infer_model_release_date('gpt-4o-2024-08-06'), '2024-08-06')
        self.assertFalse(_is_legacy_model({'id': 'claude-opus-4-6', 'releaseDate': '2026-02-17'}))
        self.assertTrue(_is_legacy_model({'id': 'gpt-4o-2024-08-06', 'releaseDate': '2024-08-06'}))
        self.assertFalse(_is_legacy_model({'id': 'deepseek-chat', 'releaseDate': ''}))
        self.assertFalse(_is_legacy_model({'id': 'my-local-model', 'source': 'custom', 'releaseDate': '2024-01-01'}))

        with tempfile.TemporaryDirectory() as tmp:
            state = load_ai_registry_state(data_root=Path(tmp))
            openai_prov = next(p for p in state['providers'] if p['id'] == 'openai')
            models = openai_prov['models']
            # Non-legacy models must precede legacy models.
            seen_legacy = False
            for m in models:
                if m['isLegacy']:
                    seen_legacy = True
                else:
                    self.assertFalse(seen_legacy, f'non-legacy model {m["id"]} appeared after legacy model')

    def test_connection_flags_empty_reply_as_failure(self) -> None:
        from pydantic_ai.messages import TextPart
        from studio.ai.providers import test_connection

        def empty_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            return ModelResponse(parts=[TextPart(content='   ')])

        def ok_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            return ModelResponse(parts=[TextPart(content='OK')])

        res_empty = test_connection(
            LlmConfig(provider='openai', model='gpt-5.2'),
            model_override=FunctionModel(empty_model),
        )
        self.assertFalse(res_empty['ok'])
        self.assertIn('empty response', res_empty['error'].lower())

        res_ok = test_connection(
            LlmConfig(provider='openai', model='gpt-5.2'),
            model_override=FunctionModel(ok_model),
        )
        self.assertTrue(res_ok['ok'])
        self.assertEqual(res_ok['reply'], 'OK')


if __name__ == '__main__':
    unittest.main()
