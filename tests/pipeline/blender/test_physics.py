"""Unit tests for physics inherit bone-overlap deduplication (#24)."""
from __future__ import annotations

from pathlib import Path
import sys
import unittest

from studio.pipeline.blender.physics import deduplicate_physics_group_paths


def _assert_valid_physics_groups(test: unittest.TestCase, resolved: list[list[str]]) -> None:
    """Assert EFF invariants: valid FIXED/MOVE chains and zero shared MOVE bones."""
    moving_bones: set[str] = set()
    for idx, paths in enumerate(resolved):
        if not paths:
            continue
        test.assertGreaterEqual(len(paths), 2, f'group {idx} has < 2 nodes: {paths}')
        path_set = set(paths)
        roots = [
            p for p in paths
            if (p.rsplit('/', 1)[0] if '/' in p else '') not in path_set
        ]
        moves = [p for p in paths if p not in roots]
        test.assertTrue(roots, f'group {idx} has no FIXED root')
        test.assertTrue(moves, f'group {idx} has no MOVE node')
        for root in roots:
            cur = root.rsplit('/', 1)[0] if '/' in root else ''
            while cur:
                test.assertNotIn(
                    cur, path_set,
                    f'group {idx} FIXED root {root} sits below active ancestor {cur}',
                )
                cur = cur.rsplit('/', 1)[0] if '/' in cur else ''
        for bone in moves:
            test.assertNotIn(
                bone, moving_bones,
                f'two physics groups drive the same MOVE bone: {bone}',
            )
            moving_bones.add(bone)


class PhysicsDeduplicationTests(unittest.TestCase):
    def test_nested_attachment_chain_keeps_subchain_and_trims_parent(self):
        # Mirrors chr_0032_lizhiyan Cape_Bag_01 vs Cape_01 (#24).
        cape_bag = [
            'Root/Spine2/M_cape_01_jnt/beltA_01_jnt',
            'Root/Spine2/M_cape_01_jnt/beltA_01_jnt/beltA_02_jnt',
            'Root/Spine2/M_cape_01_jnt/beltA_01_jnt/beltA_02_jnt/beltA_03_jnt',
            'Root/Spine2/M_cape_01_jnt/beltA_01_jnt/beltA_02_jnt/beltA_03_jnt/beltA_04_jnt',
        ]
        cape = [
            'Root/Spine2/M_cape_01_jnt',
            'Root/Spine2/M_cape_01_jnt/M_cape_02_jnt',
            'Root/Spine2/M_cape_01_jnt/beltA_01_jnt',
            'Root/Spine2/M_cape_01_jnt/beltA_01_jnt/beltA_02_jnt',
        ]
        resolved, report = deduplicate_physics_group_paths([cape_bag, cape])
        _assert_valid_physics_groups(self, resolved)
        self.assertEqual(resolved[0], cape_bag)
        self.assertEqual(
            resolved[1],
            [
                'Root/Spine2/M_cape_01_jnt',
                'Root/Spine2/M_cape_01_jnt/M_cape_02_jnt',
                'Root/Spine2/M_cape_01_jnt/beltA_01_jnt',
            ],
        )
        self.assertEqual(len(report), 1)
        self.assertEqual(report[0]['group_index'], 1)
        self.assertEqual(
            report[0]['dropped'],
            ['Root/Spine2/M_cape_01_jnt/beltA_01_jnt/beltA_02_jnt'],
        )

    def test_same_root_prefers_group_with_continuing_branch(self):
        # Mirrors chr_0035_liino MC_Liino_Bag vs MC_Liino_Skirt (#24).
        bag = [
            'Root/Spine/skirt_L_01',
            'Root/Spine/skirt_L_01/love_01',
            'Root/Spine/skirt_L_01/love_01/love_02',
            'Root/Spine/skirt_L_01/love_01/bag_01',
            'Root/Spine/skirt_L_01/love_01/bag_01/bag_02',
        ]
        skirt = [
            'Root/Spine/skirt_L_01',
            'Root/Spine/skirt_L_01/love_01',
            'Root/Spine/skirt_L_01/love_01/love_02',
            'Root/Spine/skirt_L_01/skirt_L_02',
            'Root/Spine/skirt_L_01/skirt_L_02/skirt_L_03',
        ]
        resolved, _report = deduplicate_physics_group_paths([skirt, bag])
        _assert_valid_physics_groups(self, resolved)
        self.assertEqual(resolved[1], bag)
        self.assertEqual(
            resolved[0],
            [
                'Root/Spine/skirt_L_01',
                'Root/Spine/skirt_L_01/skirt_L_02',
                'Root/Spine/skirt_L_01/skirt_L_02/skirt_L_03',
            ],
        )

    def test_duplicate_branch_prunes_childless_root(self):
        # Mirrors chr_0033_camille SkirtBack_01 vs SkirtLeftBack_01.
        skirt_back = [
            'Root/Pelvis/R_skirtD_01',
            'Root/Pelvis/R_skirtD_01/R_skirtD_02',
            'Root/Pelvis/L_skirtD_01',
            'Root/Pelvis/L_skirtD_01/L_skirtD_02',
            'Root/Pelvis/L_skirtD_01/L_skirtD_02/L_skirtD_03',
        ]
        skirt_left = [
            'Root/Pelvis/L_skirtC_01',
            'Root/Pelvis/L_skirtC_01/L_skirtC_02',
            'Root/Pelvis/L_skirtD_01',
            'Root/Pelvis/L_skirtD_01/L_skirtD_02',
            'Root/Pelvis/L_skirtD_01/L_skirtD_02/L_skirtD_03',
        ]
        resolved, _report = deduplicate_physics_group_paths([skirt_back, skirt_left])
        _assert_valid_physics_groups(self, resolved)
        self.assertEqual(resolved[0], skirt_back)
        self.assertEqual(
            resolved[1],
            ['Root/Pelvis/L_skirtC_01', 'Root/Pelvis/L_skirtC_01/L_skirtC_02'],
        )

    def test_selection_data_ignore_loses_conflict_even_with_deeper_root(self):
        # Deeper sub-group marked bone as IGNORE in selectionData -> parent keeps it.
        skirt = [
            'Root/Spine/skirt_R_01',
            'Root/Spine/skirt_R_01/skirt_R_02',
            'Root/Spine/skirt_R_01/skirt_R_02/skirt_R_03',
            'Root/Spine/skirt_R_01/skirt_R_02/skirt_R_03/skirt_R_04',
        ]
        ribbon = [
            'Root/Spine/skirt_R_01/skirt_R_02',
            'Root/Spine/skirt_R_01/skirt_R_02/yd_01',
            'Root/Spine/skirt_R_01/skirt_R_02/skirt_R_03',
            'Root/Spine/skirt_R_01/skirt_R_02/skirt_R_03/skirt_R_04',
        ]
        ignored = [
            set(),
            {
                'Root/Spine/skirt_R_01/skirt_R_02/skirt_R_03',
                'Root/Spine/skirt_R_01/skirt_R_02/skirt_R_03/skirt_R_04',
            },
        ]
        resolved, _report = deduplicate_physics_group_paths([skirt, ribbon], ignored)
        _assert_valid_physics_groups(self, resolved)
        self.assertEqual(resolved[0], skirt)
        self.assertEqual(
            resolved[1],
            [
                'Root/Spine/skirt_R_01/skirt_R_02',
                'Root/Spine/skirt_R_01/skirt_R_02/yd_01',
            ],
        )

    def test_fully_shadowed_group_becomes_empty(self):
        a = ['Root/A', 'Root/A/B', 'Root/A/B/C']
        b = ['Root/A', 'Root/A/B', 'Root/A/B/C']
        resolved, report = deduplicate_physics_group_paths([a, b])
        _assert_valid_physics_groups(self, resolved)
        self.assertEqual(resolved[0], a)
        self.assertEqual(resolved[1], [])
        self.assertEqual(report[0]['kept_count'], 0)

    def test_official_character_sources_have_no_duplicate_moving_bones(self):
        repo_root = Path(__file__).resolve().parents[3]
        addon_dir = (
            repo_root / 'data' / 'dependencies' / 'addon-scripts' / 'addons' / 'EFF_Blender'
        )
        sources_dir = repo_root / 'data' / 'inputs' / 'eff-character-sources'
        if not (addon_dir / 'eiem_physics_source.py').is_file() or not sources_dir.is_dir():
            self.skipTest('local official character sources or EFF_Blender addon not present')
        if str(addon_dir) not in sys.path:
            sys.path.insert(0, str(addon_dir))
        import eiem_physics_source as src  # type: ignore[import-not-found]

        checked = 0
        for comp_file in sorted(sources_dir.glob('*/physics/components.json')):
            try:
                ev = src.read_evidence(comp_file)
            except Exception:
                continue
            groups = [c for c in ev['components'] if c['type'] == 'BeyondBoneCloth']
            raw_lists = [src.group_transform_paths(ev, c) for c in groups]
            resolved, _ = deduplicate_physics_group_paths(raw_lists)
            _assert_valid_physics_groups(self, resolved)
            checked += 1
        self.assertGreater(checked, 0)
