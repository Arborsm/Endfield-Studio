from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from studio.ai.assistant import SupplementSpec
from studio.ai.mor import mor_candidates, stripe_evidence
from studio.pipeline.blender.export import textures
from studio.pipeline.efmi.material_decisions import decode_material_decision, serialize_material_decision
from studio.pipeline.efmi.model import ResourceDef
from studio.pipeline.supplement import build_material_decisions_from_supplement


class MorTests(unittest.TestCase):
    def test_seam_is_not_a_repeated_pattern(self):
        pixels = np.zeros((128, 128, 4), np.uint8)
        points = np.array([[.3, .5], [.7, .5]])
        pixels[64:] = 255
        self.assertFalse(stripe_evidence(pixels, points))
        pixels[::2, :, 3] = 100
        hit, = stripe_evidence(pixels, points)
        self.assertEqual((hit['direction'], hit['channel']), ('horizontal', 'A'))

    def test_shared_atlas_repair_is_bound_to_one_draw(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            src = root / 'shared.png'
            pixels = np.full((128, 128, 4), [25, 77, 128, 0], np.uint8)
            pixels[:, 64:, 1] = 100
            pixels[:, 64::2, 1] = 150
            Image.fromarray(pixels).save(src)
            original = src.read_bytes()
            uv = [(x, y) for x in (.2, .3, .7, .8) for y in (.2, .3, .4)]
            np.array(uv, '<f4').tofile(root / 'uv')
            np.arange(12, dtype='<u2').tofile(root / 'ib')
            draws = [SimpleNamespace(mesh_name=f'part{i}', texture_refs={'LightMap': 'ResourceM'},
                                     resources={}, first=i * 6, count=6, color_bindings={}) for i in range(2)]
            comp = SimpleNamespace(draws=draws, resources={'ib': 'I', 'vb1': 'V'})
            parsed = SimpleNamespace(components={2: comp}, resources={
                'ResourceM': ResourceDef('ResourceM', src.name),
                'I': ResourceDef('I', 'ib', stride=2), 'V': ResourceDef('V', 'uv', stride=8)})
            candidate, = mor_candidates(root, parsed)
            self.assertEqual(candidate['uv0_windows']['direction'], 'vertical')
            item = candidate['material_decision']
            sup = SupplementSpec(material_decisions=[item]).model_dump(exclude_none=True)
            decision, = build_material_decisions_from_supplement(parsed, sup)
            self.assertEqual(decision.key, (2, 1))
            recipe, = decode_material_decision(serialize_material_decision(decision)).bake_recipes
            self.assertEqual(recipe.params, {'channel': 'G', 'value': 125})
            for value in (True, -1, 256, 1.5):
                bad = dict(item, lightmap_channel=dict(item['lightmap_channel'], value=value))
                with self.assertRaises(ValueError):
                    build_material_decisions_from_supplement(parsed, {'material_decisions': [bad]})
            for idx in (None, False, -1, 0, 2):
                with self.assertRaises(ValueError):
                    build_material_decisions_from_supplement(
                        parsed, {'material_decisions': [dict(item, source_index=idx)]})
            draws[1].color_bindings['$alt'] = {'LightMap': 'ResourceOther'}
            self.assertFalse(mor_candidates(root, parsed))
            with self.assertRaises(ValueError):
                build_material_decisions_from_supplement(parsed, sup)
            with patch.object(textures, '_find_texconv', return_value=None):
                dst = textures.bake_lightmap_channel(src, root / 'baked', **recipe.params)
            self.assertFalse(textures._dds_is_srgb(dst))
            pixels[..., 1] = 125
            np.testing.assert_array_equal(textures._decode_rgba(dst), pixels)
            self.assertEqual(src.read_bytes(), original)
