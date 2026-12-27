from pathlib import Path
from types import SimpleNamespace
import json
import tempfile
import unittest

import numpy as np
from PIL import Image

from studio.pipeline.blender.export.highlights import _highlight_plan, _neutral_samples, resolve_clothing_highlights
from studio.pipeline.efmi.material_decisions import MaterialDecision, MaterialParamRule
from tests.ecosystems.eff.test_texture_symmetry import _dds, _bc7_mode6


class _Mesh(dict):
    def __init__(self, u=0.25):
        super().__init__(eiem_target_asset='S_actor_x_cloth_02_lod0')
        self.polygons = range(32)
        self.loops = range(96)
        self.uv_layers = {'UV0': SimpleNamespace(data=self)}
        self.u = u

    def foreach_get(self, name, values):
        values.reshape(-1, 2)[:] = [self.u, .75]


class HighlightTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ramp = self.root / 'ramp.png'
        Image.new('RGB', (64, 1), (30, 150, 250)).save(self.ramp)
        pixels = np.full((8, 8, 4), [60, 180, 250, 255], dtype=np.uint8)
        pixels[4:, :4] = [32, 32, 32, 255]
        self.base = _dds(self.root / 'color.dds', 8, 8, pixels.tobytes(), fmt=29)
        self.mat = {'eiem_source': 'materials/m_actor_x_cloth_02.mat',
                    'eiem_texture._BaseMap': str(self.base), 'eiem_texture._SpecRampMap': str(self.ramp),
                    'eiem_texture._BumpMap': 'n.dds', 'eiem_texture._MetallicGlossMap': 'p.dds',
                    'efmi_donor_snapshot_json': json.dumps({'eiem_texture._BaseMap': 'old.png',
                                                           'eiem_texture._SpecRampMap': str(self.ramp)}),
                    'eiem_float._Specular': '1', 'eiem_float._UseSpecRampMap': '1',
                    'eiem_float._SpecRampIridescentMode': '1', 'eiem_float._ClearCoat': '1',
                    'eiem_float._UseMetallicGlossMap': '1', 'eiem_float._Metallic': '.75',
                    'eiem_float._Smoothness': '.5'}

    def edits(self, policy='auto', u=.25, matched=False, decision=None, **props):
        plan = _highlight_plan(self.mat | props, _Mesh(u), policy, matched, decision, {})
        return plan['edits'] if plan else {}

    def test_neutral_and_colored_parts_on_one_atlas_and_non_iridescent_ramp(self):
        self.assertEqual(self.edits(), {'_UseSpecRampMap': '0', '_SpecRampIridescentMode': '0', '_ClearCoat': '0'})
        self.assertFalse(self.edits(u=.75))
        self.assertEqual(self.edits(**{'eiem_float._ClearCoat': '0', 'eiem_float._SpecRampIridescentMode': '0'}),
                         {'_UseSpecRampMap': '0'})
        self.assertFalse(self.edits(matched=True))
        self.assertFalse(self.edits(u=1.1))
        self.assertFalse(self.edits(**{'eiem_texture_scale._BaseMap': '2,1'}))
        self.assertFalse(self.edits(**{'eiem_texture._BumpMap': ''}))
        Image.new('RGB', (64, 1), 'gray').save(self.ramp)
        self.assertFalse(self.edits())

    def test_one_material_shared_between_neutral_sleeves_and_glasses(self):
        class Material(dict):
            name = 'cloth'
            users = 2

            def copy(self):
                clone = Material(self)
                clone.name = 'cloth.001'
                return clone

        class Draw(dict):
            def __init__(self, name, condition):
                super().__init__(efmi_conditions=condition)
                self.name = name
                self.data = _Mesh()
                self.data.materials = [shared]

        def set_switch(mat, prop, enabled):
            mat['eiem_float.' + prop] = str(int(enabled))

        shared = Material(self.mat)
        draws = [Draw('A', r'$\outfit\Sleeves == 1'), Draw('B', r'$\outfit\Glasses == 1')]
        bindings = [dict(efmi_object=obj.name, material_slot=0, component=1, materials=['cloth']) for obj in draws]
        resolve_clothing_highlights(draws, bindings, set(), [], 'auto', SimpleNamespace(set_switch=set_switch))
        self.assertEqual(draws[0].data.materials[0]['eiem_float._ClearCoat'], '0')
        self.assertEqual(draws[1].data.materials[0]['eiem_float._ClearCoat'], '1')
        self.assertNotEqual(bindings[0]['materials'], bindings[1]['materials'])

    def test_bc7_sampling_reads_selected_blocks_not_atlas_padding(self):
        opaque = _bc7_mode6([7] + [15] * 15)
        transparent = _bc7_mode6([0] * 16)
        path = _dds(self.root / 'two.dds', 8, 8, transparent * 2 + opaque + transparent, fmt=99)
        self.assertTrue(_neutral_samples(path, _Mesh(.25)))
        self.assertIsNone(_neutral_samples(path, _Mesh(.75)))

    def test_manual_strategies_keep_or_remove_specular_independently(self):
        self.assertFalse(self.edits('original'))
        self.assertEqual(self.edits('neutral', u=.75), self.edits())
        self.assertEqual(self.edits('fabric'), self.edits() | {
            '_UseMetallicGlossMap': '0', '_Metallic': '0', '_Specular': '0', '_Smoothness': '0.3',
        })

    def test_authored_effects_and_non_cloth_are_not_neutralized(self):
        decision = MaterialDecision(1, 0, 'adapter', param_rules=(MaterialParamRule('_ClearCoat', 'float', '$x'),))
        for policy in ('auto', 'neutral', 'fabric'):
            self.assertFalse(self.edits(policy, decision=decision))
            self.assertFalse(self.edits(policy, **{'eiem_texture._SpecRampMap': 'custom.dds'}))
            self.assertFalse(self.edits(policy, **{'eiem_float._SilkStockings': '1'}))
            self.assertFalse(self.edits(policy, **{'eiem_float._UseMatcap': '1'}))
            self.assertFalse(self.edits(policy, **{'eiem_source': 'm_actor_x_hair_01.mat'}))
            self.assertFalse(self.edits(policy, **{'eiem_source': 'm_actor_x_body_01.mat'}))
            self.assertFalse(self.edits(policy, **{'eiem_texture._BaseMap': 'old.png'}))
