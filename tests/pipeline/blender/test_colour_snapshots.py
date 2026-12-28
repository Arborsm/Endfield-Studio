"""Colour variants must not suppress geometry changes or generated frames."""
import types
import unittest
from unittest.mock import patch

from studio.pipeline.blender.export.colour_snapshots import reuse_colour_snapshots


class ColourSnapshotTests(unittest.TestCase):
    def test_reuse_requires_equal_geometry_and_authored_tangents(self):
        objects = [types.SimpleNamespace(name=name) for name in ('base', 'colour', 'edited', 'unrelated')]
        copies = [dict(kind='cvar', source='base', object=name) for name in ('colour', 'edited')]
        for corners in ([], [(1, 0, 0, 1)]):
            with self.subTest(generated=bool(corners)):
                def tangents():
                    return [], corners

                def snapshot(addon, obj):
                    addon.mesh_export_tangents()
                    return {'origin': obj.name}, False

                addon = types.SimpleNamespace(mesh_export_tangents=tangents)
                native = types.SimpleNamespace(_MeshSnapshot=dict, _cached_mesh_snapshot=snapshot)
                with patch('studio.pipeline.blender.export.colour_snapshots._geometry_key',
                           side_effect=lambda obj: obj.name == 'edited'):
                    with reuse_colour_snapshots(native, objects, copies):
                        rows = [native._cached_mesh_snapshot(addon, obj) for obj in objects]
                self.assertEqual([hit for _, hit in rows], [False, not corners, False, False])
                self.assertIs(native._cached_mesh_snapshot, snapshot)
                self.assertIs(addon.mesh_export_tangents, tangents)
