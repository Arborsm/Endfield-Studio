"""Regression tests for Issue #17: cross-file namespaced toggle aliases,
unmapped switch reporting, and JSON-RPC job error extraction.
"""
from __future__ import annotations

from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))

from studio.core.effkeys import resolve_default_eff_keys
from studio.core.effkeys import validate_eff_key
from studio.pipeline.blender.export.conditions import switch_condition_alternatives
from studio.pipeline.blender.export.switches import collect_unmapped_switches
from studio.pipeline.blender.export.switches import create_efmi_switch_collections
from studio.pipeline.efmi.draw_plan import build_draw_plan, expand_toggle_aliases
from studio.pipeline.efmi.parser import parse_mod
from studio.server.jobs import _pick_job_error_line


class _FakeObjects(list):
    def link(self, obj):
        if obj not in self:
            self.append(obj)


class _FakeCollection(dict):
    def __init__(self, name: str) -> None:
        super().__init__()
        self.name = name
        self.children = _FakeCollections()
        self.objects = _FakeObjects()


class _FakeCollections(list):
    def new(self, name: str) -> _FakeCollection:
        col = _FakeCollection(name)
        self.append(col)
        return col

    def link(self, col: _FakeCollection) -> None:
        if col not in self:
            self.append(col)

    def get(self, name: str):
        return next((c for c in self if c.name == name), None)

    def __contains__(self, name: object) -> bool:
        return any(c.name == name for c in self)


class _FakeBpy:
    def __init__(self) -> None:
        scene_col = _FakeCollection('Scene Collection')
        self.context = type(
            'Ctx', (), {'scene': type('Scene', (), {'collection': scene_col})()}
        )()
        self.data = type('Data', (), {'collections': _FakeCollections()})()


class _FakeObj(dict):
    def __init__(self, name: str) -> None:
        super().__init__()
        self.name = name
        self['efmi_component'] = 0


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
            # The single canonical mapped entry -> must not appear
            '$\\Mod\\mapped': {'section': 'KeyMapped', 'values': [0, 1], 'key': '3'},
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

    def test_same_section_same_tail_scopes_do_not_swallow_diagnostics(self):
        key_swaps = {
            '$\\A\\style': {'section': 'KeyStyle', 'values': [0, 1], 'key': 'K'},
            '$\\B\\style': {'section': 'KeyStyle', 'values': [0, 1], 'key': 'K'},
        }
        unmapped = collect_unmapped_switches(
            key_swaps,
            switch_variables=['$\\A\\style'],
            used_switch_variables=[],
            use_efmi_switches=True,
        )
        self.assertEqual(unmapped, ['$\\B\\style'])

    def test_explicit_short_declaration_is_not_a_silent_alias(self):
        key_swaps = {
            '$\\Mod\\mapped': {'section': 'KeyMapped', 'values': [0, 1], 'key': '3'},
            '$mapped': {'section': 'KeyMapped', 'values': [0, 1], 'key': '3'},
        }
        unmapped = collect_unmapped_switches(
            key_swaps,
            switch_variables=['$\\Mod\\mapped'],
            used_switch_variables=[],
            use_efmi_switches=True,
        )
        # The short declaration is its own switch even though the section and
        # tail match: never swallowed by the mapped namespaced sibling.
        self.assertEqual(unmapped, ['$mapped'])

    def test_unique_tail_legacy_alias_still_maps_both_ways(self):
        short_only = collect_unmapped_switches(
            {'$draw_horn': {'section': 'KeyHorn', 'values': [0, 1], 'key': '1'}},
            switch_variables=['$\\Mod\\draw_horn'],
            use_efmi_switches=True,
        )
        self.assertEqual(short_only, [])

        full_only = collect_unmapped_switches(
            {'$\\Mod\\draw_horn': {'section': 'KeyHorn', 'values': [0, 1], 'key': '1'}},
            switch_variables=['$draw_horn'],
            use_efmi_switches=True,
        )
        self.assertEqual(full_only, [])

    def test_full_reference_never_borrows_another_scopes_declaration(self):
        unmapped = collect_unmapped_switches(
            {'$\\A\\style': {'section': 'KeyStyle', 'values': [0, 1], 'key': 'K'}},
            switch_variables=['$\\B\\style'],
            use_efmi_switches=True,
        )
        self.assertEqual(unmapped, ['$\\A\\style'])


class Issue17SwitchCollectionScopesTests(unittest.TestCase):
    def _objects(self, variables):
        objects = []
        switchable = {}
        for variable, value in variables:
            obj = _FakeObj(f'{variable}-{value}')
            objects.append(obj)
            switchable[obj.name] = [(variable, value)]
        return objects, switchable

    def test_same_tail_scopes_keep_their_own_overrides_and_identities(self):
        objects, switchable = self._objects([
            ('$\\A\\style', 0), ('$\\A\\style', 1),
            ('$\\B\\style', 0), ('$\\B\\style', 1),
        ])
        key_swaps = {
            '$\\A\\style': {'key': 'K', 'values': [0, 1], 'section': 'KeyStyle'},
            '$\\B\\style': {'key': 'K', 'values': [0, 1], 'section': 'KeyStyle'},
        }
        overrides = {
            # Ambiguous short profile key: applies to neither scope.
            '$style': {'label': 'Shared', 'key': 'J'},
            '$\\B\\style': {'label': 'B only', 'key': 'M'},
        }
        bpy_ = _FakeBpy()
        with patch('studio.pipeline.blender.export.switches.bpy', bpy_):
            info = create_efmi_switch_collections(
                objects, switchable, False, key_swaps, {},
                overrides, validate_eff_key, 'test',
            )
        by_variable = {item['variable']: item for item in info}
        scope_a = by_variable['$\\A\\style']
        scope_b = by_variable['$\\B\\style']
        self.assertEqual(scope_a['source_key'], 'K')
        self.assertEqual(scope_b['source_key'], 'K')
        self.assertEqual(scope_a['key'], 'K')
        self.assertNotEqual(scope_a['label'], 'Shared')
        self.assertEqual(scope_b['label'], 'B only')
        self.assertEqual(scope_b['key'], 'M')

        groups = [
            collection
            for collection in bpy_.data.collections
            if collection.get('eiem_switch_group')
        ]
        self.assertEqual(len({g['eiem_control_id'] for g in groups}), 2)

    def test_short_override_matches_only_a_unique_owner(self):
        objects, switchable = self._objects([('$\\A\\style', 0), ('$\\A\\style', 1)])
        key_swaps = {
            '$\\A\\style': {'key': 'K', 'values': [0, 1], 'section': 'KeyStyle'},
        }
        bpy_ = _FakeBpy()
        with patch('studio.pipeline.blender.export.switches.bpy', bpy_):
            info = create_efmi_switch_collections(
                objects, switchable, False, key_swaps, {},
                {'$style': {'label': 'Only'}}, validate_eff_key, 'test',
            )
        self.assertEqual(info[0]['label'], 'Only')
        self.assertEqual(info[0]['source_key'], 'K')
        self.assertEqual(info[0]['key'], 'K')

        # An exact fully-qualified override always outranks the short alias.
        bpy_exact = _FakeBpy()
        with patch('studio.pipeline.blender.export.switches.bpy', bpy_exact):
            exact = create_efmi_switch_collections(
                objects, switchable, False, key_swaps, {},
                {
                    '$style': {'label': 'Only'},
                    '$\\A\\style': {'label': 'Exact'},
                },
                validate_eff_key, 'test',
            )
        self.assertEqual(exact[0]['label'], 'Exact')

    def test_preview_and_blender_keep_later_declared_keys_free(self):
        variables = [('$alpha', 0), ('$alpha', 1), ('$zeta', 0), ('$zeta', 1)]
        objects, switchable = self._objects(variables)
        key_swaps = {
            '$alpha': {'values': [0, 1], 'section': 'KeyAlpha'},
            '$zeta': {
                'values': [0, 1], 'key': 'CTRL+SHIFT+1', 'section': 'KeyZeta',
            },
        }
        bpy_ = _FakeBpy()
        with patch('studio.pipeline.blender.export.switches.bpy', bpy_):
            info = create_efmi_switch_collections(
                objects, switchable, False, key_swaps, {},
                {}, validate_eff_key, 'test',
            )
        blender_keys = {item['variable']: item['key'] for item in info}
        self.assertEqual(blender_keys['$zeta'], 'CTRL+SHIFT+1')
        self.assertEqual(blender_keys['$alpha'], 'CTRL+SHIFT+2')

        preview = [
            {'variable': name, 'source_key': meta.get('key', '')}
            for name, meta in key_swaps.items()
        ]
        resolve_default_eff_keys(preview)
        self.assertEqual(
            {item['variable']: item['default_eff_key'] for item in preview},
            blender_keys,
        )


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
