"""Tests for the official texture suffix taxonomy and pixel heuristics.

The pixel tests sample the official unpacked PNG corpus
(``<data-root>/inputs/eff-character-sources``) when present and skip otherwise;
the suffix tests are self-contained.
"""
from __future__ import annotations

import unittest
from pathlib import Path

import numpy as np

from tests import _bootstrap  # noqa: F401

from studio.paths import data_root
from studio.pipeline.efmi.texture_heuristics import official_suffix_role
from studio.pipeline.efmi.texture_pixels import (
    classify_rgba,
    face_map_role,
    is_diff_ramp,
    load_rgba,
    material_map_role,
)

CORPUS = data_root() / 'inputs' / 'eff-character-sources'


class OfficialSuffixTests(unittest.TestCase):
    def test_single_letter_suffixes(self):
        self.assertEqual(official_suffix_role('T_actor_liino_hair_01_D'), 'Diffuse')
        self.assertEqual(official_suffix_role('T_actor_liino_hair_01_P'), 'LightMap')
        self.assertEqual(official_suffix_role('T_actor_liino_face_01_N'), 'NormalMap')
        self.assertEqual(official_suffix_role('T_actor_liino_hair_01_HN'), 'NormalMap')
        self.assertEqual(official_suffix_role('T_actor_chen_cloth_01_E'), 'Emissive')

    def test_multi_letter_suffixes(self):
        self.assertEqual(official_suffix_role('T_actor_common_hair_03_RD'), 'DiffRamp')
        self.assertEqual(official_suffix_role('T_actor_common_hair_10_RS'), 'SpecRamp')
        self.assertEqual(official_suffix_role('T_actor_liino_hair_01_ST'), 'OutlineMask')
        self.assertEqual(official_suffix_role('T_actor_common_female_face_03_SDF'), 'SDFLightmap')
        self.assertEqual(official_suffix_role('T_actor_x_MRO'), 'MRO')

    def test_compound_masks_win_over_bare_m(self):
        self.assertEqual(official_suffix_role('T_actor_common_female_face_03_cm_M'), 'SDFMask')
        self.assertEqual(official_suffix_role('T_actor_common_face_01_hl_M'), 'Highlight')
        self.assertEqual(official_suffix_role('T_actor_liino_hair_01_sw_M'), 'HairBrowMask')

    def test_lut_d_is_shadow_lut_not_diffuse(self):
        self.assertEqual(official_suffix_role('T_actor_common_femaleskincolor01_lut_D'), 'ShadowLut')
        self.assertEqual(official_suffix_role('T_actor_common_cloth_lut_01_D'), 'ShadowLut')

    def test_numeric_resource_id_is_stripped(self):
        self.assertEqual(official_suffix_role('TextureT_actor_liino_hair_01_D_33'), 'Diffuse')
        self.assertEqual(official_suffix_role('T_actor_liino_hair_01_P_36.dds'), 'LightMap')

    def test_ambiguous_and_nonofficial_names_fall_through(self):
        self.assertIsNone(official_suffix_role('T_actor_common_hairline_03_M'))  # bare _M ambiguous
        self.assertIsNone(official_suffix_role('Resource_body_DiffuseMap'))
        self.assertIsNone(official_suffix_role('9750205d'))
        self.assertIsNone(official_suffix_role(''))

    def test_case_sensitive_no_false_positive_on_lowercase(self):
        # lowercase trailing letters are not official suffixes
        self.assertIsNone(official_suffix_role('some_texture_d'))
        self.assertIsNone(official_suffix_role('filename_mode'))


def corpus_png(pattern: str) -> Path | None:
    if not CORPUS.is_dir():
        return None
    for p in sorted(CORPUS.glob(f'*/textures/{pattern}')):
        return p
    return None


@unittest.skipUnless(CORPUS.is_dir(), 'official texture corpus not present')
class PixelHeuristicCorpusTests(unittest.TestCase):
    """Validate ported nahida pixel heuristics against official textures."""

    def load(self, pattern: str) -> np.ndarray:
        path = corpus_png(pattern)
        if path is None:
            # The corpus directory may only hold the packages converted so far;
            # individual textures are optional fixtures, not required inputs.
            self.skipTest(f'corpus texture not present: {pattern}')
        arr = load_rgba(path)
        self.assertIsNotNone(arr)
        return arr

    def test_diff_ramp_shape_and_alpha(self):
        arr = self.load('T_actor_common_hair_03_RD.png')
        self.assertTrue(is_diff_ramp(arr))
        self.assertEqual(classify_rgba(arr), 'DiffRamp')

    def test_normal_map_disk(self):
        arr = self.load('T_actor_liino_body_01_N.png')
        self.assertEqual(material_map_role(arr), 'NormalMap')

    def test_split_normal_map_disk(self):
        arr = self.load('T_actor_liino_hair_01_HN.png')
        self.assertEqual(material_map_role(arr), 'NormalMap')

    def test_lightmap_vote(self):
        arr = self.load('T_actor_liino_hair_01_P.png')
        self.assertEqual(material_map_role(arr), 'LightMap')

    def test_highlight_map(self):
        arr = self.load('T_actor_common_face_01_hl_M.png')
        self.assertEqual(face_map_role(arr), 'Highlight')

    def test_gray_mask_is_not_lightmap(self):
        # Hairline masks are single-channel gray: the pixel vote must abstain
        # rather than misreport them as light maps.
        arr = self.load('T_actor_common_hairline_03_M.png')
        self.assertIsNone(material_map_role(arr))


if __name__ == '__main__':
    unittest.main()
