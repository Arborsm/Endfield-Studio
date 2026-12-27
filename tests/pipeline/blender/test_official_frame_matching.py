"""Which official vertex a reconstructed vertex inherits its tangent frame from."""
import unittest

import numpy as np

from studio.pipeline.blender.export.materials import match_official_vertices


def _split(rows):
    rows = np.asarray(rows, dtype=np.int64)
    return rows[:, :3], rows[:, 3:]


# One triangle, shipped twice as a double-sided shell: the back copy repeats
# every (position, UV0) of the front with the reversed winding and the
# opposite normal (Moonlit C16, chr_0035 skill_01).
SHELL = [
    (0, 0, 0, 0, 0),
    (10, 0, 0, 10, 0),
    (0, 10, 0, 0, 10),
    (0, 0, 0, 0, 0),
    (10, 0, 0, 10, 0),
    (0, 10, 0, 0, 10),
]
SHELL_TRIS = [(0, 1, 2), (3, 5, 4)]
SHELL_FRAMES = [
    (1, 0, 0, 1, 0, 0, 1),
    (1, 0, 0, 1, 0, 0, 1),
    (1, 0, 0, 1, 0, 0, 1),
    (1, 0, 0, -1, 0, 0, -1),
    (1, 0, 0, -1, 0, 0, -1),
    (1, 0, 0, -1, 0, 0, -1),
]


class OfficialFrameMatchingTests(unittest.TestCase):
    def match(self, ef_rows, ef_tris, off_rows, off_tris, frames=None):
        ef_co, ef_uv = _split(ef_rows)
        off_co, off_uv = _split(off_rows)
        return match_official_vertices(
            ef_co, ef_uv, ef_tris, off_co, off_uv, off_tris,
            None if frames is None else np.asarray(frames, dtype=np.float64),
        )

    def test_double_sided_copies_resolve_through_winding(self):
        # The reconstructed draw lists the back face first; each copy must
        # still get its own side's frame, not the first vertex at the position.
        ef_rows = SHELL[3:] + SHELL[:3]
        ef_tris = [(0, 2, 1), (3, 4, 5)]
        matches, counts = self.match(ef_rows, ef_tris, SHELL, SHELL_TRIS, SHELL_FRAMES)
        self.assertEqual(matches.tolist(), [3, 4, 5, 0, 1, 2])
        self.assertEqual(counts, {'exact': 0, 'corner': 6, 'position': 0, 'unmatched': 0})

    def test_unique_key_is_exact(self):
        rows = [(0, 0, 0, 0, 0), (10, 0, 0, 10, 0), (0, 10, 0, 0, 10)]
        matches, counts = self.match(rows[::-1], [(2, 1, 0)], rows, [(0, 1, 2)])
        self.assertEqual(matches.tolist(), [2, 1, 0])
        self.assertEqual(counts['exact'], 3)

    def test_duplicate_key_without_corner_evidence_stays_unmatched(self):
        # The draw keeps one shell vertex but rebuilt its triangle: nothing
        # tells which side's copy it is.
        ef_rows = [SHELL[0], (5, 5, 5, 1, 1), (6, 6, 6, 2, 2)]
        matches, counts = self.match(ef_rows, [(0, 1, 2)], SHELL, SHELL_TRIS, SHELL_FRAMES)
        self.assertEqual(matches.tolist(), [-1, -1, -1])
        self.assertEqual(counts['unmatched'], 3)

    def test_absent_corner_does_not_veto_a_present_one(self):
        # Vertex 0 sits in an official front triangle and in an edited one.
        ef_rows = SHELL[:3] + [(-10, 0, 0, 5, 5)]
        ef_tris = [(0, 1, 2), (0, 2, 3)]
        matches, _counts = self.match(ef_rows, ef_tris, SHELL, SHELL_TRIS, SHELL_FRAMES)
        self.assertEqual(matches.tolist(), [0, 1, 2, -1])

    def test_candidates_with_one_frame_are_interchangeable(self):
        same = [SHELL_FRAMES[0]] * 6
        # Both official copies share the winding, so the corners cannot
        # separate them; identical frames make either one correct.
        matches, counts = self.match(SHELL[:3], [(0, 1, 2)], SHELL, [(0, 1, 2), (3, 4, 5)], same)
        self.assertEqual(matches.tolist(), [0, 1, 2])
        self.assertEqual(counts['corner'], 3)
        # Different frames on the same corners stay unresolved.
        matches, counts = self.match(SHELL[:3], [(0, 1, 2)], SHELL, [(0, 1, 2), (3, 4, 5)], SHELL_FRAMES)
        self.assertEqual(matches.tolist(), [-1, -1, -1])

    def test_position_only_match_requires_one_frame_at_the_position(self):
        # UV edited: the position alone decides only when every official
        # vertex there carries the same frame.
        ef_rows = [(0, 0, 0, 7, 7), (10, 0, 0, 7, 8), (0, 10, 0, 8, 7)]
        matches, counts = self.match(ef_rows, [(0, 1, 2)], SHELL, SHELL_TRIS, SHELL_FRAMES)
        self.assertEqual(matches.tolist(), [-1, -1, -1])
        matches, counts = self.match(ef_rows, [(0, 1, 2)], SHELL[:3], [(0, 1, 2)], SHELL_FRAMES[:3])
        self.assertEqual(matches.tolist(), [0, 1, 2])
        self.assertEqual(counts['position'], 3)


if __name__ == '__main__':
    unittest.main()
