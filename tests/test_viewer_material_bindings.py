"""Viewer-only INI script v1/v2 parameter, rule, UI and material binding extraction."""
import tempfile
import unittest
from pathlib import Path

from studio.viewer.package_descriptor import _viewer_bindings, describe_package, parse_package_ini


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
            'BindingRed': dict(color, channel='r', value='$tint_r'),
            'BindingBadChannel': dict(color, channel='w'),
            'BindingUnknown': dict(spec, property='_Other'),
            'BindingMissing': dict(spec, material='MaterialMissing'),
        }
        self.assertEqual(_viewer_bindings(sections)['viewerBindings']['materials'], {
            'MaterialA': [
                {'property': '_BaseColor', 'value': '$opacity', 'part': 'A'},
                {'property': '_Specular', 'value': '$shine', 'part': ''},
                {'property': '_BaseColor.r', 'value': '$tint_r', 'part': 'A'},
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

    def test_m23_single_line_and_if_else_rules_extract_bindings(self):
        sections = {
            'Mod': {'script_version': '2'},
            'MaterialCloth': {},
            'MaterialGlow': {},
            'MaterialTrackAnim': {},
            'MaterialAnimationFoo': {},
            'PartBody': {},
            'RuleEfmiParam_MaterialCloth': {
                'target': 'MaterialCloth',
                'do': 'target.color._BaseColor.a = clamp($efmi_gauze_op / 0.8, 0, 1)',
            },
            'RuleEfmiEmission_MaterialGlow': {
                'target': 'MaterialGlow',
                'do': (
                    'if $switch_abc == 0\n'
                    '    target.float._EmissionBrightness = 50\n'
                    'else\n'
                    '    target.float._EmissionBrightness = 0\n'
                    'endif'
                ),
            },
            'RuleEfmiSpec_MaterialCloth': {
                'target': 'MaterialCloth',
                'do': (
                    'target.float._Specular = lerp(0.2, 0.8, $efmi_shine)\n'
                    'target.float._SilkStockingsMinAffect = $low\n'
                    'target.float._SilkStockingsMaxAffect = $high'
                ),
            },
            'RuleGlobalSkip': {
                'scope': 'global',
                'target': 'MaterialCloth',
                'do': 'target.float._Specular = 99',
            },
            'RuleEventSkip': {
                'on': 'parameter.changed($switch_abc)',
                'target': 'MaterialGlow',
                'do': 'target.float._EmissionBrightness = 99',
            },
            'RuleTrackSkip': {
                'target': 'MaterialTrackAnim',
                'do': 'target.float._Specular = 1',
            },
            'RuleAnimSkip': {
                'target': 'MaterialAnimationFoo',
                'do': 'target.float._Specular = 1',
            },
            'RulePartSkip': {
                'target': 'PartBody',
                'do': 'target.per_draw.character_wetness = $wet',
            },
            'RuleUnsupportedPropSkip': {
                'target': 'MaterialGlow',
                'do': (
                    'target.float._UseEmission = 1\n'
                    'target.color._OutlineColor.r = 0.5\n'
                    'target.float._UnknownProp = 2'
                ),
            },
        }
        self.assertEqual(
            _viewer_bindings(sections)['viewerBindings']['materials'],
            {
                'MaterialCloth': [
                    {'property': '_BaseColor', 'value': 'clamp($efmi_gauze_op / 0.8, 0, 1)', 'part': ''},
                    {'property': '_Specular', 'value': 'lerp(0.2, 0.8, $efmi_shine)', 'part': ''},
                    {'property': '_SilkStockingsMinAffect', 'value': '$low', 'part': ''},
                    {'property': '_SilkStockingsMaxAffect', 'value': '$high', 'part': ''},
                ],
                'MaterialGlow': [
                    {
                        'property': '_EmissionBrightness',
                        'value': '($switch_abc == 0) ? (50) : (0)',
                        'part': '',
                    },
                ],
            },
        )

    def test_native_elseif_preserves_middle_material_mode(self):
        sections = {
            'Mod': {'script_version': '2'}, 'MaterialBody': {},
            'RuleSurface': {'target': 'MaterialBody', 'do': (
                'if $mode == 0\ntarget.float._Metallic = 0\n'
                'elseif $mode == 1\ntarget.float._Metallic = $metal\n'
                'else\ntarget.float._Metallic = 1\nendif'
            )},
        }
        rule, = _viewer_bindings(sections)['viewerBindings']['materials']['MaterialBody']
        self.assertEqual(rule['value'], '($mode == 0) ? (0) : (($mode == 1) ? ($metal) : (1))')

    def test_rule_elif_and_single_branch_if_with_when_guard(self):
        sections = {
            'Mod': {'script_version': '2'},
            'MaterialM': {},
            'RuleMultiBranch': {
                'target': 'MaterialM',
                'do': (
                    'if $mode == 0\n'
                    '    target.float._EmissionBrightness = 0\n'
                    'elif $mode == 1\n'
                    '    target.float._EmissionBrightness = 25\n'
                    'else\n'
                    '    target.float._EmissionBrightness = 50\n'
                    'endif'
                ),
            },
            'RuleGuarded': {
                'target': 'MaterialM',
                'enabled': '$enable_fx',
                'when': '$power > 0',
                'do': (
                    'if $boost == 1\n'
                    '    target.float._Specular = $power * 2\n'
                    'endif'
                ),
            },
            'RuleNestedIgnored': {
                'target': 'MaterialM',
                'do': (
                    'if $a == 0\n'
                    '    if $b == 1\n'
                    '        target.float._Specular = 9\n'
                    '    endif\n'
                    'endif'
                ),
            },
        }
        self.assertEqual(
            _viewer_bindings(sections)['viewerBindings']['materials'],
            {
                'MaterialM': [
                    {
                        'property': '_EmissionBrightness',
                        'value': '($mode == 0) ? (0) : (($mode == 1) ? (25) : (50))',
                        'part': '',
                    },
                    {
                        'property': '_Specular',
                        'value': '$power * 2',
                        'part': '',
                        'when': '(($enable_fx) && ($power > 0)) && ($boost == 1)',
                    },
                ],
            },
        )

    def test_binding_section_also_accepts_emission_brightness(self):
        sections = {
            'Mod': {'script_version': '2'},
            'MaterialM': {},
            'BindingGlow': {
                'target': 'material.float',
                'material': 'MaterialM',
                'property': '_EmissionBrightness',
                'value': 'max(0, $glow)',
                'part': 'PartBody',
            },
        }
        self.assertEqual(
            _viewer_bindings(sections)['viewerBindings']['materials'],
            {'MaterialM': [{'property': '_EmissionBrightness', 'value': 'max(0, $glow)', 'part': 'Body'}]},
        )

    def test_endpoint_visibility_keeps_one_continuous_parameter(self):
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td)
            (pkg / 'mod.ini').write_text(
                '[Mod]\nformat=3\nid=endpoint\nscript_version=2\n'
                '[ParameterFit]\nvariable=$fit\ntype=float\nmin=0\nmax=1\ndefault=0.25\n'
                'public=true\npersist=true\nui.type=slider\n'
                '[PartCurve]\nmesh=Mesh1\nvisible=$fit < 1\n'
                '[PartEndpoint]\nmesh=Mesh2\nvisible=$fit == 1\n'
                '[BindingFit]\ntarget=shape.weight\npart=PartCurve\nchannel=fit\nvalue=$fit\n',
                encoding='utf-8',
            )
            model = describe_package(pkg)
        self.assertEqual(model['switchGroups'], [])
        self.assertEqual([item['variable'] for item in model['shapeControls']], ['$fit'])
        self.assertEqual(model['constants']['$fit']['value'], 0.25)
        self.assertEqual(model['parts']['Curve']['shapeBindings'], {'fit': '$fit'})
        self.assertEqual(model['parts']['Endpoint']['visible'], '$fit == 1')

    def test_describe_package_parses_m23_rules_parameters_and_ui_without_duplicating_switches(self):
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td)
            (pkg / 'mod.ini').write_text(
                '[Mod]\nformat=3\nid=m23-demo\ncontrols=ini\nscript_version=2\n\n'
                '[MaterialGauze]\npath=materials/gauze.effres\n\n'
                '[MaterialGlow]\npath=materials/glow.effres\n\n'
                '[PartBody]\nmesh=Mesh1\nmaterial=MaterialGlow\nvisible=($switch_abc == 0)\n\n'
                '[KeySwitch1]\nkey=9\ntype=cycle\nlabel=glowToggle\n$switch_abc=0,1\n\n'
                '[Parameter_switch_abc]\n'
                'variable=$switch_abc\ntype=int\ndefault=0\nmin=0\nmax=1\npersist=true\npublic=true\n\n'
                '[ParameterEfmi_gauze_op]\n'
                'variable=$efmi_gauze_op\ntype=float\ndefault=0.8\nmin=0\nmax=1\n'
                'persist=true\npublic=true\nlabel=Opacity\nui.type=slider\n\n'
                '[ParameterEfmi_simd1_val_a]\n'
                'variable=$efmi_simd1_val_a\ntype=float\ndefault=0\nmin=0\nmax=100\n'
                'persist=true\npublic=true\nlabel=Emission Brightness\n\n'
                '[ParameterEfmi_bool_flag]\n'
                'variable=$efmi_bool_flag\ntype=bool\ndefault=false\n'
                'persist=true\npublic=true\nlabel=Bool Flag\n\n'
                '[UIEfmiMaterialControls]\n'
                'type=group\nlabel=Material Controls\nexpanded=true\n\n'
                '[UIEfmiParam_glowToggle]\n'
                'type=slider\nparent=UIEfmiMaterialControls\nvariable=$switch_abc\norder=0\nlabel=Glow\n\n'
                '[UIEfmiParam_gauze_op]\n'
                'type=slider\nparent=UIEfmiMaterialControls\nvariable=$efmi_gauze_op\norder=1\nlabel=Opacity\n\n'
                '[UIEfmiParam_simd1_val_a]\n'
                'type=slider\nparent=UIEfmiMaterialControls\nvariable=$efmi_simd1_val_a\norder=2\nlabel=Emission Brightness\n\n'
                '[UIEfmiParam_bool_flag]\n'
                'type=checkbox\nparent=UIEfmiMaterialControls\nvariable=$efmi_bool_flag\norder=3\nlabel=Bool Flag\n\n'
                '[RuleEfmiParam_MaterialGauze]\n'
                'target=MaterialGauze\n'
                'do=target.color._BaseColor.a = clamp($efmi_gauze_op / 0.8, 0, 1)\n\n'
                '[RuleEfmiEmission_MaterialGlow]\n'
                'target=MaterialGlow\n'
                'do=\n'
                '    if $switch_abc == 0\n'
                '        target.float._EmissionBrightness = 50\n'
                '    else\n'
                '        target.float._EmissionBrightness = 0\n'
                '    endif\n',
                encoding='utf-8',
            )
            sections = parse_package_ini(pkg / 'mod.ini')
            self.assertIn('if $switch_abc == 0', sections['RuleEfmiEmission_MaterialGlow']['do'])
            self.assertIn('target.float._EmissionBrightness = 50', sections['RuleEfmiEmission_MaterialGlow']['do'])
            model = describe_package(pkg)

        # Rules extracted from disk INI including multiline if/else block.
        self.assertEqual(
            model['viewerBindings']['materials'],
            {
                'MaterialGauze': [
                    {'property': '_BaseColor', 'value': 'clamp($efmi_gauze_op / 0.8, 0, 1)', 'part': ''},
                ],
                'MaterialGlow': [
                    {
                        'property': '_EmissionBrightness',
                        'value': '($switch_abc == 0) ? (50) : (0)',
                        'part': '',
                    },
                ],
            },
        )
        # Slider controls: both float sliders included once in UI order; reused switch & bool excluded.
        self.assertEqual(
            [sc['variable'] for sc in model['shapeControls']],
            ['$efmi_gauze_op', '$efmi_simd1_val_a'],
        )
        self.assertEqual(model['shapeControls'][0]['min'], '0')
        self.assertEqual(model['shapeControls'][0]['max'], '1')
        self.assertEqual(model['shapeControls'][1]['max'], '100')

        # Switch groups: existing KeySwitch preserved once (key 9), bool checkbox has [0, 1],
        # and pure float sliders do not create stray single-value switch cards.
        sw_by_var = {sw['variable']: sw for sw in model['switchGroups']}
        self.assertEqual(set(sw_by_var), {'$switch_abc', '$efmi_bool_flag'})
        self.assertEqual(sw_by_var['$switch_abc']['key'], '9')
        self.assertEqual(sw_by_var['$switch_abc']['label'], 'glowToggle')
        self.assertEqual(sw_by_var['$switch_abc']['values'], [0, 1])
        self.assertEqual(sw_by_var['$efmi_bool_flag']['label'], 'Bool Flag')
        self.assertEqual(sw_by_var['$efmi_bool_flag']['type'], 'checkbox')
        self.assertEqual(sw_by_var['$efmi_bool_flag']['values'], [0, 1])

        # Public parameter and UI control metadata exposed cleanly.
        self.assertEqual(
            [p['variable'] for p in model['parameters']],
            ['$switch_abc', '$efmi_gauze_op', '$efmi_simd1_val_a', '$efmi_bool_flag'],
        )
        self.assertEqual(
            [(c['variable'], c['type'], c['groupLabel'], c['order']) for c in model['uiControls']],
            [
                ('$switch_abc', 'slider', 'Material Controls', 0),
                ('$efmi_gauze_op', 'slider', 'Material Controls', 1),
                ('$efmi_simd1_val_a', 'slider', 'Material Controls', 2),
                ('$efmi_bool_flag', 'checkbox', 'Material Controls', 3),
            ],
        )

    def test_cs_material_control_rgb_metallic_smoothness_rules_extract_bindings(self):
        sections = {
            'Mod': {'script_version': '2'},
            'MaterialHair': {},
            'RuleR': {'target': 'MaterialHair', 'do': 'target.color._BaseColor.r = clamp($tint_r, 0, 1)'},
            'RuleG': {'target': 'MaterialHair', 'do': 'target.color._BaseColor.g = clamp($tint_g, 0, 1)'},
            'RuleB': {'target': 'MaterialHair', 'do': 'target.color._BaseColor.b = clamp($tint_b, 0, 1)'},
            'RuleM': {'target': 'MaterialHair', 'do': 'target.float._Metallic = clamp($metal, 0, 1)'},
            'RuleS': {'target': 'MaterialHair', 'do': 'target.float._Smoothness = clamp($smooth, 0, 1)'},
        }
        self.assertEqual(
            _viewer_bindings(sections)['viewerBindings']['materials']['MaterialHair'],
            [
                {'property': '_BaseColor.r', 'value': 'clamp($tint_r, 0, 1)', 'part': ''},
                {'property': '_BaseColor.g', 'value': 'clamp($tint_g, 0, 1)', 'part': ''},
                {'property': '_BaseColor.b', 'value': 'clamp($tint_b, 0, 1)', 'part': ''},
                {'property': '_Metallic', 'value': 'clamp($metal, 0, 1)', 'part': ''},
                {'property': '_Smoothness', 'value': 'clamp($smooth, 0, 1)', 'part': ''},
            ],
        )

    def test_v3_emission_color_springs_interacts_and_bone_pull_rules(self):
        sections = {
            'Mod': {'script_version': '3'},
            'MaterialGlow': {},
            'SpringLag': {
                'variable': '$lag_glow',
                'input': '$raw_glow * 2',
                'stiffness': '120',
                'damping': '16',
                'initial': '0.25',
                'min': '0',
                'max': '1',
            },
            'RuleEmissionRgb': {
                'target': 'MaterialGlow',
                'do': (
                    'target.color._EmissionColor.r = $lag_glow\n'
                    'target.color._EmissionColor.g = 0.5\n'
                    'target.color._EmissionColor.b = 0.25'
                ),
            },
            'InteractEfmiChestL': {
                'bone': 'xiong_L_0_skin_jnt',
                'offset': '0.0,0.01,0.02',
                'radius': '0.07',
                'max_distance': '0.08',
                'spring_stiffness': '150',
                'spring_damping': '12',
                'drag_space': 'actor',
                'priority': '10',
                'enabled': '$chest_drag_enabled',
            },
            'InteractGlobalIgnored': {
                'scope': 'global',
                'bone': 'xiong_R_0_skin_jnt',
            },
            'RuleEfmiPullChestL': {
                'target': 'game.character.bone_pose',
                'match.target': '**/xiong_L_0_skin_jnt',
                'pull.mode': 'both',
                'pull.max_angle': '16',
                'pull.max_translate': '0.025',
                'priority': '10',
                'do': 'pull interact.EfmiChestL weight=$chest_drag_enabled scale=$chest_drag_strength',
            },
            'RuleGlobalPullIgnored': {
                'scope': 'global',
                'target': 'game.character.bone_pose',
                'match.target': '**/xiong_R_0_skin_jnt',
                'do': 'pull interact.EfmiChestL weight=1',
            },
        }
        vb = _viewer_bindings(sections)['viewerBindings']
        self.assertEqual(
            vb['materials']['MaterialGlow'],
            [
                {'property': '_EmissionColor.r', 'value': '$lag_glow', 'part': ''},
                {'property': '_EmissionColor.g', 'value': '0.5', 'part': ''},
                {'property': '_EmissionColor.b', 'value': '0.25', 'part': ''},
            ],
        )
        self.assertEqual(
            vb['springs'],
            [{
                'name': 'lag_glow',
                'input': '$raw_glow * 2',
                'stiffness': 120.0,
                'damping': 16.0,
                'initial': 0.25,
                'min': 0.0,
                'max': 1.0,
            }],
        )
        self.assertEqual(len(vb['interacts']), 1)
        self.assertEqual(vb['interacts'][0]['name'], 'EfmiChestL')
        self.assertEqual(vb['interacts'][0]['bone'], 'xiong_L_0_skin_jnt')
        self.assertEqual(vb['interacts'][0]['offset'], [0.0, 0.01, 0.02])
        self.assertAlmostEqual(vb['interacts'][0]['radius'], 0.07)
        self.assertEqual(vb['interacts'][0]['enabled'], '$chest_drag_enabled')

        self.assertEqual(len(vb['bonePullRules']), 1)
        pull = vb['bonePullRules'][0]
        self.assertEqual(pull['interact'], 'EfmiChestL')
        self.assertEqual(pull['matchTargets'], ['**/xiong_L_0_skin_jnt'])
        self.assertEqual(pull['mode'], 'both')
        self.assertAlmostEqual(pull['maxAngle'], 16.0)
        self.assertAlmostEqual(pull['maxTranslate'], 0.025)
        self.assertEqual(pull['weight'], '$chest_drag_enabled')
        self.assertEqual(pull['scale'], '$chest_drag_strength')

    def test_stale_blend_mode_does_not_mark_opaque_cutout_transparent(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'materials').mkdir()
            (root / 'mod.ini').write_text(
                '[Mod]\nname=Test\n'
                '[MaterialOpaqueCutout]\npath=materials/opaque.effres\n'
                '[MaterialSheerCutout]\npath=materials/sheer.effres\n',
                encoding='utf-8',
            )
            (root / 'materials' / 'opaque.effres').write_text(
                'format=EFFMAT\n'
                'float._SurfaceType=0\n'
                'float._BlendMode=4\n'
                'float._SrcBlend=1\n'
                'float._DstBlend=0\n'
                'float._EnableAlphaTest=1\n'
                'float._AlphaClipThreshold=0.5\n',
                encoding='utf-8',
            )
            (root / 'materials' / 'sheer.effres').write_text(
                'format=EFFMAT\n'
                'float._SurfaceType=1\n'
                'float._BlendMode=4\n'
                'float._SrcBlend=1\n'
                'float._DstBlend=10\n'
                'float._EnableAlphaTest=1\n'
                'float._AlphaClipThreshold=0.1\n'
                'keyword._ALPHABLEND_ON=1\n'
                'keyword._ALPHATEST_ON=1\n',
                encoding='utf-8',
            )
            desc = describe_package(root)
            opaque = desc['materialProps']['MaterialOpaqueCutout']
            sheer = desc['materialProps']['MaterialSheerCutout']
            self.assertTrue(opaque['alphaClip'])
            self.assertFalse(opaque.get('transparent', False))
            self.assertTrue(sheer['alphaClip'])
            self.assertTrue(sheer['transparent'])
