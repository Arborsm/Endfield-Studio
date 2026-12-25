"""Build the optional Studio panel from the *final*, pruned EFF control program."""
from __future__ import annotations

from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import struct
from typing import Any
import zlib

import numpy as np

from studio.core.effkeys import switch_control_id
from studio.core.studio_panel import (
    Control, MAX_BYTES, MAX_IMAGES, MAX_ITEMS, PANEL_FILE, panel_controls, validate_panel,
)
from studio.pipeline.blender.export.effect_bake import _bilinear_resize
from studio.pipeline.blender.export.panel_canvas import build_canvas, control_title
from studio.pipeline.blender.export.textures import _decode_rgba, _texture_dimensions
from studio.pipeline.efmi.ui_panel_extract import extract_ui_panel
from studio.viewer.package_descriptor import _viewer_bindings, parse_package_ini


def _png(rgba: np.ndarray) -> bytes:
    """Blender's embedded Python has NumPy and zlib but needn't have Pillow."""
    def chunk(kind: bytes, payload: bytes) -> bytes:
        return (struct.pack('>I', len(payload)) + kind + payload
                + struct.pack('>I', zlib.crc32(payload, zlib.crc32(kind))))

    h, w = rgba.shape[:2]
    rows = np.empty((h, w * 4 + 1), dtype=np.uint8)
    rows[:, 0] = 0
    rows[:, 1:] = rgba.reshape(h, -1)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 6, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(rows, 4)) + chunk(b'IEND', b''))


class _Images:
    def __init__(self, root: Path, out: Path):
        self.root = root.resolve()
        self.out = out.resolve()
        self.cache = {}
        self.files: set[str] = set()

    def add(self, source: Path | None, limit: int = 512, crop: tuple | None = None) -> str | None:
        if not source:
            return None
        key = (source, limit, crop)
        if key not in self.cache:
            self.cache[key] = self._store(source, limit, crop)
        return self.cache[key]

    def _store(self, source: Path, limit: int, crop: tuple | None) -> str | None:
        path = source.resolve()
        if (not path.is_relative_to(self.root) or not path.is_file()
                or path.suffix.lower() not in ('.dds', '.png', '.jpg', '.jpeg')
                or path.stat().st_size > 64 * 1024 * 1024):
            return None
        w, h = _texture_dimensions(path)
        if min(w, h) < 1 or max(w, h) > 8192 or w * h > 16_777_216:
            return None
        ext = path.suffix.lower()
        if not crop and max(w, h) <= limit and ext != '.dds' and path.stat().st_size <= 4 * 1024 * 1024:
            data = path.read_bytes()
            if not data.startswith((b'\x89PNG\r\n\x1a\n', b'\xff\xd8')):
                return None
            ext = '.png' if data.startswith(b'\x89') else '.jpg'
        else:
            rgba = _decode_rgba(path)
            if rgba is None:
                return None
            if crop:
                u, v, right, bottom = crop
                rgba = rgba[round(v*h):round(bottom*h), round(u*w):round(right*w)]
                h, w = rgba.shape[:2]
                if not h or not w:
                    return None
            if max(w, h) > limit:
                ratio = limit / max(w, h)
                rgba = np.rint(_bilinear_resize(rgba, max(1, round(h*ratio)), max(1, round(w*ratio)))).astype(np.uint8)
            data, ext = _png(rgba), '.png'
        rel = f'ui/{hashlib.sha256(data).hexdigest()[:24]}{ext}'
        if rel not in self.files:
            dest = self.out / rel
            if len(self.files) >= MAX_IMAGES or dest.resolve() != dest:
                return None
            dest.parent.mkdir(exist_ok=True)
            if dest.exists():
                if not dest.is_file() or dest.read_bytes() != data:
                    return None
            else:
                with dest.open('xb') as stream:
                    stream.write(data)
            self.files.add(rel)
        return rel


def _rgb_groups(sections: dict, controls: dict[str, Control]) -> list[tuple[str, str, str]]:
    """Pair only distinct channels co-driving one material, part and rule guard."""
    program = _viewer_bindings(sections).get('viewerBindings', {})
    triples = set()
    for bindings in program.get('materials', {}).values():
        channels = defaultdict(lambda: defaultdict(set))
        for binding in bindings:
            prop = binding['property']
            if prop not in ('_BaseColor.r', '_BaseColor.g', '_BaseColor.b'):
                continue
            scope = (binding.get('part'), binding.get('when'))
            variables = re.findall(r'\$[A-Za-z_0-9]+', binding['value'])
            channels[scope][prop[-1]].update(variables)
        for group in channels.values():
            # A tint binding can also read a shared integer blend selector.
            # Other compound assignments still have ambiguous RGB inputs.
            for var in group['r'] & group['g'] & group['b']:
                if var in controls and controls[var].integer:
                    for c in 'rgb':
                        group[c].discard(var)
            if not all(len(group[c]) == 1 for c in 'rgb'):
                continue
            triple = tuple(next(iter(group[c])) for c in 'rgb')
            if len(set(triple)) != 3 or not all(k in controls for k in triple):
                continue
            rgb = [controls[k] for k in triple]
            if any(c.integer or c.values or c.shape for c in rgb):
                continue
            if len({(c.minimum, c.maximum) for c in rgb}) == 1:
                triples.add(triple)
    used = Counter(name for triple in triples for name in triple)
    return [triple for triple in sorted(triples) if all(used[k] == 1 for k in triple)]


def _icon_sources(assets, root: Path, switches: list[dict], variables: dict[str, str]) -> dict[str, str]:
    by_leaf = defaultdict(set)
    names = {v for v, _ in assets.icons}
    for frame in assets.frames:
        names.update(v for vs in frame.slots.values() for v in vs)
        names.update(d.variable for d in frame.draws if d.variable)
        names.update(frame.selectors)
        names.update(frame.dispatch_targets)
    for var in names:
        by_leaf[var.rsplit('\\', 1)[-1].lstrip('$')].add(var)
    mapping = {target: src for src, target in variables.items() if src.casefold() != target.casefold()}
    for sw in switches:
        name = sw['variable']
        mapping['$switch_' + switch_control_id(root.name, name)] = name
    sources = {}
    for target, source in mapping.items():
        source = source.casefold()
        candidates = by_leaf[source.rsplit('\\', 1)[-1].lstrip('$')]
        if source in candidates:
            sources[target] = source
        elif len(candidates) == 1 and '\\' not in source:
            sources[target] = next(iter(candidates))
    return sources


def export_studio_panel(
    out: Path, mod_root: Path, switches: list[dict], variables: dict[str, str], *, detected: bool = False,
) -> dict[str, Any]:
    sections = parse_package_ini(out / 'mod.ini')
    controls = panel_controls(sections)
    if not controls or len(controls) >= MAX_ITEMS:
        return {}
    assets = extract_ui_panel(mod_root)
    if not (detected or assets.detected or len(controls) >= 2 or any(not c.values for c in controls.values())):
        return {}
    images = _Images(mod_root, out)
    sources = _icon_sources(assets, mod_root, switches, variables)
    # EFF_Blender.switch_state_values replaces negative IDs with unused
    # nonnegative values, preserving the state collection order. Bind by the
    # stable variable ID first, then translate *within* that exact cycle.
    authored = {}
    for sw in switches:
        target = '$switch_' + switch_control_id(mod_root.name, sw['variable'])
        domain = sw.get('float_values') or sw.get('values')
        if domain and target in controls and len(domain) == len(controls[target].values):
            authored[target] = dict(zip(controls[target].values, domain))
    groups = {'outfit': [], 'material': [], 'shape': []}
    paired = set()
    for triple in _rgb_groups(sections, controls):
        ctrl = controls[triple[0]]
        groups['material'].append({
            'type': 'color_rgb', 'id': f'rgb_{len(paired) // 3}',
            'label': re.sub(r'\s+[Rr]$', '', ctrl.label), 'vars': list(triple),
            'defaults': [controls[v].default for v in triple], 'min': ctrl.minimum, 'max': ctrl.maximum,
        })
        paired.update(triple)
    icons = set()
    atlases = {source for source, _ in assets.uv}
    for index, (var, ctrl) in enumerate(controls.items()):
        if var in paired:
            continue
        source = sources.get(var, var.casefold())
        label = control_title(ctrl.label, source, assets.icons.get((source, None)))
        item = {'id': f'control_{index}', 'label': label, 'variable': var, 'default': ctrl.default}
        if ctrl.values:
            if ctrl.key:
                item['keySection'] = ctrl.key
            original = authored.get(var, {})
            if len(ctrl.values) == 2:
                off, on = sorted(ctrl.values, key=lambda n: original.get(n, n))
                # Inverted switches can explicitly draw every part at 0, not 1.
                active = set().union(*(f.visible.get(source, ()) for f in assets.frames))
                if active == {original.get(off, off)} and original.get(off, off) == 0:
                    off, on = on, off
                item.update(type='toggle', offValue=off, onValue=on)
                for state in (None, original.get(on, on), original.get(off, off)):
                    key = source, state
                    img = images.add(assets.icons.get(key), 256, crop=assets.uv.get(key))
                    if img:
                        item['icon'] = img
                        icons.add(img)
                        break
            else:
                options = []
                for value in ctrl.values:
                    state = original.get(value, value)
                    option = {'value': value, 'label': f'{state:g}'}
                    key = (source, state) if (source, state) in assets.icons else (source, None)
                    img = images.add(assets.icons.get(key), 512 if source in atlases else 256)
                    if img:
                        option['icon'] = img
                        icons.add(img)
                        if key in assets.uv:
                            option['uv'] = list(assets.uv[key])
                    options.append(option)
                item.update(type='choice', options=options)
            groups['outfit'].append(item)
        else:
            step = 1 if ctrl.integer else min(0.01, (ctrl.maximum - ctrl.minimum) / 100)
            item.update(type='slider', min=ctrl.minimum, max=ctrl.maximum, step=step)
            groups['shape' if ctrl.shape else 'material'].append(item)

    canvas, canvas_shaders = build_canvas(assets, images, groups, sources, authored, variables, controls)
    labels = {'outfit': '服装切换', 'material': '调色与材质', 'shape': '形态控制'}
    tabs = []
    counts = Counter(item['type'] for items in groups.values() for item in items)
    for name, items in groups.items():
        if not items:
            continue
        tabs.append({'id': name, 'label': labels[name], 'groups': [
            {'id': name, 'label': labels[name], 'items': items},
        ]})
    tabs[0]['groups'][0]['items'].append({
        'type': 'reset', 'id': 'reset_all', 'label': '恢复默认', 'variables': list(controls),
    })
    panel = {'version': 1, 'title': mod_root.name, 'sourceKind': 'efmi_ui_panel', 'tabs': tabs}
    bg = images.add(assets.background, 1024)
    if bg:
        panel['background'] = bg
    if canvas:
        panel['canvas'] = canvas
    validate_panel(panel, out, controls)
    data = (json.dumps(panel, ensure_ascii=False, allow_nan=False, indent=2) + '\n').encode('utf-8')
    # Never discard just a selector's alternate pages. Doing so would show
    # valid-looking controls that write to the wrong outfit after switching.
    if len(data) > MAX_BYTES and panel.get('canvas', {}).get('variants'):
        data = json.dumps(panel, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
    if len(data) > MAX_BYTES and panel.pop('canvas', None):
        data = (json.dumps(panel, ensure_ascii=False, allow_nan=False, indent=2) + '\n').encode('utf-8')
    if len(data) > MAX_BYTES:
        raise ValueError('studio_panel.json exceeds 512 KiB')
    with (out / PANEL_FILE).open('xb') as stream:
        stream.write(data)
    canvas = panel.get('canvas', {})
    variants = canvas.get('variants', [])
    # Count variables, not widgets: one color picker owns three writable
    # channels and the same selector can occur on every page.
    covered = set()
    for page in (canvas, *(v['canvas'] for v in variants)):
        for key in ('hotspots', 'widgets'):
            for item in page.get(key, ()):
                if 'variable' in item:
                    covered.add(item['variable'])
                else:
                    covered.update(item['vars'])
    evidence = assets.evidence
    root = mod_root.resolve()
    timed = {path.relative_to(root).as_posix(): sorted(lanes)
             for path, lanes in sorted(evidence.timed_shaders.items())}
    return {
        'widget_count': counts.total(), 'icon_count': len(icons), 'color_pickers': counts['color_rgb'],
        'sliders': counts['slider'], 'toggles': counts['toggle'], 'choices': counts['choice'],
        'background': bool(bg), 'control_count': len(controls), 'path': PANEL_FILE,
        'canvas_hotspots': len(canvas.get('hotspots', [])),
        'canvas_widgets': len(canvas.get('widgets', [])),
        'layout': 'original' if canvas else 'flow',
        'canvas_variants': len(variants),
        'variant_layouts': [
            {'variable': v['variable'], 'value': v['value'], 'hotspots': len(v['canvas']['hotspots']),
             'widgets': len(v['canvas']['widgets'])} for v in variants
        ],
        'canvas_control_count': len(covered), 'flow_only_controls': sorted(controls.keys() - covered),
        'source_paths': sorted(p.relative_to(root).as_posix() for p in evidence.paths),
        'canvas_shaders': sorted(p.relative_to(root).as_posix() for p in canvas_shaders) if canvas else [],
        'timed_shaders': timed, 'layout_transitions': sorted(evidence.transitions),
        'opening_stops': dict(sorted(evidence.open_stops.items())) if canvas else {},
        'scroll_inputs': sorted(evidence.scroll), 'page_inputs': sorted(evidence.pages),
    }
