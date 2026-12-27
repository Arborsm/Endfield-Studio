"""Unit tests for offline Unity Humanoid muscle-curve decoding and GLB cache versioning."""
from __future__ import annotations

import math
from pathlib import Path
import tempfile
import unittest
import zlib

import numpy as np

from studio.viewer.local_anim_glb import ensure_clip_cache_version
from studio.viewer.local_anim_humanoid import (
    decode_humanoid_channels,
    has_humanoid_muscles,
)


def _crc(path: str) -> int:
    return zlib.crc32(path.encode('utf-8')) & 0xFFFFFFFF


def _make_synthetic_human() -> tuple[dict, dict[str, int]]:
    """Build a minimal synthetic Humanoid skeleton with Root, Hips, Spine, Legs, Arms."""
    identity_q = [0.0, 0.0, 0.0, 1.0]
    default_axes = {
        'preQ': identity_q,
        'postQ': identity_q,
        'sgn': [1.0, 1.0, 1.0],
        'min': [-1.0, -1.0, -1.0],
        'max': [1.0, 1.0, 1.0],
        'length': 0.2,
    }
    raw_nodes = [
        ('Root', -1, [0.0, 0.0, 0.0], None),
        ('Root/Bip001', 0, [0.0, 1.0, 0.0], default_axes),
        ('Root/Bip001/Bip001_Spine', 1, [0.0, 0.2, 0.0], default_axes),
        ('Root/Bip001/Bip001_L_Thigh', 1, [-0.1, 0.0, 0.0], default_axes),
        ('Root/Bip001/Bip001_R_Thigh', 1, [0.1, 0.0, 0.0], default_axes),
        ('Root/Bip001/Bip001_L_UpperArm', 2, [-0.2, 0.3, 0.0], default_axes),
        ('Root/Bip001/Bip001_R_UpperArm', 2, [0.2, 0.3, 0.0], default_axes),
        ('Root/Bip001/Bip001_L_Forearm', 5, [-0.25, 0.0, 0.0], default_axes),
        ('Root/Bip001/Bip001_L_Hand', 7, [-0.25, 0.0, 0.0], default_axes),
    ]
    nodes = []
    crc_to_idx: dict[str, int] = {}
    for i, (path, parent, t, ax) in enumerate(raw_nodes):
        c = _crc(path)
        nodes.append({
            'parent': parent,
            'crc': c,
            'path': path,
            't': t,
            'q': identity_q,
            'axes': ax,
        })
        crc_to_idx[str(c)] = i

    hbi = [-1] * 25
    hbi[0] = 1   # Hips
    hbi[1] = 3   # LeftUpperLeg
    hbi[2] = 4   # RightUpperLeg
    hbi[7] = 2   # Spine
    hbi[14] = 5  # LeftUpperArm
    hbi[15] = 6  # RightUpperArm
    hbi[16] = 7  # LeftLowerArm
    hbi[18] = 8  # LeftHand

    masses = [0.0] * 25
    masses[0] = 1.0

    human = {
        'scale': 1.0,
        'upperLegTwist': 1.0,
        'legTwist': 0.0,
        'armTwist': 1.0,
        'foreArmTwist': 0.0,
        'humanBoneIndex': hbi,
        'humanBoneMass': masses,
        'nodes': nodes,
    }
    return human, crc_to_idx


class TestLocalAnimHumanoid(unittest.TestCase):
    def test_has_humanoid_muscles_detection(self) -> None:
        # Generic UI clip: only Root/Motion 0..13, no body muscles 42..102
        self.assertFalse(has_humanoid_muscles(list(range(14))))
        # Humanoid locomotion/battle clip: 0..142
        self.assertTrue(has_humanoid_muscles(list(range(143))))
        # Missing RootT/RootQ
        self.assertFalse(has_humanoid_muscles([42, 43, 44]))

    def test_spine_rotation_and_forearm_twist_transfer(self) -> None:
        human, crc_to_idx = _make_synthetic_human()
        attrs = list(range(103))
        n_frames = 4
        fmat = np.zeros((n_frames, len(attrs)), dtype=np.float32)
        # Identity RootQ (attr 13 = w = 1.0), RootT at (0, 1, 0)
        fmat[:, 8] = 1.0
        fmat[:, 13] = 1.0
        # Spine Front-Back (attr 42 -> z axis) = +0.5 rad on frames 1..3
        fmat[:, 42] = [0.0, 0.5, 0.5, 0.0]
        # LeftLowerArm twist (attr 91 -> x axis) = +0.6 rad; with foreArmTwist=0.0,
        # 100% of the twist should transfer to LeftHand (node 8) and 0% stay on Forearm (node 7).
        fmat[:, 91] = [0.0, 0.6, 0.6, 0.0]

        existing: set[tuple[int, str]] = set()
        channels = decode_humanoid_channels(
            human, fmat, attrs, crc_to_idx, existing, collapse_allowed=False,
        )
        by_target = {(idx, kind): vals for idx, kind, vals, _ in channels}

        # Hips translation and rotation must be emitted
        self.assertIn((1, 'translation'), by_target)
        self.assertIn((1, 'rotation'), by_target)

        # Spine rotation at frame 1: Unity Qz(+0.5) -> glTF RH (0, 0, -sin(0.25), cos(0.25))
        spine_q1 = by_target[(2, 'rotation')][1]
        expected_spine = np.array([0.0, 0.0, -math.sin(0.25), math.cos(0.25)], dtype=np.float32)
        self.assertAlmostEqual(float(np.abs(np.dot(spine_q1, expected_spine))), 1.0, places=5)

        # Forearm stays identity (0% twist), Hand gets full +0.6 rad X twist
        forearm_q1 = by_target[(7, 'rotation')][1]
        self.assertAlmostEqual(float(abs(forearm_q1[3])), 1.0, places=5)
        hand_q1 = by_target[(8, 'rotation')][1]
        expected_hand = np.array([math.sin(0.3), 0.0, 0.0, math.cos(0.3)], dtype=np.float32)
        self.assertAlmostEqual(float(np.abs(np.dot(hand_q1, expected_hand))), 1.0, places=5)

    def test_existing_targets_not_duplicated(self) -> None:
        human, crc_to_idx = _make_synthetic_human()
        attrs = list(range(103))
        fmat = np.zeros((2, len(attrs)), dtype=np.float32)
        fmat[:, 13] = 1.0
        existing = {(1, 'rotation'), (2, 'rotation')}
        channels = decode_humanoid_channels(
            human, fmat, attrs, crc_to_idx, existing, collapse_allowed=False,
        )
        emitted = {(idx, kind) for idx, kind, _, _ in channels}
        self.assertNotIn((1, 'rotation'), emitted)
        self.assertNotIn((2, 'rotation'), emitted)
        self.assertIn((1, 'translation'), emitted)

    def test_ensure_clip_cache_version_invalidates_stale_glbs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            clips_dir = Path(tmp) / 'clips'
            clips_dir.mkdir()
            stale = clips_dir / 'old_tpose.glb'
            stale.write_bytes(b'glTF' + b'\x00' * 100)
            ensure_clip_cache_version(clips_dir)
            self.assertFalse(stale.exists())
            self.assertTrue((clips_dir / '.glb-version').is_file())

            # Second call keeps newly generated GLBs
            fresh = clips_dir / 'new_humanoid.glb'
            fresh.write_bytes(b'glTF' + b'\x00' * 100)
            ensure_clip_cache_version(clips_dir)
            self.assertTrue(fresh.exists())


if __name__ == '__main__':
    unittest.main()
