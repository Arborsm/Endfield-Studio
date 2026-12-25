"""Translate a verified frame to package-relative Studio controls."""
from __future__ import annotations

from collections import defaultdict
import re

from studio.core.studio_panel import MAX_VARIANTS
from studio.pipeline.efmi.ui_canvas_eval import Rect, overlap


def control_title(label: str, source: str, image=None) -> str:
    """Keep author-facing text, not technical draw names or Blender suffixes."""
    raw = label.lstrip('$')
    if re.search(r'^LOD\d+\.', raw, re.I):
        raw = re.sub(r'^LOD\d+\.[\da-f]+-\d+-\d+\.', '', raw, flags=re.I)
        if image and not re.fullmatch(r'(?:item|icon|s)?\d+', image.stem, re.I):
            raw = image.stem.replace('_', ' ').title()
    if re.fullmatch(r'(?:(?:\d+_)?copy/?)+|\w+Draw/\w+', raw, re.I):
        raw = source.rsplit('\\', 1)[-1].lstrip('$')
    if m := re.fullmatch(r'swapkey_?(\d+)', raw, re.I):
        return 'Slot ' + m[1]
    if '_' not in raw and raw != source.lstrip('$') and not label.startswith('$'):
        return raw
    cleaned = re.sub(r'^(?:(?:efmi_shape|swapvar_toggle|toggle|freq)_)+|_mode$|_copy\d*$', '', raw, flags=re.I)
    words = re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', cleaned).replace('_', ' ').split()
    return ' '.join(w[:1].upper() + w[1:] for w in words) or label


def _state_key(n):
    return str(int(n)) if int(n) == n else str(n)


def _widget(draw, groups, variables):
    src = draw.variable
    if draw.kind == 'color_picker':
        # The selected HSV hue and RGB inputs share the very same suffix.
        if not re.search(r'hue\d*$', src):
            return None
        rgb = [variables.get(re.sub(r'hue(?=\d*$)', c, src)) for c in 'rgb']
        return next((it for it in groups['material'] if it.get('vars') == rgb), None)
    if draw.kind not in ('shape', 'slider') or not src:
        return None
    target = variables.get(src, src)
    for group in ('shape', 'material'):
        for item in groups[group]:
            if item['type'] == 'slider' and item['variable'] in (target, '$efmi_shape_' + src.lstrip('$')):
                return item
    return None


def _slot_matches(frame, groups, sources, assets):
    by_source = defaultdict(list)
    for item in groups['outfit']:
        var = item['variable']
        by_source[sources.get(var, var.casefold())].append(item)
    for draw in frame.draws:
        if draw.kind != 'image' or draw.role:
            continue
        names = {draw.variable} if draw.variable else frame.slots.get(draw.slot, ())
        matches = [(src, it) for src in names for it in by_source.get(src, ())]
        if len(matches) != 1:
            continue
        src, item = matches[0]
        art = {p for (name, _), p in assets.icons.items() if name == src}
        if art and draw.path not in art:
            continue
        frames = [d for d in frame.draws if d.role == 'frame' and (overlap(draw.rect, d.rect) > .7
                  or (draw.slot and d.slot == draw.slot and overlap(draw.rect, d.rect) > .1))]
        border = max(frames, key=lambda d: overlap(draw.rect, d.rect), default=None)
        yield src, item, draw, border


def _bounds(rects: list[Rect]):
    x = min(r[0] for r in rects)
    y = min(r[1] for r in rects)
    w = max(r[0] + r[2] for r in rects) - x
    h = max(r[1] + r[3] for r in rects) - y
    width, height = round(w * 1920), round(h * 1080)
    if min(width, height) < 32 or not .2 <= width / height <= 5:
        return None

    def normalized(rect):
        u, v, a, b = rect
        return [round(t, 7) for t in ((u-x)/w, (v-y)/h, a/w, b/h)]

    return width, height, normalized


def build_canvas(assets, images, groups, sources, authored, variables, controls):
    candidates = [(frame, list(_slot_matches(frame, groups, sources, assets))) for frame in assets.frames]
    if not candidates:
        return None, set()
    frame, matched = max(candidates, key=lambda pair: len(pair[1]))

    def layout(view, matches):
        return _layout(view, matches, assets, images, groups, authored, variables, controls)

    # Local arrow navigation is not a writable EFF selector. Do not create
    # inert page controls or leave stale actions on a flattened first page.
    if frame.pages and (len(frame.pages) != 1 or not any(
        sources.get(it['variable'], it['variable'].casefold()) in frame.pages for it in groups['outfit']
    )):
        return None, set()
    base = layout(frame, matched)
    if not base or not frame.replay:
        return base, frame.shaders if base else set()
    # A switch changing its own icon is already represented by stateIcons.
    # Only a change to other buttons, geometry, decoration or widgets needs
    # another canvas. Never combine independent selectors into guessed pages.
    selected = None
    selected_source = None
    for item in groups['outfit']:
        var = item['variable']
        source = sources.get(var, var.casefold())
        if source not in frame.selectors:
            continue
        ctrl = controls[var]
        domain = authored.get(var, {})
        states = {v: domain.get(v, v) for v in ctrl.values}
        if len(states) > MAX_VARIANTS + 1 or frame.selectors[source] not in states.values():
            continue
        views = {}
        shaders = set(frame.shaders)
        for value, state in states.items():
            if state == frame.selectors[source]:
                views[value] = base
                continue
            view = frame.replay(source, state)
            if not view or not (result := layout(view, list(_slot_matches(view, groups, sources, assets)))):
                break
            shaders.update(view.shaders)
            views[value] = result
        else:
            default = views[ctrl.default]
            variants = [{'variable': var, 'value': value, 'canvas': view} for value, view in views.items()
                        if value != ctrl.default and _different_layout(default, view, var)]
            if variants:
                if selected:
                    return None, set()  # v1 cannot encode two independent layout dimensions.
                selected = dict(default, variants=variants), shaders
                selected_source = source
    if frame.pages and selected_source not in frame.pages:
        return None, set()
    return selected or (base, frame.shaders)


def _different_layout(base, view, variable):
    if any(base[k] != view[k] for k in ('width', 'height', 'layers', 'widgets')):
        return True
    if len(base['hotspots']) != len(view['hotspots']):
        return True
    for old, new in zip(base['hotspots'], view['hotspots']):
        if old == new:
            continue
        if old['variable'] != variable or not old.get('stateIcons'):
            return True
        if any(old.get(k) != new.get(k) for k in old.keys() | new.keys() if k not in ('icon', 'uv')):
            return True
    return False


def _layout(frame, matched, assets, images, groups, authored, variables, controls):
    if not matched or len({item['variable'] for _, item, _, _ in matched}) != len(matched):
        return None  # Multiple selector buttons for one state are not a cycle.
    assigned = {d.order for _, _, icon, border in matched for d in (icon, border) if d}
    # Actions must not obscure one another. Overlapping pages need real tab
    # state, not a flattened snapshot with an arbitrary winner.
    regions = [(border or icon).rect for _, _, icon, border in matched]
    if any(overlap(a, b) > .25 for i, a in enumerate(regions) for b in regions[:i]):
        return None
    decoration = [d for d in frame.draws if d.kind == 'image' and d.order not in assigned and d.role != 'hover']
    widgets = []
    used = set()
    variables = {k.casefold(): v for k, v in variables.items()}
    for draw in frame.draws:
        item = _widget(draw, groups, variables)
        if not item or item['id'] in used:
            continue
        if any(overlap(draw.rect, r) > .1 for r in regions):
            continue
        widget = dict(item, rect=draw.rect)
        if item['type'] == 'color_rgb':
            hue = next((d for d in frame.draws if d.kind == 'color_hue' and d.order > draw.order), None)
            if not hue:
                continue
            widget['hueRect'] = hue.rect
            regions.append(hue.rect)
        regions.append(draw.rect)
        used.add(item['id'])
        widgets.append(widget)
    if len(matched) == 1 and not (decoration or widgets):
        return None
    bounds = _bounds(regions + [d.rect for d in decoration] + [d.rect for _, _, d, _ in matched])
    if not bounds:
        return None
    width, height, norm = bounds
    for widget in widgets:
        for key in ('rect', 'hueRect'):
            if key in widget:
                widget[key] = norm(widget[key])
    layers = []
    for draw in decoration:
        image = images.add(draw.path, 1024 if draw.path == assets.background or max(norm(draw.rect)[2:]) > .4 else 256)
        if not image:
            continue
        layer = {'id': f'layer_{draw.order}', 'kind': 'image', 'image': image,
                 'rect': norm(draw.rect), 'zOrder': draw.order}
        if draw.uv:
            layer['uv'] = list(draw.uv)
        layers.append(layer)
    hotspots = []
    for source, item, icon, border in matched:
        var = item['variable']
        values = controls[var].values
        hotspot = {k: item[k] for k in ('id', 'variable', 'keySection', 'label', 'default') if k in item}
        hotspot.update(values=list(values), rect=norm((border or icon).rect), iconRect=norm(icon.rect))
        for key, path in [('icon', icon.path), ('slotImage', border and border.path),
                          ('hoverImage', (border and border.hover) or icon.hover)]:
            if path and (image := images.add(path, 256)):
                hotspot[key] = image
        if 'icon' not in hotspot:
            return None
        if icon.uv:
            hotspot['uv'] = list(icon.uv)
        domain = authored.get(var, {})
        original = {domain.get(v, v): v for v in values}
        if len(values) == 2:
            hotspot['offValue'] = item['offValue']
        elif -1 in original:
            hotspot['offValue'] = original[-1]
        labels, states = {}, {}
        for index, (state, value) in enumerate(original.items(), 1):
            key = _state_key(value)
            if value == hotspot.get('offValue'):
                labels[key] = 'Off'
            elif value == item['default']:
                labels[key] = 'Default'
            else:
                labels[key] = 'On' if len(values) == 2 else f'Style {index}'
            if path := assets.icons.get((source, state)):
                if image := images.add(path, 256):
                    states[key] = {'image': image}
                    if uv := assets.uv.get((source, state)):
                        u, v, right, bottom = uv
                        states[key]['uv'] = [u, v, right-u, bottom-v]
        hotspot['valueLabels'] = labels
        if states:
            hotspot['stateIcons'] = states
        hotspots.append(hotspot)
    return {'width': width, 'height': height, 'aspectRatio': width / height,
            'layers': layers, 'hotspots': hotspots, 'widgets': widgets}
