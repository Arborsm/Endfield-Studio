"""Unit tests for EFMI compute shader buffer binding extraction."""
import unittest

from studio.pipeline.efmi.texture_selectors import compute_bindings_at_run


class ComputeBindingsTests(unittest.TestCase):
    def test_dispatch_inherits_caller_layer_and_shader_base_before_cleanup(self):
        from studio.pipeline.efmi.model import IniSection
        shader = IniSection('CustomShaderOverlay', lines=[
            'cs-t0 = ResourceBase', 'cs-u0 = ResourceOutput', 'Dispatch = 1, 1, 1',
            'cs-t0 = null', 'cs-u0 = null',
        ])
        snapshots = compute_bindings_at_run(
            ['cs-t15 = ResourceOverlay', 'run = CustomShaderOverlay'], shader.name, {},
            resolve_helper=lambda owner, name: shader if name == shader.name else None,
            at_dispatch=True,
        )
        self.assertEqual(snapshots, [{'cs-t15': 'ResourceOverlay', 'cs-t0': 'ResourceBase',
                                      'cs-u0': 'ResourceOutput'}])

    def test_opacity_at_dispatch_includes_last_active_parameter_write(self):
        parameters = {}
        lines = ['x72 = 0', 'if $style == 3', 'x72 = $opacity', 'endif',
                 'run = CustomShaderLayer', 'x72 = 0']
        compute_bindings_at_run(lines, 'CustomShaderLayer', {'$style': 3, '$opacity': 0.5},
                                parameters=parameters)
        self.assertEqual(parameters, {'x72': 0.5})

    def test_active_helper_clears_only_its_bound_slot(self):
        from studio.pipeline.efmi.model import IniSection
        helper = IniSection('CommandListClear', lines=[
            'if $decal != 0', 'cs-t9 = ResourceDecal', 'else', 'cs-t9 = null', 'endif',
        ])
        lines = ['run = CommandListClear', 'cs-t7 = ResourceClothing', 'run = CustomShaderProject']
        result = compute_bindings_at_run(
            lines, 'CustomShaderProject', {'$decal': 0},
            initial={'cs-t9': 'ResourceOld', 'cs-t4': 'ResourceBase'},
            resolve_helper=lambda owner, name: helper if name == helper.name else None,
        )
        self.assertEqual(result, [{'cs-t4': 'ResourceBase', 'cs-t7': 'ResourceClothing'}])

    def test_disabled_projection_clears_inherited_binding(self):
        lines = ['if $selection != 0', 'cs-t9 = ResourceDecal', 'else',
                 'cs-t9 = null', 'endif', 'run = CustomShaderProject']
        for value, expected in ((0, {}), (2, {'cs-t9': 'ResourceDecal'})):
            with self.subTest(value=value):
                self.assertEqual(compute_bindings_at_run(
                    lines, 'CustomShaderProject', {'$selection': value},
                    initial={'cs-t9': 'ResourceOld'},
                ), [expected])

    def test_only_tint_mode_at_dispatch_matters(self):
        lines = ['if $enabled == 1', 'w81 = $mode', 'else', 'w81 = 0', 'endif',
                 'run = CustomShaderBlend']
        def run(enabled):
            return compute_bindings_at_run(lines, 'CustomShaderBlend', {'$enabled': enabled},
                                           require_untinted=True)
        self.assertEqual(run(0), [{}])
        with self.assertRaisesRegex(ValueError, 'unresolved compute tint'):
            run(1)

    def test_shader_reads_active_bindings_before_cleanup(self):
        lines = [
            'cs-t4 = ResourceDefault',
            'if $skin == 1', 'cs-t4 = ref ResourceAlternate', 'endif',
            'if $overlay == 0', 'cs-t7 = null', 'endif',
            'cs-u2 = ResourceOutput', 'run = CustomShaderBlend',
            'cs-u2 = null',
        ]
        initial = {'cs-t7': 'ResourceLayer'}
        for skin in (0, 1):
            for overlay in (0, 1):
                with self.subTest(skin=skin, overlay=overlay):
                    [snapshot] = compute_bindings_at_run(
                        lines, 'CustomShaderBlend', {'$skin': skin, '$overlay': overlay},
                        initial=initial,
                    )
                    expected = {'cs-t4': 'ResourceAlternate' if skin else 'ResourceDefault',
                                'cs-u2': 'ResourceOutput'}
                    if overlay:
                        expected.update(initial)
                    self.assertEqual(snapshot, expected)
        self.assertEqual(initial, {'cs-t7': 'ResourceLayer'})
