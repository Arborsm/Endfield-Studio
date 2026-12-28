from types import SimpleNamespace
import struct
import unittest
from unittest.mock import patch

from studio.pipeline.blender.export.writer_fastpaths import _bind_patterns, _clone
from studio.pipeline.efmi import parser


class ExportFastPathTests(unittest.TestCase):
    def test_parse_results_are_isolated_by_config_and_job(self):
        with patch.object(parser, '_parse_mod', return_value={'draws': [[]]}) as parse:
            with parser.mod_parse_session():
                parser.parse_mod('mod')['draws'][0].append('edit')
                self.assertEqual(parser.parse_mod('mod')['draws'], [[]])
                parser.parse_mod('mod', adapter_switches={'a': False})
                parser.parse_mod('mod', profile={'a': True})
                self.assertEqual(parse.call_count, 3)
            with parser.mod_parse_session():
                parser.parse_mod('mod')
            self.assertEqual(parse.call_count, 4)

    def test_skin_keeps_unused_palette_and_restores_corner_order(self):
        vertices = [SimpleNamespace(groups=[SimpleNamespace(group=i, weight=1.0)])
                    for i in (1, 2, 1, 3, 2, 1, 2, 1, 2)]
        rows = [struct.pack('<IIf', 1, v.groups[0].group, 1.0) for v in vertices]
        obj = SimpleNamespace(data=SimpleNamespace(vertices=vertices))

        def writer(proxy, arm, source, cache):
            groups = [v.groups[0].group for v in proxy.data.vertices]
            self.assertEqual(groups, [1, 2, 3])
            self.assertEqual(source, [1, 0])
            return ([groups[i] for i in source], 'palette')

        self.assertEqual(_bind_patterns(writer, obj, None, [4, 2, 1, 0], None, rows),
                         ([2, 1, 2, 1], 'palette'))
        rows[3] = struct.pack('<I', 0)
        self.assertIsNone(_bind_patterns(writer, obj, None, [0], None, rows))

    def test_template_mutation_cannot_reach_original_values(self):
        tree = SimpleNamespace(data={'poses': SimpleNamespace(data=[SimpleNamespace(data=42)])})
        result = _clone(tree)
        result.data['poses'].data[0].data = 0
        result.data['poses'].data.clear()
        self.assertEqual(tree.data['poses'].data[0].data, 42)
