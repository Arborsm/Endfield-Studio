"""The material-decision channel: data decided by an adapter, consumed by the export.

Three things are pinned here.  The decision type and the rule that merges two
adapters deciding one draw.  The exporter's consumer, which must leave a draw
without a decision exactly as the parser bound it.  And the one adapter that
decides in this batch, ``rabbitfx_textures``, on mods spelled the ways the
sample library spells them.
"""
import json
import tempfile
import unittest
from pathlib import Path

from studio.pipeline.adapters import AdapterContext, decide_materials
from studio.pipeline.blender.export.conditions import eval_scalar_expression
from studio.pipeline.blender.export.textures import decided_texture_overrides
from studio.pipeline.blender.export.textures import decided_ttl_bake_plan
from studio.pipeline.efmi.material_decisions import (
    DECISION_VERSION,
    MaterialDecision,
    OpacityDecision,
    OpacityLevel,
    apply_material_decision,
    decode_material_decision,
    merge_material_decisions,
    serialize_material_decision,
)
from studio.pipeline.efmi.model import ResourceDef
from studio.pipeline.efmi.parser import parse_mod


def _decision(source, textures, cid=0, index=0, downgrade=()):
    return MaterialDecision(
        component_id=cid, source_index=index, source=source,
        textures=dict(textures), downgrade=list(downgrade),
    )


class MaterialDecisionTests(unittest.TestCase):
    def test_the_decision_survives_the_property_round_trip(self):
        decision = _decision(
            'rabbitfx_textures', {'Diffuse': 'ResourceA', 'Emissive': 'ResourceB'},
            cid=3, index=7, downgrade=['x: not mapped'],
        )
        self.assertEqual(
            decode_material_decision(serialize_material_decision(decision)),
            decision.with_kind_sources,
        )
        payload = json.loads(serialize_material_decision(decision))
        self.assertEqual(payload['version'], DECISION_VERSION)
        # A decision built without it is written with its own kinds named.
        self.assertEqual(
            payload['kind_sources'], {'Diffuse': 'rabbitfx_textures', 'Emissive': 'rabbitfx_textures'},
        )

    def test_a_kind_source_that_is_not_the_sources_is_written_and_read_back(self):
        decision = MaterialDecision(
            0, 0, 'efmittl_translucency', {'Diffuse': 'ResourceA'},
            kind_sources={'Diffuse': 'efmittl_translucency', 'Mask': 'rabbitfx_textures'},
        )
        self.assertEqual(
            decode_material_decision(serialize_material_decision(decision)), decision,
        )

    def test_a_version_1_payload_is_read_with_its_sources_derived_from_its_source(self):
        # A .blend saved before kind_sources names one adapter for the whole
        # decision, so each of its kinds is that adapter's.
        opacity = OpacityDecision(kind='static', alpha=0.5, mask='Resource_Mask')
        legacy = json.dumps({
            'version': 1, 'component_id': 3, 'source_index': 7, 'source': 'efmittl_translucency',
            'textures': {'Diffuse': 'ResourceA'},
            'downgrade': ['x: not mapped'],
            'opacity': {
                'kind': 'static', 'alpha': 0.5, 'mask': 'Resource_Mask', 'variable': '',
                'mask_channel': 0, 'mask_invert': False, 'levels': [],
            },
        })
        self.assertEqual(decode_material_decision(legacy), MaterialDecision(
            3, 7, 'efmittl_translucency', {'Diffuse': 'ResourceA'}, ['x: not mapped'], opacity,
            {'Diffuse': 'efmittl_translucency', 'opacity': 'efmittl_translucency'},
        ))
        self.assertIsNone(decode_material_decision(json.dumps({'version': 0})))

    def test_an_unusable_property_decides_nothing(self):
        for raw in ('', None, 'not json', '[]', '{"version": 999}'):
            with self.subTest(raw=raw):
                self.assertIsNone(decode_material_decision(raw))

    def test_a_newer_payload_is_read_as_absent_so_the_export_takes_the_fallback(self):
        newer = json.dumps({
            'version': DECISION_VERSION + 1, 'component_id': 0, 'source_index': 0,
            'source': 'x', 'textures': {'Diffuse': 'ResourceA'},
        })
        self.assertIsNone(decode_material_decision(newer))

    def test_a_decided_kind_wins_and_every_other_kind_keeps_the_parser_binding(self):
        fallback = {'Diffuse': 'ResourceGuessed', 'NormalMap': 'ResourceN', 'Mask': 'ResourceM'}
        decision = _decision('rabbitfx_textures', {'Diffuse': 'ResourceHanded'})
        self.assertEqual(
            apply_material_decision(decision, fallback),
            {'Diffuse': 'ResourceHanded', 'NormalMap': 'ResourceN', 'Mask': 'ResourceM'},
        )

    def test_without_a_decision_the_fallback_table_is_returned_unchanged(self):
        fallback = {'Diffuse': 'ResourceGuessed'}
        self.assertEqual(apply_material_decision(None, fallback), fallback)


class MergeTests(unittest.TestCase):
    """Two adapters deciding one draw: the earlier-registered one wins a contested kind."""

    ORDER = {'alpha': 0, 'beta': 1}

    def test_the_earlier_adapter_keeps_a_contested_kind_and_the_loss_is_recorded(self):
        merged = merge_material_decisions(
            [_decision('beta', {'Diffuse': 'ResourceBeta', 'Mask': 'ResourceMask'}),
             _decision('alpha', {'Diffuse': 'ResourceAlpha'}, downgrade=['alpha: x'])],
            self.ORDER,
        )
        self.assertEqual(merged[(0, 0)].textures, {'Diffuse': 'ResourceAlpha', 'Mask': 'ResourceMask'})
        self.assertEqual(merged[(0, 0)].source, 'alpha')
        self.assertEqual(merged[(0, 0)].kind_sources, {'Diffuse': 'alpha', 'Mask': 'beta'})
        self.assertEqual(merged[(0, 0)].downgrade, [
            'alpha: x',
            'beta: Diffuse = ResourceBeta ignored; alpha already decided Diffuse = ResourceAlpha',
        ])

    def test_each_kind_names_the_adapter_that_settled_it(self):
        # The source is the adapter registered first; a kind only the second
        # adapter decided is the second adapter's.
        opacity = OpacityDecision(kind='static', alpha=0.5)
        merged = merge_material_decisions(
            [_decision('beta', {'Mask': 'ResourceMask'}, downgrade=['beta: y']),
             MaterialDecision(0, 0, 'alpha', {'Diffuse': 'ResourceAlpha'}, opacity=opacity)],
            self.ORDER,
        )
        decision = merged[(0, 0)]
        self.assertEqual(decision.source, 'alpha')
        self.assertEqual(
            decision.kind_sources,
            {'Diffuse': 'alpha', 'opacity': 'alpha', 'Mask': 'beta'},
        )
        self.assertEqual(decision.downgrade, ['beta: y'])
        self.assertEqual(
            decode_material_decision(serialize_material_decision(decision)), decision,
        )

    def test_adapters_that_agree_on_a_kind_do_not_conflict(self):
        merged = merge_material_decisions(
            [_decision('beta', {'Diffuse': 'ResourceSame'}),
             _decision('alpha', {'Diffuse': 'ResourceSame'})],
            self.ORDER,
        )
        self.assertEqual(merged[(0, 0)].textures, {'Diffuse': 'ResourceSame'})
        self.assertEqual(merged[(0, 0)].downgrade, [])

    def test_decisions_for_different_draws_stay_apart(self):
        merged = merge_material_decisions(
            [_decision('alpha', {'Diffuse': 'A'}, cid=0, index=0),
             _decision('alpha', {'Diffuse': 'B'}, cid=0, index=1)],
            self.ORDER,
        )
        self.assertEqual(sorted(merged), [(0, 0), (0, 1)])

    def test_an_adapter_the_order_does_not_name_ranks_last(self):
        merged = merge_material_decisions(
            [_decision('mystery', {'Diffuse': 'ResourceMystery'}),
             _decision('alpha', {'Diffuse': 'ResourceAlpha'})],
            self.ORDER,
        )
        self.assertEqual(merged[(0, 0)].textures['Diffuse'], 'ResourceAlpha')


class ExportConsumerTests(unittest.TestCase):
    """``entry.py`` applies a decision through this one function."""

    RESOURCES = {
        'ResourceHanded': {'filename': 'handed.dds', 'normalized_filename': 'dds/handed.dds'},
    }

    def _table(self):
        return {
            'Diffuse': {'resource': 'ResourceGuessed', 'path': 'dds/guessed.dds'},
            'NormalMap': {'resource': 'ResourceN', 'path': 'dds/n.dds'},
        }

    def test_without_a_decision_the_texture_table_is_the_same_object(self):
        table = self._table()
        self.assertEqual(decided_texture_overrides(table, None, self.RESOURCES), (table, []))
        self.assertEqual(decided_texture_overrides(table, 'not json', self.RESOURCES), (table, []))

    def test_a_decided_kind_takes_its_resource_and_the_file_that_resource_loads(self):
        decision = _decision('rabbitfx_textures', {'Diffuse': 'ResourceHanded'})
        table, warnings = decided_texture_overrides(
            self._table(), serialize_material_decision(decision), self.RESOURCES
        )
        # The parser bound another resource; the decision is what is exported
        # and the disagreement is reported.
        self.assertEqual(warnings, [
            'Diffuse: rabbitfx_textures decided ResourceHanded where the parser '
            'bound ResourceGuessed; the decision is exported'
        ])
        self.assertEqual(table['Diffuse'], {'resource': 'ResourceHanded', 'path': 'dds/handed.dds'})
        # The kind the decision says nothing about is untouched.
        self.assertEqual(table['NormalMap'], {'resource': 'ResourceN', 'path': 'dds/n.dds'})

    def test_a_decided_resource_with_no_file_keeps_the_parser_binding_and_says_so(self):
        decision = _decision('rabbitfx_textures', {'Diffuse': 'ResourceNowhere'})
        table, warnings = decided_texture_overrides(
            self._table(), serialize_material_decision(decision), self.RESOURCES
        )
        self.assertEqual(table, self._table())
        self.assertEqual(warnings, [
            'Diffuse: rabbitfx_textures decided ResourceNowhere, which has no texture file; '
            'kept the parser binding'
        ])

    def test_a_draw_the_parser_bound_nothing_for_still_gets_the_decided_kind(self):
        decision = _decision('rabbitfx_textures', {'Diffuse': 'ResourceHanded'})
        table, warnings = decided_texture_overrides(
            None, serialize_material_decision(decision), self.RESOURCES
        )
        self.assertEqual(warnings, [])
        self.assertEqual(table, {'Diffuse': {'resource': 'ResourceHanded', 'path': 'dds/handed.dds'}})

    def test_the_parsed_resource_table_is_accepted_too(self):
        decision = _decision('rabbitfx_textures', {'Diffuse': 'ResourceHanded'})
        definition = ResourceDef('ResourceHanded', 'dds\\handed.dds')
        table, _ = decided_texture_overrides(
            None, serialize_material_decision(decision), {'ResourceHanded': definition},
        )
        self.assertEqual(table['Diffuse'], {
            'resource': 'ResourceHanded', 'path': 'dds/handed.dds',
        })

    def test_a_decision_that_agrees_with_the_parser_is_not_reported(self):
        decision = _decision('rabbitfx_textures', {'Diffuse': 'ResourceGuessed'})
        table, warnings = decided_texture_overrides(
            self._table(), serialize_material_decision(decision),
            self.RESOURCES | {
                'ResourceGuessed': {'normalized_filename': 'dds/guessed.dds'},
            },
        )
        self.assertEqual(warnings, [])
        self.assertEqual(table, self._table())


def _write_mod(root: Path, ini_text: str, textures=()) -> Path:
    root.mkdir(parents=True)
    (root / 'mod.ini').write_text(ini_text, encoding='utf-8')
    (root / 'Textures').mkdir()
    for name in textures:
        (root / 'Textures' / f'{name}.dds').write_bytes(name.encode())
    return root


def _decide(mod_root: Path, switches=None):
    parsed = parse_mod(mod_root)
    return decide_materials(
        AdapterContext(mod_root=mod_root, package=None, official_package=None, parsed=parsed),
        switches,
    ), parsed


_ENTRY = (
    '[Constants]\n'
    'global $object_guid = 1\n'
    '\n'
    '[TextureOverride_Component0]\n'
    'hash = abcdef12\n'
    'match_index_count = 12\n'
    '\n'
)


class RabbitFxDecisionTests(unittest.TestCase):
    def test_a_namespace_hand_off_decides_the_draw_it_precedes(self):
        ini = _ENTRY + (
            '[CommandList_Draw_Component0]\n'
            'ib = ref Resource_IB\n'
            'vb0 = ref Resource_VB0\n'
            'vb1 = ref Resource_VB1\n'
            'vb2 = ref Resource_VB0\n'
            'Resource\\RabbitFx\\Diffuse = ref Resource_Handed\n'
            'Resource\\RabbitFX\\Normalmap = ref Resource_Normal\n'
            'Resource\\RabbitFx\\GlowMap = ref Resource_Glow\n'
            'run = CommandList\\RabbitFX\\SetTextures\n'
            'drawindexed = 6, 0, 0\n'
            '\n'
            '[Resource_IB]\nformat = DXGI_FORMAT_R16_UINT\nstride = 6\nfilename = ib.buf\n'
            '\n'
            '[Resource_VB0]\nstride = 40\nfilename = vb0.buf\n'
            '\n'
            '[Resource_VB1]\nstride = 8\nfilename = vb1.buf\n'
            '\n'
            '[Resource_Handed]\nfilename = Textures/handed.dds\n'
            '\n'
            '[Resource_Normal]\nfilename = Textures/normal.dds\n'
            '\n'
            '[Resource_Glow]\nfilename = Textures/glow.dds\n'
        )
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', ini, ('handed', 'normal', 'glow'))
            for name, size in (('ib', 60), ('vb0', 400), ('vb1', 80)):
                (mod / name).write_bytes(b'\0' * size)
            decisions, parsed = _decide(mod)
        self.assertEqual(sorted(decisions), [(0, 0)])
        self.assertEqual(decisions[(0, 0)].source, 'rabbitfx_textures')
        # The library's GlowMap is the material's emission.
        self.assertEqual(decisions[(0, 0)].textures, {
            'Diffuse': 'Resource_Handed', 'NormalMap': 'Resource_Normal', 'Emissive': 'Resource_Glow',
        })
        self.assertEqual(decisions[(0, 0)].downgrade, [])

    def test_a_binding_written_against_the_library_slot_is_the_same_hand_off(self):
        ini = _ENTRY + (
            '[CommandList_Draw_Component0]\n'
            'ib = ref Resource_IB\n'
            'vb0 = ref Resource_VB0\n'
            'vb1 = ref Resource_VB1\n'
            'vb2 = ref Resource_VB0\n'
            'ps-t70 = ref Resource_Handed\n'
            'ps-t72 = ref Resource_Normal\n'
            'drawindexed = 6, 0, 0\n'
            '\n'
            '[Resource_IB]\nformat = DXGI_FORMAT_R16_UINT\nstride = 6\nfilename = ib.buf\n'
            '\n'
            '[Resource_VB0]\nstride = 40\nfilename = vb0.buf\n'
            '\n'
            '[Resource_VB1]\nstride = 8\nfilename = vb1.buf\n'
            '\n'
            '[Resource_Handed]\nfilename = Textures/handed.dds\n'
            '\n'
            '[Resource_Normal]\nfilename = Textures/normal.dds\n'
        )
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', ini, ('handed', 'normal'))
            for name, size in (('ib', 60), ('vb0', 400), ('vb1', 80)):
                (mod / name).write_bytes(b'\0' * size)
            decisions, parsed = _decide(mod)
            draw = parsed.components[0].draws[0]
        self.assertEqual(decisions[(0, 0)].textures, {
            'Diffuse': 'Resource_Handed', 'NormalMap': 'Resource_Normal',
        })
        # The parser does not guess an owned slot from the resource name; the
        # decision is where the draw gets its textures.
        self.assertEqual(draw.texture_refs, {})
        self.assertEqual(
            apply_material_decision(decisions[(0, 0)], draw.texture_refs),
            {'Diffuse': 'Resource_Handed', 'NormalMap': 'Resource_Normal'},
        )

    def test_a_library_slot_is_not_guessed_from_the_resource_name(self):
        """F1, RabbitFx's slice: an owned slot is decided, never guessed.

        ``ps-t70`` is RabbitFX's Diffuse whatever the texture is called.  The
        parser used to drop such a binding outright (slot number >= 60), so a
        draw whose only texture came through an owned slot bound nothing.
        """
        ini = _ENTRY + (
            '[CommandList_Draw_Component0]\n'
            'ib = ref Resource_IB\n'
            'vb0 = ref Resource_VB0\n'
            'vb1 = ref Resource_VB1\n'
            'vb2 = ref Resource_VB0\n'
            'ps-t70 = ref Resource_Opaque\n'
            'drawindexed = 6, 0, 0\n'
            '\n'
            '[Resource_IB]\nformat = DXGI_FORMAT_R16_UINT\nstride = 6\nfilename = ib.buf\n'
            '\n'
            '[Resource_VB0]\nstride = 40\nfilename = vb0.buf\n'
            '\n'
            '[Resource_VB1]\nstride = 8\nfilename = vb1.buf\n'
            '\n'
            '[Resource_Opaque]\nfilename = Textures/t0.dds\n'
        )
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', ini, ('t0',))
            for name, size in (('ib', 60), ('vb0', 400), ('vb1', 80)):
                (mod / name).write_bytes(b'\0' * size)
            decisions, parsed = _decide(mod)
            draw = parsed.components[0].draws[0]
        self.assertEqual(draw.texture_refs, {})
        self.assertEqual(decisions[(0, 0)].textures, {'Diffuse': 'Resource_Opaque'})
        self.assertEqual(
            apply_material_decision(decisions[(0, 0)], draw.texture_refs),
            {'Diffuse': 'Resource_Opaque'},
        )

    def test_a_helper_the_draw_runs_carries_the_hand_off_to_the_draw(self):
        ini = _ENTRY + (
            '[CommandList_Draw_Component0]\n'
            'ib = ref Resource_IB\n'
            'vb0 = ref Resource_VB0\n'
            'vb1 = ref Resource_VB1\n'
            'vb2 = ref Resource_VB0\n'
            'run = CommandListTexturesBegin\n'
            'drawindexed = 6, 0, 0\n'
            '\n'
            '[CommandListTexturesBegin]\n'
            'Resource\\RabbitFx\\Diffuse = ref Resource_Handed\n'
            'run = CommandList_SafeRabbitFX_SetTextures\n'
            '\n'
            '[Resource_IB]\nformat = DXGI_FORMAT_R16_UINT\nstride = 6\nfilename = ib.buf\n'
            '\n'
            '[Resource_VB0]\nstride = 40\nfilename = vb0.buf\n'
            '\n'
            '[Resource_VB1]\nstride = 8\nfilename = vb1.buf\n'
            '\n'
            '[Resource_Handed]\nfilename = Textures/handed.dds\n'
        )
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', ini, ('handed',))
            for name, size in (('ib', 60), ('vb0', 400), ('vb1', 80)):
                (mod / name).write_bytes(b'\0' * size)
            decisions, parsed = _decide(mod)
        self.assertEqual(decisions[(0, 0)].textures, {'Diffuse': 'Resource_Handed'})

    def test_a_hand_off_bound_once_per_switch_arm_is_not_decided_and_says_why(self):
        ini = _ENTRY + (
            '[Constants]\n'
            'global $hair = 0\n'
            '[KeyHair]\ntype = cycle\nkey = H\n$hair = 0,1\n'
            '[CommandList_Draw_Component0]\n'
            'ib = ref Resource_IB\n'
            'vb0 = ref Resource_VB0\n'
            'vb1 = ref Resource_VB1\n'
            'vb2 = ref Resource_VB0\n'
            'if $hair == 0\n'
            '    Resource\\RabbitFX\\Diffuse = ref Resource_Handed\n'
            'elif $hair == 1\n'
            '    Resource\\RabbitFX\\Diffuse = ref Resource_Other\n'
            'endif\n'
            'drawindexed = 6, 0, 0\n'
            '\n'
            '[Resource_IB]\nformat = DXGI_FORMAT_R16_UINT\nstride = 6\nfilename = ib.buf\n'
            '\n'
            '[Resource_VB0]\nstride = 40\nfilename = vb0.buf\n'
            '\n'
            '[Resource_VB1]\nstride = 8\nfilename = vb1.buf\n'
            '\n'
            '[Resource_Handed]\nfilename = Textures/handed.dds\n'
            '\n'
            '[Resource_Other]\nfilename = Textures/other.dds\n'
        )
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', ini, ('handed', 'other'))
            for name, size in (('ib', 60), ('vb0', 400), ('vb1', 80)):
                (mod / name).write_bytes(b'\0' * size)
            decisions, parsed = _decide(mod)
            draws = parsed.components[0].draws
        # The parser keeps the arm visible at the default state, so the draw
        # is not left without a base colour.
        self.assertEqual(
            [(d.conditions, d.texture_refs) for d in draws],
            [([], {'Diffuse': 'Resource_Handed'})],
        )
        # The adapter cannot tell from the binding which arm a draw shows, so
        # it decides nothing and reports why rather than naming one arm.
        self.assertEqual(sorted(decisions), [(0, 0)])
        self.assertEqual(decisions[(0, 0)].textures, {})
        self.assertEqual(len(decisions[(0, 0)].downgrade), 1)
        self.assertIn('bound 2 times in one section', decisions[(0, 0)].downgrade[0])

    def test_another_librarys_hand_off_is_not_rabbitfxs_to_report(self):
        # Arcane hands the gauze a ``Resource\EFMITTL\Mask`` in a section that
        # also binds RabbitFX's textures; the mask is EFMITTL's, so the
        # RabbitFX decision neither decides it nor calls it unmapped.
        ini = _ENTRY + (
            '[CommandList_Draw_Component0]\n'
            'ib = ref Resource_IB\n'
            'vb0 = ref Resource_VB0\n'
            'vb1 = ref Resource_VB1\n'
            'vb2 = ref Resource_VB0\n'
            'Resource\\EFMITTL\\Mask = ref Resource_Mask\n'
            'Resource\\RabbitFX\\Diffuse = ref Resource_Handed\n'
            'drawindexed = 6, 0, 0\n'
            '\n'
            '[Resource_IB]\nformat = DXGI_FORMAT_R16_UINT\nstride = 6\nfilename = ib.buf\n'
            '\n'
            '[Resource_VB0]\nstride = 40\nfilename = vb0.buf\n'
            '\n'
            '[Resource_VB1]\nstride = 8\nfilename = vb1.buf\n'
            '\n'
            '[Resource_Handed]\nfilename = Textures/handed.dds\n'
            '\n'
            '[Resource_Mask]\nfilename = Textures/mask.dds\n'
        )
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', ini, ('handed', 'mask'))
            for name, size in (('ib', 60), ('vb0', 400), ('vb1', 80)):
                (mod / name).write_bytes(b'\0' * size)
            decisions, parsed = _decide(mod)
        self.assertEqual(decisions[(0, 0)].textures, {'Diffuse': 'Resource_Handed'})
        self.assertEqual(decisions[(0, 0)].downgrade, [])
        self.assertIn('Mask', parsed.components[0].draws[0].texture_refs)

    def test_rabbitfxs_own_unmapped_hand_off_is_still_reported(self):
        # The same section, but the unmapped binding is RabbitFX's own.
        ini = _ENTRY + (
            '[CommandList_Draw_Component0]\n'
            'ib = ref Resource_IB\n'
            'vb0 = ref Resource_VB0\n'
            'vb1 = ref Resource_VB1\n'
            'vb2 = ref Resource_VB0\n'
            'Resource\\RabbitFX\\Diffuse = ref Resource_Handed\n'
            'Resource\\RabbitFX\\GlowMap = ref Resource_Missing\n'
            'drawindexed = 6, 0, 0\n'
            '\n'
            '[Resource_IB]\nformat = DXGI_FORMAT_R16_UINT\nstride = 6\nfilename = ib.buf\n'
            '\n'
            '[Resource_VB0]\nstride = 40\nfilename = vb0.buf\n'
            '\n'
            '[Resource_VB1]\nstride = 8\nfilename = vb1.buf\n'
            '\n'
            '[Resource_Handed]\nfilename = Textures/handed.dds\n'
        )
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', ini, ('handed',))
            for name, size in (('ib', 60), ('vb0', 400), ('vb1', 80)):
                (mod / name).write_bytes(b'\0' * size)
            decisions, parsed = _decide(mod)
        self.assertEqual(decisions[(0, 0)].textures, {'Diffuse': 'Resource_Handed'})
        self.assertEqual(len(decisions[(0, 0)].downgrade), 1)
        self.assertIn('Resource_Missing not mapped', decisions[(0, 0)].downgrade[0])

    def test_a_draw_without_a_hand_off_has_no_decision(self):
        ini = _ENTRY + (
            '[CommandList_Draw_Component0]\n'
            'ib = ref Resource_IB\n'
            'vb0 = ref Resource_VB0\n'
            'vb1 = ref Resource_VB1\n'
            'vb2 = ref Resource_VB0\n'
            'ps-t0 = Resource_Handed\n'
            'drawindexed = 6, 0, 0\n'
            '\n'
            '[Resource_IB]\nformat = DXGI_FORMAT_R16_UINT\nstride = 6\nfilename = ib.buf\n'
            '\n'
            '[Resource_VB0]\nstride = 40\nfilename = vb0.buf\n'
            '\n'
            '[Resource_VB1]\nstride = 8\nfilename = vb1.buf\n'
            '\n'
            '[Resource_Handed]\nfilename = Textures/handed.dds\n'
        )
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', ini, ('handed',))
            decisions, parsed = _decide(mod)
        self.assertEqual(decisions, {})

    def test_a_switched_off_adapter_decides_nothing(self):
        ini = _ENTRY + (
            '[CommandList_Draw_Component0]\n'
            'ib = ref Resource_IB\n'
            'vb0 = ref Resource_VB0\n'
            'vb1 = ref Resource_VB1\n'
            'vb2 = ref Resource_VB0\n'
            'Resource\\RabbitFX\\Diffuse = ref Resource_Handed\n'
            'drawindexed = 6, 0, 0\n'
            '\n'
            '[Resource_IB]\nformat = DXGI_FORMAT_R16_UINT\nstride = 6\nfilename = ib.buf\n'
            '\n'
            '[Resource_VB0]\nstride = 40\nfilename = vb0.buf\n'
            '\n'
            '[Resource_VB1]\nstride = 8\nfilename = vb1.buf\n'
            '\n'
            '[Resource_Handed]\nfilename = Textures/handed.dds\n'
        )
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', ini, ('handed',))
            on, _ = _decide(mod)
            off, _ = _decide(mod, {'rabbitfx_textures': False})
        self.assertEqual(sorted(on), [(0, 0)])
        self.assertEqual(off, {})

    def test_a_deciding_hook_that_raises_decides_nothing_and_hides_no_failure(self):
        from unittest import mock

        import studio.pipeline.adapters as registry

        ini = _ENTRY + '[CommandList_Draw_Component0]\ndrawindexed = 6, 0, 0\n'
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', ini)
            context = AdapterContext(mod_root=mod, package=None, official_package=None)

            def boom(_context):
                raise OSError('disk on fire')

            adapters = {
                name: registry.Adapter(
                    name=name,
                    evidence=lambda c: {},
                    preconditions=lambda c: {'ok': True},
                    apply=lambda c: ([], [], [], [], []),
                    decide=boom,
                )
                for name in ('a_first', 'b_second')
            }
            with (
                mock.patch.object(registry, '_REGISTRY', dict(adapters)),
                mock.patch.object(registry, 'load_adapters'),
            ):
                self.assertEqual(decide_materials(context), {})


class TtlOpacityTests(unittest.TestCase):
    """The TTL adapter's opacity verdict, and the bake the exporter plans from it."""

    _BUFFERS = (
        '[Resource_IB]\nformat = DXGI_FORMAT_R16_UINT\nstride = 6\nfilename = ib.buf\n\n'
        '[Resource_VB0]\nstride = 40\nfilename = vb0.buf\n\n'
        '[Resource_VB1]\nstride = 8\nfilename = vb1.buf\n\n'
        '[Resource_Base]\nfilename = Textures/base.dds\n\n'
        '[Resource_Mask]\nfilename = Textures/mask.dds\n\n'
    )

    @staticmethod
    def _draw_lines(body: str) -> str:
        return (
            '[CommandList_Draw_Component0]\n'
            'ib = ref Resource_IB\n'
            'vb0 = ref Resource_VB0\n'
            'vb1 = ref Resource_VB1\n'
            'vb2 = ref Resource_VB0\n'
            'ps-t0 = Resource_Base\n'
            + body
        )

    def _decide(self, ini: str):
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', ini, ('base', 'mask'))
            for name, size in (('ib', 60), ('vb0', 400), ('vb1', 80)):
                (mod / name).write_bytes(b'\0' * size)
            return _decide(mod)

    def test_an_opacity_key_is_decided_as_its_steps_and_the_bake_keeps_them(self):
        decisions, parsed = self._decide(
            _ENTRY
            + '[Constants]\nglobal persist $opacity = 0.5\n\n'
            + '[KeyOpacity]\ntype = cycle\n$opacity = 0.2, 0.5, 0.8\n\n'
            + '[CommandListTtl]\n'
            + 'Resource\\EFMITTL\\Mask = ref Resource_Mask\n'
            + '$\\EFMITTL\\mask_channel = 1\n'
            + '$\\EFMITTL\\alpha = $opacity * 4\n'
            + '$\\EFMITTL\\count = 6\n$\\EFMITTL\\first = 0\n'
            + 'run = CommandList\\EFMITTL\\Draw\n\n'
            + self._draw_lines('run = CommandListTtl\n')
            + self._BUFFERS
        )
        self.assertEqual(sorted(decisions), [(0, 0)])
        decision = decisions[(0, 0)]
        self.assertEqual(decision.source, 'efmittl_translucency')
        opacity = decision.opacity
        self.assertEqual(opacity.kind, 'cycle')
        self.assertEqual(opacity.variable, '$opacity')
        self.assertEqual(opacity.mask, 'Resource_Mask')
        self.assertEqual((opacity.mask_channel, opacity.mask_invert), (1, False))
        # Steps in key order, alpha unclamped (a pre-saturation multiplier).
        self.assertEqual([(round(level.value, 3), round(level.alpha, 3)) for level in opacity.levels],
                         [(0.2, 0.8), (0.5, 2.0), (0.8, 3.2)])
        self.assertEqual(opacity.alpha, 2.0)
        # The verdict survives the object-property round trip.
        self.assertEqual(decode_material_decision(serialize_material_decision(decision)), decision)

    def test_the_planned_bake_is_the_fallback_paths_bake(self):
        """Stepped, unstepped and state-restricted: the plan the exporter draws
        from the decision is what its fallback path computes from the same
        tables."""
        expr = '$opacity * 4'
        domains = {'$opacity': [0.2, 0.5, 0.8]}
        defaults = {'$opacity': 0.5}
        defaults_int = {'$opacity': 1}
        opacity = OpacityDecision(
            kind='cycle', alpha=2.0, mask='Resource_Mask', variable='$opacity',
            mask_channel=1,
            levels=tuple(OpacityLevel(v, max(0.0, float(eval_scalar_expression(expr, {'$opacity': v}))))
                         for v in domains['$opacity']),
        )
        decision = decode_material_decision(serialize_material_decision(
            MaterialDecision(0, 0, 'rabbitfx_textures', downgrade=['x: not mapped'], opacity=opacity),
        ))
        fallback = [(index, max(0.0, float(eval_scalar_expression(expr, {**defaults, '$opacity': value}))))
                    for index, value in enumerate(domains['$opacity'])]
        plan = decided_ttl_bake_plan(decision, True, domains, defaults_int, {}, expr, defaults)
        self.assertEqual(list(plan.variants), fallback)
        self.assertEqual((plan.default_state, plan.variable), (1, '$opacity'))
        self.assertEqual((plan.alpha, plan.mask_channel, plan.mask_invert), (2.0, 1, False))
        # Only the states the draw can reach are baked; the base diffuse is the
        # default state's when it is reachable, else the first reachable one.
        restricted = decided_ttl_bake_plan(decision, True, domains, defaults_int,
                                           {'$opacity': [0]}, expr, defaults)
        self.assertEqual(restricted.variants, ())
        self.assertEqual(restricted.alpha, fallback[0][1])
        # Colour switches off: one bake, at the alpha the mod's defaults give.
        unstepped = decided_ttl_bake_plan(decision, False, domains, defaults_int, {}, expr, defaults)
        self.assertEqual(unstepped.variants, ())
        self.assertEqual(unstepped.alpha, 2.0)

    def test_a_static_alpha_is_one_bake_and_an_unreadable_decision_plans_nothing(self):
        static = MaterialDecision(0, 0, 'efmittl_translucency', opacity=OpacityDecision(
            kind='static', alpha=0.5, mask='Resource_Mask', mask_channel=3, mask_invert=True,
        ))
        plan = decided_ttl_bake_plan(static, True, {}, {}, {}, None, {})
        self.assertEqual((plan.alpha, plan.mask_channel, plan.mask_invert, plan.variants),
                         (0.5, 3, True, ()))
        unset = MaterialDecision(0, 0, 'efmittl_translucency', opacity=OpacityDecision(kind='unset'))
        self.assertEqual(decided_ttl_bake_plan(unset, True, {}, {}, {}, None, {}).alpha, 1.0)
        for none in (None, MaterialDecision(0, 0, 'rabbitfx_textures', textures={'Diffuse': 'A'})):
            self.assertIsNone(decided_ttl_bake_plan(none, True, {}, {}, {}, None, {}))

    def test_an_opacity_that_cannot_be_read_back_decides_nothing(self):
        base = {'kind': 'static', 'alpha': 0.5, 'mask': '', 'variable': '',
                'mask_channel': 0, 'mask_invert': False, 'levels': []}
        payload = json.dumps({'version': DECISION_VERSION, 'component_id': 0, 'source_index': 0,
                              'source': 'efmittl_translucency', 'textures': {}, 'downgrade': [],
                              'kind_sources': {}})
        for broken in (dict(base, kind='sometimes'), dict(base, mask=7), dict(base, mask_channel=True),
                       dict(base, alpha='0.5'), dict(base, levels=[[0, 'x']]), {}, 'x'):
            with self.subTest(broken=broken):
                raw = json.loads(payload)
                raw['opacity'] = broken
                self.assertIsNone(decode_material_decision(json.dumps(raw)))
        # A decision without an opacity is still a decision.
        self.assertIsNone(decode_material_decision(payload).opacity)

    def test_two_adapters_deciding_the_opacity_keep_the_first(self):
        merged = merge_material_decisions([
            _decision('rabbitfx_textures', {'Diffuse': 'A'}, downgrade=['rabbitfx_textures: x']),
            MaterialDecision(0, 0, 'efmittl_translucency',
                             opacity=OpacityDecision(kind='static', alpha=0.5)),
        ], {'efmittl_translucency': 0, 'rabbitfx_textures': 1})
        self.assertEqual(merged[(0, 0)].source, 'efmittl_translucency')
        self.assertEqual(merged[(0, 0)].textures, {'Diffuse': 'A'})
        self.assertEqual(merged[(0, 0)].downgrade, ['rabbitfx_textures: x'])
        self.assertEqual(merged[(0, 0)].opacity.alpha, 0.5)
        twice = merge_material_decisions([
            MaterialDecision(0, 0, 'efmittl_translucency',
                             opacity=OpacityDecision(kind='static', alpha=0.5)),
            MaterialDecision(0, 0, 'zenkashiki_overlay',
                             opacity=OpacityDecision(kind='static', alpha=0.9)),
        ], {'efmittl_translucency': 0, 'zenkashiki_overlay': 1})
        self.assertEqual(twice[(0, 0)].opacity.alpha, 0.5)
        self.assertEqual(twice[(0, 0)].downgrade, [
            'zenkashiki_overlay: opacity ignored; efmittl_translucency already decided it',
        ])


class CorpusTests(unittest.TestCase):
    """The sample library, when it is unpacked on this machine."""

    def _root(self) -> Path:
        import os

        value = os.environ.get('EFMI_CORPUS_ROOT')
        if not value or not Path(value).is_dir():
            self.skipTest('EFMI_CORPUS_ROOT does not name an existing directory')
        return Path(value)

    def _decide(self, package: str):
        from studio.cli.analyze import corpus_mod_root

        found = corpus_mod_root(self._root() / package)
        self.assertIsNotNone(found, f'{package} has no mod')
        root = found['root']
        return decide_materials(
            AdapterContext(mod_root=root, package=None, official_package=None, parsed=found['parsed']),
        ), found['parsed']

    def test_zhuang_fangyis_bun_draw_gets_its_body_textures(self):
        """A draw whose only textures were handed to RabbitFX through owned slots.

        ``CommandListZfBunTexturesBegin`` mirrors the body textures onto
        ``ps-t70/71/72`` unconditionally, after a ``$slot_pass`` branch that
        binds the game slots.  The parser evaluates that branch at its default
        and binds nothing; the mirror is the library's declared hand-off.
        """
        decisions, parsed = self._decide('Zhuang Fangyi Ink Cheongsam full ver 5.3_llx4')
        self.assertEqual(sorted(decisions), [(1, 3)])
        draw = parsed.components[1].draws[3]
        self.assertEqual(draw.texture_refs, {})
        self.assertEqual(
            apply_material_decision(decisions[(1, 3)], draw.texture_refs),
            {
                'Diffuse': 'Resource_body_DiffuseMap',
                'LightMap': 'Resource_body_LightMap',
                'NormalMap': 'Resource_body_NormalMap',
            },
        )

    def test_a_mask_the_parser_lent_the_ttl_path_to_is_not_decided(self):
        """A high-slot mask (``ps-t112``/``ps-t118``) is not the library.

        Ardelia and Kay-Sugar Rush have TTL draws the parser planned for a
        mixed-transparency mask and never call ``CommandList\\EFMITTL\\Draw``:
        the adapter decides nothing for them, so their bake stays on the
        fallback path.
        """
        for package in ('Ardelia-Summer Flower FA018-v1.1-NSFW', 'Kay-Sugar Rush-NSFW'):
            with self.subTest(package=package):
                decisions, parsed = self._decide(package)
                ttl_draws = [draw for component in parsed.components.values()
                             for draw in component.draws if draw.ttl]
                self.assertTrue(ttl_draws)
                self.assertEqual({draw.ttl_source for draw in ttl_draws}, {'borrowed'})
                self.assertEqual(decisions, {})

    def test_the_packages_that_call_the_library_get_an_opacity_per_ttl_draw(self):
        expected = {
            'DISABLED_Arcane：Libertas & Gui_Animation_llx4': ('$gauze_op', 11),
            'Typhoeus：Nya Tech & GUI_Animation_llx4': ('$stocking_opacity', 5),
        }
        for package, (variable, steps) in expected.items():
            with self.subTest(package=package):
                decisions, parsed = self._decide(package)
                ttl_draws = {(cid, index): draw for cid, component in parsed.components.items()
                             for index, draw in enumerate(component.draws) if draw.ttl}
                self.assertTrue(ttl_draws)
                self.assertEqual({draw.ttl_source for draw in ttl_draws.values()}, {'library'})
                self.assertEqual(
                    {key for key, decision in decisions.items() if decision.opacity is not None},
                    set(ttl_draws),
                )
                for key, draw in ttl_draws.items():
                    opacity = decisions[key].opacity
                    self.assertEqual((opacity.kind, opacity.variable), ('cycle', variable))
                    self.assertEqual(len(opacity.levels), steps)
                    self.assertEqual(opacity.mask, draw.texture_refs.get('Mask'))
                    # Every step's alpha is what the staged expression gives.
                    expr = draw.ttl_alpha_expr
                    for level in opacity.levels:
                        self.assertEqual(
                            level.alpha,
                            max(0.0, float(eval_scalar_expression(expr, {variable: level.value}))),
                        )

    def test_only_packages_that_hand_textures_to_rabbitfx_get_decisions(self):
        quiet = [
            'Ardelia-Summer Flower FA018-v1.1-NSFW', 'Estella_Default_Cos_MOD_v1.0.4',
            'Kay-A Reverie in Rose', 'Kay-Sugar Rush-NSFW', 'Mod_xaihi-eff_2',
        ]
        for package in quiet:
            with self.subTest(package=package):
                if not (self._root() / package).is_dir():
                    self.skipTest(f'{package} is not in the sample library')
                self.assertEqual(self._decide(package)[0], {})

    def test_decisions_confirm_what_the_parser_already_bound(self):
        """Where the parser was right, the decision changes nothing."""
        decisions, parsed = self._decide('SERENAGILBERTA')
        self.assertEqual(len(decisions), 6)
        for (cid, index), decision in decisions.items():
            parser_refs = parsed.components[cid].draws[index].texture_refs
            self.assertEqual(
                {k: v for k, v in decision.textures.items() if parser_refs.get(k) != v},
                {},
                f'C{cid} draw {index}',
            )


if __name__ == '__main__':
    unittest.main()
