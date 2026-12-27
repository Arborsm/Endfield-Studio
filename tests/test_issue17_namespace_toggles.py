"""Regression tests for Issue #17: cross-file namespaced toggle aliases,
unmapped switch reporting, and JSON-RPC job error extraction.
"""
from __future__ import annotations

from pathlib import Path
import struct
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from studio.pipeline.blender.export.conditions import switch_condition_alternatives
from studio.pipeline.blender.export.switches import collect_unmapped_switches
from studio.pipeline.efmi.draw_plan import build_draw_plan, expand_toggle_aliases
from studio.pipeline.efmi.parser import parse_mod
from studio.server.jobs import _pick_job_error_line


def _write_minimal_buffers(root: Path) -> None:
    (root / 'pos.buf').write_bytes(
        struct.pack('<12f', 0, 0, 0, 1, 0, 0, 0, 1, 0, 1, 1, 0)
    )
    (root / 'ib.buf').write_bytes(struct.pack('<6I', 0, 1, 2, 1, 3, 2))


_MAIN_INI_TEMPLATE = """\
namespace = Zhuangfangyi\\Master

[Constants]
global persist $swapvar_toggle_1 = 0
global persist $swapvar_toggle_2 = 0
global $draw_horn = 0
global $draw_cloak = 0

[KeySwapToggle1]
key = 1
type = cycle
$swapvar_toggle_1 = -1, 0

[KeySwapToggle2]
key = 2
type = cycle
$swapvar_toggle_2 = 0, 1

[CommandListProcessToggles]
$draw_horn = ($swapvar_toggle_1 == 0)
$draw_cloak = ($swapvar_toggle_1 == 0) && ($swapvar_toggle_2 == 1)
"""

_MOD_INI_TEMPLATE = """\
[TextureOverride_EntryPoint_Component0]
hash = 11223344
match_first_index = 0
match_index_count = 6
handling = skip
run = CommandList_Draw_Component0

[CommandList_Draw_Component0]
vb0 = ResourcePosition
ib = ResourceIB
if $\\Zhuangfangyi\\Master\\draw_horn
    drawindexed = 6, 0, 0
endif
if $\\Zhuangfangyi\\Master\\draw_cloak
    drawindexed = 6, 0, 0
endif

[ResourcePosition]
type = Buffer
stride = 12
filename = pos.buf

[ResourceIB]
type = Buffer
format = DXGI_FORMAT_R32_UINT
filename = ib.buf
"""


class Issue17NamespaceTogglesTests(unittest.TestCase):
    def test_cross_file_same_dir_namespaced_process_toggles(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_minimal_buffers(root)
            (root / 'main.ini').write_text(_MAIN_INI_TEMPLATE, encoding='utf-8')
            (root / 'mod.ini').write_text(_MOD_INI_TEMPLATE, encoding='utf-8')

            parsed = parse_mod(root, apply_supplement=False)
            self.assertIn('$swapvar_toggle_1', parsed.key_swaps)
            self.assertIn('$swapvar_toggle_2', parsed.key_swaps)
            self.assertIn('$\\Zhuangfangyi\\Master\\draw_horn', parsed.toggle_aliases)
            self.assertIn('$\\Zhuangfangyi\\Master\\draw_cloak', parsed.toggle_aliases)

            sources = expand_toggle_aliases(parsed)
            self.assertIn('$\\Zhuangfangyi\\Master\\draw_horn', sources)
            self.assertIn('$\\Zhuangfangyi\\Master\\draw_cloak', sources)

            plan = build_draw_plan(parsed)
            self.assertIn('$swapvar_toggle_1', plan.switch_domains)
            self.assertEqual(tuple(plan.switch_domains['$swapvar_toggle_1']), (-1, 0))
            self.assertIn('$swapvar_toggle_2', plan.switch_domains)
            self.assertEqual(tuple(plan.switch_domains['$swapvar_toggle_2']), (0, 1))

            # Verify the export boolean solver resolves the namespaced alias cleanly.
            alts = switch_condition_alternatives(
                {'efmi_conditions': '$\\Zhuangfangyi\\Master\\draw_horn', 'efmi_component': 0},
                parsed.toggle_aliases,
                {'$swapvar_toggle_1': [-1, 0], '$swapvar_toggle_2': [0, 1]},
                parsed.defaults,
            )
            self.assertEqual(alts, [[('$swapvar_toggle_1', 0)]])

    def test_external_sibling_dir_multi_segment_namespace_toggles(self):
        with tempfile.TemporaryDirectory() as td:
            parent = Path(td)
            (parent / 'main.ini').write_text(_MAIN_INI_TEMPLATE, encoding='utf-8')
            sub = parent / 'SubMod'
            sub.mkdir()
            _write_minimal_buffers(sub)
            (sub / 'mod.ini').write_text(_MOD_INI_TEMPLATE, encoding='utf-8')

            parsed = parse_mod(sub, apply_supplement=False)
            self.assertIn('$swapvar_toggle_1', parsed.key_swaps)
            self.assertIn('$\\Zhuangfangyi\\Master\\draw_horn', parsed.toggle_aliases)
            sources = expand_toggle_aliases(parsed)
            self.assertIn('$\\Zhuangfangyi\\Master\\draw_horn', sources)

            plan = build_draw_plan(parsed)
            self.assertIn('$swapvar_toggle_1', plan.switch_domains)
            self.assertEqual(tuple(plan.switch_domains['$swapvar_toggle_1']), (-1, 0))

    def test_generalized_commandlist_namespaced_intermediate_var(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_minimal_buffers(root)
            (root / 'main.ini').write_text(
                """\
namespace = Zhuangfangyi\\Master

[Constants]
global persist $swapvar_toggle_1 = 0
global $draw_horn = 0

[KeySwapToggle1]
key = 1
type = cycle
$swapvar_toggle_1 = -1, 0

[CommandListUpdateToggles]
$draw_horn = ($swapvar_toggle_1 == 0)
""",
                encoding='utf-8',
            )
            (root / 'mod.ini').write_text(
                """\
[TextureOverride_EntryPoint_Component0]
hash = 11223344
match_first_index = 0
match_index_count = 6
handling = skip
run = CommandList_Draw_Component0

[CommandList_Draw_Component0]
vb0 = ResourcePosition
ib = ResourceIB
if $\\Zhuangfangyi\\Master\\draw_horn
    drawindexed = 6, 0, 0
endif

[ResourcePosition]
type = Buffer
stride = 12
filename = pos.buf

[ResourceIB]
type = Buffer
format = DXGI_FORMAT_R32_UINT
filename = ib.buf
""",
                encoding='utf-8',
            )
            parsed = parse_mod(root, apply_supplement=False)
            self.assertIn('$\\Zhuangfangyi\\Master\\draw_horn', parsed.toggle_aliases)
            plan = build_draw_plan(parsed)
            self.assertIn('$swapvar_toggle_1', plan.switch_domains)


class Issue17UnmappedSwitchesTests(unittest.TestCase):
    def test_authored_key_swaps_reported_even_when_not_in_used_switch_variables(self):
        key_swaps = {
            '$swapvar_toggle_1': {'section': 'KeySwapToggle1', 'values': [-1, 0], 'key': '1'},
            '$swapvar_toggle_2': {'section': 'KeySwapToggle2', 'values': [-1, 0], 'key': '2'},
            # Already mapped switch + its namespace tail duplicate -> must not appear
            '$\\Mod\\mapped': {'section': 'KeyMapped', 'values': [0, 1], 'key': '3'},
            '$mapped': {'section': 'KeyMapped', 'values': [0, 1], 'key': '3'},
            # Commented-out disabled key -> must not spam
            '$legacy_commented': {'section': 'KeyLegacy', 'values': [0, 1], 'enabled': False},
            # Consumed by shape control -> must not appear
            '$shape_driver': {'section': 'KeyShape', 'values': [0, 1], 'key': '4'},
            # Runtime/GUI guard -> must not appear
            '$menu_open': {'section': 'KeyMenu', 'values': [0, 1], 'key': 'F1'},
        }
        unmapped = collect_unmapped_switches(
            key_swaps,
            switch_variables=['$\\Mod\\mapped'],
            used_switch_variables=[],
            consumed_variables=['$shape_driver'],
            use_efmi_switches=True,
        )
        self.assertEqual(unmapped, ['$swapvar_toggle_1', '$swapvar_toggle_2'])


class Issue17JobErrorExtractionTests(unittest.TestCase):
    def test_prefers_real_runtime_error_over_blender_banner(self):
        logs = [
            'Blender 5.2.2 LTS (hash abcdef built 2026-01-01)',
            'Read blend: /tmp/scene.blend',
            'Traceback (most recent call last):',
            '  File "entry.py", line 1062, in main',
            '    raise RuntimeError(\'no reconstructed EFMI objects\')',
            'RuntimeError: no reconstructed EFMI objects',
            'Blender 5.2.2 LTS (hash abcdef built 2026-01-01)',
            'Blender quit',
            'subprocess.CalledProcessError: Command ... returned non-zero exit status 1.',
        ]
        self.assertEqual(
            _pick_job_error_line(logs),
            'RuntimeError: no reconstructed EFMI objects',
        )

    def test_falls_back_to_last_meaningful_line(self):
        logs = [
            'Blender 5.2.2 LTS (hash abcdef built 2026-01-01)',
            'custom failure note without error prefix',
            'Blender quit',
        ]
        self.assertEqual(
            _pick_job_error_line(logs),
            'custom failure note without error prefix',
        )


if __name__ == '__main__':
    unittest.main()
