"""Nudging shape-bearing meshes so the runtime instantiates the author mesh."""
import unittest

from studio.pipeline.blender.export.entry import nudge_shape_meshes


class _Vec:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z

    def copy(self):
        return _Vec(self.x, self.y, self.z)

    def __sub__(self, other):
        return _Vec(self.x - other.x, self.y - other.y, self.z - other.z)

    @property
    def length(self):
        return (self.x ** 2 + self.y ** 2 + self.z ** 2) ** 0.5


class _Vertex:
    def __init__(self, x, y, z):
        self.co = _Vec(x, y, z)


class _Block:
    def __init__(self, coords):
        self.data = [_Vertex(*c) for c in coords]


class _Mesh:
    pointer = 0

    def __init__(self, coords):
        type(self).pointer += 1
        self._pointer = type(self).pointer
        self.vertices = [_Vertex(*c) for c in coords]
        self.shape_keys = type('Keys', (), {
            'key_blocks': [_Block(coords)],
        })()
        self.updated = False

    def as_pointer(self):
        return self._pointer

    def update(self):
        self.updated = True


class _Object:
    type = 'MESH'
    name = 'Body'

    def __init__(self, mesh):
        self.data = mesh


class NudgeShapeMeshesTests(unittest.TestCase):
    def test_coincident_cluster_moves_together(self):
        mesh = _Mesh([(0.0, 0.0, 0.0), (0.0, 0.0, 0.0), (1.0, 0.0, 0.0)])
        obj = _Object(mesh)
        moved = nudge_shape_meshes([obj], delta=0.001)
        self.assertEqual(moved, ['Body'])
        self.assertAlmostEqual(mesh.vertices[0].co.x, 0.001)
        self.assertAlmostEqual(mesh.vertices[1].co.x, 0.001)
        self.assertAlmostEqual(mesh.vertices[2].co.x, 1.0)
        # The shape key moves with the base so the morph delta is unchanged.
        self.assertAlmostEqual(mesh.shape_keys.key_blocks[0].data[0].co.x, 0.001)
        self.assertTrue(mesh.updated)

    def test_shared_mesh_is_nudged_once(self):
        mesh = _Mesh([(0.0, 0.0, 0.0)])
        first, second = _Object(mesh), _Object(mesh)
        moved = nudge_shape_meshes([first, second], delta=0.001)
        self.assertEqual(moved, ['Body'])
        self.assertAlmostEqual(mesh.vertices[0].co.x, 0.001)

    def test_objects_without_shape_keys_are_ignored(self):
        mesh = _Mesh([(0.0, 0.0, 0.0)])
        mesh.shape_keys = None
        moved = nudge_shape_meshes([_Object(mesh)], delta=0.001)
        self.assertEqual(moved, [])
        self.assertAlmostEqual(mesh.vertices[0].co.x, 0.0)


if __name__ == '__main__':
    unittest.main()
