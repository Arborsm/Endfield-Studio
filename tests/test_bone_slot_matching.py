"""Regression tests for component -> official mesh index-count matching."""
import unittest
from types import SimpleNamespace

import _bootstrap  # noqa: F401
from studio.pipeline.blender.bone_slots import _match_mesh


def mesh(name, index_count, lod=0):
    return {
        'file': f'{name}.mesh',
        'name': name,
        'lod': lod,
        'index_count': index_count,
        'submeshes': [(0, 0, index_count, 0, 0, 0)],
    }


class MatchMeshTests(unittest.TestCase):
    def test_exact_index_count_still_wins(self):
        body = mesh('body_01_lod0', 17037)
        comp = SimpleNamespace(match_index_count=17037)
        matched, _sub, slot = _match_mesh(comp, [body, mesh('cloth_01_lod0', 102882)])
        self.assertIs(matched, body)
        self.assertEqual(slot, 0)

    def test_near_index_count_matches_laevatain_maid_components(self):
        # EFMI maid components carry a few extra indices:
        # 102927 -> cloth_01 102882, 17337 -> body_01 17037, 61923 -> cloth_02 61935
        body = mesh('body_01_lod0', 17037)
        cloth1 = mesh('cloth_01_lod0', 102882)
        cloth2 = mesh('cloth_02_lod0', 61935)
        meshes = [body, cloth1, cloth2]
        for count, expected in ((102927, cloth1), (17337, body), (61923, cloth2)):
            matched, _sub, _slot = _match_mesh(
                SimpleNamespace(match_index_count=count), meshes
            )
            self.assertIs(matched, expected, count)

    def test_count_far_outside_tolerance_is_unmapped(self):
        body = mesh('body_01_lod0', 17037)
        matched, _sub, _slot = _match_mesh(
            SimpleNamespace(match_index_count=40000), [body]
        )
        self.assertIsNone(matched)


if __name__ == '__main__':
    unittest.main()
