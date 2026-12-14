"""analyze's mirror check must recognise Endfield's prefix-style side names."""
import unittest

import numpy as np

from studio.cli.analyze import check_mirror_sanity
from studio.cli.analyze import mirrored_side_name


class MirroredSideName(unittest.TestCase):
    def test_side_token_forms(self):
        cases = {
            'L_breast_01_jnt': 'R_breast_01_jnt',
            'R_shortskirtA_01_jnt': 'L_shortskirtA_01_jnt',
            'Bip001_L_Calf': 'Bip001_R_Calf',
            'hair_L': 'hair_R',
            'ribbon_R2': 'ribbon_L2',
            'LeftHand': 'RightHand',
            'RightFoot': 'LeftFoot',
        }
        for leaf, want in cases.items():
            self.assertEqual(mirrored_side_name(leaf), want, leaf)

    def test_names_without_a_side(self):
        for leaf in ('Bip001_Spine2', 'Bip001_LThighTwist', 'Lower_belt', 'cloth_Ribbon'):
            self.assertIsNone(mirrored_side_name(leaf), leaf)


class CheckMirrorSanity(unittest.TestCase):
    def test_prefix_named_mirror_pairs_are_consistent(self):
        # 60 vertices on the left skinned to L_breast, their mirror images on
        # the right skinned to R_breast: a perfectly mirrored mesh.
        left = np.column_stack([np.linspace(0.05, 0.2, 60), np.linspace(1.0, 1.3, 60), np.zeros(60)])
        right = left * np.array([-1.0, 1.0, 1.0])
        mesh = {
            'part': 'PartC5_Component5',
            'positions': np.vstack([left, right]).astype(np.float32),
            'dom_leaf': ['L_breast_01_jnt'] * 60 + ['R_breast_01_jnt'] * 60,
        }
        result = check_mirror_sanity({'meshes': [mesh]})
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['consistency'], 1.0)
        self.assertEqual(result['worst_meshes'], [])


if __name__ == '__main__':
    unittest.main()
