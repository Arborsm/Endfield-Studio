"""Studio panel v1: validate presentation against actual EFF controls, never scripts."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import json
import math
from pathlib import Path
import re
from typing import Any

PANEL_FILE = 'studio_panel.json'
MAX_BYTES = 512 * 1024
MAX_IMAGES = 128
MAX_ITEMS = 256
MAX_OPTIONS = 128
MAX_VARIANTS = 16
_VAR = re.compile(r'\$[A-Za-z_][A-Za-z_0-9]*')
_STATE_KEY = re.compile(r'-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?')


@dataclass(frozen=True)
class Control:
    variable: str
    label: str
    default: float
    key: str = ''
    values: tuple[float, ...] = ()
    minimum: float = 0
    maximum: float = 1
    integer: bool = False
    shape: bool = False


def _number(value: str) -> float:
    if value.lower() in ('true', 'false'):
        return int(value.lower() == 'true')
    return float(value)


def panel_controls(sections: dict[str, dict[str, str]]) -> dict[str, Control]:
    """One writable control per variable. A Key cycle owns its Parameter's domain."""
    constants = {k.removeprefix('persist ').strip(): v for k, v in sections.get('Constants', {}).items()}
    parameters = {}
    labels = {}
    shapes = {}
    keys = {}
    for name, fields in sections.items():
        var = fields.get('variable', '')
        if name.startswith('Key') and fields.get('type', 'cycle').lower() == 'cycle':
            for key in fields:
                if _VAR.fullmatch(key):
                    keys.setdefault(key, (name, fields))
        elif name.startswith('Parameter'):
            parameters[var] = fields
        elif name.startswith('UI') and fields.get('label'):
            labels[var] = fields['label']
        elif name.startswith('ShapeControl') or re.fullmatch(r'Control\d+', name):
            shapes[var or next((k for k in fields if k.startswith('$')), '')] = fields
    controls = {}
    for var in dict.fromkeys((*keys, *parameters, *shapes)):
        if not _VAR.fullmatch(var):
            continue
        param = parameters.get(var, {})
        if 'value' in param:
            continue
        fields = param or shapes.get(var, {})
        key, binding = keys.get(var, ('', {}))
        if not key and param and param.get('public', '').lower() not in ('1', 'true'):
            continue
        kind = fields.get('type', 'float').lower()
        label = labels.get(var) or binding.get('label') or fields.get('label') or var[1:]
        try:
            values = ()
            if key:
                values = tuple(dict.fromkeys(_number(x.strip()) for x in binding[var].split(',')))
                if not 2 <= len(values) <= MAX_OPTIONS or not all(map(math.isfinite, values)):
                    continue
            elif kind == 'bool':
                values = (0, 1)
            elif kind not in ('float', 'int'):
                continue
            fallback = str(values[0]) if values and not param else '0'
            default = _number(fields.get('default', constants.get(var, fallback)))
            low = float(fields.get('ui.min', fields.get('min', 0)))
            high = float(fields.get('ui.max', fields.get('max', max(1, default))))
        except ValueError:
            continue
        if (not all(map(math.isfinite, (default, low, high)))
                or (values and default not in values)
                or (not values and (low >= high or not low <= default <= high))):
            continue
        controls[var] = Control(var, label, default, key, values, low, high, kind == 'int',
                                var in shapes or var.startswith('$efmi_shape_'))
    return controls


def _require(condition: Any) -> None:
    if not condition:
        raise ValueError('invalid studio_panel v1')


def _text(value: object) -> bool:
    return (isinstance(value, str) and bool(value.strip()) and len(value.encode('utf-8')) <= 1024
            and all(ord(ch) >= 32 for ch in value))


def _finite(value: object) -> bool:
    return type(value) in (float, int) and math.isfinite(value)


def _children(parent: dict, key: str, maximum: int):
    children = parent[key]
    _require(isinstance(children, list) and 0 < len(children) <= maximum)
    ids = set()
    for node in children:
        _require(isinstance(node, dict) and _text(node['label']) and _text(node['id']) and node['id'] not in ids)
        ids.add(node['id'])
        yield node


def _range_control(item: dict, controls: dict[str, Control], *, canvas: bool) -> None:
    if item['type'] == 'slider':
        names, defaults = [item['variable']], [item['default']]
        if not canvas or 'step' in item:
            _require(_finite(item['step']) and item['step'] > 0)
    else:
        _require(item['type'] == 'color_rgb')
        names, defaults = item['vars'], item['defaults']
        _require(isinstance(names, list) and isinstance(defaults, list)
                 and len(set(names)) == len(names) == len(defaults) == 3)
    _require(_finite(item['min']) and _finite(item['max']) and math.isfinite(item['max'] - item['min']))
    for name, default in zip(names, defaults):
        ctrl = controls[name]
        _require(not ctrl.values and _finite(default) and default == ctrl.default
                 and item['min'] == ctrl.minimum and item['max'] == ctrl.maximum
                 and not (item['type'] == 'color_rgb' and ctrl.integer))


def _rect(rect: list, *, uv: bool = False) -> None:
    _require(isinstance(rect, list) and len(rect) == 4 and all(map(_finite, rect)))
    x, y, w, h = rect
    low, high = (0, 1) if uv else (-0.25, 1.25)
    _require(w > 0 and h > 0 and low <= x and low <= y and x + w <= high and y + h <= high)


def _canvas_nodes(nodes: list):
    _require(isinstance(nodes, list) and len(nodes) <= MAX_ITEMS)
    ids = set()
    for node in nodes:
        _require(isinstance(node, dict) and _text(node['id']) and node['id'] not in ids)
        ids.add(node['id'])
        _rect(node['rect'])
        if 'uv' in node:
            _rect(node['uv'], uv=True)
        yield node


def _states(mapping: dict, values: list):
    _require(isinstance(mapping, dict) and len(mapping) <= len(values))
    seen = set()
    for key, entry in mapping.items():
        _require(isinstance(key, str) and len(key) <= 1024 and _STATE_KEY.fullmatch(key))
        value = float(key)
        _require(value in values and value not in seen)
        seen.add(value)
        yield entry


def _canvas(canvas: dict, controls: dict[str, Control], image: Callable[[str], None], *, nested=False) -> None:
    fields = {'width', 'height', 'aspectRatio', 'layers', 'hotspots', 'widgets'}
    if not nested:
        fields.add('variants')
    _require(isinstance(canvas, dict) and canvas.keys() <= fields)
    w, h, ratio = canvas['width'], canvas['height'], canvas['aspectRatio']
    _require(type(w) is int and type(h) is int and 1 <= w <= 16384 and 1 <= h <= 16384
             and _finite(ratio) and 0.99 * (w / h) <= ratio <= 1.01 * (w / h))
    for layer in _canvas_nodes(canvas['layers']):
        _require(layer.keys() <= {'id', 'kind', 'image', 'rect', 'uv', 'opacity', 'zOrder'}
                 and layer['kind'] == 'image')
        image(layer['image'])
        opacity, z = layer.get('opacity', 1), layer.get('zOrder', 0)
        _require(_finite(opacity) and 0 <= opacity <= 1 and type(z) is int and -(2**31) <= z < 2**31)
    for spot in _canvas_nodes(canvas['hotspots']):
        _require(spot.keys() <= {'id', 'rect', 'variable', 'keySection', 'label', 'values', 'default',
                                 'offValue', 'slotImage', 'hoverImage', 'icon', 'iconRect', 'uv',
                                 'stateIcons', 'valueLabels'} and _text(spot['label']))
        ctrl = controls[spot['variable']]
        values = spot['values']
        _require(spot.get('keySection', '') == ctrl.key and _finite(spot['default'])
                 and spot['default'] == ctrl.default and isinstance(values, list)
                 and 2 <= len(values) == len(ctrl.values) <= MAX_OPTIONS and all(map(_finite, values))
                 and set(values) == set(ctrl.values))
        if 'offValue' in spot:
            _require(_finite(spot['offValue']) and spot['offValue'] in values)
        if 'iconRect' in spot:
            _rect(spot['iconRect'])
        for key in ('slotImage', 'hoverImage', 'icon'):
            if key in spot:
                image(spot[key])
        for icon in _states(spot.get('stateIcons', {}), values):
            _require(isinstance(icon, dict) and icon.keys() <= {'image', 'uv'})
            image(icon['image'])
            if 'uv' in icon:
                _rect(icon['uv'], uv=True)
        for label in _states(spot.get('valueLabels', {}), values):
            _require(_text(label))
    widgets = canvas.get('widgets', [])
    for widget in _canvas_nodes(widgets):
        _require(_text(widget['label']))
        extra = widget.keys() - {'id', 'type', 'label', 'rect', 'min', 'max'}
        if widget['type'] == 'slider':
            _require(extra <= {'variable', 'default', 'step', 'trackImage'})
            if 'trackImage' in widget:
                image(widget['trackImage'])
        else:
            _require(extra <= {'vars', 'defaults', 'hueRect'})
            if 'hueRect' in widget:
                _rect(widget['hueRect'])
        _range_control(widget, controls, canvas=True)
    _require(canvas['hotspots'] and (len(canvas['hotspots']) >= 2 or canvas['layers'] or widgets))
    if 'variants' in canvas:
        variants = canvas['variants']
        _require(isinstance(variants, list) and 0 < len(variants) <= MAX_VARIANTS)
        seen = set()
        for variant in variants:
            _require(isinstance(variant, dict) and variant.keys() == {'variable', 'value', 'canvas'})
            ctrl = controls[variant['variable']]
            value = variant['value']
            _require(ctrl.variable == variants[0]['variable'] and _finite(value) and value in ctrl.values
                     and value != ctrl.default and value not in seen)
            seen.add(value)
            _canvas(variant['canvas'], controls, image, nested=True)


def validate_panel(panel: dict, package: Path, controls: dict[str, Control]) -> None:
    """Reject invalid v1 panels; remove only a broken optional layout in place."""
    _require(isinstance(panel, dict) and panel.keys() <= {
        'version', 'title', 'sourceKind', 'tabs', 'background', 'canvas',
    })
    _require(type(panel['version']) is int and panel['version'] == 1
             and panel['sourceKind'] == 'efmi_ui_panel' and _text(panel['title']))
    images: set[str] = set()
    root = package.resolve()

    def image(rel: str) -> None:
        _require(_text(rel) and rel.startswith('ui/') and not any(c in rel for c in ':\\<>"|?*')
                 and all(part and not part.endswith(('.', ' ')) for part in rel.split('/'))
                 and Path(rel).suffix.lower() in ('.png', '.jpg', '.jpeg'))
        if rel not in images:
            path = root / rel
            _require(len(images) < MAX_IMAGES and path.resolve() == path and path.is_file())
            images.add(rel)

    if 'background' in panel:
        image(panel['background'])
    groups = items = widgets = 0
    for tab in _children(panel, 'tabs', 16):
        _require(tab.keys() == {'id', 'label', 'groups'})
        for group in _children(tab, 'groups', 64):
            groups += 1
            _require(groups <= 64 and group.keys() == {'id', 'label', 'items'})
            for item in _children(group, 'items', MAX_ITEMS):
                items += 1
                _require(items <= MAX_ITEMS)
                kind = item['type']
                extra = item.keys() - {'id', 'type', 'label'}
                if kind == 'reset':
                    names = item['variables']
                    _require(extra == {'variables'} and isinstance(names, list) and 0 < len(names) <= MAX_ITEMS
                             and len(set(names)) == len(names) and all(v in controls for v in names))
                    continue
                widgets += 1
                if kind in ('toggle', 'choice'):
                    ctrl = controls[item['variable']]
                    _require(item.get('keySection', '') == ctrl.key and _finite(item['default'])
                             and item['default'] == ctrl.default)
                    extra -= {'variable', 'default', 'keySection'}
                    if kind == 'toggle':
                        _require(extra <= {'onValue', 'offValue', 'icon'})
                        values = [item['onValue'], item['offValue']]
                        if 'icon' in item:
                            image(item['icon'])
                    else:
                        options = item['options']
                        _require(ctrl.key and extra == {'options'} and isinstance(options, list)
                                 and 2 <= len(options) <= MAX_OPTIONS)
                        values = []
                        for opt in options:
                            _require(isinstance(opt, dict) and opt.keys() <= {'value', 'label', 'icon', 'uv'}
                                     and _text(opt['label']))
                            values.append(opt['value'])
                            if 'icon' in opt:
                                image(opt['icon'])
                            if 'uv' in opt:
                                uv = opt['uv']
                                _require('icon' in opt and isinstance(uv, list) and len(uv) == 4
                                         and all(map(_finite, uv)) and 0 <= uv[0] < uv[2] <= 1
                                         and 0 <= uv[1] < uv[3] <= 1)
                    _require(all(map(_finite, values)) and len(values) == len(ctrl.values)
                             and set(values) == set(ctrl.values))
                else:
                    if kind == 'slider':
                        _require(extra == {'variable', 'min', 'max', 'step', 'default'})
                    else:
                        _require(extra == {'vars', 'min', 'max', 'defaults'})
                    _range_control(item, controls, canvas=False)
    _require(widgets)
    if 'canvas' in panel:
        try:
            _canvas(panel['canvas'], controls, image)
        except (OSError, ValueError, KeyError, TypeError, OverflowError, RuntimeError):
            # Flow is validated first so an oversized or unsafe layout can never
            # consume its image budget or invalidate its EFF controls.
            del panel['canvas']


def _unique_fields(pairs: list) -> dict | None:
    # Defer duplicate-field rejection to the containing schema. Every object
    # is required to be a dict, so a duplicate inside canvas fails only there.
    obj = dict(pairs)
    return obj if len(obj) == len(pairs) else None


def load_panel(package: Path, sections: dict[str, dict[str, str]]) -> dict | None:
    path = package / PANEL_FILE
    try:
        if not path.is_file() or path.is_symlink() or path.stat().st_size > MAX_BYTES:
            return None
        with path.open('rb') as stream:
            raw = stream.read(MAX_BYTES + 1)
        _require(len(raw) <= MAX_BYTES)
        panel = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique_fields)
        validate_panel(panel, package, panel_controls(sections))
        return panel
    except (OSError, ValueError, KeyError, TypeError, OverflowError, RuntimeError):
        return None
