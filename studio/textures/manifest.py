"""Portable texture.ini v1. Never resolve an author path outside its package."""
from configparser import ConfigParser
from pathlib import Path
import math
import ntpath
import re

from PIL import Image, ImageOps


def identifier(value: str) -> str:
    if not re.fullmatch(r'[A-Za-z0-9_-][A-Za-z0-9_.-]{0,95}', value) or value.endswith('.') or ntpath.isreserved(value):
        raise ValueError(f'Invalid ID: {value}')
    return value


def child(root: Path, name: str) -> Path:
    parts = name.replace('\\', '/').split('/')
    if any(not p or p.endswith((' ', '.')) or ':' in p or ntpath.isreserved(p) for p in parts):
        raise ValueError(f'Invalid package path: {name}')
    path = root
    for part in parts:
        path /= part
        if path.is_symlink() or path.is_junction():
            raise ValueError(f'Linked package path: {name}')
    return path


def dimensions(w: int, h: int):
    if min(w, h) < 1 or max(w, h) > 8192 or w*h > 16777216:
        raise ValueError(f'Invalid size: {w} × {h}')
    return w, h


def coordinates(value, count):
    parts = value.split(',') if isinstance(value, str) else value if isinstance(value, (list, tuple)) else [value]
    if len(parts) != count:
        raise ValueError('Invalid coordinate count')
    result = tuple(float(v) for v in parts)
    if not all(math.isfinite(v) and abs(v) <= 3.4028234e38 for v in result):
        raise ValueError('Invalid coordinate')
    return result


def same_geometry(left, right, *, overlap=False):
    for key, count in (('border', 4), ('uv', 4), ('pivot', 2), ('ppu', 1)):
        if left.get(key) in (None, '') or (overlap and right.get(key) in (None, '')):
            continue
        if right.get(key) in (None, ''):
            return False
        a, b = coordinates(left[key], count), coordinates(right[key], count)
        # Two tolerances may overlap even if the constraints differ slightly.
        eps = 2.1e-6 if overlap else 1e-6
        if any(not math.isclose(x, y, rel_tol=eps, abs_tol=eps) for x, y in zip(a, b)):
            return False
    return True


def check_geometry(rule, size):
    if rule.get('uv'):
        coordinates(rule['uv'], 4)
    if 'pivot' in rule:
        coordinates(rule['pivot'], 2)
    if 'ppu' in rule and coordinates(rule['ppu'], 1)[0] <= 0:
        raise ValueError('Invalid pixels per unit')
    left, bottom, right, top = coordinates(rule.get('border', '0,0,0,0'), 4)
    if left < 0 or right < 0 or left+right > size[0]:
        raise ValueError('Invalid horizontal border')
    if bottom < 0 or top < 0 or bottom+top > size[1]:
        raise ValueError('Invalid vertical border')


def render(source: Path, size=None, fit='contain', region=None):
    with Image.open(source, formats=['PNG', 'DDS', 'TGA', 'WEBP']) as image:
        # A source atlas can exceed the runtime GPU budget. Enforce that budget
        # on the selected output region, not on the author's unmodified input.
        if max(image.size) > 16384 or image.width * image.height > 67108864:
            raise ValueError(f'Input too large: {image.size}')
        rgba = image.convert('RGBA')
    if region:
        scale = region.get('scale', 1)
        if scale != 1:
            if not 0 < scale <= 16:
                raise ValueError('Invalid atlas scale')
            size_scaled = dimensions(int(rgba.width/scale), int(rgba.height/scale))
            rgba = rgba.resize(size_scaled, Image.Resampling.LANCZOS)
        x, y, w, h = region['rect']
        dimensions(w, h)
        if min(x, y) < 0 or x+w > rgba.width or y+h > rgba.height:
            raise ValueError('Atlas region out of bounds')
        rgba = rgba.crop((x, y, x+w, y+h))
        if region.get('flip') == 'horizontal':
            rgba = ImageOps.mirror(rgba)
        elif region.get('flip') == 'vertical':
            rgba = ImageOps.flip(rgba)
        turn = region.get('rotation', 0)
        if turn not in (0, 90, 180, 270):
            raise ValueError('Invalid atlas rotation')
        rgba = rgba.rotate(turn, expand=True)
        if 'canvas' in region:
            canvas = Image.new('RGBA', dimensions(*region['canvas']))
            ox, oy = region['offset']
            if min(ox, oy) < 0 or ox+rgba.width > canvas.width or oy+rgba.height > canvas.height:
                raise ValueError('Invalid atlas offset')
            canvas.paste(rgba, (ox, oy))
            rgba = canvas
    if not size:
        return rgba
    size = dimensions(*size)
    if fit == 'stretch':
        return rgba.resize(size, Image.Resampling.LANCZOS)
    if fit == 'crop':
        return ImageOps.fit(rgba, size, Image.Resampling.LANCZOS)
    if fit == 'contain':
        return ImageOps.pad(rgba, size, Image.Resampling.LANCZOS, color=(0, 0, 0, 0))
    raise ValueError(f'Invalid fit: {fit}')


def read_ini(path):
    ini = ConfigParser(interpolation=None, delimiters=('=',), empty_lines_in_values=False)
    ini.read_string(path.read_text('utf-8-sig'))
    if ini.defaults() or any('\n' in v for section in ini.values() for v in section.values()):
        raise ValueError('Defaults and multiline values are not supported')
    return ini


def validate(root: Path):
    if root.is_symlink() or root.is_junction():
        raise ValueError('Linked package')
    for path in root.rglob('*'):
        child(root, path.relative_to(root).as_posix())
        if path.name.casefold() in ('mod.ini', 'mod.ini.off', 'texture.ini') and path != root/'texture.ini':
            raise ValueError(f'Forbidden nested entry: {path}')
    ini = read_ini(root/'texture.ini')
    mod = dict(ini['Mod'])
    if mod['format'] != '1':
        raise ValueError('Unsupported texture.ini format')
    identifier(mod['id'])
    mod['priority'] = int(mod.get('priority', 0))
    if not -(2**31) <= mod['priority'] < 2**31:
        raise ValueError('Priority exceeds signed 32-bit range')
    if mod.get('revision'):
        identifier(mod['revision'])
    if mod.get('cover'):
        render(child(root, mod['cover']))
    rules = []
    groups = {}
    ids = set()
    for section in ini.sections():
        if section == 'Mod':
            continue
        if not section.startswith('Texture.'):
            raise ValueError(section)
        key = identifier(section[8:])
        if key.lower() in ids:
            raise ValueError(f'Duplicate binding: {key}')
        ids.add(key.lower())
        rule = dict(ini[section])
        if 'binding' in rule:
            detail = read_ini(child(root, rule['binding']))['Binding']
            if rule.keys() & detail.keys():
                raise ValueError('Duplicate binding fields')
            rule.update(detail)
        if rule['type'] not in ('Sprite', 'RawImage') or not rule['name']:
            raise ValueError(key)
        rule['rank'] = int(rule.get('rank', 0))
        if not -(2**31) <= rule['rank'] < 2**31:
            raise ValueError('Binding rank exceeds signed 32-bit range')
        if rule['scope'] == 'control':
            if not rule.get('page') or not rule.get('control'):
                raise ValueError('Missing Pick')
        elif rule['scope'] != 'resource' or rule.get('all') != '1':
            raise ValueError('Confirm all matching positions or Pick a control')
        if rule.get('target'):
            child(root, rule['target'])
        size = dimensions(int(rule['width']), int(rule['height']))
        check_geometry(rule, size)
        mode = rule.get('playback', 'on_enter')
        order = rule.get('order', 'sequential')
        seconds = int(rule.get('interval_seconds', 10))
        if mode not in ('on_enter', 'interval', 'manual') or order not in ('sequential', 'shuffle') or not 1 <= seconds <= 3600:
            raise ValueError(f'Invalid playback: {key}')
        frames = [k for k in rule if k.startswith('frame.')]
        if bool(frames) == ('file' in rule):
            raise ValueError('Specify file or numbered frames')
        files = [rule[f'frame.{i+1}'] for i in range(len(frames))] if frames else [rule['file']]
        items = [identifier(rule.get(f'item.{i+1}', str(i+1))) for i in range(len(files))]
        if len(set(items)) != len(items):
            raise ValueError('Duplicate playlist item')
        if rule.get('group'):
            group = identifier(rule['group'])
            groups.setdefault(group, []).append((items, mode, order, seconds, rule.get('master') == '1'))
        for name in files:
            if name == '@original' and (rule.get('group') or 'file' in rule):
                continue
            path = child(root, name)
            if path.suffix.lower() != '.png' or path.stat().st_size > 32*1024**2:
                raise ValueError(name)
            with Image.open(path, formats=['PNG']) as image:
                if image.size != size:
                    raise ValueError(f'{name}: expected {size}')
                image.load()
        rules.append(dict(rule, id=key, files=files, items=items))
    if not rules:
        raise ValueError('Empty package')
    for group, columns in groups.items():
        if sum(c[-1] for c in columns) != 1 or any(c[:-1] != columns[0][:-1] for c in columns):
            raise ValueError(f'Incomplete sync group: {group}')
    return dict(mod, rules=rules)


def sliced_preview(image, border, output):
    """Scale the center and edges independently. Unity's border starts at bottom left."""
    check_geometry({'border': border}, image.size)
    left, bottom, right, top = map(round, coordinates(border, 4))
    width, height = dimensions(*output)
    if left+right > min(width, image.width):
        raise ValueError('Invalid horizontal border')
    if top+bottom > min(height, image.height):
        raise ValueError('Invalid vertical border')
    result = Image.new('RGBA', output)
    xs = (0, left, image.width-right, image.width)
    ys = (0, top, image.height-bottom, image.height)
    tx = (0, left, width-right, width)
    ty = (0, top, height-bottom, height)
    for x in range(3):
        for y in range(3):
            if xs[x] == xs[x+1] or ys[y] == ys[y+1]:
                continue
            w, h = tx[x+1]-tx[x], ty[y+1]-ty[y]
            if w and h:
                cell = image.crop((xs[x], ys[y], xs[x+1], ys[y+1]))
                # Sample straight RGBA channels independently. Pillow's default RGBA
                # resize rounds through 8-bit premultiplied alpha, tinting faint edges.
                if cell.size != (w, h):
                    cell = Image.merge('RGBA', [
                        band.resize((w, h), Image.Resampling.BILINEAR) for band in cell.split()
                    ])
                result.paste(cell, (tx[x], ty[y]))
    return result
