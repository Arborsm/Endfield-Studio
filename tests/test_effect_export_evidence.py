"""Export diagnostics must describe active effects, not unused source passes."""
from pathlib import Path
import unittest

from studio.pipeline.adapters import AdapterContext
from studio.pipeline.adapters.cs_material_controls import CsDispatchBinding, CsMaterialScanResult
from studio.pipeline.adapters.effect_diagnostics import reconcile_shape_exports
from studio.pipeline.adapters.rabbitfx_textures import _apply, _evidence
from studio.pipeline.efmi.model import ComponentDef, DrawRange, IniSection, ParsedMod


class EffectExportEvidenceTests(unittest.TestCase):
    def test_verified_shapes_keep_incomplete_and_unrelated_losses(self):
        def row(name):
            return dict(draw_name=name, layer='pass', capability='vertex_displacement', tier='unsupported',
                        applied_fallback='omit', evidence=[])

        rows = [row(name) for name in ('A/rig.hlsl', 'B/rig.hlsl', 'ctrl.hlsl', 'move.hlsl')]
        report = dict(name='effect_diagnostics', enabled=True, evidence={'diagnostics': rows})
        packed = dict(shader='a\\RIG.hlsl', channels=['wave', 'shift'], missing=['stretch'],
                      animated=['wave', 'shift'], sampled=['wave'], stateful=['shift'],
                      equivalent='', parts=['PartA'])
        indexed = dict(shader='ctrl.hlsl', channels=['arm'], driver='$mode', state=2,
                       parts=['PartB'], verified=True)
        reconcile_shape_exports([report], [packed], [indexed, dict(indexed, shader='move.hlsl', verified=False)])
        self.assertEqual(report['evidence']['tier_counts'], {'approximate': 2, 'unsupported': 2})
        self.assertIn('sampled tracks: wave', rows[0]['applied_fallback'])
        self.assertIn('stretch', rows[0]['what_is_lost'])
        self.assertIn('Manual instead of timed: shift', rows[0]['what_is_lost'])
        self.assertIn('$mode == 2', rows[2]['applied_fallback'])
        self.assertEqual(rows[1]['applied_fallback'], 'omit')
        self.assertEqual(rows[3]['applied_fallback'], 'omit')
        self.assertEqual(len(report['warnings']), 2)

    def _context(self, section):
        root = Path('inputs')
        comp = ComponentDef(0)
        parsed = ParsedMod(root, root / 'test.ini', {}, [section], {}, {0: comp}, {}, {},
                           all_sections=[section], parse_path='raw_crossib')
        ctx = AdapterContext(root, None, None, parsed=parsed)
        ctx.extras['evidence'] = _evidence(ctx)
        return ctx

    def test_raw_reduced_lod_only_is_not_an_exported_texture_branch(self):
        section = IniSection('TextureOverride_LOD1.12345678_60_0', lines=[
            'ps-t70 = ResourceA', 'ps-t70 = ResourceB', 'drawindexed = 60, 0, 0',
        ])
        ctx = self._context(section)
        self.assertFalse(_apply(ctx)[3])
        self.assertEqual(ctx.extras['evidence']['filtered_lod_sections'], [section.name])
        ctx.parsed.components[0].draws.append(DrawRange(
            0, 60, 0, [], 'active', None, handoffs=(('', section.name, 1, 'Diffuse', 'ResourceA'),)))
        self.assertIn('switch branches', _apply(ctx)[3][0])
        ctx.parsed.components[0].draws.clear()
        ctx.parsed.parse_path = 'main'
        self.assertIn('switch branches', _apply(ctx)[3][0])

    def test_separate_exit_helper_only_restores_its_own_unchanged_snapshot(self):
        ctx = self._context(IniSection('CommandListExit', lines=['ps-t74 = reference ResourceBefore']))
        enter = IniSection('CommandListEnter', lines=['ResourceBefore = ref ps-t74'])
        ctx.parsed.all_sections.extend([enter, IniSection('ResourceBefore')])
        self.assertFalse(_apply(ctx)[3])
        enter.lines.append('ResourceBefore = ref ps-t72')
        self.assertIn('RainMap', _apply(ctx)[3][0])

    def test_dispatch_pair_is_not_a_file_switch_but_an_extra_file_is(self):
        section = IniSection('CommandListTint', lines=['ps-t70 = ResourceOutput', 'ps-t70 = ResourceSource'])
        ctx = self._context(section)
        target = IniSection('ResourceOutput', kv={'mode': 'uav'})
        ctx.parsed.all_sections.append(target)
        binding = CsDispatchBinding(section.name, 'CustomShaderTint', 'tint.hlsl', 'uniform_tint', 87,
                                    input_resource='ResourceSource', output_resource='ResourceOutput')
        ctx.extras['cs_material_scan'] = CsMaterialScanResult((), (binding,), {}, (), ())
        self.assertFalse(_apply(ctx)[3])
        target.kv['filename'] = 'alternate.dds'
        self.assertIn('switch branches', _apply(ctx)[3][0])
        del target.kv['filename']
        section.lines.append('ps-t70 = ResourceOther')
        ctx.extras['evidence'] = _evidence(ctx)
        self.assertIn('switch branches', _apply(ctx)[3][0])
