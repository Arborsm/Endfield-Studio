"""Which official mesh a component stands for when a mod hooks several LODs.

- A compiled INI declares one component's LOD0 and LOD1 hashes in two entry
  sections of one tier (Kay Champagne Tide); the component keeps LOD0.
- A mod with one component per LOD has a reduced-LOD index count that names
  two mesh families (Typhoeus Nya Tech: ``cloth_04_lod1`` and
  ``vfxpart_01_lod1``, 8961 indices each); the family another component
  already replaces wins, and the duplicate tier is dropped.
"""
from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from studio.pipeline.blender.bone_slots import lod_tier_duplicates
from studio.pipeline.blender.bone_slots import match_components
from studio.pipeline.efmi.parser import parse_mod


def _entry(name: str, hash_: str, count: int, level: int) -> str:
    return (
        f'[{name}]\nhash = {hash_}\nmatch_index_count = {count}\n'
        'if DRAW_TYPE == 4\n'
        '    $\\EFMIv1\\component_id = 0\n'
        f'    $v093 = {level}\n'
        '    CommandList\\EFMIv1\\Callback_Component_DrawCustom = ref CommandList002\n'
        'endif\n\n'
    )


class CompiledLodEntryTests(unittest.TestCase):
    """Two same-tier entry points of one component: the one with fewer indices is the reduced LOD."""

    def _component(self, *entries: str):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'mod.ini').write_text(
                '[Constants]\nglobal $v093 = 0\n\n' + ''.join(entries)
                + '[CommandList002]\ndrawindexed = 6, 0, 0\n',
                encoding='utf-8', newline='\n',
            )
            with contextlib.redirect_stdout(io.StringIO()):
                return parse_mod(root).components[0]

    def test_hash_only_primary_never_inherits_a_reduced_lod_range(self):
        primary = '[TextureOverride_Component0]\nhash = db438d56\nrun = CommandList002\n'
        reduced = (
            '[TextureOverride_Component0_LOD0]\nhash = 4cfb0d44\n'
            'match_index_count = 29655\nmatch_first_index = 3\nmatch_first_vertex = 9\n'
            'run = CommandList002\n'
        )
        for entries in ((primary, reduced), (reduced, primary)):
            with self.subTest(entries=entries):
                comp = self._component(*entries)
                self.assertEqual(comp.hash, 'db438d56')
                self.assertIsNone(comp.match_index_count)
                self.assertIsNone(comp.match_first_index)
                self.assertIsNone(comp.match_first_vertex)

    def test_lod0_entry_is_kept_when_the_lod1_entry_follows(self):
        component = self._component(
            _entry('TextureOverride001', '4d2f186e', 22911, 0),
            _entry('TextureOverride002', '67e2932c', 9603, 1),
        )
        self.assertEqual((component.hash, component.match_index_count), ('4d2f186e', 22911))

    def test_lod0_entry_is_kept_when_the_lod1_entry_comes_first(self):
        component = self._component(
            _entry('TextureOverride002', '67e2932c', 9603, 1),
            _entry('TextureOverride001', '4d2f186e', 22911, 0),
        )
        self.assertEqual((component.hash, component.match_index_count), ('4d2f186e', 22911))


def _mesh(name: str, count: int) -> dict:
    return {'name': name, 'lod': int(name[-1]), 'index_count': count, 'submeshes': [(0, 0, count, 0, 0, 0)]}


class ReducedLodFamilyTieTests(unittest.TestCase):
    MESHES = [
        _mesh('S_actor_typhoea_cloth_04_lod0', 17337),
        _mesh('S_actor_Typhoea_vfxpart_01_lod1', 8961),
        _mesh('S_actor_typhoea_cloth_04_lod1', 8961),
        _mesh('S_actor_Typhoea_vfxpart_01_lod0', 20000),
    ]

    def _match(self, counts: dict[int, int]) -> dict[int, str]:
        components = {cid: SimpleNamespace(match_index_count=count) for cid, count in counts.items()}
        return {cid: mesh['name'] for cid, (mesh, _sub, _slot) in match_components(components, self.MESHES).items()}

    def test_tie_goes_to_the_family_another_component_replaces(self):
        self.assertEqual(self._match({8: 17337, 12: 8961})[12], 'S_actor_typhoea_cloth_04_lod1')

    def test_tie_without_a_settled_family_keeps_package_order(self):
        self.assertEqual(self._match({12: 8961})[12], 'S_actor_Typhoea_vfxpart_01_lod1')

    def test_tie_two_settled_families_share_keeps_package_order(self):
        matched = self._match({8: 17337, 9: 20000, 12: 8961})
        self.assertEqual(matched[12], 'S_actor_Typhoea_vfxpart_01_lod1')

    def test_reduced_tier_of_a_replaced_family_is_dropped(self):
        self.assertEqual(
            lod_tier_duplicates({8: ('cloth_04', 0), 12: ('cloth_04', 1), 3: ('vfxpart_01', 1)}),
            {12: 0},
        )


if __name__ == '__main__':
    unittest.main()
