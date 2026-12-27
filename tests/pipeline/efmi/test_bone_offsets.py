"""Unit tests for cross-IB and per-component draw bone-offset resolution."""
import unittest
from types import SimpleNamespace

from tests import _bootstrap  # noqa: F401
from studio.pipeline.efmi.bone_offsets import resolve_draw_bone_offset


def component(cid, hash_value, offset, vb2=None):
    return SimpleNamespace(
        component_id=cid,
        hash=hash_value,
        bone_index_offset=offset,
        resources={'vb2': vb2} if vb2 else {},
    )


class ResolveDrawBoneOffsetTests(unittest.TestCase):
    def setUp(self):
        self.provider = component(1, '99451bd3', 4096, 'Resource_99451bd3_3879_0_Blend')
        self.consumer = component(4, 'd6128f13', 16384, 'Resource_d6128f13_14664_0_Blend')
        self.components = {1: self.provider, 4: self.consumer}

    def draw(self, vb2):
        return SimpleNamespace(resources={'vb2': vb2})

    def test_cross_ib_draw_uses_provider_palette(self):
        # A body section can execute a draw from the 99451 IB; its weights are
        # indices into the 99451 palette, not the body palette.
        self.assertEqual(
            resolve_draw_bone_offset(self.consumer, self.draw('Resource_99451bd3_3879_0_Blend'), self.components),
            4096,
        )

    def test_own_buffer_keeps_consumer_offset(self):
        self.assertEqual(
            resolve_draw_bone_offset(self.consumer, self.draw('Resource_d6128f13_14664_0_Blend'), self.components),
            16384,
        )

    def test_component_vb2_and_lod0_names_still_resolve(self):
        self.assertEqual(
            resolve_draw_bone_offset(self.consumer, self.draw('Resource_Component1_VB2'), self.components),
            4096,
        )
        self.assertEqual(
            resolve_draw_bone_offset(self.consumer, self.draw('LOD0.99451bd3_Blend'), self.components),
            4096,
        )

    def test_unseparated_resource_blend_name_resolves_provider(self):
        # Perlica RavenbQOS writes ``vb2 = Resourceee4a5da9Blend`` in its
        # cross-IB blocks: no ``_``/``-`` between ``Resource`` and the hash.
        self.assertEqual(
            resolve_draw_bone_offset(
                self.consumer, self.draw('Resource99451bd3Blend'), self.components
            ),
            4096,
        )
        self.assertEqual(
            resolve_draw_bone_offset(
                self.consumer, self.draw('ResourceffffffffBlend'), self.components
            ),
            16384,
        )

    def test_unknown_buffer_falls_back_to_consumer(self):
        self.assertEqual(
            resolve_draw_bone_offset(self.consumer, self.draw('Resource_ffffffff_9_0_Blend'), self.components),
            16384,
        )
        self.assertEqual(resolve_draw_bone_offset(self.consumer, self.draw(''), self.components), 16384)


if __name__ == '__main__':
    unittest.main()
