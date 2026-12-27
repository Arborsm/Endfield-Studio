"""Unit tests for shader input stream resource binding resolution."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from studio.pipeline.efmi.boss_palettes import bake_weights
from studio.pipeline.efmi.buffers import load_mesh_buffers
from studio.pipeline.efmi.model import IniSection, ResourceDef
from studio.pipeline.efmi.packed_shapes import bind_interpolated_channels, unpack_frequencies
from studio.pipeline.efmi.resources import resolve_present_resource_aliases
from studio.pipeline.efmi.toggles import collect_defaults_and_toggle_aliases


class ShaderInputTests(unittest.TestCase):
    def test_startup_migration_preserves_float_and_signed_states(self):
        sections = [
            IniSection('Constants', lines=['global persist $weight=-9999', 'global $saved=0.05217',
                                           'global $dress=-1', 'post run = CommandListImport']),
            IniSection('CommandListImport', lines=['if $weight == -9999', '$weight = $saved', 'endif']),
            IniSection('CommandListClick', lines=['$weight=1']),
        ]
        defaults, _ = collect_defaults_and_toggle_aliases({}, sections)
        self.assertEqual(defaults, {'$weight': 0.05217, '$saved': 0.05217, '$dress': -1})

    def test_present_default_selects_vertex_source(self):
        resources = {r.name: r for r in [ResourceDef('ResourceActive'), ResourceDef('ResourceBase', 'base.buf', 16),
                                         ResourceDef('ResourceExtra', 'extra.buf', 16)]}
        sections = [IniSection('Present', lines=['run = CommandListBind']),
                    IniSection('CommandListBind', lines=['if $weight == 0', 'ResourceActive = ref ResourceBase',
                                                         'else', 'ResourceActive = ref ResourceExtra', 'endif'])]
        resolve_present_resource_aliases(sections, resources, {'$weight': 0})
        self.assertEqual(resources['ResourceActive'].filename, 'base.buf')
        self.assertEqual(resources['ResourceActive'].stride, 16)

    def test_structured_vertex_keeps_authored_vectors_and_global_slot(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data = {'vb0': np.array([1, 2, 3, 0, 1, 0, 1, 0, 0, -1], '<f4'),
                    'vb1': np.zeros(2, '<f4'), 'vb2': np.array([65535, 0, 0, 0, 485, 0, 0, 0], '<u2'),
                    'ib': np.zeros(3, '<u2')}
            resources = {}
            for name, array in data.items():
                array.tofile(root / name)
                resources[name] = ResourceDef(name, name, array.nbytes)
            buffers = load_mesh_buffers(root, SimpleNamespace(resources=resources), {k:k for k in data})
            np.testing.assert_equal(buffers['positions'], [[1, 2, 3]])
            np.testing.assert_equal(buffers['normals'], [[0, 1, 0]])
            np.testing.assert_equal(buffers['tangents'], [[1, 0, 0, -1]])
            self.assertEqual(buffers['blend_indices'][0, 0], 485)

    def test_frequency_slots_accumulate_and_check_bounds(self):
        deltas = np.array([[1, 0, 0], [2, 0, 0]])
        indices = np.array([0, 1, -1, 0])
        frequencies = np.array([4, 4, 4, 255])
        result = dict(unpack_frequencies(deltas, indices, frequencies, 2, 2))
        np.testing.assert_equal(result[4], [[3, 0, 0], [0, 0, 0]])
        with self.assertRaises(ValueError):
            list(unpack_frequencies(deltas, indices + 2, frequencies, 2, 2))

    def test_native_palette_merges_before_selecting_strongest_four(self):
        rows = {0: [(1, 0.5), (2, 0.5)], 1: [(1, 0.6), (3, 0.4)],
                2: [(4, 0.8), (5, 0.2)]}
        weights = np.array([[0.5, 0.25, 0.25, 0]], np.float32)
        indices = np.array([[0, 1, 2, 99]])
        result, targets = bake_weights(weights, indices, rows)
        np.testing.assert_equal(targets, [[1, 2, 4, 3]])
        np.testing.assert_allclose(result[0], np.array([0.4, 0.25, 0.2, 0.1]) / 0.95)
        with self.assertRaises(ValueError):
            bake_weights(weights, indices + 3, rows)

    def test_multiframe_part_binding_uses_exported_channel(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ini = root / 'mod.ini'
            ini.write_text('[Constants]\n[MeshX]\npath=x.mesh\n[PartX]\nmesh=MeshX\n')
            bind_interpolated_channels(root, {'size', 'absent'}, lambda _: {'blend_channels': [('size', 0, 0, 4)]})
            text = ini.read_text()
            self.assertEqual(text.count('channel=size'), 1)
            self.assertIn('value=$efmi_shape_size', text)
            self.assertNotIn('absent', text)
