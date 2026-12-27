"""Unit tests for secondary INI path resolution and shader origin tracking."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from studio.pipeline.efmi.parser import _collect_secondary_ini_sections
from studio.pipeline.efmi.component_scan import build_section_map, resolve_section_name


class ShaderOriginTests(unittest.TestCase):
    def test_same_relative_shader_path_in_two_secondary_files(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            primary = root / 'mod.ini'
            primary.touch()
            for namespace in ('first', 'second'):
                directory = root / namespace
                directory.mkdir()
                (directory / 'shared.hlsl').write_text(namespace, encoding='utf-8')
                (directory / 'dispatch.ini').write_text(
                    f'namespace = {namespace}\n[CustomShaderBlend]\ncs = shared.hlsl\n',
                    encoding='utf-8',
                )
            sections = _collect_secondary_ini_sections(root, primary)
            actual = {
                section.namespace: (section.source_ini.parent / section.kv['cs']).read_text()
                for section in sections
            }
            self.assertEqual(actual, {'first': 'first', 'second': 'second'})
            index = build_section_map(sections)
            for namespace in ('first', 'second'):
                selected = resolve_section_name(index, f'CustomShader\\{namespace.upper()}\\Blend')
                self.assertEqual(selected.namespace, namespace)
