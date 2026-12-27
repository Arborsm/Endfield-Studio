"""Which triangles the pre-export tangent repair touches (M14 vertex inflation)."""
import unittest

import numpy as np

from studio.pipeline.blender.export.transfer import tangent_stuck_triangles
from studio.pipeline.blender.export.transfer import triangles_needing_tangent_repair
from studio.pipeline.blender.export.transfer import unusable_tangent_frames

# Two triangles sharing an edge, one loop per corner.
TRI_VERTS = np.array([[0, 1, 2], [2, 1, 3]])
TRI_LOOPS = np.array([[0, 1, 2], [3, 4, 5]])
POSITIONS = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0]], dtype=np.float32)


def loop_uvs(vertex_uvs):
    """Per-corner UV0 written from one value per vertex, as reconstruct does."""
    return np.asarray(vertex_uvs, dtype=np.float32)[TRI_VERTS.reshape(-1)]


class TangentStuckTriangles(unittest.TestCase):
    def test_thin_but_nonzero_uv_triangle_is_left_alone(self):
        # A strap mapped to a narrow strip: determinant ~1e-12, far below the
        # old 1e-8 cut.  The add-on recovers its tangent, so nothing is stuck
        # and no corner may be rewritten (that is what split the vertices).
        uv = loop_uvs([[0.5, 0.2], [0.5 + 1e-6, 0.2], [0.5, 0.2 + 1e-6], [0.5 + 1e-6, 0.2 + 1e-6]])
        uv_stuck, pos_stuck = tangent_stuck_triangles(POSITIONS, uv, TRI_VERTS, TRI_LOOPS)
        self.assertFalse(uv_stuck.any())
        self.assertFalse(pos_stuck.any())

    def test_collapsed_and_collinear_uv_are_stuck(self):
        # Triangle 0 maps to one point; triangle 1 to a line of constant u.
        uv = loop_uvs([[0.3, 0.3], [0.3, 0.3], [0.3, 0.3], [0.3, 0.9]])
        uv_stuck, _ = tangent_stuck_triangles(POSITIONS, uv, TRI_VERTS, TRI_LOOPS)
        self.assertEqual(uv_stuck.tolist(), [True, True])

    def test_non_finite_uv_and_coincident_positions_are_stuck(self):
        uv = loop_uvs([[0, 0], [1, 0], [0, 1], [np.nan, 1]])
        positions = POSITIONS.copy()
        positions[1] = positions[0]
        uv_stuck, pos_stuck = tangent_stuck_triangles(positions, uv, TRI_VERTS, TRI_LOOPS)
        self.assertEqual(uv_stuck.tolist(), [False, True])
        self.assertEqual(pos_stuck.tolist(), [True, False])


class TrianglesNeedingTangentRepair(unittest.TestCase):
    def test_stuck_triangle_with_usable_frames_is_not_repaired(self):
        # MikkTSpace already gave every corner a frame (from the neighbouring
        # triangle), so the add-on never falls back to the stuck triangle.
        uv_bad, pos_bad = triangles_needing_tangent_repair(
            np.array([True, False]), np.array([False, False]), TRI_LOOPS, np.zeros(6, dtype=bool))
        self.assertFalse(uv_bad.any())
        self.assertFalse(pos_bad.any())

    def test_only_stuck_triangles_with_an_unusable_frame_are_repaired(self):
        bad = np.zeros(6, dtype=bool)
        bad[[1, 4]] = True  # one corner of each triangle has no Mikk frame
        uv_bad, pos_bad = triangles_needing_tangent_repair(
            np.array([True, False]), np.array([False, True]), TRI_LOOPS, bad)
        self.assertEqual(uv_bad.tolist(), [True, False])
        self.assertEqual(pos_bad.tolist(), [False, True])


class UnusableTangentFrames(unittest.TestCase):
    def test_matches_the_add_on_usable_rule(self):
        tangents = [[1, 0, 0], [0, 0, 0], [np.nan, 0, 0], [0, 1, 0], [0, 0, 1]]
        signs = [1, 1, -1, 0, -1]
        self.assertEqual(unusable_tangent_frames(tangents, signs).tolist(),
                         [False, True, True, True, False])


if __name__ == '__main__':
    unittest.main()
