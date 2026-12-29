"""GameBanana integration: categories/operators, feed/index, detail, NSFW metadata, and job downloads.

API facts verified against the live service and the nahida reference:
- Base URL https://gamebanana.com/apiv13, Endfield game id 21842.
- Categories: GET /Mod/Categories with _idGameRow=21842 or _idCategoryRow=<id>.
- Subfeed: GET /Game/21842/Subfeed with _sSort/_nPage (15 records per page).
- Category Index: GET /Mod/Index with _nPerpage/_aFilters[Generic_Category]/_nPage/_sSort.
- Detail: GET /{ModelName}/{id}/ProfilePage; files in _aFiles[].
- NSFW flag lives at _bHasContentRatings; blurred preview lives at _sFile220Sfw.
"""
from __future__ import annotations

from collections import OrderedDict
import gzip
import http.client
import json
import threading
import time
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

from studio.server.context import ServerContext
from studio.server.rpc import invalid_params
from studio.version import APP_VERSION, GITHUB_REPO, PACKAGE_NAME

GAME_ID = '21842'
SKINS_CAT_ID = 35464
OPERATORS_CAT_ID = 42770
BASE = 'https://gamebanana.com/apiv13'
BASE_HOST = 'gamebanana.com'
BASE_PREFIX = '/apiv13'
USER_AGENT = f'{PACKAGE_NAME}/{APP_VERSION} (+https://github.com/{GITHUB_REPO})'
RATE_LIMIT_SECONDS = 0.35
CATEGORY_CACHE_TTL = 600.0
FEED_CACHE_TTL = 75.0
DETAIL_CACHE_TTL = 90.0
CACHE_MAX_ENTRIES = 128

_throttle_lock = threading.Lock()
_last_request_ts = 0.0
_thread_local = threading.local()
_cache_lock = threading.Lock()
_category_cache: dict[str, Any] = {'ts': 0.0, 'data': None}
_response_cache: OrderedDict[tuple[Any, ...], tuple[float, Any]] = OrderedDict()


def _throttle() -> None:
    global _last_request_ts
    with _throttle_lock:
        now = time.monotonic()
        target = max(now, _last_request_ts + RATE_LIMIT_SECONDS)
        wait = target - now
        _last_request_ts = target
    if wait > 0:
        time.sleep(wait)


def _cache_get(key: tuple[Any, ...], ttl: float) -> Any | None:
    now = time.monotonic()
    with _cache_lock:
        entry = _response_cache.get(key)
        if entry is None:
            return None
        ts, data = entry
        if (now - ts) >= ttl:
            _response_cache.pop(key, None)
            return None
        _response_cache.move_to_end(key)
        return data


def _cache_set(key: tuple[Any, ...], value: Any) -> None:
    with _cache_lock:
        _response_cache[key] = (time.monotonic(), value)
        _response_cache.move_to_end(key)
        while len(_response_cache) > CACHE_MAX_ENTRIES:
            _response_cache.popitem(last=False)


def clear_gb_cache() -> None:
    with _cache_lock:
        _category_cache['ts'] = 0.0
        _category_cache['data'] = None
        _response_cache.clear()


def _get_conn() -> http.client.HTTPSConnection:
    conn = getattr(_thread_local, 'gb_conn', None)
    if conn is None:
        conn = http.client.HTTPSConnection(BASE_HOST, 443, timeout=30)
        _thread_local.gb_conn = conn
    return conn


def _reset_conn() -> None:
    conn = getattr(_thread_local, 'gb_conn', None)
    if conn is not None:
        try:
            conn.close()
        except OSError:
            pass
        _thread_local.gb_conn = None


def _decode_body(raw: bytes, encoding: str) -> bytes:
    if 'gzip' in (encoding or '').lower():
        return gzip.decompress(raw)
    return raw


def _get_json(path: str, params: dict | None = None) -> dict | list:
    _throttle()
    qs = ('?' + urllib.parse.urlencode(params, doseq=True)) if params else ''
    req_path = f'{BASE_PREFIX}{path}{qs}'
    headers = {
        'User-Agent': USER_AGENT,
        'Accept-Encoding': 'gzip',
        'Connection': 'keep-alive',
    }
    for attempt in range(2):
        try:
            conn = _get_conn()
            conn.request('GET', req_path, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
            status = resp.status
            if status in (301, 302, 303, 307, 308):
                url = f'{BASE}{path}{qs}'
                req = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
                with urllib.request.urlopen(req, timeout=30) as uresp:
                    return json.loads(uresp.read())
            if status >= 400:
                raise invalid_params(f'gamebanana http {status} for {path}')
            body = _decode_body(raw, resp.getheader('Content-Encoding') or '')
            return json.loads(body)
        except (http.client.HTTPException, OSError, EOFError) as exc:
            _reset_conn()
            if attempt == 0:
                continue
            raise invalid_params(f'gamebanana request failed: {str(exc)[:120]}') from exc
        except (urllib.error.HTTPError,) as exc:
            raise invalid_params(f'gamebanana http {exc.code} for {path}') from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise invalid_params(f'gamebanana request failed: {str(exc)[:120]}') from exc
    raise invalid_params(f'gamebanana request failed for {path}')


def _record_summary(rec: dict) -> dict:
    preview = rec.get('_aPreviewContent') or {}
    shot = preview.get('screenshot') or {}
    thumb = ''
    thumb_sfw = ''
    base = shot.get('_sBaseUrl', '')
    file530 = shot.get('_sFile530') or shot.get('_sFile220') or shot.get('_sFile', '')
    file_sfw = shot.get('_sFile220Sfw') or ''
    if base and file530:
        thumb = f'{base}/{file530}'
    if base and file_sfw:
        thumb_sfw = f'{base}/{file_sfw}'
    submitter = rec.get('_aSubmitter') or {}
    sub_cat = rec.get('_aSubCategory') or {}
    root_cat = rec.get('_aRootCategory') or {}
    return {
        'id': rec.get('_idRow'),
        'model': rec.get('_sModelName', 'Mod'),
        'name': rec.get('_sName', ''),
        'thumbnail': thumb,
        'thumbnailSfw': thumb_sfw,
        'nsfw': bool(rec.get('_bHasContentRatings')),
        'likes': rec.get('_nLikeCount', 0),
        'views': rec.get('_nViewCount', 0),
        'downloads': rec.get('_nDownloadCount', 0),
        'submitter': submitter.get('_sName', ''),
        'profileUrl': rec.get('_sProfileUrl', ''),
        'hasFiles': bool(rec.get('_bHasFiles')),
        'obsolete': bool(rec.get('_bIsObsolete')),
        'category': root_cat.get('_sName', ''),
        'subCategory': sub_cat.get('_sName', ''),
        'subCategoryIcon': sub_cat.get('_sIconUrl', ''),
    }


def _category_item(row: dict) -> dict:
    return {
        'id': int(row.get('_idRow') or 0),
        'name': str(row.get('_sName') or ''),
        'count': int(row.get('_nItemCount') or 0),
        'iconUrl': str(row.get('_sIconUrl') or ''),
        'url': str(row.get('_sUrl') or ''),
    }


def register(registry: dict) -> None:
    def gb_categories(ctx: ServerContext, params):
        args = params if isinstance(params, dict) else {}
        force = bool(args.get('force'))
        now = time.monotonic()
        if not force:
            with _cache_lock:
                if _category_cache['data'] is not None and (now - _category_cache['ts']) < CATEGORY_CACHE_TTL:
                    return _category_cache['data']

        root_raw = _get_json('/Mod/Categories', {'_idGameRow': GAME_ID, '_sSort': 'a_to_z', '_bShowEmpty': 'false'})
        skins_raw = _get_json('/Mod/Categories', {'_idCategoryRow': SKINS_CAT_ID, '_sSort': 'a_to_z', '_bShowEmpty': 'false'})
        ops_raw = _get_json('/Mod/Categories', {'_idCategoryRow': OPERATORS_CAT_ID, '_sSort': 'count', '_bShowEmpty': 'false'})

        result = {
            'root': [_category_item(r) for r in root_raw] if isinstance(root_raw, list) else [],
            'skinsSubcategories': [_category_item(r) for r in skins_raw] if isinstance(skins_raw, list) else [],
            'operators': [_category_item(r) for r in ops_raw] if isinstance(ops_raw, list) else [],
        }
        with _cache_lock:
            _category_cache['ts'] = time.monotonic()
            _category_cache['data'] = result
        return result

    def gb_feed(ctx: ServerContext, params):
        """Browse mods via /Mod/Index. The game filter keeps every sort and
        pagination combination valid — unlike the Subfeed endpoint, which
        silently returns empty pages for Generic_* sorts and errors on
        others."""
        args = params if isinstance(params, dict) else {}
        force = bool(args.get('force'))
        page = max(1, int(args.get('page', 1)))
        sort = str(args.get('sort', 'default') or 'default')
        category_id = int(args.get('categoryId') or 0)
        per_page = max(15, min(50, int(args.get('perPage', 30) or 30)))

        idx_sort = 'Generic_Newest' if sort == 'default' else sort
        cache_key = ('feed', page, idx_sort, category_id, per_page)
        if not force:
            cached = _cache_get(cache_key, FEED_CACHE_TTL)
            if cached is not None:
                return cached
        query: dict = {
            '_nPerpage': per_page,
            '_aFilters[Generic_Game]': GAME_ID,
            '_nPage': page,
            '_sSort': idx_sort,
        }
        if category_id > 0:
            query['_aFilters[Generic_Category]'] = category_id
        data = _get_json('/Mod/Index', query)
        raw_records = data.get('_aRecords', []) if isinstance(data, dict) else []
        meta = (data.get('_aMetadata') or {}) if isinstance(data, dict) else {}
        records = [_record_summary(r) for r in raw_records]
        result = {
            'records': records,
            'page': page,
            'categoryId': category_id,
            'totalRecords': meta.get('_nRecordCount', len(records)),
            'perPage': meta.get('_nPerpage', per_page),
            'isComplete': bool(meta.get('_bIsComplete')),
        }
        _cache_set(cache_key, result)
        return result

    def gb_detail(ctx: ServerContext, params):
        args = params if isinstance(params, dict) else {}
        force = bool(args.get('force'))
        model = str(args.get('model') or 'Mod')
        item_id = args.get('id')
        if not item_id:
            raise invalid_params('gb.detail requires "id"')
        item_id_int = int(item_id)
        cache_key = ('detail', model, item_id_int)
        if not force:
            cached = _cache_get(cache_key, DETAIL_CACHE_TTL)
            if cached is not None:
                return cached
        data = _get_json(f'/{urllib.parse.quote(model)}/{item_id_int}/ProfilePage')
        if not isinstance(data, dict):
            raise invalid_params('invalid detail payload')
        files = []
        for f in data.get('_aFiles', []) or []:
            files.append({
                'id': f.get('_idRow'),
                'file': f.get('_sFile', ''),
                'downloadUrl': f.get('_sDownloadUrl', ''),
                'md5': f.get('_sMd5Checksum', ''),
                'version': f.get('_sVersion', ''),
                'size': f.get('_nFilesize', 0),
                'downloads': f.get('_nDownloadCount', 0),
                'description': f.get('_sDescription', '') or '',
                'dateAdded': f.get('_tsDateAdded', 0),
                'avResult': f.get('_sAvResult', '') if f.get('_sAvState') == 'done' else '',
                'archived': bool(f.get('_bIsArchived')),
            })
        # Full screenshot gallery: base url + raw file is the full-size image,
        # _sFile530/_sFile220 are downscaled thumbs when present.
        screenshots = []
        preview = data.get('_aPreviewContent') or {}
        for shot in preview.get('screenshots') or []:
            base = shot.get('_sBaseUrl', '')
            raw = shot.get('_sFile', '')
            if not base or not raw:
                continue
            screenshots.append({
                'url': f'{base}/{raw}',
                'thumb': f"{base}/{shot['_sFile530']}" if shot.get('_sFile530') else f'{base}/{raw}',
                'nsfwThumb': f"{base}/{shot['_sFile220Sfw']}" if shot.get('_sFile220Sfw') else '',
            })
        credits = []
        for group in data.get('_aCredits') or []:
            for author in group.get('_aAuthors') or []:
                credits.append({
                    'group': group.get('_sGroupName', ''),
                    'name': author.get('_sName', ''),
                    'avatarUrl': author.get('_sAvatarUrl', ''),
                    'profileUrl': author.get('_sProfileUrl', ''),
                })
        submitter = data.get('_aSubmitter') or {}
        summary = _record_summary(data)
        result = {
            'id': data.get('_idRow'),
            'model': data.get('_sModelName', model),
            'name': data.get('_sName', ''),
            'description': (data.get('_sDescription') or '')[:2000],
            'textHtml': (data.get('_sText') or '')[:200000],
            'nsfw': summary['nsfw'],
            'thumbnail': summary['thumbnail'],
            'thumbnailSfw': summary['thumbnailSfw'],
            'submitter': summary['submitter'],
            'submitterAvatar': submitter.get('_sAvatarUrl', ''),
            'submitterProfileUrl': submitter.get('_sProfileUrl', ''),
            'category': summary['category'],
            'subCategory': summary['subCategory'],
            'profileUrl': data.get('_sProfileUrl', ''),
            'likes': data.get('_nLikeCount', 0),
            'views': data.get('_nViewCount', 0),
            'downloads': data.get('_nDownloadCount', 0),
            'postCount': data.get('_nPostCount', 0),
            'updatesCount': data.get('_nUpdatesCount', 0),
            'version': data.get('_sVersion', ''),
            'dateAdded': data.get('_tsDateAdded', 0),
            'dateModified': data.get('_tsDateModified', 0),
            'obsolete': bool(data.get('_bIsObsolete')),
            'screenshots': screenshots,
            'credits': credits,
            'files': files,
        }
        _cache_set(cache_key, result)
        return result

    def _post_record(rec: dict) -> dict:
        poster = rec.get('_aPoster') or {}
        return {
            'id': rec.get('_idRow'),
            'textHtml': (rec.get('_sText') or '')[:20000],
            'trashed': (rec.get('_sText') or '') == '[trashed]',
            'dateAdded': rec.get('_tsDateAdded', 0),
            'replyCount': rec.get('_nReplyCount', 0),
            'pinned': bool(rec.get('_iPinLevel')),
            'labels': [str(x) for x in rec.get('_aLabels') or []],
            'posterName': poster.get('_sName', ''),
            'posterAvatar': poster.get('_sAvatarUrl', ''),
            'posterProfileUrl': poster.get('_sProfileUrl', ''),
            'posterTitle': poster.get('_sUserTitle', ''),
        }

    def gb_posts(ctx: ServerContext, params):
        args = params if isinstance(params, dict) else {}
        model = str(args.get('model') or 'Mod')
        item_id = args.get('id')
        if not item_id:
            raise invalid_params('gb.posts requires "id"')
        page = max(1, int(args.get('page', 1)))
        data = _get_json(f'/{urllib.parse.quote(model)}/{int(item_id)}/Posts', {'_nPage': page})
        if not isinstance(data, dict):
            raise invalid_params('invalid posts payload')
        posts = [_post_record(rec) for rec in data.get('_aRecords') or []]
        meta = data.get('_aMetadata') or {}
        return {
            'posts': posts,
            'page': page,
            'totalRecords': meta.get('_nRecordCount', len(posts)),
            'perPage': meta.get('_nPerpage', 15),
            'isComplete': bool(meta.get('_bIsComplete')),
        }

    def gb_post_replies(ctx: ServerContext, params):
        """Replies to a post: GET /Post/{id}/Posts. Verified live; reply
        records carry _idParentPostRow and _aLabels (e.g. 'Submitter')."""
        args = params if isinstance(params, dict) else {}
        post_id = args.get('postId')
        if not post_id:
            raise invalid_params('gb.postReplies requires "postId"')
        page = max(1, int(args.get('page', 1)))
        data = _get_json(f'/Post/{int(post_id)}/Posts', {'_nPage': page})
        if not isinstance(data, dict):
            raise invalid_params('invalid replies payload')
        posts = [_post_record(rec) for rec in data.get('_aRecords') or []]
        meta = data.get('_aMetadata') or {}
        return {
            'posts': posts,
            'page': page,
            'totalRecords': meta.get('_nRecordCount', len(posts)),
            'perPage': meta.get('_nPerpage', 15),
            'isComplete': bool(meta.get('_bIsComplete')),
        }

    def gb_updates(ctx: ServerContext, params):
        args = params if isinstance(params, dict) else {}
        model = str(args.get('model') or 'Mod')
        item_id = args.get('id')
        if not item_id:
            raise invalid_params('gb.updates requires "id"')
        page = max(1, int(args.get('page', 1)))
        data = _get_json(f'/{urllib.parse.quote(model)}/{int(item_id)}/Updates', {'_nPage': page})
        if not isinstance(data, dict):
            raise invalid_params('invalid updates payload')
        updates = []
        for rec in data.get('_aRecords') or []:
            changelog = [
                {'text': str(entry.get('text', '')), 'cat': str(entry.get('cat', ''))}
                for entry in rec.get('_aChangeLog') or []
                if isinstance(entry, dict)
            ]
            updates.append({
                'id': rec.get('_idRow'),
                'name': rec.get('_sName', ''),
                'textHtml': (rec.get('_sText') or '')[:20000],
                'dateAdded': rec.get('_tsDateAdded', 0),
                'profileUrl': rec.get('_sProfileUrl', ''),
                'significant': bool(rec.get('_bIsSignificant')),
                'changelog': changelog,
            })
        meta = data.get('_aMetadata') or {}
        return {
            'updates': updates,
            'page': page,
            'totalRecords': meta.get('_nRecordCount', len(updates)),
            'perPage': meta.get('_nPerpage', 5),
            'isComplete': bool(meta.get('_bIsComplete')),
        }

    def gb_download_start(ctx: ServerContext, params):
        """Enqueue an asynchronous download; progress arrives via
        ``gb.download.progress`` notifications and ``gb.download.list``."""
        args = params if isinstance(params, dict) else {}
        url = str(args.get('downloadUrl') or '').strip()
        name = str(args.get('file') or 'download.bin').strip()
        expected_md5 = str(args.get('md5') or '').strip().lower()
        if not url:
            raise invalid_params('gb.download.start requires "downloadUrl"')
        from studio.server.downloads import get_manager

        try:
            rec = get_manager(ctx).start(
                url=url,
                file=name,
                md5=expected_md5,
                mod_id=int(args.get('modId') or 0),
                mod_name=str(args.get('modName') or ''),
                file_id=int(args.get('fileId') or 0),
                target_ecosystem=str(args.get('targetEcosystem') or ''),
            )
        except ValueError as exc:
            raise invalid_params(str(exc)) from exc
        return {'download': rec}

    def gb_download_redeploy(ctx: ServerContext, params):
        args = params if isinstance(params, dict) else {}
        dl_id = str(args.get('id') or '').strip()
        target_eco = str(args.get('targetEcosystem') or '').strip().lower()
        if not dl_id or not target_eco:
            raise invalid_params('gb.download.redeploy requires "id" and "targetEcosystem"')
        from studio.server.downloads import get_manager
        try:
            rec = get_manager(ctx).redeploy(dl_id, target_eco)
        except ValueError as exc:
            raise invalid_params(str(exc)) from exc
        return {'download': rec}

    def gb_download_list(ctx: ServerContext, params):
        from studio.server.downloads import get_manager

        return {'downloads': get_manager(ctx).list()}

    def gb_download_cancel(ctx: ServerContext, params):
        args = params if isinstance(params, dict) else {}
        dl_id = str(args.get('id') or '')
        if not dl_id:
            raise invalid_params('gb.download.cancel requires "id"')
        from studio.server.downloads import get_manager

        return {'cancelled': get_manager(ctx).cancel(dl_id)}

    def gb_download_remove(ctx: ServerContext, params):
        args = params if isinstance(params, dict) else {}
        dl_id = str(args.get('id') or '')
        if not dl_id:
            raise invalid_params('gb.download.remove requires "id"')
        from studio.server.downloads import get_manager

        return {'removed': get_manager(ctx).remove(dl_id)}

    def gb_download_clear(ctx: ServerContext, params):
        from studio.server.downloads import get_manager

        return {'cleared': get_manager(ctx).clear_finished()}

    registry['gb.categories'] = gb_categories
    registry['gb.feed'] = gb_feed
    registry['gb.detail'] = gb_detail
    registry['gb.posts'] = gb_posts
    registry['gb.postReplies'] = gb_post_replies
    registry['gb.updates'] = gb_updates
    registry['gb.download.start'] = gb_download_start
    registry['gb.download.redeploy'] = gb_download_redeploy
    registry['gb.download.list'] = gb_download_list
    registry['gb.download.cancel'] = gb_download_cancel
    registry['gb.download.remove'] = gb_download_remove
    registry['gb.download.clear'] = gb_download_clear
