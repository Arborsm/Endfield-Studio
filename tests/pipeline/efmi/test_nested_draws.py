"""Unit tests for nested CommandList geometry draws and texture-only skip detection."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.audit import prescan_efmi_corpus as prescan
from studio.pipeline.efmi.parser import parse_mod


class NestedDrawTests(unittest.TestCase):
    def test_native_match_owns_nested_draw_but_texture_helper_does_not(self):
        text = """
[TextureOverrideState]
hash = 12345678
match_index_count = 99
run = CommandListState
[CommandListState]
ps-t1 = ResourceDiffuse
[TextureOverrideBody]
hash = abcdef12
match_index_count = 54
run = CommandListParts
[CommandListParts]
run = CommandListGeometry
[CommandListGeometry]
ib = ref ResourceIndex
vb0 = ref ResourcePosition
drawindexedinstanced = 12, 1, 6, 0, 0
[ResourceIndex]
filename = Triangle.buf
format = R16_UINT
[ResourcePosition]
filename = Vertex.buf
stride = 12
"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'mod.ini').write_text(text)
            parsed = parse_mod(root)
        self.assertEqual(list(parsed.components), [0])
        comp = parsed.components[0]
        self.assertEqual((comp.hash, comp.match_index_count), ('abcdef12', 54))
        self.assertEqual([(d.count, d.first, d.resources['ib']) for d in comp.draws],
                         [(12, 6, 'ResourceIndex')])

    def test_efmi_texture_override_without_geometry_is_skipped(self):
        text = """
; drawindexed is mentioned only in a comment
[TextureOverrideTitle]
hash = abcd1234
if $\\EFMIv1\\enable_mods
ps-t0 = ResourceTitle
endif
[ResourceTitle]
filename = title.dds
"""
        files = [{'path': name, 'size': 100, 'is_dir': False}
                 for name in ('mod.ini', 'title.dds')]
        def extract(_, archive, dest):
            (dest / 'mod.ini').write_text(text)
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / 'ui.zip'
            archive.touch()
            with (
                patch.object(
                    prescan, '_list_archive_entries', return_value=(files, None)
                ),
                patch.object(prescan, '_extract_inis', side_effect=extract),
            ):
                record = prescan._scan_one_archive(archive, '7z', {})
        self.assertEqual(record['cluster_key'], 'skip:texture_or_shader_only')

    def test_pose_requires_compute_skinning_slots_in_one_section(self):
        bindings = 'cs-t110 = copy Pool[$uid]\ncs-t111 = ref ResourceBlend\ncs-u5 = ResourceOut\n'
        self.assertTrue(prescan._has_pose_pass(bindings + 'CS-T112 = ref ResourcePose'))
        for other in ('gs-t112 = ResourceText', 'ps-t112 = ResourceDepth',
                      'cs-t112 = null', '; cs-t112 = ResourcePose',
                      '[Other]\ncs-t112 = ResourcePose'):
            with self.subTest(other=other):
                self.assertFalse(prescan._has_pose_pass(bindings + other))
