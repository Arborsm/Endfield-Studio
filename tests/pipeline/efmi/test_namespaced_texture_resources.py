"""Unit tests for namespaced 3DMigoto texture resource resolution."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from studio.pipeline.efmi.ini_parser import parse_ini
from studio.pipeline.efmi.resources import collect_resources


class NamespacedTextureResourceTests(unittest.TestCase):
    def test_identically_named_local_textures_resolve_by_namespace(self):
        sections = []
        with TemporaryDirectory() as directory:
            for namespace in ('Body', 'Face'):
                ini = Path(directory) / (namespace + '.ini')
                ini.write_text(f'Namespace = {namespace}\n[ResourceBase]\nfilename = {namespace}.dds\n'
                               '[ResourceOutput]\ntype = Texture2D\nformat = R8G8B8A8_UNORM\n',
                               encoding='utf-8-sig')
                sections.extend(parse_ini(ini)[1])
        resources = collect_resources(sections)
        self.assertEqual(resources[r'Resource\Body\Base'].filename, 'Body.dds')
        self.assertEqual(resources[r'Resource\Face\Base'].filename, 'Face.dds')
        self.assertEqual(resources[r'Resource\Body\Output'].format, 'R8G8B8A8_UNORM')
        self.assertIsNone(resources[r'Resource\Face\Output'].filename)
