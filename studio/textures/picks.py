"""Offline lookup for explicitly selected Pick records. Names never establish identity."""
import json
from pathlib import Path
import shutil

from studio.textures.manifest import child, identifier, check_geometry, same_geometry


def read_pick(plugin, key):
    path = child(plugin, f'ui_texture_state/picks/{identifier(key)}.json')
    record = json.loads(path.read_text('utf-8'))
    if (not isinstance(record, dict) or record.get('id') != key or
            record.get('type') not in ('Sprite', 'RawImage') or
            not all(isinstance(record.get(k), str) and record[k] for k in ('name', 'page', 'control')) or
            not all(isinstance(record.get(k), int) and record[k] > 0 for k in ('width', 'height'))):
        raise ValueError('拾取记录缺少有效的控件或尺寸信息')
    check_geometry(record, (record['width'], record['height']))
    fields = ('border', 'pivot', 'ppu', 'id', 'type', 'name', 'page', 'control', 'texture', 'width', 'height', 'textureWidth',
              'textureHeight', 'rect', 'uv', 'dynamic', 'exportRequested')
    return dict({k: record[k] for k in fields if k in record}, scope='control', frames=[])


def records(plugin):
    picks, errors = [], []
    folder = child(plugin, 'ui_texture_state/picks')
    for file in sorted(folder.glob('*.json'), reverse=True):
        try:
            picks.append(read_pick(plugin, file.stem))
        except (OSError, ValueError, TypeError) as exc:
            errors.append(f'{file.name}: {exc}')
    return picks, errors


def pick_source(catalog, game, record, params):
    if record.get('dynamic'):
        raise ValueError('动态纹理不能绑定或导出，请重新拾取静态图片')
    catalog.check_game(game)
    kind = 'Sprite' if record['type'] == 'Sprite' else 'Texture2D'
    if 'assetId' not in params:
        return catalog.search(exact_name=record['name'], kind=kind, offset=params.get('offset', 0), limit=20)
    detail = catalog.detail(game, params['version'], int(params['assetId']))
    required = ('name', 'width', 'height', 'texture', 'textureWidth', 'textureHeight', 'rect')
    if (detail['kind'] != kind or (kind == 'Sprite' and not same_geometry(record, detail)) or any(record.get(k) not in ('', None) and record[k] != detail.get(k)
                                     for k in required)):
        raise ValueError('候选与拾取的原图属性不一致，不能关联或导出')
    if not record.get('texture') or (kind == 'Sprite' and not record.get('rect')):
        raise ValueError('缺少原纹理或矩形信息，无法确认来源，请重新拾取')
    if 'output' not in params:
        return detail
    output = Path(params['output'])
    if not output.is_absolute() or not output.is_dir():
        raise ValueError('请选择导出目录')
    dest = output/f"pick-{record['id']}-{detail['assetId']}.png"
    with Path(detail['original']).open('rb') as src, dest.open('xb') as dst:
        try:
            shutil.copyfileobj(src, dst)
            dst.flush()
        except OSError:
            dst.close()
            dest.unlink(missing_ok=True)
            raise
    return dict(path=str(dest))
