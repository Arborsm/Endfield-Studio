"""Regression tests for RabbitFX multi-draw glow propagation and body emission activation."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from tests import _bootstrap  # noqa: F401

from studio.pipeline.adapters import AdapterContext, decide_materials
from studio.pipeline.blender.export.emission import _enabled as emission_enabled
from studio.pipeline.blender.export.textures import activate_material_emission
from studio.pipeline.efmi.parser import parse_mod


def _write_mod(root: Path, ini_text: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / 'mod.ini').write_text(ini_text, encoding='utf-8')
    (root / 'Textures').mkdir(exist_ok=True)
    (root / 'Textures' / 'b.dds').write_bytes(b'base')
    (root / 'Textures' / 'f.dds').write_bytes(b'glow')
    (root / 'Meshes').mkdir(exist_ok=True)
    (root / 'Meshes' / 'ib.buf').write_bytes(b'\x00' * 12)
    (root / 'Meshes' / 'vb0.buf').write_bytes(b'\x00' * 40)
    (root / 'Meshes' / 'vb1.buf').write_bytes(b'\x00' * 8)
    return root


def _common_resources() -> str:
    return (
        '\n[Resource_IB]\nformat = DXGI_FORMAT_R16_UINT\nstride = 6\nfilename = Meshes/ib.buf\n'
        '[Resource_VB0]\nstride = 40\nfilename = Meshes/vb0.buf\n'
        '[Resource_VB1]\nstride = 8\nfilename = Meshes/vb1.buf\n'
        '[ResourceB]\nfilename = Textures/b.dds\n'
        '[ResourceF]\nfilename = Textures/f.dds\n'
    )


class RabbitFxMultiDrawGlowTests(unittest.TestCase):
    def test_slider_guarded_glow_propagates_to_all_draws_after_run(self) -> None:
        ini = (
            '[Constants]\n'
            'global persist $Val_A = 0\n'
            'global persist $Outfit = 0\n'
            '\n[KeyOutfit]\nkey = 1\ntype = cycle\n$Outfit = 0,1\n'
            '\n[TextureOverride_Component0]\n'
            'hash = 00000001\nmatch_index_count = 18\nhandling = skip\n'
            'run = CommandList_Draw_Component0\n'
            '\n[CommandList_Draw_Component0]\n'
            'ib = ref Resource_IB\nvb0 = ref Resource_VB0\nvb1 = ref Resource_VB1\nvb2 = ref Resource_VB0\n'
            'Resource\\RabbitFX\\Diffuse = ref ResourceB\n'
            'run = CommandList\\RabbitFX\\SetTextures\n'
            'if $Val_A > 0\n'
            '    Resource\\RabbitFX\\GlowMap = ref ResourceF\n'
            '    $\\RabbitFX\\brightness = $Val_A\n'
            'endif\n'
            'run = CommandList\\RabbitFX\\Run\n'
            'drawindexed = 6, 0, 0\n'
            'drawindexed = 6, 6, 0\n'
            'if $Outfit == 1\n'
            '    drawindexed = 6, 12, 0\n'
            'endif\n'
            + _common_resources()
        )
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', ini)
            parsed = parse_mod(mod)
            decisions = decide_materials(AdapterContext(mod, None, None, parsed=parsed))
        self.assertEqual(len(parsed.components[0].draws), 3)
        for idx in range(3):
            dec = decisions.get((0, idx))
            self.assertIsNotNone(dec, f'missing decision for draw {idx}')
            self.assertIsNotNone(dec.emission, f'missing emission for draw {idx}')
            self.assertEqual(dec.emission.kind, 'slider')
            self.assertEqual(dec.emission.variable, '$Val_A')
            self.assertEqual(dec.emission.glow_resource, 'ResourceF')

    def test_scoped_glow_run_does_not_leak_outside_closed_if(self) -> None:
        ini = (
            '[Constants]\n'
            'global persist $Val_A = 0\n'
            'global persist $jacket = 0\n'
            '\n[KeyJacket]\nkey = 2\ntype = cycle\n$jacket = 0,1\n'
            '\n[TextureOverride_Component0]\n'
            'hash = 00000001\nmatch_index_count = 12\nhandling = skip\n'
            'run = CommandList_Draw_Component0\n'
            '\n[CommandList_Draw_Component0]\n'
            'ib = ref Resource_IB\nvb0 = ref Resource_VB0\nvb1 = ref Resource_VB1\nvb2 = ref Resource_VB0\n'
            'if $jacket == 1\n'
            '    if $Val_A > 0\n'
            '        Resource\\RabbitFX\\GlowMap = ref ResourceF\n'
            '        $\\RabbitFX\\brightness = $Val_A\n'
            '    endif\n'
            '    run = CommandList\\RabbitFX\\Run\n'
            '    drawindexed = 6, 0, 0\n'
            'endif\n'
            'drawindexed = 6, 6, 0\n'
            + _common_resources()
        )
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', ini)
            parsed = parse_mod(mod)
            decisions = decide_materials(AdapterContext(mod, None, None, parsed=parsed))
        self.assertEqual(len(parsed.components[0].draws), 2)
        self.assertIsNotNone(decisions[(0, 0)].emission)
        self.assertTrue((0, 1) not in decisions or decisions[(0, 1)].emission is None)

    def test_clean_second_run_and_null_clear_stop_glow_propagation(self) -> None:
        for label, breaker in (
            ('clean', 'run = CommandList\\RabbitFX\\Clean\n'),
            ('second_run', 'run = CommandList\\RabbitFX\\Run\n'),
            ('null_glow', 'Resource\\RabbitFX\\GlowMap = null\n'),
        ):
            with self.subTest(breaker=label):
                ini = (
                    '[Constants]\n'
                    'global persist $Val_A = 0\n'
                    '\n[TextureOverride_Component0]\n'
                    'hash = 00000001\nmatch_index_count = 12\nhandling = skip\n'
                    'run = CommandList_Draw_Component0\n'
                    '\n[CommandList_Draw_Component0]\n'
                    'ib = ref Resource_IB\nvb0 = ref Resource_VB0\nvb1 = ref Resource_VB1\nvb2 = ref Resource_VB0\n'
                    'if $Val_A > 0\n'
                    '    Resource\\RabbitFX\\GlowMap = ref ResourceF\n'
                    '    $\\RabbitFX\\brightness = $Val_A\n'
                    'endif\n'
                    'run = CommandList\\RabbitFX\\Run\n'
                    'drawindexed = 6, 0, 0\n'
                    f'{breaker}'
                    'drawindexed = 6, 6, 0\n'
                    + _common_resources()
                )
                with tempfile.TemporaryDirectory() as td:
                    mod = _write_mod(Path(td) / 'mod', ini)
                    parsed = parse_mod(mod)
                    decisions = decide_materials(AdapterContext(mod, None, None, parsed=parsed))
                self.assertEqual(len(parsed.components[0].draws), 2)
                self.assertIsNotNone(decisions[(0, 0)].emission)
                self.assertTrue((0, 1) not in decisions or decisions[(0, 1)].emission is None)

    def test_raw_crossib_slider_guarded_glow_propagates_to_subsequent_draws(self) -> None:
        ini = (
            '[Constants]\n'
            'global persist $Val_C = 0\n'
            '\n[TextureOverride_Raw]\n'
            'hash = deadbeef\n'
            'match_first_index = 0\n'
            'match_index_count = 12\n'
            'handling = skip\n'
            'ib = ref Resource_IB\nvb0 = ref Resource_VB0\nvb1 = ref Resource_VB1\nvb2 = ref Resource_VB0\n'
            'Resource\\RabbitFX\\Diffuse = ref ResourceB\n'
            'run = CommandList\\RabbitFX\\SetTextures\n'
            'if $Val_C > 0\n'
            '    Resource\\RabbitFX\\GlowMap = ref ResourceF\n'
            '    $\\RabbitFX\\brightness = $Val_C\n'
            'endif\n'
            'run = CommandList\\RabbitFX\\Run\n'
            'drawindexed = 6, 0, 0\n'
            'drawindexed = 6, 6, 0\n'
            + _common_resources()
        )
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', ini)
            parsed = parse_mod(mod)
            decisions = decide_materials(AdapterContext(mod, None, None, parsed=parsed))
        self.assertTrue(parsed.components)
        cid = next(iter(parsed.components))
        self.assertEqual(len(parsed.components[cid].draws), 2)
        for idx in range(2):
            dec = decisions.get((cid, idx))
            self.assertIsNotNone(dec, f'missing decision for raw draw {idx}')
            self.assertIsNotNone(dec.emission, f'missing emission for raw draw {idx}')
            self.assertEqual(dec.emission.kind, 'slider')
            self.assertEqual(dec.emission.variable, '$Val_C')
            self.assertEqual(dec.emission.glow_resource, 'ResourceF')

    def test_activate_material_emission_sets_keyword_when_addon_fallback_omits_it(self) -> None:
        # Official M_actor_*_body_01 materials omit _MetallicGlossMap, so
        # EFF_Blender's set_switch() returns without raising and writes only
        # eiem_float._UseEmission = '1' without eiem_keyword._EMISSION = '1'.
        body_mat = {
            'eiem_texture._BaseMap': 'textures/base.dds',
            'eiem_texture_scale._EmissionMap': '1,1',
            'eiem_float._UseEmission': '0',
            'eiem_float._EmissionBrightness': '1',
            'eiem_value4._EmissionColor': '0,0,0,1',
        }

        def _fake_set_switch(mat: dict, name: str, enabled: bool) -> None:
            mat['eiem_float.' + name] = '1' if enabled else '0'

        mock_addon = SimpleNamespace(
            material_editor=SimpleNamespace(
                features=SimpleNamespace(set_switch=_fake_set_switch)
            )
        )
        activate_material_emission(body_mat, mock_addon)
        self.assertEqual(body_mat['eiem_float._UseEmission'], '1')
        self.assertEqual(body_mat['eiem_keyword._EMISSION'], '1')
        self.assertEqual(body_mat['eiem_value4._EmissionColor'], '1,1,1,1')
        self.assertTrue(emission_enabled(body_mat))


if __name__ == '__main__':
    unittest.main()
