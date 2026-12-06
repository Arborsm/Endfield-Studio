"""Baking EFMI shape defaults into static geometry (``--bake-shapes``)."""
import numpy as np
import unittest

from studio.pipeline.blender.export.shape_bake import (
    bake_shape_positions,
    resolve_shape_default,
)


class ResolveShapeDefaultTests(unittest.TestCase):
    def test_spec_default_wins_and_dollar_prefix_is_optional(self):
        specs = {'Boobsize': {'default_value': 1.0}}
        self.assertEqual(resolve_shape_default('Boobsize', specs, {}), 1.0)
        self.assertEqual(resolve_shape_default('$Boobsize', specs, {}), 1.0)

    def test_efmi_constants_are_the_fallback(self):
        specs = {'Pregnant': {'min_value': 0, 'max_value': 1}}
        defaults = {'$Pregnant': 0.5}
        self.assertEqual(
            resolve_shape_default('Pregnant', specs, defaults), 0.5
        )

    def test_persisted_user_state_wins_over_the_authored_default(self):
        specs = {'Pregnant': {'default_value': 1.0}}
        self.assertEqual(
            resolve_shape_default('Pregnant', specs, {}, {'pregnant': 0.0}),
            0.0,
        )

    def test_unknown_or_sentinel_defaults_are_reported_as_none(self):
        self.assertIsNone(resolve_shape_default('Boobsize', {}, {}))
        self.assertIsNone(
            resolve_shape_default('Boobsize', {'Boobsize': {'default_value': -9999}}, {})
        )
        self.assertIsNone(
            resolve_shape_default('Boobsize', {'Boobsize': {'default_value': 'n/a'}}, {})
        )


class BakeShapePositionsTests(unittest.TestCase):
    def test_channels_are_summed_at_their_weights(self):
        base = np.zeros((2, 3), dtype=np.float32)
        delta_a = np.array([[0.0, 0.0, 1.0], [0.0, 0.0, 0.0]])
        delta_b = np.array([[0.0, 2.0, 0.0], [0.0, 0.0, 0.0]])
        baked = bake_shape_positions(base, [(delta_a, 1.0), (delta_b, 0.5)])
        np.testing.assert_allclose(baked[0], [0.0, 1.0, 1.0])
        np.testing.assert_allclose(baked[1], [0.0, 0.0, 0.0])

    def test_the_input_base_is_not_modified(self):
        base = np.zeros((1, 3), dtype=np.float32)
        bake_shape_positions(base, [(np.ones((1, 3)), 0.25)])
        np.testing.assert_allclose(base, np.zeros((1, 3)))

    def test_a_mismatched_delta_is_rejected(self):
        with self.assertRaises(ValueError):
            bake_shape_positions(
                np.zeros((2, 3)), [(np.zeros((1, 3)), 1.0)]
            )


if __name__ == '__main__':
    unittest.main()


class _FakeArray:
    def __init__(self, count):
        self.co = np.zeros(count * 3, dtype=np.float32)
        self.count = count

    def __len__(self):
        return self.count

    def foreach_get(self, attribute, out):
        assert attribute == 'co'
        out[:] = self.co

    def foreach_set(self, attribute, values):
        assert attribute == 'co'
        self.co[:] = values


class _FakeKey:
    def __init__(self, name, coords):
        self.name = name
        self.data = _FakeArray(len(coords))
        self.data.co[:] = np.asarray(coords, dtype=np.float32).ravel()


class _FakeShapeKeys:
    def __init__(self, blocks):
        self.key_blocks = blocks


class _FakeMesh:
    def __init__(self, blocks):
        count = len(blocks[0].data.co) // 3
        self.vertices = _FakeArray(count)
        self.vertices.co[:] = blocks[0].data.co
        self.shape_keys = _FakeShapeKeys(blocks) if blocks else None
        self.props = {}
        self.pointer = id(self)

    def as_pointer(self):
        return self.pointer

    def keys(self):
        return list(self.props)

    def __getitem__(self, key):
        return self.props[key]

    def __delitem__(self, key):
        del self.props[key]

    def update(self):
        pass


class _FakeObject:
    type = 'MESH'
    name = 'Fake'

    def __init__(self, mesh, props):
        self.data = mesh
        self.props = dict(props)

    def get(self, key, default=None):
        return self.props.get(key, default)

    def __getitem__(self, key):
        return self.props[key]

    def __setitem__(self, key, value):
        self.props[key] = value

    def __delitem__(self, key):
        del self.props[key]

    def keys(self):
        return list(self.props)

    def shape_key_clear(self):
        self.data.shape_keys = None


class BakeObjectShapeDefaultsTests(unittest.TestCase):
    def _object(self, base, channels, props=None):
        from studio.pipeline.blender.export.entry import (
            bake_shape_defaults_into_geometry,
        )

        blocks = [_FakeKey('Basis', base)]
        merged = {}
        for name, coords, variable in channels:
            blocks.append(_FakeKey(name, coords))
            merged[f'efmi_shapekey_{name}_variable'] = variable
        merged.update(props or {})
        mesh = _FakeMesh(blocks)
        obj = _FakeObject(mesh, merged)
        baked = bake_shape_defaults_into_geometry(
            [obj], {'Boobsize': {'default_value': 1.0}}, {}
        )
        return obj, baked

    def test_applies_the_default_weight_and_removes_the_keys(self):
        base = np.zeros((2, 3))
        moved = np.array([[2.0, 0.0, 0.0], [0.0, 4.0, 0.0]])
        obj, baked = self._object(base, [('Boobsize', moved, 'Boobsize')])
        self.assertEqual(baked, [obj.name])
        np.testing.assert_allclose(
            obj.data.vertices.co.reshape((-1, 3)), moved
        )
        self.assertIsNone(obj.data.shape_keys)
        self.assertEqual(obj.keys(), [])

    def test_interpolated_channels_keep_their_controls(self):
        base = np.zeros((1, 3))
        obj, baked = self._object(
            base,
            [('Boobsize', np.ones((1, 3)), 'Boobsize')],
            {'efmi_interpolated_channels': '["Boobsize"]'},
        )
        self.assertEqual(baked, [])
        self.assertIsNotNone(obj.data.shape_keys)
        np.testing.assert_allclose(obj.data.vertices.co, 0.0)

    def test_zero_defaults_are_flattened_to_the_same_geometry(self):
        # default_value is 0 here: geometry stays put, the dead slider goes.
        from studio.pipeline.blender.export.entry import (
            bake_shape_defaults_into_geometry,
        )

        blocks = [
            _FakeKey('Basis', np.zeros((1, 3))),
            _FakeKey('Boobsize', np.ones((1, 3))),
        ]
        mesh = _FakeMesh(blocks)
        target = _FakeObject(
            mesh, {'efmi_shapekey_Boobsize_variable': 'Boobsize'}
        )
        baked = bake_shape_defaults_into_geometry(
            [target], {'Boobsize': {'default_value': 0.0}}, {}
        )
        self.assertEqual(baked, [target.name])
        self.assertIsNone(target.data.shape_keys)
        np.testing.assert_allclose(target.data.vertices.co, 0.0)
