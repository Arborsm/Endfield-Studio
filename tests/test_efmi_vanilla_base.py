"""The un-drawn body band is filled with the mod's own authored skin Part."""
import hashlib
import struct
import tempfile
import unittest
from pathlib import Path

from studio.pipeline.efmi.vanilla_base import add_body_base_part

_ENVELOPE = struct.Struct('<16sIIQQ32s')


def _raw_effmesh(path: Path, *, z_low: float, z_high: float) -> None:
    body = bytearray(b'EFFMESH\x00')
    body.extend(struct.pack('<i', 1))
    for text in ('unity', 'test', 'mesh'):
        raw = text.encode()
        body.extend(struct.pack('<B', len(raw)))
        body.extend(raw)
    body.extend(struct.pack('<i', 2))
    positions = (0.0, 0.0, z_low, 0.0, 0.0, z_high)
    body.extend(struct.pack('<i', len(positions)))
    body.extend(struct.pack(f'<{len(positions)}f', *positions))
    for _ in range(11):
        body.extend(struct.pack('<i', 0))
    body.extend(struct.pack('<i', 0))
    path.write_bytes(bytes(body))


def _pack(value) -> bytes:
    if isinstance(value, int):
        return struct.pack('<Q', value)
    raw = str(value).encode('utf-8')
    return struct.pack('<Q', len(raw)) + raw


def _write_authored_mesh(path: Path, *, part: str) -> None:
    file_rel = f'meshes/{path.name}'
    native = b'NATIVE'
    author = b'AUTHOR'
    meta = bytearray()
    meta.extend(_pack('EFF_AUTHOR_RESOURCE_METADATA/3'))
    meta.extend(_pack(1))
    for value in (part, file_rel, 'assets/test/body.asset', 'marker',
                  'deadbeef', 'MaterialM_body'):
        meta.extend(_pack(value))
    meta.extend(_pack(3))
    meta.extend(_pack(9))
    for _ in range(2):
        meta.extend(_pack(0))  # bone paths / shape names
    meta.extend(_pack(0))  # binding hashes
    meta.extend(_pack(0))  # bone bounds
    meta.extend(_pack(0))  # selected native fields
    meta.extend(_pack(len(native)))
    meta.extend(_pack(len(author)))
    meta.extend(_pack(hashlib.sha256(author).hexdigest()))
    payload = native + author
    header = _ENVELOPE.pack(b'EFF_AUTHOR_FILE3', 3, 1, len(meta), len(payload),
                            hashlib.sha256(bytes(meta)).digest())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + bytes(meta) + payload)


class BodyBaseTests(unittest.TestCase):
    def _packages(self, root: Path) -> tuple[Path, Path]:
        official = root / 'official'
        (official / 'meshes').mkdir(parents=True)
        _raw_effmesh(official / 'meshes' / 'S_actor_test_body_01_lod0.mesh',
                     z_low=0.73, z_high=1.49)
        package = root / 'package'
        _write_authored_mesh(package / 'meshes' / 'mask.effres', part='PartMask')
        _write_authored_mesh(package / 'meshes' / 'thigh.effres', part='PartThigh')
        _write_authored_mesh(package / 'meshes' / 'cap.effres', part='PartCap')
        (package / 'mod.ini').write_text(
            '[Mod]\nformat=3\nid=Test\n\n'
            '[ReplaceS_actor_test_body_01_lod0]\n'
            'target.asset=S_actor_test_body_01_lod0\n'
            'parts=PartMask,PartThigh,PartCap\n\n'
            '[MaterialM_body]\npath=materials/M.effres\nsource.asset=M_body\n\n'
            '[KeySwitch1]\nkey=0\ntype=cycle\n$switch_1=0,1,2,3\nlabel=leg\n\n'
            '[PartMask]\nmesh=MeshMask\nvisible=($switch_1 == 1)\nmaterial_slot=0\n'
            'material=MaterialM_body\n\n'
            '[PartThigh]\nmesh=MeshThigh\nvisible=($switch_1 == 0)\nmaterial_slot=0\n'
            'material=MaterialM_body\n\n'
            '[PartCap]\nmesh=MeshCap\nvisible=($switch_2 == 1)\nmaterial_slot=0\n'
            'material=MaterialM_body\n\n'
            '[MeshMask]\npath=meshes/mask.effres\n\n'
            '[MeshThigh]\npath=meshes/thigh.effres\n\n'
            '[MeshCap]\npath=meshes/cap.effres\n', encoding='utf-8')
        return package, official

    def _reader(self):
        shapes = {
            'mask.effres': (0.62, 1.25, 100),
            'thigh.effres': (0.68, 1.14, 1000),
            'cap.effres': (1.30, 1.49, 5000),
            'PartBodyBase_0.effres': (0.68, 1.14, 1000),
        }

        def read(path):
            low, high, triangles = shapes[path.name]
            return {'vertices': [0.0, 0.0, low, 0.0, 0.0, high],
                    'indices': [0] * (triangles * 3)}

        return read

    def test_biggest_part_spanning_the_official_edge_is_reused(self):
        with tempfile.TemporaryDirectory() as td:
            package, official = self._packages(Path(td))
            reports = add_body_base_part(package, official, mesh_reader=self._reader())
            self.assertEqual(len(reports), 1)
            self.assertEqual(reports[0]['source_part'], 'PartThigh')
            self.assertEqual(reports[0]['part'], 'PartBodyBase_0')
            self.assertEqual(reports[0]['official_body_bottom'], 0.73)
            text = (package / 'mod.ini').read_text(encoding='utf-8')
            self.assertIn('parts=PartBodyBase_0,PartMask,PartThigh,PartCap', text)
            self.assertIn('[MeshPartBodyBase_0]\npath=meshes/PartBodyBase_0.effres', text)
            self.assertIn('visible=($switch_1 == 1 || $switch_1 == 2 || $switch_1 == 3)', text)

    def test_complex_variant_condition_is_not_approximated(self):
        with tempfile.TemporaryDirectory() as td:
            package, official = self._packages(Path(td))
            ini = package / 'mod.ini'
            text = ini.read_text(encoding='utf-8')
            text = text.replace(
                'visible=($switch_1 == 0)\nmaterial_slot=0',
                'visible=(($switch_1 == 0) && ($switch_2 == 1))\nmaterial_slot=0',
                1,
            )
            text = text.replace(
                'visible=($switch_1 == 1)\nmaterial_slot=0',
                'visible=1\nmaterial_slot=0',
                1,
            )
            text = text.replace(
                'visible=($switch_2 == 1)\nmaterial_slot=0',
                'visible=1\nmaterial_slot=0',
                1,
            )
            ini.write_text(text, encoding='utf-8')
            self.assertEqual(
                add_body_base_part(package, official, mesh_reader=self._reader()), []
            )
            self.assertNotIn('PartBodyBase_0', ini.read_text(encoding='utf-8'))
            self.assertFalse((package / 'meshes' / 'PartBodyBase_0.effres').exists())

    def test_cloned_mesh_declares_the_new_part_in_its_envelope(self):
        with tempfile.TemporaryDirectory() as td:
            package, official = self._packages(Path(td))
            add_body_base_part(package, official, mesh_reader=self._reader())
            clone = package / 'meshes' / 'PartBodyBase_0.effres'
            self.assertTrue(clone.is_file())
            raw = clone.read_bytes()
            _magic, _version, _kind, meta_len, _payload, digest = _ENVELOPE.unpack_from(raw, 0)
            meta = raw[_ENVELOPE.size:_ENVELOPE.size + meta_len]
            self.assertEqual(digest, hashlib.sha256(meta).digest())
            self.assertIn(b'PartBodyBase_0', meta)
            self.assertIn(b'meshes/PartBodyBase_0.effres', meta)

    def test_no_raw_native_mesh_is_copied(self):
        with tempfile.TemporaryDirectory() as td:
            package, official = self._packages(Path(td))
            add_body_base_part(package, official, mesh_reader=self._reader())
            copied = [p.name for p in (package / 'meshes').iterdir() if p.suffix == '.mesh']
            self.assertEqual(copied, [])

    def test_missing_official_mesh_is_skipped(self):
        with tempfile.TemporaryDirectory() as td:
            package, official = self._packages(Path(td))
            (official / 'meshes' / 'S_actor_test_body_01_lod0.mesh').unlink()
            self.assertEqual(add_body_base_part(package, official, mesh_reader=self._reader()), [])

    def test_non_body_targets_are_untouched(self):
        with tempfile.TemporaryDirectory() as td:
            package, official = self._packages(Path(td))
            (package / 'mod.ini').write_text(
                '[Mod]\nformat=3\nid=Test\n\n'
                '[ReplaceS_actor_test_face_01_lod0]\n'
                'target.asset=S_actor_test_face_01_lod0\nparts=PartFace\n\n'
                '[PartFace]\nmesh=MeshFace\nvisible=1\nmaterial_slot=0\n',
                encoding='utf-8')
            self.assertEqual(add_body_base_part(package, official, mesh_reader=self._reader()), [])


    def test_body_base_is_skipped_when_siblings_cover_every_complement_state(self):
        with tempfile.TemporaryDirectory() as td:
            package, official = self._packages(Path(td))
            ini = package / 'mod.ini'
            text = ini.read_text(encoding='utf-8')
            text = text.replace(
                'visible=($switch_1 == 1)\nmaterial_slot=0',
                (
                    'visible=($switch_1 == 1 || $switch_1 == 2 || '
                    '$switch_1 == 3)\nmaterial_slot=0'
                ),
                1,
            )
            ini.write_text(text, encoding='utf-8')

            self.assertEqual(
                add_body_base_part(package, official, mesh_reader=self._reader()), []
            )
            self.assertNotIn('PartBodyBase_0', ini.read_text(encoding='utf-8'))
            self.assertFalse((package / 'meshes' / 'PartBodyBase_0.effres').exists())


if __name__ == '__main__':
    unittest.main()
