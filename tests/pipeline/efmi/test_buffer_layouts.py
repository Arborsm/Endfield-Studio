import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from studio.core.conversion_summary import build_conversion_summary
from studio.pipeline.blender.reconstruct import (
    parse_fail_on_broken_draws,
    record_draw_failure,
    save_reconstruction_report,
)
from studio.pipeline.efmi.buffer_layouts import infer_buffer_layouts, select_layout
from studio.pipeline.efmi.buffers import load_mesh_buffers
from studio.pipeline.efmi.model import ComponentDef, DrawRange, ParsedMod, ResourceDef
from studio.pipeline.efmi.deformers import extract_linear_delta
from studio.pipeline.supplement import apply_parse_supplement


class LayoutTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.draw = DrawRange(0, 3, 0, [], 'mesh', None)
        self.comp = ComponentDef(0, draws=[self.draw])
        self.mod = ParsedMod(self.root, self.root / 'mod.ini', {}, [], {}, {0: self.comp}, {}, {})

    def write(self, edges=None, *, width=2, vertices=3):
        for slot, stride in [('vb0', 16), ('vb1', 12), ('vb2', 12), ('ib', width * 3)]:
            file = self.root / (slot + '.buf')
            payload = (b''.join(i.to_bytes(width, 'little') for i in range(3))
                       if slot == 'ib' else bytes(vertices * stride))
            head, tail = (edges or {}).get(slot, (b'', b''))
            file.write_bytes(head + payload + tail)
            self.comp.resources[slot] = slot
            self.mod.resources[slot] = ResourceDef(slot, file.name, stride)

    def load(self):
        return load_mesh_buffers(self.root, self.mod, self.comp.resources)

    def test_independent_headers_and_footers(self):
        self.write({'ib': (b'index-header', b''), 'vb0': (b'', b'positions'.ljust(128, bytes(1))),
                    'vb1': (b'uv-stream'.ljust(32, bytes(1)), b''),
                    'vb2': (b'', b'skin'.ljust(256, bytes(1)))}, width=4)
        infer_buffer_layouts(self.mod)
        self.assertEqual(self.mod.buffer_layouts[0]['state'], 'handled')
        buffers = self.load()
        self.assertEqual(buffers['ib'].tolist(), [0, 1, 2])
        for key in ('positions', 'uv', 'weights'):
            self.assertEqual(len(buffers[key]), 3)
            self.assertFalse(buffers[key].any())
        self.assertEqual((self.root / 'vb0.buf').stat().st_size, 176)
        morph = self.root / 'morph.buf'
        morph.write_bytes(b'morph-head' + bytes(48))
        delta = extract_linear_delta(self.root / 'vb0.buf', morph, layout=self.mod.resources['vb0'].layout)
        self.assertEqual(delta.shape, (3, 3))

    def test_double_wrapper_with_zero_first_vertex(self):
        self.write({'vb1': (b'UV-header'.ljust(27, bytes(1)), b'end-uv'.ljust(43, bytes(1)))})
        infer_buffer_layouts(self.mod)
        self.assertEqual(self.mod.resources['vb1'].layout.offset, 27)
        self.assertFalse(self.load()['uv'].any())

    def test_shared_resource_is_not_shortened_for_one_consumer(self):
        self.write({'vb0': (b'', b'possible-metadata')})
        self.mod.components[1] = ComponentDef(1, resources={'vb0': 'vb0'}, draws=[self.draw])
        infer_buffer_layouts(self.mod)
        self.assertIsNone(self.mod.resources['vb0'].layout)

    def test_stale_stride_proposal_with_independent_footer(self):
        self.write({'vb1': (b'', b'data-tag')})
        self.mod.resources['vb1'].stride = 20
        infer_buffer_layouts(self.mod)
        choice = self.mod.buffer_layouts[0]['candidates'][0]
        self.assertEqual(choice['streams']['vb1']['stride'], 12)
        (self.root / 'vb1.buf').write_bytes(bytes(36) + b'new-data')
        self.assertFalse(select_layout(self.mod, 0, choice['id'], apply=True))

    def test_shared_binary_and_stale_decision(self):
        tag = bytes(range(1, 29))
        self.write({k: (b'', tag) for k in ('ib', 'vb0', 'vb1', 'vb2')})
        infer_buffer_layouts(self.mod)
        self.assertEqual(len(self.load()['positions']), 3)
        (self.root / 'vb1.buf').write_bytes(bytes(36) + tag[::-1])
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.load()

    def test_normal_unused_vertices_are_not_metadata(self):
        self.write(vertices=5)
        infer_buffer_layouts(self.mod)
        self.assertFalse(self.mod.buffer_layouts)
        self.assertEqual(len(self.load()['positions']), 5)

    def test_ambiguous_edges_not_automatically_trimmed(self):
        self.write()
        (self.root / 'vb1.buf').write_bytes(b'HEAD' + bytes(32) + b'TAIL')
        infer_buffer_layouts(self.mod)
        self.assertEqual(len(self.mod.buffer_layouts[0]['candidates']), 2)
        self.assertIsNone(self.mod.resources['vb1'].layout)

    def test_stride_proposal_and_failure_report(self):
        self.write()
        self.mod.resources['vb1'].stride = 8
        infer_buffer_layouts(self.mod)
        row = self.mod.buffer_layouts[0]
        self.assertEqual(row['state'], 'candidate')
        candidate = row['candidates'][0]['id']
        self.assertFalse(select_layout(self.mod, 0, 'invented', apply=True))
        manifest = {'source': str(self.root), 'warnings': []}
        with self.assertRaises(ValueError) as err:
            self.load()
        for index in range(2):
            record_draw_failure(manifest, 0, index, self.draw, err.exception)
        path = self.root / 'report.json'
        # Default skips broken draws and records them in the report without aborting.
        save_reconstruction_report(path, manifest, self.mod)
        done_summary = build_conversion_summary(
            status='done', target_ecosystem='eff',
            artifacts={'reports': str(path)}, options={},
        )
        self.assertEqual(done_summary['errorCount'], 0)
        self.assertGreaterEqual(done_summary['warningCount'], 1)
        self.assertIn('vb1.buf', done_summary['diagnostics'][0]['detail'])
        self.assertEqual(json.loads(path.read_text())['reconstruction_failures'][0]['draws'], [0, 1])

        # Opt-in strict mode aborts before export.
        with self.assertRaisesRegex(RuntimeError, '2 draws'):
            save_reconstruction_report(path, manifest, self.mod, fail_on_broken_draws=True)
        summary = build_conversion_summary(status='error', target_ecosystem='eff',
                                           artifacts={'reports': str(path)}, options={})
        self.assertEqual(summary['errorCount'], 1)
        self.assertIn('vb1.buf', summary['diagnostics'][0]['detail'])
        self.assertTrue(parse_fail_on_broken_draws(['a', 'b', '--fail-on-broken-draws']))
        self.assertTrue(parse_fail_on_broken_draws(['--no-skip-broken-draws']))
        self.assertFalse(parse_fail_on_broken_draws(['a', 'b']))
        apply_parse_supplement(self.mod, {'component_patches': {'0': {'buffer_layout_id': candidate}}})
        self.assertEqual(len(self.load()['uv']), 3)
        self.assertEqual(row['state'], 'handled')

    def test_invalid_index_or_unexplained_bytes_are_not_trimmed(self):
        self.write({'vb1': (b'', bytes(5))})
        infer_buffer_layouts(self.mod)
        self.assertFalse(self.mod.buffer_layouts)
        self.write({'vb1': (b'', b'wrapper')})
        (self.root / 'ib.buf').write_bytes(bytes([0, 0, 1, 0, 3, 0]))
        infer_buffer_layouts(self.mod)
        self.assertFalse(self.mod.buffer_layouts)
        with self.assertRaises(ValueError):
            self.load()
