"""Resolve Sprite → SpriteAtlas → Texture2D without guessing by display name."""
from contextlib import ExitStack, contextmanager
from math import ceil, floor, isfinite
from pathlib import Path
import re

from PIL import Image, ImageDraw

from studio.textures.manifest import dimensions, render
from studio.viewer.local_anim_index import lookup_cab_bundles


def _resolve(owner, pointer, kind, exporter, index, stack):
    if pointer is None or not pointer.m_PathID:
        raise ValueError(f'缺少 {kind} 引用')
    ok, obj = pointer.TryGet()
    if ok:
        return obj
    slot = int(pointer.m_FileID) - 1
    external = owner.assetsFile.m_Externals
    if not 0 <= slot < len(external):
        raise ValueError(f'无法定位 {kind} · PathID {pointer.m_PathID}')
    cab = str(external[slot].fileName)
    if not re.fullmatch(r'CAB-[0-9a-fA-F]{32}', cab):
        raise ValueError(f'无法识别外部资源文件：{cab}')
    bundle = lookup_cab_bundles(index, {cab}).get(cab)
    if not bundle:
        raise ValueError(f'索引缺少 {kind} 所在的 {cab}')
    manager = exporter.load_bundle(bundle)
    stack.callback(manager.Clear)
    matches = [item for item in exporter.find_objects(manager, int(pointer.m_PathID), kind)
               if str(item.assetsFile.fileName).casefold() == cab.casefold()]
    if len(matches) != 1:
        raise ValueError(f'{kind} 引用缺失或不唯一：{cab} / {pointer.m_PathID}')
    return matches[0]


@contextmanager
def texture_source(exporter, index, row):
    with ExitStack() as stack:
        manager = exporter.load_bundle(row['bundle'])
        stack.callback(manager.Clear)
        objects = exporter.find_objects(manager, int(row['pathId']), row['kind'])
        if len(objects) != 1:
            raise ValueError('包内资源不存在或 PathID 不唯一')
        obj = objects[0]
        if row['kind'] != 'Sprite':
            yield obj, obj, None
            return
        owner, data = obj, obj.m_RD
        atlas = obj.m_SpriteAtlas
        if atlas is not None and atlas.m_PathID:
            owner = _resolve(obj, atlas, 'SpriteAtlas', exporter, index, stack)
            if not owner.m_RenderDataMap.ContainsKey(obj.m_RenderDataKey):
                raise ValueError('图集中缺少该 Sprite 的区域，需手工确认')
            data = owner.m_RenderDataMap[obj.m_RenderDataKey]
        if data.alphaTexture is not None and data.alphaTexture.m_PathID:
            raise ValueError('独立透明通道需要手工合成，未导出不完整图像')
        texture = _resolve(owner, data.texture, 'Texture2D', exporter, index, stack)
        yield obj, texture, data


def sprite_crop(sprite, texture_height, data=None):
    data = sprite.m_RD if data is None else data
    r = sprite.m_Rect
    canvas = list(dimensions(round(r.width), round(r.height)))
    # m_RD.textureRect may be fractional mesh bounds even for a regular sheet.
    # In that case the logical Sprite rect is already in the source texture.
    if not data.settingsRaw.packed and not getattr(getattr(sprite, 'm_SpriteAtlas', None), 'm_PathID', 0):
        return dict(rect=[round(r.x), texture_height-round(r.y+r.height), *canvas],
                    rotation=0, offset=[0, 0], canvas=canvas)
    packed = data.textureRect
    transform = int(data.settingsRaw.packingRotation) if data.settingsRaw.packed else 0
    if transform not in range(5):
        raise ValueError('未知的图集方向，需手工确认')
    # WriteSourceTexturePng has already flipped Y. Rotate270 from SpriteHelper
    # operates before that flip, hence the inverse angle on this top-left PNG.
    scale = float(data.downscaleMultiplier) or 1.0
    if not isfinite(scale) or scale <= 0:
        raise ValueError('图集缩放比例无效')
    left, bottom = floor(packed.x), floor(packed.y)
    right, top = ceil(packed.x+packed.width), ceil(packed.y+packed.height)
    w, h = right-left, top-bottom
    offset = data.textureRectOffset
    return dict(rect=[left, int(texture_height/scale)-top, w, h],
                rotation={3: 180, 4: 270}.get(transform, 0), scale=scale,
                flip={1: 'horizontal', 2: 'vertical'}.get(transform), canvas=canvas,
                offset=[round(offset.X), canvas[1]-round(offset.Y)-(w if transform == 4 else h)])


def _tight_mask(runtime, sprite, image):
    from System.Reflection import BindingFlags
    assembly = runtime.Assembly.LoadFrom(str(runtime.bin_dir/'AnimeStudio.Utility.dll'))
    helper = assembly.GetType('AnimeStudio.SpriteHelper', True)
    method = helper.GetMethod('GetTriangles', BindingFlags.Static | BindingFlags.NonPublic)
    if not method:
        raise ValueError('解析器无法读取紧密图集的网格')
    triangles = method.Invoke(None, [sprite.m_RD])
    if not len(triangles):
        raise ValueError('缺少紧密图集的网格，不能确认相邻区域')
    mask = Image.new('1', image.size)
    brush = ImageDraw.Draw(mask)
    pivot, ppu = sprite.m_Pivot, sprite.m_PixelsToUnits
    for triangle in triangles:
        brush.polygon([(v.X*ppu + image.width*pivot.X, image.height*(1-pivot.Y) - v.Y*ppu)
                       for v in triangle], fill=1)
    return Image.composite(image, Image.new('RGBA', image.size), mask)


def extract_sprite(path: Path, sprite, data, row, runtime, manual=None):
    r, b = sprite.m_Rect, sprite.m_Border
    row.update(rect=','.join(str(round(v)) for v in (r.x, r.y, r.width, r.height)),
               border=','.join(str(v) for v in (b.X, b.Y, b.Z, b.W)),
               pivot=[sprite.m_Pivot.X, sprite.m_Pivot.Y], ppu=sprite.m_PixelsToUnits,
               width=round(r.width), height=round(r.height))
    if manual is not None:
        rect, offset = manual['rect'], manual.get('offset', [0, 0])
        if (len(rect) != 4 or len(offset) != 2 or
                any(type(v) is not int for v in [*rect, *offset])):
            raise ValueError('请填写整数像素坐标')
        region = dict(rect=rect, rotation=manual.get('rotation', 0), offset=offset,
                      canvas=[row['width'], row['height']], manual=True)
        row['atlasRegion'] = region
        return render(path, region=region)
    region = sprite_crop(sprite, row['textureHeight'], data)
    row['atlasRegion'] = region
    image = render(path, region=region)
    if data.settingsRaw.packed and str(data.settingsRaw.packingMode) == 'Tight':
        image = _tight_mask(runtime, sprite, image)
    return image
