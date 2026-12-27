"""Contract tests using final EFF sections, not the pre-pruning switch list."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from studio.core.conversion_summary import build_conversion_summary
from studio.core.effkeys import switch_control_id
from studio.core.studio_panel import MAX_BYTES, PANEL_FILE
from studio.pipeline.adapters.effect_diagnostics import reconcile_studio_panel
from studio.pipeline.blender.export.studio_panel import export_studio_panel
from studio.pipeline.efmi.ini_rules import apply_ini_rules
from studio.pipeline.efmi.linear_dds import rgba8_unorm_dds
from studio.pipeline.efmi.ui_panel_extract import PanelAssets
from studio.ecosystems.eff.post_export import summarize_export_health
from studio.pipeline.efmi.packed_shapes import bind_interpolated_channels
from studio.server.methods.viewer import register
from studio.viewer.package_descriptor import describe_package, parse_package_ini


def _rgb(material='MaterialBody'):
    return ''.join(
        f'[Parameter{c}]\nvariable=${c}\nmin=0\nmax=2\ndefault={default}\npublic=true\nlabel=Body Tint {c.upper()}\n'
        f'[Rule{c}]\ntarget={material}\ndo=target.color._BaseColor.{c} = clamp(${c},0,2)\n'
        for c, default in zip('rgb', (1.0, 0.75, 0.25))
    )


class StudioPanelTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'source'
        self.out = Path(tmp.name) / 'package'
        self.root.mkdir()
        self.out.mkdir()
        self.ini = self.out / 'mod.ini'
        self.path = self.out / PANEL_FILE
        self.header = '[Mod]\nid=Appearance\nformat=3\nscript_version=2\n[MaterialBody]\n'
        self.keys = '[KeyLook]\ntype=cycle\n$look=1,3,7\n[Constants]\npersist $look=3\n'
        self.assets = PanelAssets()

    def export(self, body, *, detected=False, switches=()):
        self.ini.write_text(self.header + body, encoding='utf-8')
        with patch('studio.pipeline.blender.export.studio_panel.extract_ui_panel', return_value=self.assets):
            return export_studio_panel(self.out, self.root, list(switches), {}, detected=detected)

    def test_actual_control_domains_and_shared_rgb(self):
        report = self.export(self.keys + _rgb() + '''
[ParameterOpacity]
variable=$opacity
public=true
default=0.5
min=0
max=1
ui.min=0.1
ui.max=0.9
[UIOpacity]
variable=$opacity
type=slider
label=透明度
[Parameter_efmi_shape_body]
variable=$efmi_shape_body
default=0.1
min=-1
max=1
public=true
[BindingWeight]
target=shape.weight
part=PartBody
channel=Body
value=$efmi_shape_body
[PartBody]
shape.Size=$old
[ShapeControlOld]
variable=$old
min=0
max=1
[ParameterDerived]
variable=$readonly
value=$opacity * 2
[ParameterHidden]
variable=$private
default=1
public=false
[ParameterBool]
variable=$coat
type=bool
default=true
public=true
''', switches=[{'variable': '$pruned'}])
        self.assertEqual((report['widget_count'], report['color_pickers'], report['sliders'], report['toggles']),
                         (6, 1, 3, 1))
        (self.out / 'state.ini').write_text('[Values]\n$r=0.8\n$look=7\n')
        model = describe_package(self.out)
        panel = model['studioPanel']
        self.assertEqual(model['stateIni']['$r'], '0.8')
        self.assertEqual(model['parts']['Body']['shapeBindings'], {'Body': '$efmi_shape_body', 'Size': '$old'})
        self.assertEqual([t['id'] for t in panel['tabs']], ['outfit', 'material', 'shape'])
        items = [i for t in panel['tabs'] for g in t['groups'] for i in g['items']]
        rgb = next(i for i in items if i['type'] == 'color_rgb')
        self.assertEqual(rgb['vars'], ['$r', '$g', '$b'])
        self.assertEqual(rgb['defaults'], [1, 0.75, 0.25])
        self.assertEqual(rgb['max'], 2)
        alpha = next(i for i in items if i.get('variable') == '$opacity')
        self.assertEqual((alpha['min'], alpha['max'], alpha['label']), (0.1, 0.9, '透明度'))
        choice = next(i for i in items if i['type'] == 'choice')
        self.assertEqual((choice['keySection'], choice['default']), ('KeyLook', 3))
        self.assertEqual([o['value'] for o in choice['options']], [1, 3, 7])
        self.assertCountEqual(next(i['variables'] for i in items if i['type'] == 'reset'),
                              ['$r', '$g', '$b', '$opacity', '$look', '$efmi_shape_body', '$old', '$coat'])

    def test_rgb_must_share_material_and_bounds(self):
        for body in (_rgb().replace('target=MaterialBody\ndo=target.color._BaseColor.g',
                                    'target=MaterialOther\ndo=target.color._BaseColor.g') + '[MaterialOther]\n',
                     _rgb().replace('max=2', 'max=3', 1)):
            with self.subTest(body=body):
                report = self.export(body)
                self.assertEqual((report['color_pickers'], report['sliders']), (0, 3))
                self.path.unlink()

    def test_no_interaction_or_only_one_switch_without_ui(self):
        self.assertEqual(self.export('[ParameterOnly]\nvariable=$read\nvalue=0\n', detected=True), {})
        self.assertEqual(self.export(self.keys), {})
        self.assertFalse(self.path.exists())
        self.assertEqual(self.export(self.keys, detected=True)['choices'], 1)

    def test_switch_identity_survives_reordering_and_dds_is_deduplicated(self):
        source_var = '$Skirt'
        target = '$switch_' + switch_control_id(self.root.name, source_var)
        data = np.zeros((600, 1200, 4), np.uint8)
        data[:] = [24, 67, 91, 190]
        for state in (3, 7):
            file = self.root / f'asset{state}.dds'
            file.write_bytes(rgba8_unorm_dds(data))
            self.assets.icons[('$skirt', state)] = file
        self.assets.background = file
        self.assets.uv['$skirt', 3] = (0.25, 0, 0.75, 1)
        summary = self.export('[KeyOther]\n$other=0,1\n' + self.keys.replace('$look', target),
                              switches=[{'variable': source_var}, {'variable': '$removed'}])
        self.assertEqual(summary['icon_count'], 1)
        self.assertEqual(summarize_export_health(self.out)['textures'], 0)
        panel = describe_package(self.out)['studioPanel']
        options = panel['tabs'][0]['groups'][0]['items'][1]['options']
        self.assertNotIn('icon', options[0])
        self.assertEqual(options[1]['uv'], [0.25, 0, 0.75, 1])
        self.assertEqual(options[1]['icon'], options[2]['icon'])
        with Image.open(self.out / options[1]['icon']) as image:
            self.assertEqual((image.format, image.size), ('PNG', (512, 256)))
            self.assertEqual(image.getpixel((50, 50)), (24, 67, 91, 190))
        with Image.open(self.out / panel['background']) as image:
            self.assertEqual(image.size, (1024, 512))

    def test_renumbered_negative_state_binds_original_image_and_actual_eff_value(self):
        name = '$outfit'
        var = '$switch_' + switch_control_id(self.root.name, name)
        image = self.root / 'removed.png'
        Image.new('RGBA', (8, 4), 'blue').save(image)
        self.assets.icons[name, -1] = image
        self.export(f'[KeyLook]\nkey=X\n{var}=2,0,1\n',
                    switches=[{'variable': name, 'values': [-1, 0, 1]}], detected=True)
        choice = describe_package(self.out)['studioPanel']['tabs'][0]['groups'][0]['items'][0]
        self.assertEqual([(o['value'], o['label'], 'icon' in o) for o in choice['options']],
                         [(2, '-1', True), (0, '0', False), (1, '1', False)])

    def test_out_of_tree_images_and_escaped_references_are_not_read(self):
        external = self.out.parent / 'outside.png'
        Image.new('RGBA', (5, 5)).save(external)
        self.assets.background = external
        self.assets.icons['$look', 1] = external
        self.export(self.keys, detected=True)
        self.assertFalse((self.out / 'ui').exists())
        panel = describe_package(self.out)['studioPanel']
        self.assertNotIn('background', panel)
        for image in ('ui/../../outside.png', 'ui/../mod.ini', '/outside.png', 'ui/not-found.jpg',
                      'C:\\outside.jpg', 'ui/a:b.png', 'ui\\x.png', 'https://example.com/i.png'):
            with self.subTest(image=image):
                self.path.write_text(json.dumps(dict(panel, background=image)))
                self.assertNotIn('studioPanel', describe_package(self.out))
        (self.out / 'ui').mkdir()
        try:
            (self.out / 'ui/link.png').symlink_to(external)
        except OSError:
            self.skipTest('symlink unavailable')
        self.path.write_text(json.dumps(dict(panel, background='ui/link.png')))
        self.assertNotIn('studioPanel', describe_package(self.out))

    def test_malformed_stale_and_executable_sidecars_fall_back_to_keys(self):
        self.export(self.keys, detected=True)
        raw = self.path.read_text(encoding='utf-8')
        for invalid in ('{', ' ' * (MAX_BYTES+1), raw.replace('"version": 1', '"version": 2'),
                        raw.replace('$look', '$missing'), raw.replace('"default": 3', '"default": false'),
                        raw.replace('"value": 7', '"value": 8'), raw.replace('"value": 1', '"value": NaN'),
                        raw.replace('"tabs":', '"script": "do", "tabs":'),
                        raw.replace('"tabs":', '"tabs": [], "tabs":')):
            self.path.write_text(invalid, encoding='utf-8')
            model = describe_package(self.out)
            self.assertNotIn('studioPanel', model)
            self.assertEqual(model['keySwitches'][0]['variable'], '$look')

    def test_runtime_stage_and_settings_survive_saving_rgb_and_interpolated_shape(self):
        self.ini.write_text(self.header + _rgb() + '[MeshA]\npath=a.effres\n[PartBody]\nmesh=MeshA\n')
        bind_interpolated_channels(self.out, {'Size'}, lambda path: {'blend_channels': [('Size',)]})
        export_studio_panel(self.out, self.root, [], {})
        model = describe_package(self.out)
        self.assertTrue(model['constants']['$efmi_shape_size']['persist'])
        self.assertEqual(model['parts']['Body']['shapeBindings']['Size'], '$efmi_shape_size')
        prefs = self.out / 'state.ini'
        prefs.write_text('; EFF Mod ID: Appearance_INSTANCE_' + 'a'*64 + '\n[Values]\n$g=0.6\n'
                         '[Settings]\nkey_switch_enabled=0\n[Stage]\nmode=free\naudio_volume=0.5\n')
        self.assertEqual(describe_package(self.out)['stateIni'], {'$g': '0.6'})
        registry = {}
        register(registry)
        registry['viewer.saveState'](None, {'packageDir': str(self.out), 'variables': {
            'r': 1.5, '$g': 0.2, 'b': 0.3, 'efmi_shape_size': 0.625,
        }})
        self.assertIn('[Settings]\nkey_switch_enabled=0\n[Stage]\nmode=free\naudio_volume=0.5', prefs.read_text())
        self.assertEqual(describe_package(self.out)['stateIni'], {
            '$r': '1.5', '$g': '0.2', '$b': '0.3', '$efmi_shape_size': '0.625',
        })
        mirror = self.out / 'studio_preferences.json'
        self.assertEqual(json.loads(mirror.read_bytes())['values']['$efmi_shape_size'], 0.625)
        prefs.unlink()
        self.assertEqual(describe_package(self.out)['stateIni']['$g'], '0.2')
        prefs.write_text('[Values]\n$g=0.4\n')
        self.assertEqual(describe_package(self.out)['stateIni'], {'$g': '0.4'})
        mirror.write_text('{"version":1,"modId":"Other","values":{"$g":0.1}}')
        prefs.unlink()
        self.assertIsNone(describe_package(self.out)['stateIni'])
        prefs.write_text('; EFF Mod ID: Other\n[Values]\n$r=2\n')
        self.assertIsNone(describe_package(self.out)['stateIni'])

    def test_publication_targets_only_surviving_generated_key(self):
        token = switch_control_id(self.root.name, '$outfit')
        self.ini.write_text(self.header + f'[KeyLook]\n$switch_{token}=0,1,2\n'
                            f'[Parameter_switch_{token}]\nvariable=$switch_{token}\ntype=int\ndefault=0\n'
                            '[Parameter_switch_private]\nvariable=$switch_private\npublic=false\n')
        apply_ini_rules(self.out, mod_root=self.root, material_reports=[], material_ids={},
                        switch_info=[{'variable': '$outfit'}, {'variable': '$deleted'}])
        sections = parse_package_ini(self.ini)
        self.assertEqual(sections['Parameter_switch_'+token]['public'], 'true')
        self.assertEqual(sections['Parameter_switch_private']['public'], 'false')
        self.assertEqual(len([s for s in sections if s.startswith('Parameter')]), 2)

    def test_panel_diagnostics_merge_only_panel_rows_and_keep_paths_and_coverage(self):
        panel = {
            'path': PANEL_FILE, 'widget_count': 2, 'control_count': 4, 'canvas_hotspots': 1,
            'canvas_variants': 1, 'canvas_control_count': 4,
            'variant_layouts': [{'variable': '$look', 'value': 1, 'hotspots': 1, 'widgets': 1}],
            'canvas_shaders': ['ui/draw.hlsl'], 'timed_shaders': {'ui/clock.hlsl': ['x88']},
            'scroll_inputs': ['$wheel_scroll'], 'layout_transitions': ['$open_t'],
        }
        rows = [dict(draw_name=path, tier='unsupported', capability='ui_panel', evidence=[path + ':proof'])
                for path in ('ui/draw.hlsl', 'ui/clock.hlsl', 'help/draw.hlsl')]
        rows.insert(1, {'draw_name': 'shirt', 'tier': 'unsupported', 'capability': 'other'})
        report = {'name': 'effect_diagnostics', 'enabled': True, 'applied': [],
                  'evidence': {'diagnostics': rows, 'diagnostic_count': 4, 'shader_count': 4}}
        draws = [dict(row) for row in rows]
        reconcile_studio_panel([report], draws, panel)
        ui, other = report['diagnostics']
        self.assertEqual(report['diagnostics'], draws)
        self.assertEqual(other['draw_name'], 'shirt')
        self.assertEqual(report['evidence']['diagnostic_count'], 2)
        self.assertEqual(report['evidence']['shader_count'], 4)
        self.assertEqual(report['evidence']['tier_counts'], {'approximate': 1, 'unsupported': 1})
        self.assertEqual(len(report['warnings']), 1)
        self.assertIn('Conditional layouts', ui['effect_summary'])
        self.assertIn('4/4', ui['applied_fallback'])
        self.assertIn('ui/clock.hlsl', ui['what_is_lost'])
        self.assertIn('help/draw.hlsl', ui['what_is_lost'])
        self.assertNotIn('ui/draw.hlsl', ui['what_is_lost'])
        self.assertIn('scroll=$wheel_scroll', ui['evidence'])
        self.assertIn('transition=$open_t', ui['evidence'])
        for path in ('ui/draw.hlsl', 'ui/clock.hlsl', 'help/draw.hlsl'):
            self.assertIn('shader=' + path, ui['evidence'])
            self.assertIn(path + ':proof', ui['evidence'])

    def test_disabled_panel_is_info_without_feature_badge(self):
        rows = [{'capability': 'ui_panel', 'tier': 'unsupported', 'applied_fallback': 'omit'}]
        report = {'name': 'effect_diagnostics', 'enabled': True, 'applied': [], 'evidence': {'diagnostics': rows}}
        diagnostics = []
        reconcile_studio_panel([report], diagnostics, {'disabled': True})
        path = self.out / 'disabled-conversion-report.json'
        path.write_text(json.dumps({
            'studio_panel': {'disabled': True}, 'effect_diagnostics': diagnostics, 'adapters': [report],
        }), encoding='utf-8')
        summary = build_conversion_summary(status='done', artifacts={'reports': str(path)})
        self.assertFalse(any(b['id'] == 'studio_panel' for b in summary['features']))
        self.assertEqual([(d['tier'], d['severity']) for d in summary['diagnostics']], [('disabled', 'info')])
        self.assertEqual(summary['warningCount'], 0)
        self.assertEqual(summary['adapters'][0]['status'], 'skipped')

    def test_only_an_emitted_panel_upgrades_ui_diagnostics_and_badge(self):
        rows = [{'capability': 'ui_panel', 'tier': 'unsupported', 'applied_fallback': 'omit'},
                {'capability': 'other', 'tier': 'unsupported'}]
        report = {'name': 'effect_diagnostics', 'enabled': True, 'applied': [], 'evidence': {'diagnostics': rows}}
        reconcile_studio_panel([report], [], {})
        self.assertEqual(rows[0]['tier'], 'unsupported')
        stats = self.export(self.keys, detected=True)
        reconcile_studio_panel([report], [], stats)
        self.assertEqual(report['evidence']['tier_counts'], {'approximate': 1, 'unsupported': 1})
        self.assertIn(PANEL_FILE, rows[0]['applied_fallback'])
        self.assertIn('Flow layout fallback', rows[0]['effect_summary'])
        self.assertNotRegex(rows[0]['what_is_lost'], r'(?i)animat|transition|scroll|timed')
        self.assertEqual(len(report['warnings']), 1)
        path = self.out / 'demo-conversion-report.json'
        path.write_text(json.dumps({'studio_panel': stats}))
        summary = build_conversion_summary(status='done', artifacts={'reports': str(path)})
        self.assertEqual(next(b['count'] for b in summary['features'] if b['id']=='studio_panel'), 1)
