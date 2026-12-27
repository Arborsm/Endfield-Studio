"""Regression tests for merged-skeleton VertexGroupOffsets/Counts extraction."""
import unittest
from types import SimpleNamespace

from tests import _bootstrap  # noqa: F401
from studio.pipeline.shared.bone_slots import scan_merged_skeleton_ranges


def section(name, lines):
    return SimpleNamespace(name=name, lines=lines)


# EFMI v1 style (Tangtang): no CommandListInitializeMergedSkeleton section at
# all — the ranges are written inside an arbitrary numbered command list using
# plain numeric pools referenced indirectly through the Input_MergedSkeleton
# bindings, with the component id carried by a plain scalar variable.
TANGTANG_STYLE = [
    section('CommandList016', [
        'if !$v008',
        'Pool\EFMIv1\Input_MergedSkeleton_Component_VertexGroupOffsets = ref Pool003',
        'Pool\EFMIv1\Input_MergedSkeleton_Component_VertexGroupCounts = ref Pool002',
        'run = CommandList\EFMIv1\MergedSkeleton_AttachComponent',
        'endif',
    ]),
    section('CommandList019', [
        'run = CommandList\EFMIv1\InitializeMergedSkeleton',
        'local $v006 = $\EFMIv1\cfg_ms_max_lod_level_count',
        'local $v002',
        '$v002 = 0',
        '$Pool003[$v002] = 0',
        '$Pool002[$v002] = 29',
        '$v002 = 1',
        '$Pool003[$v002] = 29',
        '$Pool002[$v002] = 12',
        '$v002 = 9',
        '$Pool003[$v002] = 325',
        '$Pool002[$v002] = 80',
    ]),
]

# Newer style (Kay): dedicated CommandListInitializeMergedSkeleton section
# writing semantically-named pools with a $cmp_id variable.
KAY_STYLE = [
    section('CommandListInitializeMergedSkeleton', [
        'local $cmp_id',
        '$cmp_id = 0',
        '$Pool_MergedSkeleton_Component_VertexGroupOffsets[$cmp_id] = 0',
        '$Pool_MergedSkeleton_Component_VertexGroupCounts[$cmp_id] = 78',
        '$cmp_id = 1',
        '$Pool_MergedSkeleton_Component_VertexGroupOffsets[$cmp_id] = 78',
        '$Pool_MergedSkeleton_Component_VertexGroupCounts[$cmp_id] = 14',
    ]),
]


class ScanMergedSkeletonRangesTests(unittest.TestCase):
    def test_tangtang_v1_numeric_pools_in_numbered_command_list(self):
        ranges = scan_merged_skeleton_ranges(TANGTANG_STYLE)
        self.assertEqual(ranges.get(0), (0, 29))
        self.assertEqual(ranges.get(1), (29, 12))
        self.assertEqual(ranges.get(9), (325, 80))

    def test_kay_canonical_section_still_parses(self):
        ranges = scan_merged_skeleton_ranges(KAY_STYLE)
        self.assertEqual(ranges.get(0), (0, 78))
        self.assertEqual(ranges.get(1), (78, 14))

    def test_no_merged_skeleton_returns_empty(self):
        ranges = scan_merged_skeleton_ranges([
            section('CommandList001', ['run = CommandList002']),
        ])
        self.assertEqual(ranges, {})

    def test_unpaired_offset_or_count_is_dropped(self):
        incomplete = [
            section('CommandList016', [
                'Pool\EFMIv1\Input_MergedSkeleton_Component_VertexGroupOffsets = ref Pool003',
                'Pool\EFMIv1\Input_MergedSkeleton_Component_VertexGroupCounts = ref Pool002',
            ]),
            section('CommandList019', [
                '$v002 = 0',
                '$Pool003[$v002] = 0',
                # missing counts write for component 0
            ]),
        ]
        self.assertEqual(scan_merged_skeleton_ranges(incomplete), {})


if __name__ == '__main__':
    unittest.main()
