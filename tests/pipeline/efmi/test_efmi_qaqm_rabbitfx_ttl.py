"""Unit tests for QAQM persistbak defaults, non-rectangular toggles, RabbitFX/TTL, and switch overrides."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tests import _bootstrap  # noqa: F401
from studio.core.effkeys import validate_eff_key
from studio.pipeline.blender.export.conditions import disjoint_condition_boxes
from studio.pipeline.blender.export.switches import create_efmi_switch_collections
from studio.pipeline.efmi.parser import parse_mod


def _write_minimal_mod(root: Path, ini_text: str, extra_files: dict[str, bytes | str] | None = None) -> None:
    (root / 'mod.ini').write_text(ini_text, encoding='utf-8')
    (root / 'fx1.dds').write_bytes(b'DDS ')
    (root / 'fx2.dds').write_bytes(b'DDS ')
    (root / 'fx3.dds').write_bytes(b'DDS ')
    for rel, content in (extra_files or {}).items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding='utf-8')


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
        self.context = type('Ctx', (), {'scene': type('Scene', (), {'collection': scene_col})()})()
        self.data = type('Data', (), {'collections': _FakeCollections()})()


class _FakeObj(dict):
    def __init__(self, name: str, conditions: str) -> None:
        super().__init__()
        self.name = name
        self['efmi_conditions'] = conditions
        self['efmi_component'] = 0


class QaqmPersistbakAndToggleExprTests(unittest.TestCase):
    def test_qaqm_persistbak_backfills_missing_defaults_without_clobbering(self):
        ini = """
[Constants]
global $required_efmi_version = 1.46
global $object_guid = 100
global $mesh_vertex_count = 10
global $component_count = 1
global $max_instance_count = 1
global $bones_count = 1
global $swapvar_explicit = 3
global $draw_cleavage = 1

[KeyA]
key = 1
type = cycle
$\\QAQM\\Persist\\Bridge_01\\swapvar_a = -1,0

[KeyB]
key = 2
type = cycle
$\\QAQM\\Persist\\Bridge_01\\swapvar_b = 0,1,2

[KeyExplicit]
key = 3
type = cycle
$swapvar_explicit = 0,1,2,3

[CommandListProcessToggles]
$draw_cleavage = !(($\\QAQM\\Persist\\Bridge_01\\swapvar_a == 0) && (($\\QAQM\\Persist\\Bridge_01\\swapvar_b == 0) || ($\\QAQM\\Persist\\Bridge_01\\swapvar_b == 1)))

[TextureOverride_C0]
hash = 11111111
match_priority = 0
handling = skip
run = CommandList_Draw_Component0

[CommandList_Draw_Component0]
if $draw_cleavage
    drawindexed = 12, 0, 0
endif
"""
        bak = """
[Constants]
global persist $swapvar_a = -1
global persist $swapvar_b = 2
global persist $swapvar_explicit = 1
"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_minimal_mod(root, ini, {'mod.ini.qaqm-persistbak': bak})
            parsed = parse_mod(root)

        self.assertEqual(parsed.defaults['$\\QAQM\\Persist\\Bridge_01\\swapvar_a'], -1)
        self.assertEqual(parsed.defaults['$\\QAQM\\Persist\\Bridge_01\\swapvar_b'], 2)
        self.assertEqual(parsed.defaults['$swapvar_explicit'], 3)
        self.assertEqual(parsed.toggle_aliases['$draw_cleavage'][0], 'expr')
        self.assertEqual(parsed.defaults['$draw_cleavage'], 1)

        switch_domains = {
            var: list(meta.get('values') or ())
            for var, meta in parsed.key_swaps.items()
            if meta.get('values')
        }
        boxes = disjoint_condition_boxes(
            '$draw_cleavage',
            switch_domains,
            defaults=parsed.defaults,
            toggle_aliases=parsed.toggle_aliases,
        )
        self.assertTrue(boxes)


class RabbitFxAndTtlArmsTests(unittest.TestCase):
    def test_bindfxmap_clean_shadow_isolation_and_ttl_arms(self):
        ini = """
[Constants]
global $required_efmi_version = 1.46
global $object_guid = 200
global $mesh_vertex_count = 10
global $component_count = 1
global $max_instance_count = 1
global $bones_count = 1
global persist $swapvar_0 = 0
global persist $swapvar_2 = 0
global persist $swapvar_3 = 0

[Key0]
key = 1
type = cycle
$swapvar_0 = 0,1

[Key2]
key = 2
type = cycle
$swapvar_2 = 0,1,2

[Key3]
key = 3
type = cycle
$swapvar_3 = 0,1

[ResourceFXMap_fx1]
filename = fx1.dds
[ResourceFXMap_fx2]
filename = fx2.dds
[ResourceFXMap_fx3]
filename = fx3.dds

[CommandList_ClearRabbitFXTextures]
ps-t61 = null

[CommandList_SafeRabbitFX_Run_Skin]
run = CommandList_ClearRabbitFXTextures
if o0 !== null && ps->cb_size(0) == 45
    run = CommandList\\RabbitFX\\Run
else
    run = CommandList\\RabbitFX\\Clean
endif

[CommandList_BindFXMap_SkinTorso]
if $swapvar_0 == 0
    if $swapvar_2 == 0 || $swapvar_2 == 1
        Resource\\RabbitFX\\FXMap = ref ResourceFXMap_fx2
    else
        Resource\\RabbitFX\\FXMap = ref ResourceFXMap_fx3
    endif
else
    Resource\\RabbitFX\\FXMap = ref ResourceFXMap_fx1
endif
run = CommandList_SafeRabbitFX_Run_Skin

[CommandList_BindFXMap_SkinArms]
Resource\\RabbitFX\\FXMap = ref ResourceFXMap_fx1
run = CommandList_SafeRabbitFX_Run_Skin

[TextureOverride_C0]
hash = 22222222
match_priority = 0
handling = skip
run = CommandList_Draw_Component0

[CommandList_Draw_Component0]
if rt_width == rt_height
    run = CommandList_BindFXMap_SkinArms
    drawindexed = 99, 0, 0
endif
run = CommandList_BindFXMap_SkinTorso
drawindexed = 120, 0, 0
if $swapvar_3 == 0
    $\\EFMITTL\\first = 0
    $\\EFMITTL\\count = 62328
else
    $\\EFMITTL\\first = 51360
    $\\EFMITTL\\count = 10968
endif
run = CommandList\\EFMITTL\\Draw
run = CommandList\\RabbitFX\\Clean
drawindexed = 60, 120, 0
"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_minimal_mod(root, ini)
            parsed = parse_mod(root)

        draws = parsed.components[0].draws
        skin_torso = [d for d in draws if d.first == 0 and d.count == 120]
        self.assertEqual(len(skin_torso), 1)
        self.assertEqual(len(skin_torso[0].cutout_refs), 3)

        ttl_draws = [d for d in draws if d.ttl]
        self.assertEqual(len(ttl_draws), 2)
        self.assertEqual({(d.first, d.count) for d in ttl_draws}, {(0, 62328), (51360, 10968)})

        after_clean = [d for d in draws if d.first == 120 and d.count == 60]
        self.assertEqual(len(after_clean), 1)
        self.assertEqual(after_clean[0].cutout_refs, [])


class SwitchOverridesTests(unittest.TestCase):
    def test_case_insensitive_and_default_override(self):
        fake_bpy = _FakeBpy()
        objs = [
            _FakeObj('PartA', '$\\QAQM\\Persist\\Bridge\\SwapVar == 0'),
            _FakeObj('PartB', '$\\QAQM\\Persist\\Bridge\\SwapVar == 1'),
            _FakeObj('PartC', '$\\QAQM\\Persist\\Bridge\\SwapVar == 2'),
        ]
        switchable = {
            'PartA': [('$\\QAQM\\Persist\\Bridge\\SwapVar', 0)],
            'PartB': [('$\\QAQM\\Persist\\Bridge\\SwapVar', 1)],
            'PartC': [('$\\QAQM\\Persist\\Bridge\\SwapVar', 2)],
        }
        key_swaps = {
            '$\\QAQM\\Persist\\Bridge\\SwapVar': {
                'key': '6',
                'values': [0, 1, 2],
                'label': 'Outfit',
            }
        }
        overrides = {
            '$\\qaqm\\persist\\bridge\\swapvar': {
                'label': 'Cheongsam_Top',
                'default': 2,
            }
        }
        with patch('studio.pipeline.blender.export.switches.bpy', fake_bpy):
            info = create_efmi_switch_collections(
                objs,
                switchable,
                False,
                key_swaps,
                {'$\\QAQM\\Persist\\Bridge\\SwapVar': 0},
                overrides,
                validate_eff_key,
                'test',
            )
        self.assertEqual(len(info), 1)
        self.assertEqual(info[0]['label'], 'Cheongsam_Top')
        self.assertEqual(info[0]['default'], 2)

        # Invalid/out-of-domain default override is ignored cleanly.
        fake_bpy2 = _FakeBpy()
        bad_overrides = {
            '$\\qaqm\\persist\\bridge\\swapvar': {
                'default': 99,
            }
        }
        with patch('studio.pipeline.blender.export.switches.bpy', fake_bpy2):
            info2 = create_efmi_switch_collections(
                objs,
                switchable,
                False,
                key_swaps,
                {'$\\QAQM\\Persist\\Bridge\\SwapVar': 1},
                bad_overrides,
                validate_eff_key,
                'test',
            )
        self.assertEqual(info2[0]['default'], 1)

        # The published `$switch_<id>` follows the source switch, not chance:
        # both exports give the group the same id, another mod another one.
        groups = [
            next(c for c in bpy_.data.collections if c.get('eiem_switch_group'))
            for bpy_ in (fake_bpy, fake_bpy2)
        ]
        self.assertRegex(groups[0]['eiem_control_id'], r'^[0-9a-f]{16}$')
        self.assertEqual(groups[0]['eiem_control_id'], groups[1]['eiem_control_id'])
        fake_bpy3 = _FakeBpy()
        with patch('studio.pipeline.blender.export.switches.bpy', fake_bpy3):
            create_efmi_switch_collections(
                objs, switchable, False, key_swaps,
                {'$\\QAQM\\Persist\\Bridge\\SwapVar': 1}, {}, validate_eff_key, 'other mod',
            )
        other = next(c for c in fake_bpy3.data.collections if c.get('eiem_switch_group'))
        self.assertNotEqual(other['eiem_control_id'], groups[0]['eiem_control_id'])


if __name__ == '__main__':
    unittest.main()
