"""Tests for external AI CLI diagnosis, standalone diagnose CLI, and MCP diagnostic tools."""
from __future__ import annotations

import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from tests import _bootstrap  # noqa: F401
from studio.ai.external_cli import (
    build_cli_command,
    clear_external_cli_sessions,
    detect_external_clis,
    diagnose_mod_external_cli,
    parse_external_cli_proposal,
)
from studio.cli import diagnose as diagnose_cli


def _make_minimal_efmi_mod(root: Path) -> Path:
    mod = root / 'sample_mod'
    mod.mkdir(parents=True, exist_ok=True)
    (mod / 'mod.ini').write_text(
        '; sample EFMI mod\n'
        '[Constants]\n'
        'global persist $swap_outfit = 0\n'
        '\n'
        '[KeySwapOutfit]\n'
        'key = 7\n'
        'type = cycle\n'
        '$swap_outfit = 0, 1\n'
        '\n'
        '[TextureOverrideComponent0]\n'
        'hash = 11223344\n'
        'match_first_index = 0\n'
        'ib = ResourceIB0\n'
        'if $swap_outfit == 0\n'
        '    drawindexed = 3, 0, 0\n'
        'endif\n'
        '\n'
        '[ResourceIB0]\n'
        'type = Buffer\n'
        'format = DXGI_FORMAT_R32_UINT\n'
        'filename = ib0.buf\n',
        encoding='utf-8',
    )
    (mod / 'ib0.buf').write_bytes(b'\x00' * 12)
    return mod


class ExternalAiCliTests(unittest.TestCase):
    def tearDown(self) -> None:
        clear_external_cli_sessions()

    def test_detect_external_clis_lists_all_presets(self):
        clis = detect_external_clis()
        ids = [c['id'] for c in clis]
        self.assertEqual(ids, ['claude', 'codex', 'gemini', 'opencode', 'custom'])
        custom = next(c for c in clis if c['id'] == 'custom')
        self.assertTrue(custom['detected'])

    def test_build_cli_command_shapes(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            mod_dir = t / 'mod'
            mod_dir.mkdir()
            prompt_file = t / 'prompt.md'
            output_file = t / 'out.txt'
            report_file = t / 'reports' / 'conversion-report.json'
            report_file.parent.mkdir()
            report_file.write_text('{}', encoding='utf-8')

            argv_claude, stdin_c, out_c = build_cli_command(
                'claude',
                binary_path='/usr/bin/claude',
                mod_dir=mod_dir,
                prompt_file=prompt_file,
                output_file=output_file,
                model='sonnet',
                report_path=report_file,
            )
            self.assertEqual(argv_claude[:3], ['/usr/bin/claude', '-p', '--output-format'])
            self.assertIn('--add-dir', argv_claude)
            self.assertIn('--model', argv_claude)
            self.assertTrue(stdin_c)
            self.assertFalse(out_c)

            argv_codex, stdin_x, out_x = build_cli_command(
                'codex',
                binary_path='/usr/bin/codex',
                mod_dir=mod_dir,
                prompt_file=prompt_file,
                output_file=output_file,
                model='gpt-5',
            )
            self.assertEqual(argv_codex[:2], ['/usr/bin/codex', 'exec'])
            self.assertIn('--skip-git-repo-check', argv_codex)
            self.assertIn('read-only', argv_codex)
            self.assertIn('-o', argv_codex)
            self.assertEqual(argv_codex[-1], '-')
            self.assertTrue(stdin_x)
            self.assertTrue(out_x)

            argv_custom, stdin_u, out_u = build_cli_command(
                'custom',
                mod_dir=mod_dir,
                prompt_file=prompt_file,
                output_file=output_file,
                custom_command='my-agent --in {prompt_file} --out {output_file} --cwd {mod_dir}',
            )
            self.assertEqual(
                argv_custom,
                ['my-agent', '--in', str(prompt_file), '--out', str(output_file), '--cwd', str(mod_dir)],
            )
            self.assertFalse(stdin_u)
            self.assertTrue(out_u)

    def test_parse_external_cli_proposal_variants(self):
        fenced = (
            'I checked mod.ini and found a missing variable default.\n'
            '```json\n'
            '{"summary": "Set default", "findings": ["Found toggle"], "supplement": {"parse": {"variable_defaults": {"$swap_outfit": 1}}}}\n'
            '```\n'
        )
        prop = parse_external_cli_proposal(fenced)
        self.assertEqual(prop.summary, 'Set default')
        self.assertEqual(prop.supplement.parse.variable_defaults, {'$swap_outfit': 1})

        bare = '{"parse": {"variable_defaults": {"$swap_outfit": 0}}}'
        prop2 = parse_external_cli_proposal(bare)
        self.assertEqual(prop2.supplement.parse.variable_defaults, {'$swap_outfit': 0})

        with self.assertRaises(RuntimeError):
            parse_external_cli_proposal('No json here at all.')

    def test_diagnose_mod_external_cli_end_to_end_and_followup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mod = _make_minimal_efmi_mod(root)
            helper = root / 'fake_cli.py'
            helper.write_text(
                'import json, sys\n'
                'prompt = sys.stdin.read()\n'
                'sys.stderr.write("analyzing mod.ini...\\n")\n'
                'is_follow = "Current User Follow-up Question" in prompt\n'
                'out = {\n'
                '  "summary": "Follow-up ok" if is_follow else "Initial ok",\n'
                '  "findings": ["Checked TextureOverrideComponent0"],\n'
                '  "supplement": {"parse": {"variable_defaults": {"$swap_outfit": 1 if is_follow else 0}}},\n'
                '}\n'
                'print("```json\\n" + json.dumps(out) + "\\n```")\n',
                encoding='utf-8',
            )
            cmd = f'"{sys.executable}" "{helper}"'

            events: list[dict] = []
            streams: list[dict] = []
            res1 = diagnose_mod_external_cli(
                mod,
                'custom',
                custom_command=cmd,
                user_note='Check swap_outfit default',
                on_event=events.append,
                on_stream=streams.append,
            )
            self.assertEqual(res1['provider'], 'cli:custom')
            self.assertEqual(res1['summary'], 'Initial ok')
            self.assertTrue(res1['validation']['valid'])
            self.assertEqual(res1['supplement']['parse']['variable_defaults'], {'$swap_outfit': 0})
            self.assertTrue(res1['sessionId'])
            self.assertTrue(any('analyzing' in s.get('delta', '') for s in streams))

            res2 = diagnose_mod_external_cli(
                mod,
                'custom',
                custom_command=cmd,
                session_id=res1['sessionId'],
                followup_question='Switch default to 1',
            )
            self.assertEqual(res2['turnCount'], 2)
            self.assertEqual(res2['summary'], 'Follow-up ok')
            self.assertEqual(res2['supplement']['parse']['variable_defaults'], {'$swap_outfit': 1})


class StandaloneDiagnoseCliTests(unittest.TestCase):
    def test_context_validate_and_save_subcommands(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mod = _make_minimal_efmi_mod(root)
            patch_path = root / 'patch.json'
            patch_path.write_text(
                json.dumps({'parse': {'variable_defaults': {'$swap_outfit': 1}}}),
                encoding='utf-8',
            )

            buf = io.StringIO()
            with mock.patch('sys.stdout', buf):
                rc = diagnose_cli.main(['context', str(mod)])
            self.assertEqual(rc, 0)
            ctx_data = json.loads(buf.getvalue())
            self.assertIn('actionable_gaps', ctx_data)

            buf = io.StringIO()
            with mock.patch('sys.stdout', buf):
                rc = diagnose_cli.main(['validate', str(mod), str(patch_path)])
            self.assertEqual(rc, 0)
            self.assertTrue(json.loads(buf.getvalue())['valid'])

            buf = io.StringIO()
            with mock.patch('sys.stdout', buf):
                rc = diagnose_cli.main([
                    'save', str(mod), str(patch_path), '--notes', 'CLI test', '--in-mod-dir',
                ])
            self.assertEqual(rc, 0)
            save_res = json.loads(buf.getvalue())
            self.assertTrue(save_res['saved'])
            saved_profile = json.loads(Path(save_res['path']).read_text(encoding='utf-8'))
            self.assertEqual(saved_profile['notes'], 'CLI test')
            self.assertEqual(
                saved_profile['supplement']['parse']['variable_defaults'],
                {'$swap_outfit': 1},
            )


class McpDiagnosticToolsTests(unittest.TestCase):
    def test_mcp_diagnose_validate_and_save_supplement(self):
        try:
            from studio.mcp.__main__ import StudioTools
        except ImportError:
            self.skipTest('mcp package not installed in this environment')

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / 'mcp_ws'
            ws.mkdir()
            tools = StudioTools(ws)
            try:
                src = _make_minimal_efmi_mod(tools.incoming)
                imp = tools.import_mod(src.name)
                self.assertEqual(imp['ecosystem'], 'efmi')
                imp_id = imp['importId']

                ctx = tools.diagnose_context(imp_id)
                self.assertIn('actionable_gaps', ctx)

                secs = tools.list_mod_ini_sections(imp_id, 'Key')
                self.assertTrue(any(s['name'] == 'KeySwapOutfit' for s in secs))

                raw = tools.read_mod_ini_sections(imp_id, ['KeySwapOutfit'])
                self.assertIn('KeySwapOutfit', raw.get('sections', raw))

                val = tools.validate_supplement(
                    imp_id,
                    {'parse': {'variable_defaults': {'$swap_outfit': 1}}},
                )
                self.assertTrue(val['valid'])

                saved = tools.save_supplement(
                    imp_id,
                    {'parse': {'variable_defaults': {'$swap_outfit': 1}}},
                    notes='Saved via MCP test',
                )
                self.assertTrue(saved['ok'])
                self.assertTrue(saved['saved'])
                self.assertTrue(saved['path'].endswith('efmi2eff.json'))
            finally:
                tools.close()


if __name__ == '__main__':
    unittest.main()
