"""Regression: LOD0 palette substitution must also match meshes whose filenames
carry a submesh suffix after the LOD token (`fur_01_lod0_20`/`fur_01_lod1_8`).

The original `_lod\d+$` family regex never matched those names, so the LOD0
palette-order substitution silently skipped them and merged-skeleton slots for
fur/ear/tail donor components were labeled in LOD1 order — vertices weighted to
tail bones rendered as sky-high spikes during animation (T-pose stays clean
because rest skinning is self-cancelling).
"""
import re
import unittest

from studio.pipeline.blender.bone_slots import _FAMILY_RE


class TestLodFamilyRegex(unittest.TestCase):
    def test_plain_lod_suffix_matches(self):
        self.assertEqual(
            _FAMILY_RE.sub('', 'S_actor_tangtang_body_01_lod0'),
            'S_actor_tangtang_body_01',
        )
        self.assertEqual(
            _FAMILY_RE.sub('', 'S_actor_tangtang_body_01_lod1'),
            'S_actor_tangtang_body_01',
        )

    def test_submesh_suffixed_lod_matches(self):
        self.assertEqual(
            _FAMILY_RE.sub('', 'S_actor_tangtang_fur_01_lod0_20'),
            'S_actor_tangtang_fur_01',
        )
        self.assertEqual(
            _FAMILY_RE.sub('', 'S_actor_tangtang_fur_01_lod1_8'),
            'S_actor_tangtang_fur_01',
        )

    def test_family_groups_lods_together(self):
        families = {
            _FAMILY_RE.sub('', name)
            for name in (
                'S_actor_tangtang_fur_01_lod0_20',
                'S_actor_tangtang_fur_01_lod1_8',
                'S_actor_tangtang_fur_01_lod2',
                'S_actor_tangtang_fur_01_lod3',
            )
        }
        self.assertEqual(families, {'S_actor_tangtang_fur_01'})

    def test_non_lod_names_untouched(self):
        self.assertEqual(_FAMILY_RE.sub('', 'S_actor_tangtang_face_01'), 'S_actor_tangtang_face_01')
        # a trailing _lodN-like token in the middle of the name must not strip
        self.assertEqual(
            _FAMILY_RE.sub('', 'S_actor_x_lod1_extra'),
            'S_actor_x_lod1_extra',
        )


if __name__ == '__main__':
    unittest.main()
