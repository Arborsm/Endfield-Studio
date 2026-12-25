"""The optional authored layout must never weaken or replace v1 validation."""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from studio.core.studio_panel import MAX_IMAGES, MAX_ITEMS, PANEL_FILE, load_panel, panel_controls, validate_panel


class StudioCanvasTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.package = Path(temp.name)
        self.sidecar = self.package / PANEL_FILE
        (self.package / 'ui').mkdir()
        for name in ('flow.jpg', 'bg.png', 'atlas.png'):
            (self.package / 'ui' / name).write_bytes(b'asset')
        self.sections = {
            'KeyStyle': {'key': 'F6', '$style': '-1,0,0.5'},
            'Constants': {'persist $style': '0'},
            'ParameterHat': {'variable': '$hat', 'public': 'true', 'type': 'bool'},
            'ParameterPrivate': {'variable': '$private', 'public': 'false'},
            'ParameterDerived': {'variable': '$derived', 'public': 'true', 'value': '$r*2'},
            **{f'Parameter{name}': {'variable': f'${name}', 'public': 'true', 'default': '1', 'max': '2'}
               for name in ('r', 'g', 'b', 'size')},
        }
        # Legacy UV is an endpoint pair. The same atlas on canvas uses extents.
        choice = {'id': 'style', 'type': 'choice', 'variable': '$style', 'label': 'Style',
                  'keySection': 'KeyStyle', 'default': 0, 'options': [
                      {'value': -1, 'label': 'Off'}, {'value': 0, 'label': 'Default'},
                      {'value': 0.5, 'label': 'Alt', 'icon': 'ui/flow.jpg', 'uv': [0.6, 0, 1, 1]},
                  ]}
        group = {'id': 'styles', 'label': 'Styles', 'items': [choice]}
        self.flow = {'version': 1, 'sourceKind': 'efmi_ui_panel', 'title': 'Appearance',
                     'tabs': [{'id': 'main', 'label': 'Main', 'groups': [group]}]}
        self.layer = {'id': 'background', 'kind': 'image', 'image': 'ui/bg.png',
                      'rect': [-0.25, 0, 1.5, 1], 'uv': [0.6, 0, 0.4, 1], 'zOrder': -2, 'opacity': 0.8}
        self.spot = {'id': 'slot', 'variable': '$style', 'label': 'Style', 'keySection': 'KeyStyle',
                     'values': [0.5, -1, 0], 'default': 0, 'offValue': -1, 'rect': [0, 0, 0.5, 0.5],
                     'icon': 'ui/atlas.png', 'iconRect': [0.1, 0.1, 0.3, 0.3], 'uv': [0.6, 0, 0.4, 1],
                     'hoverImage': 'ui/atlas.png', 'slotImage': 'ui/bg.png',
                     'stateIcons': {'5e-1': {'image': 'ui/atlas.png', 'uv': [0, 0.5, 1, 0.5]}},
                     'valueLabels': {'-1': 'Off', '0': 'Default', '0.5': 'Alt'}}
        self.slider = {'id': 'size', 'type': 'slider', 'label': 'Size', 'variable': '$size',
                       'rect': [0.5, 0, 0.5, 0.1], 'min': 0, 'max': 2, 'default': 1,
                       'trackImage': 'ui/atlas.png'}
        self.rgb = {'id': 'tint', 'type': 'color_rgb', 'label': 'Tint', 'vars': ['$r', '$g', '$b'],
                    'rect': [0.5, 0.1, 0.4, 0.9], 'hueRect': [0.9, 0.1, 0.1, 0.9],
                    'min': 0, 'max': 2, 'defaults': [1, 1, 1]}
        self.canvas = {'width': 1600, 'height': 800, 'aspectRatio': 2, 'layers': [self.layer],
                       'hotspots': [self.spot], 'widgets': [self.slider, self.rgb]}

    def load(self, canvas):
        self.sidecar.write_text(json.dumps({'canvas': canvas, **self.flow}), encoding='utf-8')
        return load_panel(self.package, self.sections)

    def test_geometry_conventions_and_minimum_viable_layout(self):
        self.assertEqual(self.load(self.canvas), dict(self.flow, canvas=self.canvas))
        del self.canvas['widgets']
        self.assertEqual(self.load(self.canvas)['canvas'], self.canvas)
        self.canvas['layers'] = []
        self.assertEqual(self.load(self.canvas), self.flow)
        self.canvas['widgets'] = [dict(self.slider, step=0.01)]
        self.assertEqual(self.load(self.canvas)['canvas'], self.canvas)
        self.canvas['widgets'] = []
        self.canvas['hotspots'].append({'id': 'hat', 'rect': [0.5, 0, 0.5, 0.5], 'variable': '$hat',
                                        'values': [0, 1], 'default': 0, 'label': 'Hat'})
        self.assertEqual(self.load(self.canvas)['canvas'], self.canvas)
        self.canvas['hotspots'][1]['id'] = 'slot'
        self.assertEqual(self.load(self.canvas), self.flow)

    def test_variants_share_one_finite_selector_and_validate_each_layout(self):
        variant = {'variable': '$style', 'value': 0.5, 'canvas': self.canvas}
        valid = dict(self.canvas, variants=[variant, dict(variant, value=-1)])
        self.assertEqual(self.load(valid)['canvas'], valid)
        unsafe = dict(self.canvas, layers=[dict(self.layer, image='ui/../outside.png')])
        for variants in ([variant, variant], [dict(variant, value=0)], [dict(variant, value=2)],
                         [dict(variant, variable='$size')], [variant, dict(variant, variable='$hat', value=1)],
                         [dict(variant, canvas=valid)], [dict(variant, canvas=unsafe)]):
            self.assertEqual(self.load(dict(self.canvas, variants=variants)), self.flow)

    def test_bad_geometry_and_structural_limits_retain_flow(self):
        for key, bad in (
            ('width', [0, -2, 16385, 1600.0, '1600', True]), ('height', [None, False, 800.5]),
            ('aspectRatio', [float('inf'), float('nan'), -1, 1.97, 2.03, '2']),
            ('hotspots', [[], {}, [None]]), ('widgets', [None, [self.slider, self.slider]]),
            ('layers', [[self.layer, self.layer], [dict(self.layer, kind='script')]]),
        ):
            for value in bad:
                with self.subTest(key=key, value=value):
                    self.assertEqual(self.load({**self.canvas, key: value}), self.flow)
        for node, key in ((self.layer, 'rect'), (self.spot, 'rect'), (self.spot, 'iconRect'),
                          (self.slider, 'rect'), (self.rgb, 'hueRect')):
            for rect in ([0, 0, 1], [-0.26, 0, 1, 1], [0, 0.5, 1, 0.76], [0, 0, 0, 1],
                         [True, 0, 0.1, 1], [0, 0, 1, -0.5], [0, 0, float('nan'), 1]):
                with self.subTest(key=key, rect=rect):
                    original, node[key] = node[key], rect
                    self.assertEqual(self.load(self.canvas), self.flow)
                    node[key] = original
        for kind in ('layers', 'hotspots', 'widgets'):
            many = [dict(self.canvas[kind][0], id=str(i)) for i in range(MAX_ITEMS + 1)]
            with self.subTest(kind=kind):
                self.assertEqual(self.load(dict(self.canvas, **{kind: many})), self.flow)
                many.pop()
                self.assertEqual(self.load(dict(self.canvas, **{kind: many}))['canvas'][kind], many)

    def test_only_writable_matching_domains_and_numeric_states(self):
        for node, changes in (
            (self.layer, [dict(opacity=1.01), dict(zOrder=1.5), dict(uv=[0.6, 0, 1, 1])]),
            (self.spot, [dict(variable='$removed'), dict(keySection='KeyMissing'), dict(default=-1),
                         dict(values=[0.5, 0, 0]), dict(values=[0.5, 0]), dict(offValue=False),
                         dict(offValue=1), dict(values=[0.5, False, -1]), dict(uv=[0, 0, 1.01, 1]),
                         dict(stateIcons={'2': {'image': 'ui/bg.png'}}),
                         dict(stateIcons={'0': {'image': 'ui/bg.png', 'uv': [0, 1, 1, 1]}}),
                         dict(valueLabels={'0.5': 'One', '5e-1': 'Two'}), dict(valueLabels={'0': 0}),
                         dict(valueLabels={'NaN': 'Off'}), dict(valueLabels={' 0': 'Default'}),
                         dict(script='run')]),
            (self.slider, [dict(variable='$private'), dict(variable='$derived'), dict(variable='$hat'),
                           dict(default=0), dict(step=0), dict(max=3), dict(type='toggle')]),
            (self.rgb, [dict(vars=['$r', '$g', '$r']), dict(vars=['$r', '$g', '$style']),
                        dict(defaults=[1, 1, 0]), dict(min=-1), dict(type='script')]),
        ):
            for change in changes:
                with self.subTest(change=change):
                    saved = node.copy()
                    node.update(change)
                    self.assertEqual(self.load(self.canvas), self.flow)
                    node.clear()
                    node.update(saved)
        self.sections['Parameterg']['type'] = 'int'
        self.assertEqual(self.load(self.canvas), self.flow)

    def test_all_canvas_images_share_sandbox_and_budget_with_flow(self):
        outside = self.package / 'outside.png'
        outside.write_bytes(b'outside')
        for node, key in ((self.layer, 'image'), (self.spot, 'icon'), (self.spot, 'slotImage'),
                          (self.spot, 'hoverImage'), (self.spot['stateIcons']['5e-1'], 'image'),
                          (self.slider, 'trackImage')):
            with self.subTest(key=key):
                original, node[key] = node[key], 'ui/../outside.png'
                self.assertEqual(self.load(self.canvas), self.flow)
                node[key] = original
        layers = []
        for i in range(MAX_IMAGES - 2):
            rel = f'ui/{i}.png'
            (self.package / rel).write_bytes(b'asset')
            layers.append(dict(self.layer, id=str(i), image=rel))
        self.canvas['layers'] = layers
        self.assertEqual(self.load(self.canvas), self.flow)
        layers.pop()
        self.assertEqual(self.load(self.canvas)['canvas'], self.canvas)
        link = self.package / 'ui' / 'link.png'
        try:
            link.symlink_to(outside)
        except OSError:
            self.skipTest('symlink unavailable')
        layers[0]['image'] = 'ui/link.png'
        self.assertEqual(self.load(self.canvas), self.flow)

    def test_invalid_canvas_is_removed_at_validation_not_only_on_read(self):
        panel = dict(self.flow, canvas=deepcopy(self.canvas))
        del panel['canvas']['hotspots'][0]['variable']
        validate_panel(panel, self.package, panel_controls(self.sections))
        self.assertEqual(panel, self.flow)
        self.load(self.canvas)
        raw = self.sidecar.read_text(encoding='utf-8')
        self.sidecar.write_text(raw.replace('"width":', '"width": 1600, "width":'), encoding='utf-8')
        self.assertEqual(load_panel(self.package, self.sections), self.flow)
        self.sidecar.write_text(raw.replace('"version":', '"version": 1, "version":'), encoding='utf-8')
        self.assertIsNone(load_panel(self.package, self.sections))
        self.flow['tabs'][0]['groups'][0]['items'][0]['options'][2]['uv'] = [0.6, 0, 0.4, 1]
        self.assertIsNone(self.load(self.canvas))
