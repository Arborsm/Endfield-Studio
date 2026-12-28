"""Raw XXMI/CrossIB texture capture tests.

Newer EFMI/XXMI packages bind outfit textures through RabbitFX/EFMITTL named
slots instead of ``ps-t*``. Draw-scoped bindings populate ``draw.texture_refs``
without polluting component-wide ``component.texture_refs`` fallbacks.
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tests import _bootstrap  # noqa: F401
from studio.pipeline.efmi.model import ComponentDef
from studio.pipeline.efmi.model import DrawRange
from studio.pipeline.efmi.model import IniSection
from studio.pipeline.efmi.model import ResourceDef
from studio.pipeline.efmi.parser import parse_mod
from studio.pipeline.efmi.raw_crossib import parse_raw_crossib_components


def _section(name: str, lines: list[str], **kv: str) -> IniSection:
    return IniSection(name=name, kv=dict(kv), lines=list(lines))


def _resources(*names: str) -> dict[str, ResourceDef]:
    return {
        name: ResourceDef(name=name, filename=f'Textures/{name}.dds')
        for name in names
    }


def _parse(section: IniSection, resource_names: list[str]) -> dict:
    components: dict = {}
    parse_raw_crossib_components(
        [section],
        _resources(*resource_names),
        components,
        {section.name: section},
        {},
        {},
        None,
    )
    return components


class RawCrossibTextureCaptureTests(unittest.TestCase):
    def test_pixel_constant_bindings_are_scoped_separately_from_geometry(self):
        section = _section('TextureOverride_40e4dccb_1234', [
            'ib = ref Resource_IB',
            'ps-cb2 = ref Resource_Default',
            'if $show == 1',
            'ps-cb2 = Resource_Alt',
            'PS-CB9 = Resource_Extra',
            'drawindexed = 36, 0, 0',
            'endif',
            'drawindexed = 36, 36, 0',
            'ps-cb2 = null',
            'drawindexed = 36, 72, 0',
        ])
        comp = _parse(section, ['Resource_Default', 'Resource_Alt', 'Resource_Extra'])[0]
        self.assertEqual([d.pixel_constants for d in comp.draws], [
            {'ps-cb2': 'Resource_Alt', 'ps-cb9': 'Resource_Extra'},
            {'ps-cb2': 'Resource_Default'}, {},
        ])
        self.assertTrue(all(d.resources == {'ib': 'Resource_IB'} for d in comp.draws))

    def test_rabbitfx_named_bindings_are_captured(self) -> None:
        section = _section(
            'TextureOverride_40e4dccb_1234',
            [
                'ib = ref Resource_Component0_IB',
                'vb0 = ref Resource_Component0_VB0',
                r'Resource\RabbitFx\Diffuse = ref Resource-A1-0-DiffuseMap',
                r'Resource\RabbitFx\LightMap = ref Resource-AT4-0-LightMap',
                'ps-t0 = ref Resource-N1-0-NormalMap',
                '; [mesh:Ear] [vertex_count:120]',
                'drawindexed = 36, 0, 0',
            ],
        )
        components = _parse(
            section,
            [
                'Resource-A1-0-DiffuseMap',
                'Resource-AT4-0-LightMap',
                'Resource-N1-0-NormalMap',
            ],
        )
        self.assertEqual(len(components), 1)
        component = components[0]
        self.assertEqual(component.texture_refs, {})
        self.assertEqual(len(component.draws), 1)
        draw = component.draws[0]
        self.assertEqual(
            draw.texture_refs.get('Diffuse'), 'Resource-A1-0-DiffuseMap'
        )
        self.assertEqual(
            draw.texture_refs.get('LightMap'), 'Resource-AT4-0-LightMap'
        )
        self.assertEqual(
            draw.texture_refs.get('NormalMap'), 'Resource-N1-0-NormalMap'
        )

    def test_efmittl_namespace_is_equivalent(self) -> None:
        section = _section(
            'TextureOverride_4f006df1_200',
            [
                'ib = ref Resource_Component1_IB',
                'vb0 = ref Resource_Component1_VB0',
                r'Resource\EFMITTL\Diffuse = ref Resource-B2-0-DiffuseMap',
                'drawindexed = 18, 0, 0',
            ],
        )
        components = _parse(section, ['Resource-B2-0-DiffuseMap'])
        self.assertEqual(components[0].texture_refs, {})
        self.assertEqual(
            components[0].draws[0].texture_refs.get('Diffuse'),
            'Resource-B2-0-DiffuseMap',
        )

    def test_ps_t_bindings_still_work(self) -> None:
        section = _section(
            'TextureOverride_eddaabb8_300',
            [
                'ib = ref Resource_Component3_IB',
                'vb0 = ref Resource_Component3_VB0',
                'ps-t0 = ref Resource-C1-0-DiffuseMap',
                'ps-t1 = ref Resource-C1-1-LightMap',
                'drawindexed = 33, 0, 0',
            ],
        )
        components = _parse(
            section, ['Resource-C1-0-DiffuseMap', 'Resource-C1-1-LightMap']
        )
        component = components[0]
        self.assertEqual(component.texture_refs, {})
        draw = component.draws[0]
        self.assertEqual(
            draw.texture_refs.get('Diffuse'), 'Resource-C1-0-DiffuseMap'
        )
        self.assertEqual(
            draw.texture_refs.get('LightMap'), 'Resource-C1-1-LightMap'
        )

    def test_named_binding_without_resource_is_ignored(self) -> None:
        section = _section(
            'TextureOverride_eddaabb8_300',
            [
                'ib = ref Resource_Component3_IB',
                r'Resource\RabbitFx\Diffuse = ref Resource-Missing-0-DiffuseMap',
                'drawindexed = 33, 0, 0',
            ],
        )
        components = _parse(section, [])
        self.assertEqual(components[0].texture_refs, {})
        self.assertEqual(components[0].draws[0].texture_refs, {})


class RawCrossibHandoffTests(unittest.TestCase):
    """A hand-off on the raw path is recorded like one on the main path, so
    the RabbitFX adapter reaches a verdict on it (``MaterialDecision``)."""

    def _section(self, *bindings: str, draws: int = 1) -> IniSection:
        lines = ['ib = ref Resource_Component0_IB', 'vb0 = ref Resource_Component0_VB0']
        for index in range(draws):
            lines += list(bindings)
            lines.append(f'drawindexed = 36, {index * 36}, 0')
        return _section('TextureOverride_40e4dccb_1234', lines)

    def test_library_slot_binding_is_a_handoff_not_a_guess(self) -> None:
        # ``ps-t70`` is RabbitFX's Diffuse slot.  A texture named like a light
        # map bound there must not be guessed into ``LightMap``: the library
        # reads it as its base colour.
        section = self._section('ps-t70 = ref Resource-Skin_L')
        components = _parse(section, ['Resource-Skin_L'])
        draw = components[0].draws[0]
        self.assertEqual(draw.texture_refs, {})
        self.assertEqual(
            [(kind, resource) for *_, kind, resource in draw.handoffs],
            [('Diffuse', 'Resource-Skin_L')],
        )

    def test_cleared_library_slot_is_a_handoff_of_null(self) -> None:
        section = self._section('ps-t70 = null')
        components = _parse(section, [])
        self.assertEqual(
            components[0].draws[0].handoffs,
            (('', section.name, 3, 'Diffuse', 'null'),),
        )

    def test_shader_private_slots_are_handoffs_not_guessed_material_refs(self) -> None:
        # DiscardMap / FXMap / RainMap now travel as hand-offs (the adapter
        # settles DiscardMap -> _HairBrowMask and reports the other two), while
        # none of them becomes a guessed material texture_ref.
        section = self._section(
            'ps-t73 = ref Resource_Cutout', 'ps-t61 = ref Resource_Cutout', 'ps-t74 = null',
        )
        components = _parse(section, ['Resource_Cutout'])
        draw = components[0].draws[0]
        self.assertEqual(
            [(kind, resource) for *_, kind, resource in draw.handoffs],
            [('DiscardMap', 'Resource_Cutout'), ('FXMap', 'Resource_Cutout'),
             ('RainMap', 'null')],
        )
        self.assertEqual(draw.texture_refs, {})
        # The cut-out slots bound directly are cut-outs, as on the main path.
        self.assertEqual(draw.cutout_refs, [((), 'Resource_Cutout')])

    def test_restoring_a_saved_cutout_slot_is_not_a_cutout(self) -> None:
        # ``ps-t61 = ref <saved copy>`` puts a saved bind back: not a cut-out,
        # whoever the copy is named after.
        section = self._section(
            'ps-t61 = ref Resource_Cutout', 'ResourceSaved61 = ref ps-t61',
            'ps-t61 = null', 'ps-t61 = ref ResourceSaved61',
        )
        components = _parse(section, ['Resource_Cutout'])
        draw = components[0].draws[0]
        self.assertEqual(draw.cutout_refs, [((), 'Resource_Cutout')])
        self.assertEqual(
            [(kind, resource) for *_, kind, resource in draw.handoffs],
            [('FXMap', 'ResourceSaved61')],
        )

    def test_direct_cutout_slot_binding_agrees_with_the_main_path(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for name in ('cutout.dds', 'fxmap.dds'):
                (root / name).write_bytes(b'DDS ')
            template = (
                '[Resource_X]\nfilename = cutout.dds\n\n'
                '[Resource_Y]\nfilename = fxmap.dds\n\n'
                '{section}\n{bind}\n'
                'drawindexed = 36, 0, 0\n'
            )
            raw_section = '[TextureOverride_40e4dccb_1234]\nhash = 40e4dccb'
            main_section = '[CommandList_Draw_Component0]'
            for bind in ('ps-t61 = ref Resource_X', 'ps-t116 = ref Resource_Y'):
                cutouts = []
                for section_name in (raw_section, main_section):
                    (root / 'mod.ini').write_text(
                        template.format(section=section_name, bind=bind),
                        encoding='utf-8',
                    )
                    cutouts.append(
                        next(iter(parse_mod(root).components.values())).draws[0].cutout_refs,
                    )
                self.assertEqual(cutouts[0], [((), bind.rsplit(' ', 1)[1])])
                self.assertEqual(cutouts[1], cutouts[0])

    def test_namespace_binding_is_a_handoff_too(self) -> None:
        section = self._section(r'Resource\RabbitFX\LightMap = ref Resource-Skin_L')
        components = _parse(section, ['Resource-Skin_L'])
        draw = components[0].draws[0]
        self.assertEqual(
            [(kind, resource) for *_, kind, resource in draw.handoffs],
            [('LightMap', 'Resource-Skin_L')],
        )

    def test_a_hand_off_belongs_to_the_draw_that_follows_it(self) -> None:
        # The first draw is drawn, then the mod hands a second texture over
        # and draws again: the first draw must not inherit the second hand-off.
        section = self._section(
            'ps-t70 = ref Resource-Skin_A', draws=1,
        )
        section.lines += ['ps-t70 = ref Resource-Skin_B', 'drawindexed = 36, 36, 0']
        components = _parse(section, ['Resource-Skin_A', 'Resource-Skin_B'])
        first, second = components[0].draws
        self.assertEqual(
            [h[3:] for h in first.handoffs], [('Diffuse', 'Resource-Skin_A')])
        self.assertEqual(
            [h[3:] for h in second.handoffs], [('Diffuse', 'Resource-Skin_B')])

    def test_other_high_slots_keep_their_name_driven_behaviour(self) -> None:
        section = self._section('ps-t14 = ref Resource-Skin_D')
        components = _parse(section, ['Resource-Skin_D'])
        draw = components[0].draws[0]
        self.assertEqual(draw.handoffs, ())
        self.assertEqual(draw.texture_refs, {'Diffuse': 'Resource-Skin_D'})

    def test_non_standard_ps_slots_do_not_clobber_rabbitfx_with_polluted_or_opaque_dds(self) -> None:
        # Arcane-style body & ink-sleeve passes: RabbitFX sets Diffuse/NormalMap,
        # then ps-t14/15 bind vanilla_t14/15 dumps or opaque ink-effect textures.
        # Neither must overwrite the explicit RabbitFX bindings even when
        # infer_texture_kind would guess Diffuse/LightMap from the DDS header.
        section = _section(
            'TextureOverride_8acb2466_4002_0',
            [
                'ib = Resource_Component1_IB',
                'vb0 = Resource_Component1_VB0',
                r'Resource\RabbitFx\Diffuse = ref Resource_DiffuseMap_Body',
                r'Resource\RabbitFx\NormalMap = ref Resource_NormalMap_Body',
                r'run = CommandList\RabbitFX\SetTextures',
                'ps-t14 = Resource_ModC_Vanilla_T14',
                'ps-t15 = Resource_ModC_Vanilla_T15',
                'drawindexed = 36, 0, 0',
                r'Resource\RabbitFx\Diffuse = ref Resource_RightSleeve_Diffuse',
                r'Resource\RabbitFx\NormalMap = ref Resource_RightSleeve_NormalMap',
                'ps-t14 = Resource_RightSleeve_Effect_T14',
                'ps-t15 = Resource_RightSleeve_Effect_T15',
                'drawindexed = 36, 36, 0',
            ],
        )
        resources = {
            'Resource_Component1_IB': ResourceDef(name='Resource_Component1_IB', filename='ib.buf'),
            'Resource_Component1_VB0': ResourceDef(name='Resource_Component1_VB0', filename='vb0.buf'),
            'Resource_DiffuseMap_Body': ResourceDef(name='Resource_DiffuseMap_Body', filename='Textures/DiffuseMap_Body.dds'),
            'Resource_NormalMap_Body': ResourceDef(name='Resource_NormalMap_Body', filename='Textures/NormalMap_Body.dds'),
            'Resource_ModC_Vanilla_T14': ResourceDef(name='Resource_ModC_Vanilla_T14', filename='Textures/vanilla_t14_9f20bd71.dds'),
            'Resource_ModC_Vanilla_T15': ResourceDef(name='Resource_ModC_Vanilla_T15', filename='Textures/vanilla_t15_bd0ceafb.dds'),
            'Resource_RightSleeve_Diffuse': ResourceDef(name='Resource_RightSleeve_Diffuse', filename='Textures/5ad69c82-DiffuseMap.dds'),
            'Resource_RightSleeve_NormalMap': ResourceDef(name='Resource_RightSleeve_NormalMap', filename='Textures/5ad69c82-NormalMap.dds'),
            'Resource_RightSleeve_Effect_T14': ResourceDef(name='Resource_RightSleeve_Effect_T14', filename='Textures/ps-t14.body.dds'),
            'Resource_RightSleeve_Effect_T15': ResourceDef(name='Resource_RightSleeve_Effect_T15', filename='Textures/ps-t15.yinwen.dds'),
        }
        components: dict[int, ComponentDef] = {}
        # Simulate DDS-format heuristic guessing Diffuse/LightMap for opaque names.
        def fake_infer(name: str) -> str | None:
            if 'T14' in name:
                return 'Diffuse'
            if 'T15' in name:
                return 'LightMap'
            return None

        parse_raw_crossib_components(
            [section],
            resources,
            components,
            {section.name: section},
            {},
            {},
            fake_infer,
        )
        body_draw, sleeve_draw = components[0].draws
        self.assertEqual(body_draw.texture_refs['Diffuse'], 'Resource_DiffuseMap_Body')
        self.assertEqual(body_draw.texture_refs['NormalMap'], 'Resource_NormalMap_Body')
        self.assertNotIn('LightMap', body_draw.texture_refs)
        self.assertEqual(sleeve_draw.texture_refs['Diffuse'], 'Resource_RightSleeve_Diffuse')
        self.assertEqual(sleeve_draw.texture_refs['NormalMap'], 'Resource_RightSleeve_NormalMap')
        self.assertNotIn('LightMap', sleeve_draw.texture_refs)

    def test_nested_glow_toggle_survives_off_outer_branch_and_does_not_bleed_after_null_cleanup(self) -> None:
        from studio.pipeline.adapters import AdapterContext
        from studio.pipeline.adapters.rabbitfx_textures import (
            decide_rabbitfx_draws,
            decide_rabbitfx_handoffs,
            scan_rabbitfx_bindings,
        )
        from studio.pipeline.efmi.model import ParsedMod

        section = _section(
            'TextureOverride_LOD0.1f3a085f_59172_0',
            [
                'ib = Resource_Component1_IB',
                'vb0 = Resource_Component1_VB0',
                r'Resource\RabbitFx\Diffuse = ref Resource_Base_D',
                'if $swapkey2 == 0',
                r'  Resource\RabbitFx\Diffuse = ref Resource_Helmet_D',
                '  if $glowkey == 0',
                r'    $\RabbitFX\brightness = 10',
                r'    Resource\RabbitFX\Glowmap = ref Resource_Glow_Clothing1',
                '  else',
                r'    $\RabbitFX\brightness = 0',
                r'    Resource\RabbitFX\Glowmap = ref null',
                '  endif',
                r'  run = CommandList\RabbitFX\Run',
                '  drawindexed = 36, 0, 0',
                'endif',
                r'Resource\RabbitFX\Glowmap = ref null',
                r'$\RabbitFX\brightness = 0',
                r'run = CommandList\RabbitFX\Run',
                'if $swapkey0 == 0',
                r'  Resource\RabbitFx\Diffuse = ref Resource_Coat_D',
                '  drawindexed = 36, 36, 0',
                'endif',
            ],
        )
        resources = {
            name: ResourceDef(name=name, filename=f'Textures/{name}.dds')
            for name in (
                'Resource_Component1_IB',
                'Resource_Component1_VB0',
                'Resource_Base_D',
                'Resource_Helmet_D',
                'Resource_Coat_D',
                'Resource_Glow_Clothing1',
            )
        }
        components: dict[int, ComponentDef] = {}
        parse_raw_crossib_components(
            [section],
            resources,
            components,
            {section.name: section},
            {},
            {'$swapkey2': 1, '$swapkey0': 0, '$glowkey': 0},
            None,
        )
        helmet_draw, coat_draw = components[0].draws
        self.assertEqual(helmet_draw.texture_refs.get('Emissive'), 'Resource_Glow_Clothing1')
        self.assertNotIn('Emissive', coat_draw.texture_refs)
        self.assertFalse(any('Emissive' in arm for arm in coat_draw.color_bindings.values()))

        from types import SimpleNamespace

        parsed = SimpleNamespace(
            all_sections=[section],
            resources=resources,
            components=components,
        )
        ctx = AdapterContext(mod_root=Path('.'), package=None, official_package=None, parsed=parsed)
        evidence = scan_rabbitfx_bindings(ctx)
        verdicts = decide_rabbitfx_handoffs(evidence, lambda r: resources[r].filename if r in resources else None)
        decisions = {d.source_index: d for d in decide_rabbitfx_draws(parsed, verdicts, evidence)}
        self.assertEqual(decisions[0].textures.get('Emissive'), 'Resource_Glow_Clothing1')
        self.assertIsNotNone(decisions[0].emission)
        self.assertNotIn('Emissive', decisions[1].textures)
        self.assertIsNone(decisions[1].emission)
        self.assertFalse(any('RabbitFX\\Run' in d.effect_summary for d in decisions[1].diagnostics))

    def test_a_raw_ttl_draw_is_the_library_s(self) -> None:
        # The raw path plans a TTL draw for the library call it saw, so it
        # says so: an unsourced TTL draw would be of unknown origin.
        section = _section(
            'TextureOverride_4f006df1_200',
            [
                'ib = ref Resource_Component1_IB',
                'vb0 = ref Resource_Component1_VB0',
                r'$\EFMITTL\count = 36',
                r'$\EFMITTL\first = 0',
                r'run = CommandList\EFMITTL\Draw',
            ],
        )
        components = _parse(section, [])
        self.assertEqual(len(components[0].draws), 1)
        self.assertTrue(components[0].draws[0].ttl)
        self.assertEqual(components[0].draws[0].ttl_source, 'library')

    def test_a_plain_raw_draw_is_not_ttl(self) -> None:
        section = _section(
            'TextureOverride_4f006df1_200',
            ['ib = ref Resource_Component1_IB', 'vb0 = ref Resource_Component1_VB0',
             'drawindexed = 18, 0, 0'],
        )
        draw = _parse(section, [])[0].draws[0]
        self.assertFalse(draw.ttl)


class RawParsePathTests(unittest.TestCase):
    """``ParsedMod.parse_path``: which parser produced the components."""

    def _parse_root(self, ini_text: str) -> object:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'Meshes').mkdir()
            for name in ('ib', 'vb0', 'vb1'):
                (root / 'Meshes' / f'{name}.buf').write_bytes(b'\0' * 64)
            (root / 'mod.ini').write_text(
                '[Resource_IB]\nfilename = Meshes/ib.buf\n'
                '[Resource_VB0]\nfilename = Meshes/vb0.buf\n'
                '[Resource_VB1]\nfilename = Meshes/vb1.buf\n\n' + ini_text,
                encoding='utf-8',
            )
            return parse_mod(root)

    def test_a_mod_without_an_efmi_entrypoint_is_parsed_raw(self) -> None:
        parsed = self._parse_root(
            '[TextureOverride_12345678_12_0]\n'
            'hash = 12345678\nmatch_index_count = 12\nhandling = skip\n'
            'ib = Resource_IB\nvb0 = Resource_VB0\n'
            'drawindexed = 12, 0, 0\n'
        )
        self.assertTrue(parsed.components)
        self.assertEqual(parsed.parse_path, 'raw_crossib')
        self.assertFalse(parsed.has_merged_skeleton)

    def test_a_mod_with_an_efmi_entrypoint_takes_the_main_path(self) -> object:
        parsed = self._parse_root(
            '[Constants]\nglobal $object_guid = 1\n\n'
            '[TextureOverride_EntryPoint_Component0]\n'
            'hash = 00000001\nmatch_index_count = 12\nhandling = skip\n'
            'run = CommandList_Draw_Component0\n\n'
            '[CommandList_Draw_Component0]\n'
            'ib = ref Resource_IB\nvb0 = ref Resource_VB0\n'
            'drawindexed = 12, 0, 0\n'
        )
        self.assertTrue(parsed.components)
        self.assertEqual(parsed.parse_path, 'main')
        self.assertFalse(parsed.has_merged_skeleton)

    def test_the_path_is_kept_on_the_parse_not_on_a_draw(self) -> None:
        # The field is audit metadata: a serialized draw does not carry it.
        self.assertNotIn('parse_path', DrawRange.__dataclass_fields__)
        self.assertNotIn('parse_path', ComponentDef.__dataclass_fields__)


class HandAuthoredWardrobeDetectTests(unittest.TestCase):
    """A wardrobe classifies the intercepted shader, then binds by mode.

    ``[Constants]`` only holds ``$material_mode = 0``; the real value comes
    from ``run = CommandListDetectBodyMaterial`` (ps->cb_size / srv_dimension
    probes).  Judging ``if $material_mode == N`` against the declared default
    would drop every Base/Normal/Property binding of the outfit.
    """

    DETECT = _section(
        'CommandListDetectBodyMaterial',
        [
            '$material_mode = 0',
            'if ps->cb_size(0) == 45',
            '    $material_mode = 1',
            'elif ps->cb_size(0) == 27',
            '    $material_mode = 2',
            'endif',
        ],
    )

    RESOURCES = [
        'ResourceBareDiffuse', 'ResourceBareProperty', 'ResourceBareNormal',
        'ResourceBodyHoseBlackDiffuse', 'ResourceBodyHoseBlackProperty',
        'ResourceBodyHoseBlackNormal', 'ResourceBodyHoseWhiteDiffuse',
        'ResourceLeatherBlackDiffuse', 'ResourceLeatherBlackProperty',
        'ResourceLeatherBlackNormal', 'ResourceLeatherWhiteDiffuse',
        'ResourceBody_Position', 'ResourceBody_Index',
        'ResourceLeather_Position', 'ResourceLeather_Index',
    ]

    @staticmethod
    def _mode_block(diffuse: str, prop: str, normal: str) -> list[str]:
        return [
            'if $material_mode == 1',
            f'    ps-t16 = ref {diffuse}',
            f'    ps-t17 = ref {prop}',
            f'    ps-t18 = ref {normal}',
            'elif $material_mode == 2',
            f'    ps-t0 = ref {diffuse}',
            f'    ps-t1 = ref {normal}',
            'elif $material_mode == 3',
            f'    ps-t13 = ref {diffuse}',
            'endif',
        ]

    def _parse(self, lines: list[str], extra=()):
        section = _section(
            'TextureOverrideWardrobeNear', lines,
            hash='9cd919fa', match_index_count='60',
        )
        sections = [section, self.DETECT, *extra]
        components: dict = {}
        parse_raw_crossib_components(
            sections,
            _resources(*self.RESOURCES),
            components,
            {item.name: item for item in sections},
            {
                '$hosiery': {'values': [0, 1]},
                '$tone': {'values': [0, 1]},
                '$color': {'values': [0, 1]},
            },
            {'$hosiery': 1, '$tone': 0, '$color': 0, '$material_mode': 0},
            None,
        )
        self.assertEqual(len(components), 1)
        return components[0]

    @staticmethod
    def _arm(draw, condition: str) -> dict:
        return next(
            (dict(arm) for cond, arm in draw.color_bindings.items()
             if str(cond) == condition),
            {},
        )

    def test_mode_arms_keep_base_normal_and_property_maps(self) -> None:
        component = self._parse([
            r'if $\EFMIv1\enable_mods',
            '    run = CommandListDetectBodyMaterial',
            '    if $hosiery == 0',
            *[f'        {line}' for line in self._mode_block(
                'ResourceBareDiffuse', 'ResourceBareProperty', 'ResourceBareNormal')],
            '    else',
            *[f'        {line}' for line in self._mode_block(
                'ResourceBodyHoseBlackDiffuse', 'ResourceBodyHoseBlackProperty',
                'ResourceBodyHoseBlackNormal')],
            '    endif',
            '    vb0 = ref ResourceBody_Position',
            '    ib = ref ResourceBody_Index',
            '    drawindexed = 30, 0, 0',
            'endif',
        ])
        draw = component.draws[-1]
        self.assertEqual(
            draw.texture_refs,
            {
                'Diffuse': 'ResourceBodyHoseBlackDiffuse',
                'NormalMap': 'ResourceBodyHoseBlackNormal',
                'LightMap': 'ResourceBodyHoseBlackProperty',
            },
        )

    def test_user_switch_arms_do_not_outlive_the_draw_that_bound_them(self) -> None:
        component = self._parse([
            r'if $\EFMIv1\enable_mods',
            '    run = CommandListDetectBodyMaterial',
            '    if $hosiery == 0',
            *[f'        {line}' for line in self._mode_block(
                'ResourceBareDiffuse', 'ResourceBareProperty', 'ResourceBareNormal')],
            '    else',
            *[f'        {line}' for line in self._mode_block(
                'ResourceBodyHoseBlackDiffuse', 'ResourceBodyHoseBlackProperty',
                'ResourceBodyHoseBlackNormal')],
            '    endif',
            '    vb0 = ref ResourceBody_Position',
            '    ib = ref ResourceBody_Index',
            '    drawindexed = 30, 0, 0',
            '    if $color == 0',
            *[f'        {line}' for line in self._mode_block(
                'ResourceLeatherBlackDiffuse', 'ResourceLeatherBlackProperty',
                'ResourceLeatherBlackNormal')],
            '    else',
            *[f'        {line}' for line in self._mode_block(
                'ResourceLeatherWhiteDiffuse', 'ResourceLeatherBlackProperty',
                'ResourceLeatherBlackNormal')],
            '    endif',
            '    vb0 = ref ResourceLeather_Position',
            '    ib = ref ResourceLeather_Index',
            '    drawindexed = 30, 30, 0',
            'endif',
        ])
        body, leather = component.draws
        self.assertEqual(
            self._arm(body, '$hosiery == 0')['Diffuse'], 'ResourceBareDiffuse'
        )
        self.assertEqual(
            body.texture_refs['LightMap'], 'ResourceBodyHoseBlackProperty'
        )
        self.assertEqual(
            leather.texture_refs,
            {
                'Diffuse': 'ResourceLeatherBlackDiffuse',
                'NormalMap': 'ResourceLeatherBlackNormal',
                'LightMap': 'ResourceLeatherBlackProperty',
            },
        )
        self.assertEqual(
            self._arm(leather, '$color == 1')['Diffuse'],
            'ResourceLeatherWhiteDiffuse',
        )
        # The hosiery switch belonged to the body draw; the leather block
        # rebound all three roles, so none of its arms survive here.
        self.assertFalse(
            any('$hosiery' in str(cond) for cond in leather.color_bindings)
        )
        self.assertEqual(
            set(self._arm(leather, '$color == 0')),
            {'Diffuse'},
        )

    def test_fixed_material_after_switched_draw_drops_prior_colour_arms(self) -> None:
        helper = _section('CommandListDrawOutfit', [
            'if $color == 0',
            *self._mode_block('ResourceLeatherBlackDiffuse', 'ResourceLeatherBlackProperty', 'ResourceLeatherBlackNormal'),
            'else',
            *self._mode_block('ResourceLeatherWhiteDiffuse', 'ResourceLeatherBlackProperty', 'ResourceLeatherBlackNormal'),
            'endif',
            'vb0 = ref ResourceLeather_Position', 'ib = ref ResourceLeather_Index',
            'drawindexed = 30, 0, 0',
            *self._mode_block('ResourceBareDiffuse', 'ResourceLeatherBlackProperty', 'ResourceLeatherBlackNormal'),
            'vb0 = ref ResourceBody_Position', 'ib = ref ResourceBody_Index',
            'drawindexed = 30, 30, 0',
        ])
        component = self._parse([
            'run = CommandListDetectBodyMaterial', 'run = CommandListDrawOutfit',
        ], extra=(helper,))
        tinted, fixed = component.draws
        self.assertEqual(self._arm(tinted, '$color == 1')['Diffuse'], 'ResourceLeatherWhiteDiffuse')
        self.assertEqual(fixed.texture_refs['Diffuse'], 'ResourceBareDiffuse')
        self.assertEqual(fixed.color_bindings, {})

    def test_detect_helper_inherits_the_callers_classifier(self) -> None:
        helper = _section(
            'CommandListWardrobeShoe',
            [
                'if $color == 0',
                *[f'    {line}' for line in self._mode_block(
                    'ResourceLeatherBlackDiffuse', 'ResourceLeatherBlackProperty',
                    'ResourceLeatherBlackNormal')],
                'else',
                *[f'    {line}' for line in self._mode_block(
                    'ResourceLeatherWhiteDiffuse', 'ResourceLeatherBlackProperty',
                    'ResourceLeatherBlackNormal')],
                'endif',
                'vb0 = ref ResourceLeather_Position',
                'ib = ref ResourceLeather_Index',
                'drawindexed = 30, 0, 0',
            ],
        )
        component = self._parse([
            r'if $\EFMIv1\enable_mods',
            '    run = CommandListDetectBodyMaterial',
            '    run = CommandListWardrobeShoe',
            'endif',
        ], extra=(helper,))
        draw = component.draws[-1]
        self.assertEqual(
            draw.texture_refs,
            {
                'Diffuse': 'ResourceLeatherBlackDiffuse',
                'NormalMap': 'ResourceLeatherBlackNormal',
                'LightMap': 'ResourceLeatherBlackProperty',
            },
        )
        self.assertEqual(
            self._arm(draw, '$color == 1')['Diffuse'],
            'ResourceLeatherWhiteDiffuse',
        )



if __name__ == '__main__':
    unittest.main()
