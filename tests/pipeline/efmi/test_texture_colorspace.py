"""``[Texture*] linear=`` follows the colour space the DDS declares."""
import tempfile
import unittest
from pathlib import Path

from studio.pipeline.efmi.package_ini import align_texture_colorspace


def dds_header(dxgi: int | None = None, fourcc: bytes = b'DX10') -> bytes:
    header = bytearray(148)
    header[:4] = b'DDS '
    header[84:88] = fourcc
    if dxgi is not None:
        header[128:132] = dxgi.to_bytes(4, 'little')
    return bytes(header)


BC7_UNORM, BC7_SRGB, BC5_UNORM = 98, 99, 83


class AlignTextureColorspaceTests(unittest.TestCase):
    def _run(self, files: dict[str, bytes], ini: str) -> tuple[dict, str]:
        with tempfile.TemporaryDirectory() as tmp:
            pkg = Path(tmp)
            (pkg / 'textures').mkdir()
            for name, data in files.items():
                (pkg / 'textures' / name).write_bytes(data)
            (pkg / 'mod.ini').write_text(ini, encoding='utf-8')
            report = align_texture_colorspace(pkg)
            return report, (pkg / 'mod.ini').read_text(encoding='utf-8')

    def test_srgb_author_map_in_a_linear_template_slot_becomes_srgb(self):
        # Void Raider Camille: a BC7_UNORM_SRGB file where the official _P was linear.
        report, text = self._run(
            {'p.dds': dds_header(BC7_SRGB)},
            '[TextureP]\ndds=textures/p.dds\nlinear=true\n\n[MaterialM]\ntexture._MetallicGlossMap=TextureP\n',
        )
        self.assertIn('[TextureP]\ndds=textures/p.dds\nlinear=false\n', text)
        self.assertEqual(report['changed'][0]['linear'], ['true', 'false'])

    def test_unorm_author_diffuse_becomes_linear(self):
        report, text = self._run(
            {'d.dds': dds_header(BC7_UNORM)}, '[TextureD]\ndds=textures/d.dds\nlinear=false\n'
        )
        self.assertIn('linear=true', text)
        self.assertEqual(len(report['changed']), 1)

    def test_matching_declarations_are_left_alone(self):
        ini = '[TextureN]\ndds=textures/n.dds\nlinear=true\n'
        report, text = self._run({'n.dds': dds_header(BC5_UNORM)}, ini)
        self.assertEqual((report['changed'], text), ([], ini))

    def test_legacy_header_names_no_colour_space(self):
        ini = '[TextureD]\ndds=textures/d.dds\nlinear=true\n'
        report, text = self._run({'d.dds': dds_header(fourcc=b'DXT1')}, ini)
        self.assertEqual((report['changed'], text), ([], ini))

    def test_missing_key_is_added_inside_its_section(self):
        report, text = self._run(
            {'d.dds': dds_header(BC7_SRGB)},
            '[TextureD]\ndds=textures/d.dds\n\n[MaterialM]\ntexture._BaseMap=TextureD\n',
        )
        self.assertIn('[TextureD]\ndds=textures/d.dds\nlinear=false\n\n[MaterialM]', text)
        self.assertEqual(report['changed'][0]['linear'], [None, 'false'])


if __name__ == '__main__':
    unittest.main()
