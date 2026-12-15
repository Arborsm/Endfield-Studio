"""Sharing identical Format-3 mesh/material resources between Parts."""
import struct
import tempfile
from pathlib import Path
import unittest

from studio.pipeline.efmi.resource_dedupe import dedupe_resource_package


_HEADER = struct.Struct('<16sIIQQ32s')


def _envelope(kind: int, payload: bytes) -> bytes:
    return _HEADER.pack(b'EFF_AUTHOR_FILE3', 3, kind, 0, len(payload), b'\0' * 32) + payload


class ResourceDedupeTests(unittest.TestCase):
    def _package(self, root: Path, *, mesh_b_skeleton: str = '') -> None:
        (root / 'meshes').mkdir()
        (root / 'materials').mkdir()
        mesh_payload = b'EFFMESH\x00' + b'mesh-body'
        (root / 'meshes' / 'a.effres').write_bytes(_envelope(1, mesh_payload))
        (root / 'meshes' / 'b.effres').write_bytes(_envelope(1, mesh_payload))
        (root / 'meshes' / 'c.effres').write_bytes(_envelope(1, b'EFFMESH\x00other'))
        (root / 'materials' / 'm1.effres').write_bytes(_envelope(2, b'format=EFFMAT body'))
        (root / 'materials' / 'm2.effres').write_bytes(_envelope(2, b'format=EFFMAT body'))
        (root / 'materials' / 'm3.effres').write_bytes(_envelope(2, b'format=EFFMAT face'))
        lines = [
            '[Mod]', 'format=3', 'id=test', '',
            '[MeshA]', 'path=meshes/a.effres', '',
            '[MeshB]', 'path=meshes/b.effres',
        ]
        if mesh_b_skeleton:
            lines.append(f'skeleton={mesh_b_skeleton}')
        lines += [
            '', '[MeshC]', 'path=meshes/c.effres', '',
            '[MaterialM1]', 'path=materials/m1.effres', 'texture._BaseMap=TextureA', '',
            '[MaterialM2]', 'path=materials/m2.effres', 'texture._BaseMap=TextureA', '',
            '[MaterialM3]', 'path=materials/m3.effres', 'texture._BaseMap=TextureB', '',
            '[PartA]', 'mesh=MeshA', 'material=MaterialM1', 'visible=1', '',
            '[PartB]', 'mesh=MeshB', 'material=MaterialM2', 'visible=1', '',
            '[PartC]', 'mesh=MeshC', 'material=MaterialM3', 'visible=1',
        ]
        (root / 'mod.ini').write_text('\n'.join(lines) + '\n', encoding='utf-8')

    def test_identical_meshes_and_materials_are_shared(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._package(root)
            report = dedupe_resource_package(root)
            self.assertEqual(report['meshes']['unique_meshes'], 2)
            self.assertEqual(report['meshes']['removed_meshes'], 1)
            self.assertEqual(report['materials']['unique_materials'], 2)
            self.assertEqual(report['materials']['removed_materials'], 1)
            self.assertFalse((root / 'meshes' / 'b.effres').exists())
            self.assertFalse((root / 'materials' / 'm2.effres').exists())
            text = (root / 'mod.ini').read_text(encoding='utf-8')
            # Key-for-key equal to PartA now: the Part pass removes it.
            self.assertNotIn('[PartB]', text)
            self.assertIn('[PartA]\nmesh=MeshA\nmaterial=MaterialM1\n', text)
            self.assertIn('[PartC]\nmesh=MeshC\nmaterial=MaterialM3\n', text)

    def test_a_duplicate_whose_id_starts_the_kept_id_is_removed(self):
        # 庄方宜墨韵: the kept material is `..._0_2`, its duplicate `..._0`.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'materials').mkdir()
            for name in ('a', 'b'):
                (root / 'materials' / f'{name}.effres').write_bytes(_envelope(2, b'format=EFFMAT body'))
            (root / 'mod.ini').write_text('\n'.join([
                '[Mod]', 'format=3', 'id=test', '',
                '[MaterialBody_0_2]', 'path=materials/a.effres', '',
                '[MaterialBody_0]', 'path=materials/b.effres', '',
                '[PartA]', 'material=MaterialBody_0_2', 'visible=1', '',
                '[PartB]', 'material=MaterialBody_0', 'visible=0',
            ]) + '\n', encoding='utf-8')
            report = dedupe_resource_package(root)
            self.assertEqual(report['materials']['removed_materials'], 1)
            text = (root / 'mod.ini').read_text(encoding='utf-8')
            self.assertNotIn('[MaterialBody_0]', text)
            self.assertFalse((root / 'materials' / 'b.effres').exists())
            self.assertIn('[PartB]\nmaterial=MaterialBody_0_2\nvisible=0\n', text)

    def test_identical_parts_are_merged(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._package(root)
            # After the mesh and material passes ``PartA`` and ``PartB`` are
            # key-for-key equal: one Part stays and the list drops the other.
            ini = root / 'mod.ini'
            ini.write_text(
                ini.read_text(encoding='utf-8')
                + '\n[ReplaceBody]\nparts=PartA,PartB,PartC,PartB\n',
                encoding='utf-8',
            )
            report = dedupe_resource_package(root)
            self.assertEqual(report['parts']['removed_parts'], 1)
            text = ini.read_text(encoding='utf-8')
            self.assertNotIn('[PartB]', text)
            self.assertIn('parts=PartA,PartC\n', text)

    def test_parts_that_differ_only_in_visible_are_both_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._package(root)
            ini = root / 'mod.ini'
            text = ini.read_text(encoding='utf-8')
            # Same mesh and material, another ``visible=``: the condition may
            # be the only thing telling two pass branches apart.
            ini.write_text(
                text.replace(
                    '[PartB]\nmesh=MeshB\nmaterial=MaterialM2\nvisible=1\n',
                    '[PartB]\nmesh=MeshA\nmaterial=MaterialM1\nvisible=($switch_1 == 1)\n',
                ) + '\n[ReplaceBody]\nparts=PartA,PartB\n',
                encoding='utf-8',
            )
            report = dedupe_resource_package(root)
            self.assertEqual(report['parts'], {})
            text = ini.read_text(encoding='utf-8')
            self.assertIn('[PartB]\nmesh=MeshA', text)
            self.assertIn('parts=PartA,PartB', text)
    def test_meshes_with_different_skeletons_are_not_shared(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._package(root, mesh_b_skeleton='SkeletonOther')
            report = dedupe_resource_package(root)
            self.assertEqual(report['meshes'], {})
            self.assertTrue((root / 'meshes' / 'b.effres').exists())
            text = (root / 'mod.ini').read_text(encoding='utf-8')
            self.assertIn('[PartB]\nmesh=MeshB\n', text)


if __name__ == '__main__':
    unittest.main()
