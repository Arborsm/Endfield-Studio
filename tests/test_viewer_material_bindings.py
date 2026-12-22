"""Viewer-only INI script v1 parameter and material binding extraction."""
import unittest

from studio.viewer.package_descriptor import _viewer_bindings


class ViewerMaterialBindingTests(unittest.TestCase):
    def test_forward_reference_and_cycle_are_independent(self):
        sections = {
            'Mod': {'script_version': '1'},
            'ParameterA': {'variable': '$a', 'value': '$b + 1'},
            'ParameterB': {'variable': '$b', 'value': '$slider * 2'},
            'ParameterC': {'variable': '$c', 'value': '$c'},
            'ParameterSlider': {'variable': '$slider', 'default': '0.5'},
        }
        self.assertEqual(
            _viewer_bindings(sections)['viewerBindings']['parameters'],
            [('b', '$slider * 2'), ('a', '$b + 1')],
        )

    def test_stocking_range_accepts_only_scalar_bindings(self):
        rule = dict(target='material.float', material='MaterialA',
                    property='_SilkStockingsMinAffect', value='$low', part='A')
        sections = {
            'Mod': {'script_version': '1'},
            'MaterialA': {},
            'BindingMin': rule,
            'BindingMax': dict(rule, property='_SilkStockingsMaxAffect', value='$high'),
            'BindingChannel': dict(rule, channel='x'),
            'BindingColor': dict(rule, target='material.color', channel='a'),
        }
        self.assertEqual(_viewer_bindings(sections)['viewerBindings']['materials']['MaterialA'], [
            {'property': '_SilkStockingsMinAffect', 'value': '$low', 'part': 'A'},
            {'property': '_SilkStockingsMaxAffect', 'value': '$high', 'part': 'A'},
        ])

    def test_silk_falloff_is_a_scalar_binding(self):
        rule = dict(target='material.float', material='MaterialA',
                    property='_SilkStockingsSpecularFalloff', value='$falloff', part='A')
        sections = {
            'Mod': {'script_version': '1'}, 'MaterialA': {},
            'BindingFalloff': rule, 'BindingChannel': dict(rule, channel='x'),
        }
        self.assertEqual(_viewer_bindings(sections)['viewerBindings']['materials']['MaterialA'], [
            {'property': '_SilkStockingsSpecularFalloff', 'value': '$falloff', 'part': 'A'},
        ])

    def test_limit_targets_to_supported_channels_and_declared_materials(self):
        color = dict(target='material.color', material='MaterialA', property='_BaseColor',
                     channel='a', value='$opacity', part='A')
        spec = dict(target='material.float', material='MaterialA', property='_Specular', value='$shine')
        sections = {
            'Mod': {'script_version': '1'},
            'MaterialA': {},
            'BindingAlpha': color,
            'BindingSpec': spec,
            'BindingRed': dict(color, channel='r'),
            'BindingUnknown': dict(spec, property='_Other'),
            'BindingMissing': dict(spec, material='MaterialMissing'),
        }
        self.assertEqual(_viewer_bindings(sections)['viewerBindings']['materials'], {
            'MaterialA': [
                {'property': '_BaseColor', 'value': '$opacity', 'part': 'A'},
                {'property': '_Specular', 'value': '$shine', 'part': ''},
            ],
        })
        sections['Mod'] = {}
        self.assertEqual(_viewer_bindings(sections), {})

    def test_accepts_script_version_2_and_3_and_normalizes_part_prefix(self):
        for version in ('1', '2', '3'):
            sections = {
                'Mod': {'script_version': version},
                'MaterialCloth': {},
                'MaterialTrackFoo': {},
                'PartClothA': {},
                'BindingAlpha': {
                    'target': 'material.color',
                    'material': 'MaterialCloth',
                    'property': '_BaseColor',
                    'channel': 'a',
                    'value': '$alpha',
                    'part': 'PartClothA',
                },
                'BindingBadMaterialSection': {
                    'target': 'material.float',
                    'material': 'Mod',
                    'property': '_Specular',
                    'value': '$shine',
                },
                'BindingTrackSection': {
                    'target': 'material.float',
                    'material': 'MaterialTrackFoo',
                    'property': '_Specular',
                    'value': '$shine',
                },
            }
            self.assertEqual(
                _viewer_bindings(sections)['viewerBindings']['materials'],
                {'MaterialCloth': [{'property': '_BaseColor', 'value': '$alpha', 'part': 'ClothA'}]},
            )

        for invalid in ('', '0', '-1', 'yes'):
            self.assertEqual(_viewer_bindings({'Mod': {'script_version': invalid}}), {})
