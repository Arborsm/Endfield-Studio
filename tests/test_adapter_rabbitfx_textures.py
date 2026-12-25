"""``rabbitfx_textures`` adapter: RabbitFX hand-offs are named, not rewritten.

The adapter is read-only, so every test asserts the report and that the files
it read are byte-for-byte unchanged afterwards.
"""
from dataclasses import replace
import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any

from studio.pipeline.adapters import (
    AdapterContext,
    apply_adapters,
    decide_materials,
    get_adapter,
)
from studio.pipeline.adapters.rabbitfx_textures import (
    MATERIAL_TARGET_SLOTS,
    MATERIAL_TARGETS,
    _UNMAPPED_REASONS,
)
from studio.pipeline.blender.export.branch_coverage import (
    bound_texture, part_origins, parts_cover, reconcile_texture_parts, selectors_known,
)
from studio.pipeline.blender.export.entry import apply_material_slot_overrides, snapshot_material_donor_state
from studio.pipeline.efmi.rabbitfx_slots import slot_restore_lines
from studio.pipeline.blender.export.textures import resolve_material_slot_for_kind
from studio.pipeline.efmi.material_decisions import decode_material_decision, serialize_material_decision


def _write_mod(root: Path, ini_text: str) -> Path:
    root.mkdir(parents=True)
    (root / 'mod.ini').write_text(ini_text, encoding='utf-8')
    (root / 'Textures').mkdir()
    (root / 'Textures' / 'base.dds').write_bytes(b'diffuse')
    (root / 'Textures' / 'normal.dds').write_bytes(b'normal')
    (root / 'Textures' / 'glow.dds').write_bytes(b'glow')
    return root


def _snapshot(root: Path) -> dict[str, bytes]:
    return {str(path.relative_to(root)): path.read_bytes()
            for path in sorted(root.rglob('*')) if path.is_file()}


#: A component whose draw command list feeds RabbitFX with the body textures
#: and then draws, spelled like SERENAGILBERTA / Typhoeus in the sample library.
_WITH_RABBITFX = (
    '[Constants]\n'
    'global $object_guid = 1\n'
    '\n'
    '[TextureOverride_EntryPoint_Component0]\n'
    'hash = 00000001\n'
    'match_index_count = 12\n'
    'handling = skip\n'
    'run = CommandList_Draw_Component0\n'
    '\n'
    '[CommandList_Draw_Component0]\n'
    'ib = ref Resource_IB\n'
    'vb0 = ref Resource_VB0\n'
    'vb1 = ref Resource_VB1\n'
    'vb2 = ref Resource_VB0\n'
    'Resource\\RabbitFX\\Diffuse = ref Resource_Diffuse\n'
    'Resource\\RabbitFX\\LightMap = ref Resource_Light\n'
    'Resource\\RabbitFX\\NormalMap = ref Resource_Normal\n'
    'Resource\\RabbitFX\\GlowMap = ref Resource_Glow\n'
    '$\\RabbitFX\\brightness = 50\n'
    'run = CommandList\\RabbitFX\\Run\n'
    'drawindexed = 6, 0, 0\n'
    '\n'
    '[CommandList_Draw_Component1]\n'
    'ib = ref Resource_IB\n'
    'vb0 = ref Resource_VB0\n'
    'vb1 = ref Resource_VB1\n'
    'vb2 = ref Resource_VB0\n'
    'ps-t70 = Resource_Diffuse\n'
    'ps-t72 = Resource_Normal\n'
    'ps-t61 = null\n'
    'ps-t71 = Resource_Light\n'
    'drawindexed = 6, 0, 0\n'
    '\n'
    '[CommandList_Draw_Component2]\n'
    'ib = ref Resource_IB\n'
    'vb0 = ref Resource_VB0\n'
    'vb1 = ref Resource_VB1\n'
    'vb2 = ref Resource_VB0\n'
    'ps-t70 = ref Resource_Missing\n'
    'drawindexed = 6, 0, 0\n'
    '\n'
    '[Resource_IB]\n'
    'format = DXGI_FORMAT_R16_UINT\n'
    'stride = 6\n'
    'filename = Meshes/ib.buf\n'
    '\n'
    '[Resource_VB0]\n'
    'stride = 40\n'
    'filename = Meshes/vb0.buf\n'
    '\n'
    '[Resource_VB1]\n'
    'stride = 8\n'
    'filename = Meshes/vb1.buf\n'
    '\n'
    '[Resource_Diffuse]\n'
    'filename = Textures/base.dds\n'
    '\n'
    '[Resource_Light]\n'
    'filename = Textures/light.dds\n'
    '\n'
    '[Resource_Normal]\n'
    'filename = Textures/normal.dds\n'
    '\n'
    '[Resource_Glow]\n'
    'filename = Textures/glow.dds\n'
)

_NO_RABBITFX = (
    '[Constants]\n'
    'global $object_guid = 1\n'
    '\n'
    '; RabbitFX bindings are shipped commented out: the panel owns them.\n'
    ';Resource\\RabbitFx\\Diffuse = ref Resource_Diffuse\n'
    '\n'
    '[CommandList_Draw_Component0]\n'
    'ps-t0 = Resource_Diffuse\n'
    'ps-t14 = Resource_Normal\n'
    'drawindexed = 6, 0, 0\n'
    '\n'
    '[Resource_Diffuse]\n'
    'filename = Textures/base.dds\n'
)


def _apply(mod_root: Path) -> tuple[list[dict], dict[str, bytes]]:
    package = mod_root.parent / 'package'
    official = mod_root.parent / 'official'
    before = _snapshot(mod_root)
    reports = apply_adapters(AdapterContext(
        mod_root=mod_root, package=package, official_package=official,
    ))
    return reports, before


def _rabbitfx(reports: list[dict]) -> dict:
    return next(report for report in reports if report['name'] == 'rabbitfx_textures')


def _decide(mod_root: Path) -> tuple[dict, Any]:
    from studio.pipeline.efmi.parser import parse_mod

    parsed = parse_mod(mod_root)
    decisions = decide_materials(AdapterContext(
        mod_root=mod_root, package=None, official_package=None, parsed=parsed,
    ))
    return decisions, parsed


class RabbitFxTexturesTests(unittest.TestCase):
    def test_the_adapter_is_registered_after_body_base(self):
        self.assertEqual(get_adapter('rabbitfx_textures').name, 'rabbitfx_textures')
        with tempfile.TemporaryDirectory() as td:
            reports, _ = _apply(_write_mod(Path(td) / 'mod', _NO_RABBITFX))
        self.assertEqual(
            [r['name'] for r in reports],
            [
                'body_base', 'cs_material_controls', 'effect_diagnostics',
                'efmittl_translucency', 'rabbitfx_textures', 'zenkashiki_overlay',
            ],
        )

    def test_without_a_binding_the_precondition_fails_and_nothing_is_decided(self):
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', _NO_RABBITFX)
            reports, before = _apply(mod)
            self.assertEqual(_snapshot(mod), before)
        report = _rabbitfx(reports)
        self.assertTrue(report['enabled'])
        self.assertEqual(report['evidence']['binding_count'], 0)
        self.assertEqual(report['evidence']['bindings'], [])
        self.assertEqual(report['preconditions'], {'rabbitfx_texture_binding_present': False})
        self.assertEqual(report['applied'], ['skipped: unmet rabbitfx_texture_binding_present'])
        self.assertEqual(report['downgrade'], [])
        self.assertEqual(report['warnings'], [])

    def test_namespace_and_slot_bindings_are_both_evidence(self):
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', _WITH_RABBITFX)
            reports, before = _apply(mod)
            self.assertEqual(_snapshot(mod), before)
        evidence = _rabbitfx(reports)['evidence']
        self.assertEqual(evidence['binding_count'], 9)
        self.assertEqual(evidence['kinds'], ['Diffuse', 'FXMap', 'GlowMap', 'LightMap', 'NormalMap'])
        namespace = next(b for b in evidence['bindings'] if b['spelling'] == 'namespace')
        self.assertEqual(
            (namespace['file'], namespace['line'], namespace['resource']),
            ('mod.ini', 15, 'Resource_Diffuse'),
        )
        self.assertEqual(namespace['text'], 'Resource\\RabbitFX\\Diffuse = ref Resource_Diffuse')
        self.assertEqual(namespace['slot'], 'ps-t70')
        self.assertEqual(namespace['section_kind'], 'CommandList')
        # A slot spelled with a lower-case ``fx`` in the namespace still counts,
        # as does the bare ``ps-tN =`` spelling the library's own INI uses.
        slots = {(b['section'], b['kind']) for b in evidence['bindings'] if b['spelling'] == 'slot'}
        self.assertEqual(slots, {
            ('CommandList_Draw_Component1', 'Diffuse'),
            ('CommandList_Draw_Component1', 'NormalMap'),
            ('CommandList_Draw_Component1', 'LightMap'),
            ('CommandList_Draw_Component1', 'FXMap'),
            ('CommandList_Draw_Component2', 'Diffuse'),
        })
        self.assertEqual(evidence['run_count'], 1)
        self.assertEqual(evidence['brightness_values'], [50.0])
        self.assertEqual(evidence['runs'][0]['draws_after_run'], 1)

    def test_every_reported_target_is_a_slot_the_exporter_maps(self):
        """A texture reported as applied must land where the exporter puts it."""
        self.assertEqual(set(MATERIAL_TARGETS), set(MATERIAL_TARGET_SLOTS))
        self.assertFalse(set(_UNMAPPED_REASONS) & set(MATERIAL_TARGETS))
        for kind, slot in MATERIAL_TARGET_SLOTS.items():
            with self.subTest(kind=kind):
                # A source material that declares only this slot.
                source_mat = {f'eiem_texture.{slot}': f'{slot[1:]}.dds'}
                prop, warn = resolve_material_slot_for_kind(
                    kind, source_mat, Path(f'{kind}.dds')
                )
                self.assertEqual((prop, warn), (slot, None))
                self.assertIn(slot, MATERIAL_TARGETS[kind])

    def test_a_source_material_without_the_light_map_slot_is_skipped(self):
        prop, warn = resolve_material_slot_for_kind(
            'LightMap', {'eiem_texture._BaseMap': 'base.dds'}, Path('light.dds')
        )
        self.assertIsNone(prop)
        self.assertIsNotNone(warn)

    def test_mappable_textures_are_applied_and_the_rest_say_why_not(self):
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', _WITH_RABBITFX)
            reports, before = _apply(mod)
            self.assertEqual(_snapshot(mod), before)
        report = _rabbitfx(reports)
        self.assertEqual(report['preconditions'], {'rabbitfx_texture_binding_present': True})
        self.assertEqual(report['added_parts'], [])
        self.assertEqual(report['removed_parts'], [])
        applied = report['applied']
        self.assertIn(
            'mod.ini:CommandList_Draw_Component0:15: Diffuse: Resource_Diffuse -> '
            'texture._BaseMap (Textures/base.dds)',
            applied,
        )
        self.assertIn(
            'mod.ini:CommandList_Draw_Component0:17: NormalMap: Resource_Normal -> '
            'texture._BumpMap (Textures/normal.dds)',
            applied,
        )
        self.assertIn(
            'mod.ini:CommandList_Draw_Component1:29: NormalMap: Resource_Normal -> '
            'texture._BumpMap (Textures/normal.dds)',
            applied,
        )
        self.assertEqual(len(applied), 7)
        # The light map goes to the slot the exporter reads it from, when the
        # source material has one.
        self.assertIn(
            'mod.ini:CommandList_Draw_Component0:16: LightMap: Resource_Light -> '
            'eiem_texture._MetallicGlossMap (only if the source material declares '
            'that slot; otherwise skipped) (Textures/light.dds)',
            applied,
        )
        # The one binding whose resource has no file is warned about, see the
        # dedicated test below.
        self.assertEqual(len(report['warnings']), 1)

        downgrade = report['downgrade']
        self.assertFalse([line for line in downgrade if ' LightMap: ' in line])
        # A slot the mod only clears carries nothing to map.
        self.assertIn(
            'mod.ini:CommandList_Draw_Component1:30: FXMap: cleared (bound to null); nothing to map',
            downgrade,
        )
        # The glow pass is the library's own shader; only its texture survives.
        self.assertIn(
            'CommandList\\RabbitFx\\Run: invoked by 1 sections, 1 of them followed by a draw; '
            'this is the RabbitFX glow pass at brightness 50; EFF has no shader for it, '
            'so only the GlowMap texture survives',
            downgrade,
        )
        # Every downgrade line is the glow pass or a binding with its reason.
        for line in downgrade[:-1]:
            self.assertRegex(line, r'not mapped \(.+\)$|cleared \(bound to null\); nothing to map$')

    def test_a_staging_name_is_never_decided_as_a_material_texture(self):
        # The parser's binding path refuses a staging name or a vanilla dump.
        # The decision channel settled the same binding by its file alone, so
        # a mod that parks a slot under such a name before handing it over got
        # the staging texture on its material.
        ini = _WITH_RABBITFX.replace(
            'Resource\\RabbitFX\\Diffuse = ref Resource_Diffuse\n',
            'Resource\\RabbitFX\\Diffuse = ref Resource_DiffuseSaved\n',
        )
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', ini)
            (mod / 'mod.ini').write_text(
                (mod / 'mod.ini').read_text(encoding='utf-8')
                + '[Resource_DiffuseSaved]\nfilename = Textures/base.dds\n',
                encoding='utf-8',
            )
            reports, before = _apply(mod)
            self.assertEqual(_snapshot(mod), before)
        report = _rabbitfx(reports)
        self.assertFalse([
            line for line in report['applied'] if ' Resource_DiffuseSaved ' in line
        ])
        self.assertIn(
            'mod.ini:CommandList_Draw_Component0:15: Diffuse: '
            'staging name or vanilla dump, not a material texture',
            report['downgrade'],
        )

    def test_a_resource_without_a_file_is_a_warning_and_a_downgrade(self):
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', _WITH_RABBITFX)
            reports, before = _apply(mod)
            self.assertEqual(_snapshot(mod), before)
        report = _rabbitfx(reports)
        self.assertEqual(report['warnings'], [
            'mod.ini:CommandList_Draw_Component2:39: Diffuse: Resource_Missing is not defined '
            'by a [Resource] section or names one without a filename',
        ])
        self.assertIn(
            'mod.ini:CommandList_Draw_Component2:39: Diffuse: Resource_Missing not mapped '
            '(texture file unknown)',
            report['downgrade'],
        )

    def test_switch_branches_need_one_part_per_variant(self):
        ini = _WITH_RABBITFX.replace(
            'Resource\\RabbitFX\\Diffuse = ref Resource_Diffuse\n',
            'if $haircolor == 0\n'
            '    Resource\\RabbitFx\\Diffuse = ref Resource_Diffuse\n'
            'elif $haircolor == 1\n'
            '    Resource\\RabbitFx\\Diffuse = ref Resource_Normal\n'
            'endif\n',
        )
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', ini)
            reports, before = _apply(mod)
            self.assertEqual(_snapshot(mod), before)
        report = _rabbitfx(reports)
        # Component 0 still has the light, normal and glow textures it binds once.
        self.assertEqual(sorted(line.split(': ')[1] for line in report['applied']
                                if 'Component0' in line), ['GlowMap', 'LightMap', 'NormalMap'])
        self.assertIn(
            'mod.ini:CommandList_Draw_Component0:16,18: Diffuse: bound 2 times in one section '
            '(switch branches); a Part holds one material, so each variant needs its own Part',
            report['downgrade'],
        )

    def test_only_complete_draws_clear_branch_losses_even_with_shared_mesh_names(self):
        # The parser records the last arm, not the selected state. Neither
        # this hand-off nor another draw's successful split proves coverage.
        ini = _WITH_RABBITFX.replace(
            'Resource\\RabbitFX\\Diffuse = ref Resource_Diffuse\n',
            'if $haircolor == 0\n'
            '    Resource\\RabbitFx\\Diffuse = ref Resource_Diffuse\n'
            'else\n'
            '    Resource\\RabbitFx\\Diffuse = ref Resource_Normal\n'
            'endif\n',
        )
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', ini)
            decisions, parsed = _decide(mod)
            decision = decisions[(0, 0)]
            rows = [
                {'object': name, 'material_decision': serialize_material_decision(
                    replace(decision, source_index=index)
                )}
                for name, index in [('hair', 0), ('sleeve', 1), ('sleeve_pass', 1)]
            ]
            cells = [({'$haircolor': (0,)}, 'base.dds'), ({'$haircolor': (1,)}, 'other.dds')]
            diagnostics = []
            resolved = reconcile_texture_parts(
                rows, {row['object']: {'Diffuse': cells} for row in rows},
                {'hair': {'Diffuse': cells}, 'sleeve': {'Diffuse': cells},
                 'sleeve_pass': {'Diffuse': cells[:1]}},
                {'$haircolor': [0, 1]}, diagnostics,
            )
            report = _rabbitfx(apply_adapters(AdapterContext(
                mod, None, None, parsed=parsed, extras={'resolved_texture_branches': resolved},
            )))
        self.assertEqual(resolved, {(0, 0, 'Diffuse')})
        self.assertEqual([(d['source_index'], d['tier']) for d in diagnostics], [(1, 'approximate')])
        self.assertIn('Per-branch Diffuse', diagnostics[0]['what_is_lost'])
        self.assertFalse(any('Component0' in d and 'Diffuse:' in d for d in report['downgrade']))
        cleaned = decode_material_decision(rows[0]['material_decision'])
        self.assertFalse(any('Diffuse:' in line for line in cleaned.downgrade))
        self.assertTrue(any('custom VFX' in d.effect_summary for d in cleaned.diagnostics))
        self.assertTrue(any('Per-branch Diffuse' in d.what_is_lost for d in
                            decode_material_decision(rows[1]['material_decision']).diagnostics))

    def test_only_emitted_descendants_of_the_right_draw_supply_switch_coverage(self):
        copies = [
            {'source': 'hair', 'kind': 'cvar', 'object': 'truncated'},
            {'source': 'truncated', 'kind': 'cut', 'object': 'cut'},
            {'source': 'body', 'kind': 'diffuse', 'object': 'baked'},
            {'source': 'body', 'kind': 'alt', 'object': 'unrelated'},
        ]
        switches = [{'variable': '$color', 'states': {
            '0': ['hair', 'body'], '1': ['cut', 'baked', 'unrelated'],
        }}]
        parts = part_origins(['hair', 'body'], copies, switches)
        actual = {}
        for name, texture in [('hair', 'a'), ('cut', 'b'), ('body', 'a')]:
            source, box = parts[name]
            actual.setdefault(source, []).append((box, texture))
        expected = [({'$color': (0,)}, 'a'), ({'$color': (1,)}, 'b')]
        self.assertTrue(parts_cover(expected, actual['hair'], {'$color': [0, 1]}))
        self.assertFalse(parts_cover(expected, actual['body'], {'$color': [0, 1]}))
        self.assertNotIn('unrelated', parts)
        source, box = parts['baked']
        actual[source].append((box, 'b'))
        self.assertTrue(parts_cover(expected, actual['body'], {'$color': [0, 1]}))

    def test_switch_coverage_requires_correct_textures_and_all_subdivisions(self):
        domains = {'$color': [0, 1], '$cut': [0, 1]}
        cells = [({'$color': (0,)}, 'a.dds'), ({'$color': (1,)}, 'b.dds')]
        complete = [cells[0]] + [
            ({'$color': (1,), '$cut': (v,)}, 'b.dds') for v in (0, 1)
        ]
        self.assertTrue(parts_cover(cells, complete, domains))
        self.assertFalse(parts_cover(cells, complete[:-1], domains))
        self.assertFalse(parts_cover(cells, [(box, 'a.dds') for box, _ in cells], domains))
        self.assertFalse(parts_cover(cells, [(box, 'b.dds') for box, _ in complete], domains))
        self.assertFalse(parts_cover(cells, cells, {}))
        self.assertFalse(parts_cover(cells, [({}, 'a.dds'), ({}, 'b.dds')], domains))
        self.assertFalse(parts_cover([], complete, domains))
        # An unrelated glow switch only proves a stable diffuse if each
        # resulting Part still carries this draw's original texture.
        self.assertTrue(parts_cover([({}, 'a.dds')], [({}, 'a.dds')], domains))
        self.assertFalse(parts_cover([({}, 'a.dds')], cells, domains))

    def test_each_kind_needs_its_own_coverage_even_when_one_sibling_is_missing(self):
        ini = _WITH_RABBITFX.replace(
            '$\\RabbitFX\\brightness = 50',
            'if $style == 1\n'
            '  Resource\\RabbitFX\\NormalMap = ref Resource_AltNormal\n'
            '  Resource\\RabbitFX\\LightMap = ref Resource_AltLight\n'
            '  Resource\\RabbitFX\\GlowMap = ref Resource_AltGlow\n'
            'endif\n$\\RabbitFX\\brightness = 50',
        )
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', ini)
            decisions, parsed = _decide(mod)
            rows = [{'object': 'body', 'material_decision': serialize_material_decision(decisions[0, 0])}]
            a, b = {'$style': (0,)}, {'$style': (1,)}
            expected = {'NormalMap': [(a, 'n'), (b, 'n2')], 'LightMap': [(a, 'l'), (b, 'l2')],
                        'Emissive': [(a, 'e'), (b, 'e2')]}
            actual = dict(expected, LightMap=[(a, 'l'), (b, 'n2')])
            diagnostics = []
            resolved = reconcile_texture_parts(
                rows, {'body': expected}, {'body': actual}, {'$style': [0, 1]}, diagnostics,
            )
            report = _rabbitfx(apply_adapters(AdapterContext(
                mod, None, None, parsed=parsed, extras={'resolved_texture_branches': resolved},
            )))
        self.assertEqual(resolved, {(0, 0, 'NormalMap'), (0, 0, 'Emissive')})
        self.assertEqual([d['what_is_lost'].split()[1] for d in diagnostics], ['LightMap'])
        remaining = decode_material_decision(rows[0]['material_decision'])
        self.assertEqual([d.what_is_lost.split()[1] for d in remaining.diagnostics
                          if d.what_is_lost.startswith('Per-branch')], ['LightMap'])
        self.assertTrue(any('LightMap: bound' in line for line in report['downgrade']))
        self.assertFalse(any('GlowMap: bound' in line or 'NormalMap: bound' in line
                             for line in report['downgrade']))
        self.assertTrue(any('GlowMap bindings covered' in line for line in report['applied']))

    def test_coverage_resolves_case_and_only_repeated_draw_conjuncts(self):
        guard = r'$managed == $\external\active'
        selectors = [f'({guard}) && ($color == {v})' for v in (0, 1)]
        domains = {'$Color': [0, 1]}
        self.assertTrue(selectors_known(selectors, f'({guard}) && ($Socks == 1)', domains))
        self.assertFalse(selectors_known(selectors, f'({guard}) || ($Socks == 1)', domains))
        self.assertFalse(selectors_known([f'({guard}) || $color == 0'], guard, domains))
        self.assertFalse(selectors_known(['$unknown == 1 && $color == 0'], guard, domains))
        self.assertFalse(selectors_known([r'$\other\color == 0'], guard, domains))
        self.assertFalse(selectors_known(['$color =='], guard, domains))

    def test_reset_needs_disabled_emission_and_original_donor_texture(self):
        mat = {'eiem_texture._EmissiveTex': 'donor', 'eiem_float._UseEmission': '1'}
        snapshot_material_donor_state(mat)
        mat['eiem_texture._EmissiveTex'] = 'masked'
        inputs = {'masked': 'transcoded', 'transcoded': 'source'}
        self.assertEqual(bound_texture(mat, 'Emissive', inputs), 'source')
        self.assertEqual(bound_texture(mat, 'LightMap', inputs), '')
        mat['eiem_float._UseEmission'] = '0'
        self.assertEqual(bound_texture(mat, 'Emissive', inputs), '')
        apply_material_slot_overrides(mat, {'_EmissiveTex': ''})
        self.assertIsNone(bound_texture(mat, 'Emissive', inputs))
        self.assertFalse(parts_cover([({}, None)], [({}, '')], {}))
        self.assertFalse(parts_cover([({}, '')], [({}, '')], {}))
        self.assertTrue(parts_cover([({}, None)], [({}, None)], {}))
        self.assertEqual(bound_texture({'eiem_texture._NormalMap': 'n'}, 'NormalMap', {}), 'n')
        self.assertEqual(bound_texture({'eiem_texture._BaseMap': 'n'}, 'NormalMap', {}), '')

    def test_slot_restore_after_draw_is_not_an_additional_material_branch(self):
        ini = _WITH_RABBITFX.replace(
            '[CommandList_Draw_Component1]',
            '[TextureOverride_EntryPoint_Component1]\nhash = 00000002\nmatch_index_count = 12\n'
            'handling = skip\nrun = CommandList_Draw_Component1\n[CommandList_Draw_Component1]',
        ).replace('ps-t71 = Resource_Light\ndrawindexed = 6, 0, 0',
            'ResourceTemp = ref ps-t71\nps-t71 = Resource_Light\ndrawindexed = 6, 0, 0\n'
            'ps-t71 = ref ResourceTemp\nResourceTemp = null\ndrawindexed = 6, 6, 0')
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', ini)
            decisions, parsed = _decide(mod)
            report = _rabbitfx(_apply(mod)[0])
        self.assertEqual(decisions[1, 0].textures['LightMap'], 'Resource_Light')
        self.assertFalse(parsed.components[1].draws[1].handoffs)
        self.assertNotIn('ResourceTemp', str(report['evidence']['bindings']))
        save = 'ResourceTemp = ref ps-t71'
        restore = 'ps-t71 = reference ResourceTemp'
        self.assertFalse(slot_restore_lines([save, 'run = Draw', 'ps-t72 = ResourceTemp']))
        self.assertFalse(slot_restore_lines([save, 'run = Draw', 'ResourceTemp = ref ResourceAlt', restore]))
        self.assertFalse(slot_restore_lines(['if $x', save, 'run = Draw', 'else', restore]))

    def test_the_report_is_the_one_apply_adapters_serialises(self):
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', _WITH_RABBITFX)
            reports, _ = _apply(mod)
        report = _rabbitfx(reports)
        self.assertEqual(sorted(report), [
            'added_parts', 'applied', 'downgrade', 'enabled', 'evidence', 'name',
            'preconditions', 'reason', 'removed_parts', 'warnings',
        ])
        self.assertEqual(report['enabled'], True)
        self.assertEqual(report['reason'], '')
        self.assertEqual(json.loads(json.dumps(reports)), reports)
        # Switched off: reported, with no evidence, and nothing decided.
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', _WITH_RABBITFX)
            before = _snapshot(mod)
            reports = apply_adapters(
                AdapterContext(mod_root=mod, package=mod.parent / 'package',
                               official_package=mod.parent / 'official'),
                {'rabbitfx_textures': False},
            )
            self.assertEqual(_snapshot(mod), before)
        report = _rabbitfx(reports)
        self.assertFalse(report['enabled'])
        self.assertEqual(report['evidence'], {})
        self.assertEqual(report['applied'], [])

    def test_a_texture_override_section_is_recognised_too(self):
        ini = (
            '[TextureOverride_LOD0.879c5214_168_0]\n'
            'hash = 879c5214\n'
            'Resource\\RabbitFx\\Diffuse = ref Resource-879c5214-168-0-DiffuseMap\n'
            'Resource\\RabbitFx\\NormalMap = ref Resource-879c5214-168-0-NormalMap\n'
            'run = CommandList\\RabbitFx\\SetTextures\n'
            'drawindexed = 54816,0,0\n'
            '\n'
            '[Resource-879c5214-168-0-DiffuseMap]\n'
            'filename = Textures/base.dds\n'
            '\n'
            '[Resource-879c5214-168-0-NormalMap]\n'
            'filename = Textures/normal.dds\n'
        )
        with tempfile.TemporaryDirectory() as td:
            mod = _write_mod(Path(td) / 'mod', ini)
            reports, before = _apply(mod)
            self.assertEqual(_snapshot(mod), before)
        report = _rabbitfx(reports)
        self.assertEqual(report['evidence']['section_kinds'], ['TextureOverride'])
        self.assertEqual(sorted(report['applied']), [
            'mod.ini:TextureOverride_LOD0.879c5214_168_0:3: Diffuse: '
            'Resource-879c5214-168-0-DiffuseMap -> texture._BaseMap (Textures/base.dds)',
            'mod.ini:TextureOverride_LOD0.879c5214_168_0:4: NormalMap: '
            'Resource-879c5214-168-0-NormalMap -> texture._BumpMap (Textures/normal.dds)',
        ])
        self.assertEqual(report['downgrade'], [])


class CorpusTests(unittest.TestCase):
    """The sample library, when it is unpacked on this machine."""

    #: Packages with a live ``run = CommandList\\RabbitFX\\(Run|SetTextures)``
    #: in the sample library, and the number of bindings found on 2026-12-13.
    EXPECTED = {
        'SERENAGILBERTA': 13,
        'ardeliansfw_e2c27': 3,
        'Typhoeus Luxuria 1.3 alpha': 7,
        'Liino Moonlit Violet Ver Zenkashiki': 19,
    }

    def _root(self) -> Path:
        value = os.environ.get('EFMI_CORPUS_ROOT')
        if not value or not Path(value).is_dir():
            self.skipTest('EFMI_CORPUS_ROOT does not name an existing directory')
        return Path(value)

    def test_packages_that_run_rabbitfx_are_recognised(self):
        from studio.cli import analyze

        root = self._root()
        for name, count in self.EXPECTED.items():
            with self.subTest(package=name):
                found = analyze.corpus_mod_root(root / name)
                self.assertIsNotNone(found)
                reports, _ = _apply(found['root'])
                report = _rabbitfx(reports)
                self.assertEqual(report['preconditions'], {'rabbitfx_texture_binding_present': True})
                self.assertEqual(report['evidence']['binding_count'], count)
                self.assertTrue(report['applied'])
                self.assertTrue(report['downgrade'])
        # The other way of spelling it: a package with no RabbitFX hand-off.
        quiet = analyze.corpus_mod_root(root / 'Kay-A Reverie in Rose')
        if quiet is not None:
            reports, _ = _apply(quiet['root'])
            self.assertFalse(
                _rabbitfx(reports)['preconditions']['rabbitfx_texture_binding_present']
            )


if __name__ == '__main__':
    unittest.main()
