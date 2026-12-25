"""Recognize EFMI screen quads from the bound HLSL, without running shaders.

Only combine a known clip-space transform with a known pixel mapping. In
particular, finding t100 or an IniParams declaration alone says nothing about
which part of a texture (if any) is shown on the quad.
"""
from __future__ import annotations

import math
import re
import stat
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from studio.pipeline.efmi.shader_ir import strip_comments

_Rect = tuple[float, float, float, float]
_FULL = (0., 0., 1., 1.)
_MAX_SOURCE = 128 * 1024


@dataclass(frozen=True, slots=True)
class _Quad:
    row: str
    flip_y: bool = False
    centered: bool = False
    settled: tuple[str, float] | None = None


@dataclass(frozen=True, slots=True)
class _Pixel:
    kind: str
    flip_y: bool = False
    uv_row: str = ''
    clip_x: tuple[str, str] | None = None
    clip_rect: tuple[str, str] | None = None


def _stage(lines: list[str], stage: str) -> str:
    """Select simple EFMI stage guards and inline only direct register aliases."""
    active = ''
    aliases = {}
    body = []
    for line in lines:
        line = line.strip()
        if line.startswith('#ifdef'):
            if active or line not in ('#ifdef VERTEX_SHADER', '#ifdef PIXEL_SHADER'):
                return ''
            active = line[7:]
        elif line == '#endif':
            active = ''
        elif active and active != stage:
            continue
        elif line.startswith('#define'):
            if m := re.fullmatch(r'#define\s+(\w+)\s+IniParams\s*\[\s*(\d{1,4})\s*\]'
                                 r'(\.[xyzw]{1,4})?', line):
                aliases[m[1]] = '@' + m[2] + (m[3] or '')
        elif line.startswith('#'):
            return ''  # do not follow includes or guess conditional branches
        else:
            body.append(line)
    if active:
        return ''
    code = ''.join(body)
    if aliases:
        code = re.sub(r'\b[A-Za-z_]\w*\b', lambda m: aliases.get(m[0], m[0]), code)
    code = re.sub(r'\s+', '', code)
    code = re.sub(r'IniParams\[(\d{1,4})\]', r'@\1', code)
    return re.sub(r'(?<![\w.])(\d+)\.0+f?\b', r'\1', code)


def _vertex(code: str) -> _Quad | None:
    if ('Texture1D<float4>IniParams:register(t120);' not in code
            or ':SV_VertexID' not in code or ':SV_Position' not in code):
        return None

    # A texture quad emitted from four UV corners. Both Y inversions happen
    # in the VS here; the PS receives top-down UVs without another flip.
    m = re.search(r'\.pos=float4\(\((@\d+)\.zw\.x\+uv\.x\*\1\.xy\.x\)\*2-1,'
                  r'1-\(\1\.zw\.y\+\(1-uv\.y\)\*\1\.xy\.y\)\*2,0,1\);', code)
    if m and ('float2uv=float2(vertex==0||vertex==1,vertex==0||vertex==2);' in code
              and '.uv=float2(uv.x,1-uv.y);' in code):
        return _Quad(m[1][1:])

    # A local float4 bound to a window, with the two vertex ID bits as UV.
    m = re.search(r'float4(\w+)=@(\d+);\w+\.uv=float2\((\w+)&1u?,\3>>1u?\);'
                  r'float2screen=\1\.zw\+\1\.xy\*(\()?\w+\.uv(-0\.5\))?;', code)
    if m and bool(m[4]) == bool(m[5]) and '=float4(screen.x*2-1,1-screen.y*2,0,1);' in code:
        return _Quad(m[2], centered=bool(m[4]))

    # The switch and if/else variants construct the same four NDC corners.
    # OFFSET is the top-left: (2*x - 1, 2*(1 - y) - 1); the lower edge is
    # reached by *subtracting* twice the height. Check actual corner writes,
    # not just macro names: a pivot, rotation or added translation is unsafe.
    m = re.search(r'(?:^|[;{])(?:float2)?(\w+)(?:\.xy)?=float2\(\(?2\*(@\d+)\.xy\.x\)?,'
                  r'\(?(?:2\*\(?-\2\.xy\.y\)?|-2\*\2\.xy\.y)\)?\);', code)
    if not m or '.pos.zw=float2(0,1);' not in code:
        return None
    base, row = m.groups()
    x, y = f'{row}.zw.x*2-1', f'(1-{row}.zw.y)*2-1'
    offset = re.search(r'(?:^|[;{])(?:float2)?(\w+)(?:'
                       rf'\.x={re.escape(x)};\1\.y={re.escape(y)};|'
                       rf'=float2\({re.escape(x)},{re.escape(y)}\);)', code)
    if not offset:
        return None
    origin = offset[1]
    # A launching quad is also representable at its fully open stop: ease=1,
    # scale=(1,1), overshoot and launchShift vanish, so the pivot cancels.
    if '.pos.xy=localPos+' in code:
        fade = re.search(r'floatappear=saturate\(@(\d+)\.y/([1-9]\d{0,3})\);', code)
        if not fade or not all(term in code for term in (
            'ease=appear*appear*(3-2*appear);', 'overshoot=sin(ease*3.1415926)*',
            'scale=float2(lerp(0.82,1,ease)+overshoot*0.35,lerp(0.72,1,ease)+overshoot);',
            'localPos=launchPivot+(localPos-launchPivot)*scale;localPos+=launchShift;',
            f'.pos.xy=localPos+{origin};',
        )):
            return None
        shift = code.replace('max(1-ease,0)', '1-ease')
        if 'launchShift=float2(-0.055*pow(1-ease,1.1),-0.16*pow(1-ease,1.25));' not in shift:
            return None
        corners = re.findall(
            r'localPos=float2\(([^,;]+),([^);]+)\);\w+\.uv=float2\(([01]),([01])\);', code
        )
        if corners != [(base + '.x', base + '.y', '1', '0'), (base + '.x', '0', '1', '1'),
                       ('0', base + '.y', '0', '0'), ('0', '0', '0', '1')]:
            return None
        return _Quad(row[1:], flip_y=True, settled=('y' + fade[1], float(fade[2])))
    corners = re.findall(r'\.pos\.xy=float2\(([^,;]+),([^);]+)\);\w+\.uv=float2\(([01]),([01])\);',
                         code)
    if len(corners) != 4 or code.count('.pos.xy') != 4 + code.count('.pos.xy=0;'):
        return None
    flip = corners[0][3] == '0'
    for i, (px, py, u, v) in enumerate(corners):
        right, bottom = i < 2, i % 2 == 0
        if (px.removeprefix('0+') != (f'{base}.x+' if right else '') + origin + '.x'
                or py.removeprefix('0+') != (f'{base}.y+' if bottom else '') + origin + '.y'
                or int(u) != right or int(v) != (bottom ^ flip)):
            return None
    return _Quad(row[1:], flip)


def _pixel(code: str) -> _Pixel | None:
    if ':SV_Target' not in code or 'main(' not in code:
        return None
    texture = re.search(r'Texture2D(?:<(?:float|uint)4>)?(\w{1,128}):register\(t100\);', code)
    if not texture:
        if ('uv*float2(' in code and re.search(r'=\d+\+\d+\*saturate\(@\d+\.[xyzw]\);', code)
                and 'clamp(p.x,' in code and 'max(rail,knob)' in code):
            return _Pixel('slider')
        if re.search(r'lerp\(float3\(1,1,1\),HueToRGB\(@\d+\.[xyzw]\),input\.uv\.x\)'
                     r'\*\(1-input\.uv\.y\)', code):
            return _Pixel('color_picker')
        if 'returnfloat4(HueToRGB(input.uv.x),' in code:
            return _Pixel('color_hue')
        if ('smoothstep(' in code and 'length(' in code
                and re.search(r'returnfloat4\((@\d+)\.rgb,\1\.a\*coverage\);', code)):
            return _Pixel('shape')
        return None

    tex = texture[1]
    flip = 'input.uv.y=1-input.uv.y;' in code
    if re.search(r'\.uv(?:\.[xy]+)?[+*/-]?=', code.replace('input.uv.y=1-input.uv.y;', '')):
        return None
    # UVRECT.xy + UVRECT.zw * uv is origin + extent, not UV endpoints.
    atlas = re.search(r'float2uv=(@\d+)\.xy\+saturate\(input\.uv\)\*\1\.zw;', code)
    if atlas and (f'{tex}.Load(' in code
                  and re.search(r'position=uv\*(?:float2\(width,height\)|dimensions)-0\.5;', code)):
        clip = re.search(r'screen_x=(@\d+)\.zw\.x\+input\.uv\.x\*\1\.xy\.x;'
                         r'if\(screen_x<@(\d+)\.z\|\|screen_x>@\2\.w\)discard;', code)
        return _Pixel('image', flip, atlas[1][1:], (clip[1][1:], clip[2]) if clip else None)

    if ('float2safeUV=saturate(input.uv);' in code
            and f'{tex}.GetDimensions(dims.x,dims.y);' in code
            and (f'{tex}.Load(int3(int2(safeUV*max(dims-1,0)),0))' in code
                 or f'sampleBilinearPremul({tex},safeUV,dims)' in code and 't.Load(' in code)):
        return _Pixel('image', flip)
    if f'{tex}.GetDimensions(' in code and f'{tex}.Load(' in code:
        if re.search(rf'{tex}\.Load\(int3\(input\.uv(?:\.xy)?\*'
                     r'(?:float2\(width,height\)|dims\.xy),0\)\)', code):
            return _Pixel('image', flip)
        if ('float2uv=float2(input.uv.x,1-input.uv.y);' in code
                and 'sample_icon_premul(uv,width,height)' in code):
            return _Pixel('image', not flip)
        if 'SampleFiltered(input.uv,uint2(width,height),mipCount)' in code:
            clip = re.search(r'if\((@\d+)\.xy\.x>0&&\1\.xy\.y>0\)\{'
                             r'float2screenPosition=input\.pos\.xy/\1\.xy;'
                             r'if\(screenPosition\.x<(@\d+)\.x\|\|screenPosition\.x>\2\.z\|\|'
                             r'screenPosition\.y<\2\.y\|\|screenPosition\.y>\2\.w\)\{discard;', code)
            rows = (clip[1][1:], clip[2][1:]) if clip else None
            return _Pixel('image', flip, clip_rect=rows)
    if (re.search(rf'{tex}\.Sample\(\w+,input\.uv\)', code)
            or f'loadArtwork({tex},input.uv)' in code and 'artwork.Load(' in code):
        return _Pixel('image', flip)
    return None


@dataclass(frozen=True, slots=True)
class _Source:
    quad: _Quad | None = None
    pixel: _Pixel | None = None
    pixel_inputs: frozenset[str] = frozenset()


@lru_cache(maxsize=128)
def _analyze(path: Path, size: int, mtime_ns: int) -> _Source:
    with path.open('rb') as stream:
        data = stream.read(size + 1)
    if len(data) != size:
        return _Source()
    lines = strip_comments(data.decode('utf-8-sig', errors='replace')).splitlines()
    pixel = _stage(lines, 'PIXEL_SHADER')
    # _stage has discarded declarations of unused aliases and removed comments.
    # Require a read of the exact scalar lane; a rect OFFSET or a constant
    # trigonometric expression is not a clock. Unknown PS code is never drawn.
    inputs = frozenset(lane + row for row, lanes in re.findall(r'@(\d+)\.([xyzw]+)', pixel)
                       for lane in lanes) if ':SV_Target' in pixel and 'main(' in pixel else frozenset()
    return _Source(_vertex(_stage(lines, 'VERTEX_SHADER')), _pixel(pixel), inputs)


def _source(path: Path) -> _Source:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > _MAX_SOURCE:
        return _Source()
    return _analyze(path, info.st_size, info.st_mtime_ns)


def panel_inputs(vs: Path, ps: Path) -> tuple[str, frozenset[str], tuple[str, float] | None] | None:
    """Inspect even procedural overlays, without accepting them as image quads."""
    try:
        vertex = _source(vs)
        if vertex.quad:
            pixel = vertex if vs == ps else _source(ps)
            return vertex.quad.row, pixel.pixel_inputs, vertex.quad.settled
    except OSError:
        pass
    return None


def _bounds(quad: _Quad, pixel: _Pixel, env: dict[str, float]) -> _Rect | None:
    if pixel.clip_x and pixel.clip_x[0] == quad.row:
        row = pixel.clip_x[1]
        if 'z' + row in env and 'w' + row in env:
            return env['z' + row], -math.inf, env['w' + row], math.inf
    if pixel.clip_rect:
        screen, row = pixel.clip_rect
        if (env.get('x' + screen, 0) > 0 and env.get('y' + screen, 0) > 0
                and all(k + row in env for k in 'xyzw')):
            return env['x' + row], env['y' + row], env['z' + row], env['w' + row]
    return None


def shader_draw(vs: Path, ps: Path, env: dict[str, float]) -> tuple[str, _Rect, _Rect | None] | None:
    """Return top-left screen and texture XYWH; None UV means the entire image."""
    try:
        source = _source(vs)
        quad = source.quad
        if not quad:
            return None
        pixel = (source if vs == ps else _source(ps)).pixel
    except OSError:
        return None
    if not pixel or (pixel.kind == 'image' and quad.flip_y != pixel.flip_y):
        return None
    if quad.settled:
        register, stop = quad.settled
        if env.get(register, 0) < stop:
            return None
    row = quad.row
    try:
        x, y, w, h = env['z' + row], env['w' + row], env['x' + row], env['y' + row]
        u, v, du, dv = _FULL
        if row := pixel.uv_row:
            u, v, du, dv = env['x' + row], env['y' + row], env['z' + row], env['w' + row]
    except KeyError:
        return None
    if not (w > 0 and h > 0 and 0 <= u < u + du <= 1 and 0 <= v < v + dv <= 1):
        return None
    if quad.centered:
        x, y = x - w / 2, y - h / 2
    if not (math.isfinite(x + w) and math.isfinite(y + h)):
        return None
    if bounds := _bounds(quad, pixel, env):
        left, top, right, bottom = bounds
        if not (left < right and top < bottom):
            return None
        if right <= x or left >= x + w or bottom <= y or top >= y + h:
            return None
        if x < left or x + w > right:
            x0, x1 = max(left, x), min(right, x + w)
            u0 = u + du * ((x0 - x) / w) if x < left else u
            u1 = u + du * ((x1 - x) / w) if x + w > right else u + du
            x, w, u, du = x0, x1 - x0, u0, u1 - u0
        if y < top or y + h > bottom:
            y0, y1 = max(top, y), min(bottom, y + h)
            v0 = v + dv * ((y0 - y) / h) if y < top else v
            v1 = v + dv * ((y1 - y) / h) if y + h > bottom else v + dv
            y, h, v, dv = y0, y1 - y0, v0, v1 - v0
        if du <= 0 or dv <= 0:
            return None
    uv = (u, v, du, dv)
    return pixel.kind, (x, y, w, h), None if uv == _FULL else uv
