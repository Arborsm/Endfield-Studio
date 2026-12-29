"""Read texture metadata from EIDX without extracting game bundles during search."""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import mmap
from pathlib import Path
from tempfile import TemporaryDirectory
import re
import sqlite3
import struct
import threading
from uuid import uuid4

from PIL import Image

from studio.core.endfield_exporter import endfield_exporter
from studio.paths import Work, resolve_deps_dir
from studio.viewer.local_anim_index import _extract_preceding_name, default_eidx_path
from studio.textures.manifest import render
from studio.textures.atlas import extract_sprite, texture_source
from studio.textures.packages import write_json

_RECORD = re.compile(rb'(assets/[^\x00-\x1f]{1,1024})(?:\x09Texture2D|\x06Sprite)(.{8}).(Bundles/Windows/[^\x00-\x1f]{1,300}?\.ab)', re.S)
_LOCK = threading.RLock()
_EXT_RE = re.compile(r'\.(?:png|tga|dds|jpg|jpeg|webp|psd|bmp)$', re.I)
_RES_TOKEN_RE = re.compile(
    r'(?:@[234]x|(?:^|[_-])(?:uhd|hd|sd|ld|hq|lq|high|mid|med|medium|low|large|big|small|mini|thumb|mobile|pc|lod\d+|\d+x\d+|32|64|128|256|512|1024|2048|4096))(?=$|[_-])',
    re.I,
)
_DIR_RES_SEGMENT_RE = re.compile(
    r'^(?:uhd|hd|sd|ld|hq|lq|high|mid|med|medium|low|large|big|small|mini|mobile|pc|lod\d+|\d+x\d+|256|512|1024|2048|4096)$',
    re.I,
)
_GENERIC_STEMS = frozenset({
    'bg', 'background', 'icon', 'image', 'img', 'mask', 'frame', 'title',
    'line', 'btn', 'button', 'text', 'panel', 'root', 'bar', 'box', 'dot',
    'arrow', 'close', 'back', 'white', 'black', 'glow', 'shadow', 'border',
})
_HIGH_HINT_RE = re.compile(r'(?:^|[_/-])(?:uhd|4096|2048|1024|hd|high|hq|large|big|pc|@[34]x)(?:$|[._/-])', re.I)
_LOW_HINT_RE = re.compile(r'(?:^|[_/-])(?:low|sd|ld|lq|small|mini|thumb|mobile|128|64|32|lod[1-9])(?:$|[._/-])', re.I)


def _normalize_stem(raw):
    stem = _EXT_RE.sub('', (raw or '').strip().lower())
    prev = None
    while prev != stem:
        prev = stem
        stem = _RES_TOKEN_RE.sub('', stem).strip('_-')
    return stem or (raw or '').strip().lower()


def _dedupe_key(row):
    target = (row['target'] or '').replace('\\', '/').lower()
    raw_name = (row['name'] or '').strip() or target.rsplit('/', 1)[-1]
    stem = _normalize_stem(raw_name)
    if stem in _GENERIC_STEMS or len(stem) < 4:
        parts = [p for p in target.rsplit('/', 1)[0].split('/') if p and not _DIR_RES_SEGMENT_RE.match(p)]
        parent = '/'.join(_normalize_stem(p) for p in parts[-2:])
        return (row['category'], parent, stem)
    return (row['category'], stem)


def _variant_rank(row):
    kind_score = 1 if (row['category'] == 'ui' and row['kind'] == 'Sprite') else 0
    w = row.get('width') or 0
    h = row.get('height') or 0
    area = int(w) * int(h)
    hint_src = f"{row.get('name') or ''}/{row.get('target') or ''}"
    tier = 1 if _HIGH_HINT_RE.search(hint_src) else (-1 if _LOW_HINT_RE.search(hint_src) else 0)
    return (-kind_score, -area, -tier, int(row['assetId']))


def records(index):
    with index.open('rb') as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data:
        for m in _RECORD.finditer(data):
            raw, pid, bundle = m.groups()
            name = _extract_preceding_name(data, m.start(), len(raw))
            path = raw.decode('utf-8', 'replace')
            kind = 'Sprite' if data[m.end(1)] == 6 else 'Texture2D'
            category = ('ui' if kind == 'Sprite' or '/ui/' in path else
                        'character' if '/actor/' in path or '/characters/' in path else
                        'weapon' if '/wpn/' in path or '/weapon/' in path else 'scene')
            yield name, path, kind, str(struct.unpack('<q', pid)[0]), bundle.decode(), category


class Catalog:
    def __init__(self, data, version=None):
        self.deps = resolve_deps_dir(data)
        self.index = default_eidx_path(self.deps)
        stat = self.index.stat()
        self.current = f'{stat.st_size}-{stat.st_mtime_ns}'
        self.version = version or self.current
        if not re.fullmatch(r'\d+-\d+', self.version):
            raise ValueError('Invalid resource version')
        self.cache = data / Work.TEXTURE_CACHE / self.version
        self.db = self.cache / 'assets.sqlite'
        with _LOCK:
            if not self.db.exists():
                if self.version != self.current:
                    raise ValueError('历史索引缓存已清理，请选择当前版本')
                self.cache.mkdir(parents=True, exist_ok=True)
                tmp = self.cache / (uuid4().hex + '.tmp')
                try:
                    with closing(sqlite3.connect(tmp)) as db:
                        db.execute('CREATE TABLE assets (name, target, kind, pathId, bundle, category)')
                        db.executemany('INSERT INTO assets VALUES (?,?,?,?,?,?)', records(self.index))
                        db.execute('CREATE INDEX categories ON assets(category)')
                        db.commit()
                    tmp.replace(self.db)
                finally:
                    tmp.unlink(missing_ok=True)
            with closing(sqlite3.connect(self.db)) as db:
                if not db.execute('PRAGMA table_info(dimensions)').fetchone():
                    db.execute('CREATE TABLE dimensions (asset INTEGER PRIMARY KEY, width INTEGER, height INTEGER)')
                    for meta in self.cache.glob('*/detail.json'):
                        try:
                            item = json.loads(meta.read_text('utf-8'))
                            db.execute('INSERT OR REPLACE INTO dimensions VALUES (?,?,?)',
                                       (int(meta.parent.name), int(item['width']), int(item['height'])))
                        except (OSError, ValueError, KeyError, TypeError):
                            continue
                    db.commit()

    def versions(self):
        result = []
        for file in self.cache.parent.glob('*/assets.sqlite'):
            key = file.parent.name
            if not re.fullmatch(r'\d+-\d{1,19}', key):
                continue
            date = datetime.fromtimestamp(int(key.split('-')[1]) / 1e9, timezone.utc)
            result.append(dict(version=key, current=key == self.current,
                               label=date.strftime('%Y-%m-%d %H:%M UTC')))
        return sorted(result, key=lambda row: (row['current'], row['label']), reverse=True)

    def check_game(self, game):
        if self.version != self.current:
            raise ValueError('历史索引只可浏览缓存，请重新选择当前版本')
        stamp = self.index.with_name('.last-verified.json')
        if stamp.is_file() and game:
            info = json.loads(stamp.read_text('utf-8'))
            exe = (game/'Endfield.exe').stat()
            if (Path(info['game']).resolve() != game.resolve() or
                    (exe.st_mtime_ns, exe.st_size) != (info.get('exe_mtime_ns'), info.get('exe_size')) or
                    self.version != f"{info.get('size')}-{info.get('mtime_ns')}"):
                raise ValueError('游戏目录或版本已变化，请先更新游戏资源索引')

    def remember_size(self, asset_id, width, height):
        with closing(sqlite3.connect(self.db)) as db:
            db.execute('INSERT OR REPLACE INTO dimensions VALUES (?,?,?)', (asset_id, width, height))
            db.commit()

    def measure(self, game, asset):
        self.check_game(game)
        if asset['version'] != self.current:
            raise ValueError('Resource index changed')
        row, = self.search(ids=[int(asset['assetId'])])
        if row['width'] is None:
            with _LOCK:
                exporter = endfield_exporter(self.deps/'animestudio', game, self.index.parent.parent)
                manager = exporter.load_bundle(row['bundle'])
                try:
                    obj = exporter.find_object(manager, int(row['pathId']), row['kind'])
                    if obj is None:
                        raise ValueError('Resource not found in bundle')
                    if row['kind'] == 'Sprite':
                        w, h = round(obj.m_Rect.width), round(obj.m_Rect.height)
                    else:
                        w, h = int(obj.m_Width), int(obj.m_Height)
                    self.remember_size(row['assetId'], w, h)
                    row.update(width=w, height=h)
                finally:
                    manager.Clear()
        return row['width'], row['height']

    def search(self, query='', category='', kind='', offset=0, limit=60, ids=None, width=None, height=None,
               exact_name=None, dedupe=False):
        where = ['1']
        args = []
        if exact_name is not None:
            where.append('name=?')
            args.append(exact_name)
        for field, value in [('category', category), ('kind', kind), ('width', width), ('height', height)]:
            if value:
                where.append(f'{field}=?')
                args.append(value)
        for token in query.lower().split():
            where.append('(instr(lower(name),?) OR instr(lower(target),?))')
            args.extend([token, token])
        if ids is not None:
            where.append('a.rowid IN (' + ','.join('?' for _ in ids) + ')')
            args.extend(ids)
        page_limit = max(1, min(200, limit))
        page_offset = max(0, offset)
        with closing(sqlite3.connect(self.db)) as db:
            db.row_factory = sqlite3.Row
            sql = ('SELECT a.rowid AS assetId,a.*,width,height FROM assets a '
                   'LEFT JOIN dimensions d ON d.asset=a.rowid WHERE ') + ' AND '.join(where)
            if not dedupe:
                rows = db.execute(sql+' ORDER BY a.rowid LIMIT ? OFFSET ?', [*args, page_limit, page_offset])
                return [dict(row, version=self.version) for row in rows]
            all_rows = [dict(row, version=self.version) for row in db.execute(sql + ' ORDER BY a.rowid', args)]
        grouped = {}
        order = []
        for row in all_rows:
            key = _dedupe_key(row)
            if key not in grouped:
                grouped[key] = []
                order.append(key)
            grouped[key].append(row)
        merged = []
        for key in order:
            members = sorted(grouped[key], key=_variant_rank)
            best = dict(members[0])
            if len(members) > 1:
                best['variants'] = members
            merged.append(best)
        return merged[page_offset:page_offset + page_limit]

    def _extract(self, game, row, folder, *, retain, allow_manual=False, manual=None):
        self.check_game(game)
        exporter = endfield_exporter(self.deps/'animestudio', game, self.index.parent.parent)
        with texture_source(exporter, self.index, row) as (obj, texture, data):
            cab = str(texture.assetsFile.fileName)
            identity = f'{cab or row["bundle"]}:{texture.m_PathID}'
            key = hashlib.sha256(identity.encode()).hexdigest()
            path = self.cache/'sheets'/(key+'.png')
            if not path.is_file():
                if not retain:
                    path = folder/'sheet.png'
                path.parent.mkdir(exist_ok=True)
                with TemporaryDirectory(dir=path.parent) as scratch:
                    tmp = Path(scratch)/'texture.png'
                    exporter.export_texture_png(texture, tmp)
                    with Image.open(tmp) as source:
                        source.verify()
                    tmp.replace(path)
            with Image.open(path) as source:
                row.update(textureWidth=source.width, textureHeight=source.height,
                           texture=str(texture.m_Name), name=str(obj.m_Name), sheetKey=key,
                           texturePathId=str(texture.m_PathID), textureCab=cab)
            if data is None:
                return render(path)
            try:
                return extract_sprite(path, obj, data, row, exporter.runtime, manual)
            except ValueError as exc:
                if not allow_manual or manual is not None or 'rect' not in row:
                    raise
                row.pop('atlasRegion', None)
                row.update(regionError=str(exc), atlas=str(path))
                return None

    def _cached(self, row, folder):
        meta = folder/'detail.json'
        if not meta.exists() or not (folder/'original.png').exists():
            return None
        saved = json.loads(meta.read_text('utf-8'))
        if saved.get('assetId') != row['assetId'] or saved.get('version') != self.version:
            return None
        key = saved.get('sheetKey', '')
        if re.fullmatch('[a-f0-9]{64}', key):
            atlas = self.cache/'sheets'/(key+'.png')
        elif self.version != self.current:
            atlas = folder/'texture.png'
        else:
            return None
        if atlas.is_file():
            return dict(saved, original=str(folder/'original.png'), atlas=str(atlas))

    def thumbnail(self, game, asset_id, edge):
        row, = self.search(ids=[int(asset_id)])
        folder = self.cache / str(row['assetId'])
        dest = folder/f'thumb-v2-{edge}.png'
        with _LOCK:
            if dest.is_file():
                return dest
            if self.version != self.current and (folder/f'thumb-{edge}.png').is_file():
                return folder/f'thumb-{edge}.png'
            folder.mkdir(exist_ok=True)
            with TemporaryDirectory(dir=folder) as temp:
                tmp = Path(temp)/'thumb.png'
                cached = self._cached(row, folder)
                image = (render(Path(cached['original'])) if cached else
                         self._extract(game, row, Path(temp), retain=False))
                self.remember_size(row['assetId'], image.width, image.height)
                image.thumbnail((edge, edge))
                image.save(tmp)
                tmp.replace(dest)
            return dest

    def detail(self, game, version, asset_id, *, allow_manual=False, manual=None):
        if version != self.version:
            raise ValueError('Game index changed; select the resource again')
        row, = self.search(ids=[int(asset_id)])
        folder = self.cache / str(row['assetId'])
        with _LOCK:
            cached = self._cached(row, folder)
            if cached and manual is None:
                return cached
            if manual is not None and (not allow_manual or row['kind'] != 'Sprite' or cached):
                raise ValueError('请选择 Sprite 后再手工确认区域')
            folder.mkdir(exist_ok=True)
            image = self._extract(game, row, folder, retain=True, allow_manual=allow_manual, manual=manual)
            if image is None:
                return row
            with TemporaryDirectory(dir=folder) as temp:
                tmp = Path(temp)/'original.png'
                image.save(tmp)
                tmp.replace(folder/'original.png')
            row.update(width=image.width, height=image.height, alpha=image.getchannel('A').getbbox(),
                       original=str(folder/'original.png'), atlas=str(self.cache/'sheets'/(row['sheetKey']+'.png')))
            write_json(folder/'detail.json', row)
            self.remember_size(row['assetId'], image.width, image.height)
            return row
