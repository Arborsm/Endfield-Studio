"""Texture workshop RPC. The selected game is always taken from current settings."""
import base64
from configparser import Error as IniError
from io import BytesIO
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from uuid import uuid4

from studio.paths import Work
from studio.core.mod_library.service import LIBRARY_MUTATION_LOCK
from studio.core.mod_library.prefs import is_folder_ignored
from studio.server.rpc import invalid_params
from studio.textures.catalog import Catalog
from studio.textures.manifest import child, identifier, render, validate, sliced_preview
from studio.textures.packages import conflicts, edit_package, install, inventory, prepare, project, link_model, linked_toggle, model_links, write_json
from studio.textures.sources import import_sources
from studio.textures.updates import update_review
from studio.textures.reports import check_scope, release_report, rendered_scope, row_id
from studio.textures.picks import records, read_pick, pick_source


def preview(image, limit):
    edge = min(2048, max(32, int(limit)))
    image.thumbnail((edge, edge))
    png = BytesIO()
    image.save(png, format='PNG')
    return 'data:image/png;base64,' + base64.b64encode(png.getvalue()).decode()


def _start_release(ctx, params):
    action = params['action']
    label = {'check': '检查贴图包', 'publish': '发布贴图包', 'export': '导出贴图包'}[action]
    draft = params['draft']
    game = ctx.settings().get('game_dir')
    report = ctx.data_root / Work.JOBS / 'textures' / (uuid4().hex + '.json')

    def run(job, progress, log):
        current = None
        total = sum(len(rule['frames']) for rule in draft['rules'])
        count = 0

        def frame_started(rule, frame):
            nonlocal count, current
            current = row_id(frame)
            progress(dict(percent=round(95*count/max(1,total)), name=f"{rule['name']} · {count+1}/{total}"))
            count += 1

        def commit():
            if ctx.settings().get('game_dir') != game:
                raise ValueError('游戏目录已切换，请重新预览')
            with job.lock:
                if job.cancel_requested:
                    raise InterruptedError('已取消')
                job.committing = True

        def execute():
            if ctx.settings().get('game_dir') != game:
                raise ValueError('游戏目录已切换，请重新预览')
            return dispatch(ctx, action, params, cancelled=lambda: job.cancel_requested,
                            on_frame=frame_started, commit=commit, job_report=report)

        try:
            if action == 'publish':
                with ctx.lock_for('ui-textures'), LIBRARY_MUTATION_LOCK:
                    info = execute()
            else:
                info = execute()
        except Exception as exc:
            failure = release_report(draft, action, error=exc, cancelled=job.cancel_requested)
            write_json(report, dict(failure, lastStartedRow=current))
            with job.lock:
                job.artifacts['report'] = str(report)
            raise
        return dict(package=json.dumps(info, ensure_ascii=False), report=str(report))

    return dict(jobId=ctx.jobs.start_callable('textureRelease', label, run).id)


def dispatch(ctx, action, p, *, cancelled=lambda: False, on_frame=None, commit=lambda: None, job_report=None):
    data = ctx.data_root
    configured = ctx.settings().get('game_dir')
    game = Path(configured) if configured else None
    plugin = game/'plugin' if game and (game/'Endfield.exe').is_file() else None
    if action == 'variant':
        from studio.textures.packages import select_variant
        choice = select_variant(p['rule'])
        return dict(id=choice['id'], original=bool(choice.get('original')))
    if action == 'release':
        return _start_release(ctx, p)
    if action in ('status', 'plugin', 'refresh'):
        from studio.textures.runtime import runtime
        return runtime(ctx, plugin, action, p)
    if action == 'list':
        picks, pick_errors = records(plugin) if plugin else ([], [])
        projects = data / Work.TEXTURE_PROJECTS
        packages = list(inventory(plugin)) if plugin else []
        link_errors = []
        links = {item['textureId']: item['modelId'] for item in model_links(plugin, link_errors).values()} if plugin else {}
        for info in packages:
            if info.get('id') in links:
                info['linkedModel'] = links[info['id']]
            if info.get('cover'):
                info['coverPreview'] = preview(render(child(Path(info['path']), info['cover'])), 128)
        draft_ids = []
        draft_meta = {}
        for draft_file in sorted(projects.glob('*/draft.json')):
            key = draft_file.parent.name
            draft_ids.append(key)
            try:
                raw_draft = json.loads(draft_file.read_text(encoding='utf-8'))
                if isinstance(raw_draft, dict):
                    draft_meta[key] = {
                        'name': str(raw_draft.get('name') or ''),
                        'version': str(raw_draft.get('version') or ''),
                        'rulesCount': len(raw_draft.get('rules') or []),
                        'rowsCount': len(raw_draft.get('rows') or []),
                    }
            except (OSError, ValueError, TypeError):
                pass
        return dict(drafts=draft_ids,
                    draftMeta=draft_meta,
                    packages=packages,
                    legacy=[f.name for f in (plugin/'ui_textures').glob('*.png')] if plugin else [],
                    picks=picks, pickErrors=pick_errors, linkErrors=link_errors)
    if action == 'pick':
        if not plugin:
            raise ValueError('请选择游戏目录')
        record = read_pick(plugin, p['id'])
        result = pick_source(Catalog(data), game, record, p)
        if 'assetId' in p and 'output' not in p:
            result['preview'] = preview(render(Path(result['original'])), 512)
        return result
    if action == 'versions':
        return Catalog(data).versions()
    if action == 'search':
        return Catalog(data, p.get('version')).search(**{k:v for k,v in p.items() if k != 'version'})
    if action == 'batch':
        reports = data / Work.JOBS / 'textures'
        assets = p.get('assets')
        measure = bool(p.get('measure'))
        if p.get('retry'):
            previous = json.loads(child(reports, identifier(p['retry'])+'.json').read_text('utf-8'))
            assets = previous['pending']
            measure = previous['measure']
        output = Path(p.get('output', ''))
        if not plugin or not assets or not measure and (not output.is_absolute() or not output.is_dir()):
            raise ValueError('Select game resources and an output folder')
        assets = [dict(assetId=int(a['assetId']), version=a['version']) for a in assets]

        def export(job, progress, log):
            catalog = Catalog(data)
            report = reports / (uuid4().hex + '.json')
            rows = []
            total = len(assets)
            pending = []
            for i, asset in enumerate(assets):
                if job.cancel_requested:
                    pending.extend(assets[i:])
                    break
                row = dict(asset)
                try:
                    if measure:
                        row['width'], row['height'] = catalog.measure(game, row)
                    else:
                        detail = catalog.detail(game, row['version'], row['assetId'])
                        dest = output / f"{row['assetId']}.png"
                        with Path(detail['original']).open('rb') as src, dest.open('xb') as dst:
                            try:
                                shutil.copyfileobj(src, dst)
                                dst.flush()
                            except OSError:
                                dst.close()
                                dest.unlink(missing_ok=True)
                                raise
                        row['path'] = str(dest)
                except Exception as exc:
                    row['error'] = str(exc)
                    pending.append(asset)
                    log(str(exc))
                rows.append(row)
                progress(dict(percent=round(100*(i+1)/total), name=f'{i+1}/{total}'))
            write_json(report, dict(rows=rows, cancelled=job.cancel_requested, pending=pending, measure=measure))
            return dict(report=report, failed=sum('error' in row for row in rows),
                        pending=len(pending), retry=report.stem, operation='measure' if measure else 'export')

        label = '读取贴图尺寸' if measure else '导出贴图原图'
        return dict(jobId=ctx.jobs.start_callable('textures', label, export).id)
    if action == 'material':
        from studio.textures.materials import slots, export_material
        catalog = Catalog(data)
        catalog.check_game(game)
        if p['version'] != catalog.version:
            raise ValueError('Resource index changed')
        asset, = catalog.search(ids=[int(p['assetId'])])
        if asset['category'] not in ('character', 'weapon'):
            raise ValueError('Select a character or weapon texture')
        if 'output' not in p:
            return [slot for _, slot in slots(data, asset['target'])]
        return export_material(data, project(data, p['id']), asset['target'], p['selection'],
                               p['frame'], Path(p['output']))
    if action == 'thumbnail':
        if not plugin:
            raise ValueError('Select a game directory')
        edge = max(32, min(256, int(p.get('limit', 84))))
        path = Catalog(data, p['version']).thumbnail(game, p['assetId'], edge)
        return 'data:image/png;base64,' + base64.b64encode(path.read_bytes()).decode()
    if action == 'detail':
        if not plugin:
            raise ValueError('Select a game directory')
        catalog = Catalog(data, p['version'])
        row = catalog.detail(game, p['version'], p['assetId'], allow_manual=p.get('allowManual', False),
                             manual=p.get('manual'))
        atlas = bool(p.get('atlas') or row.get('regionError'))
        path = Path(row['atlas' if atlas else 'original'])
        limit = max(32, min(2048, int(p.get('limit', 768))))
        cache = path.with_name(f'{path.stem}-v2-{limit}.txt')
        if not atlas and row.get('atlasRegion', {}).get('manual'):
            return dict(row, preview=preview(render(path), limit), showingAtlas=False)
        if not cache.is_file():
            tmp = cache.with_suffix(f'.{uuid4().hex}.tmp')
            tmp.write_text(preview(render(path), limit), 'ascii')
            tmp.replace(cache)
        return dict(row, preview=cache.read_text('ascii'), showingAtlas=atlas)
    if action == 'package':
        if not plugin:
            raise ValueError('Select a game directory')
        if p.get('edit'):
            return edit_package(data, Path(p['path']))
        if 'removePick' in p:
            key = identifier(p['removePick'])
            child(plugin, f'ui_texture_state/picks/{key}.json').unlink()
            return {}
        if 'model' in p:
            if p['model'] and is_folder_ignored(data, plugin, p['model']):
                raise ValueError('不能关联已忽略的模型包')
            link_model(plugin, p['id'], p['model'])
            return {}
        if p.get('enabled') or 'path' in p:
            installed = list(inventory(plugin))
            if 'enabled' in p:
                info, = [item for item in installed if item.get('id') == p['id'] and item['active'] is not None]
            else:
                info = validate(Path(p['path']))
            if p.get('newId'):
                info['id'] = identifier(p['newId'])
            if p.get('priority') is not None:
                info['priority'] = int(p['priority'])
            legacy = [file.name for file in (plugin/'ui_textures').glob('*.png')]
            info['conflicts'] = conflicts(info, installed, legacy)
            if p.get('inspect'):
                if 'path' in p and not p.get('newId'):
                    info['updateReview'] = update_review(plugin, installed, Path(p['path']), info)
                return info
            if p.get('disabled') and (not p.get('newId') or 'enabled' in p):
                raise ValueError('请选择另存新包')
            if p.get('disabled'):
                info['conflicts'] = [c for c in info['conflicts'] if c['source'] == info['id']]
            if any(not item['winner'] for item in info['conflicts']):
                raise ValueError('同级冲突，请先调整包优先级或绑定排序')
            if info['conflicts'] and p.get('confirmed') != info['conflicts']:
                raise ValueError('覆盖范围已变化，请重新检查并确认')
        if 'enabled' in p:
            for link in model_links(plugin).values():
                if link['textureId'] == p['id'] and is_folder_ignored(data, plugin, link['modelId']):
                    raise ValueError('关联模型已被忽略，请解除关联后再试')
            linked_toggle(plugin, p['id'], p['enabled'], root=ctx.resource_root, data_root=data)
            return {}
        if p.get('update') and not p.get('confirmedUpdate'):
            raise ValueError('请先预览并确认更新内容')
        return install(plugin, Path(p['path']), p.get('update', False), p.get('newId'), p.get('priority'),
                       confirmed_update=p.get('confirmedUpdate'), disabled=p.get('disabled', False))
    root = project(data, p['id'])
    draft_path = root/'draft.json'
    if action == 'load':
        return json.loads(draft_path.read_text('utf-8'))
    if action == 'sources':
        return import_sources(root, p['paths'], p.get('efmi', False))
    if action == 'preview':
        item = p['frame']
        image = render(child(root, item['source']), p.get('size'), item.get('fit', 'contain'), item.get('region'))
        if p.get('controlSize'):
            image = sliced_preview(image, p['border'], p['controlSize'])
        return preview(image, p.get('limit', 768))
    draft = p['draft']
    if draft['id'] != p['id']:
        raise ValueError('Mismatched project')
    if action == 'save':
        write_json(draft_path, draft)
        return {}
    indexed = [rule for rule in draft['rules'] if rule.get('assetId') is not None]
    if indexed:
        catalog = Catalog(data)
        catalog.check_game(game)
        for rule in indexed:
            if (rule.get('version') != catalog.version or
                    not catalog.search(ids=[int(rule['assetId'])])):
                raise ValueError(f"资源索引已变化，请重新绑定：{rule['name']}")
    confirmed_scope = p.get('confirmedScope')
    check_scope(draft, action, confirmed_scope)
    with TemporaryDirectory(dir=root) as tmp:
        stage = Path(tmp)/'package'
        info = prepare(root, draft, stage, cancelled, on_frame)
        if action == 'check' or confirmed_scope is not None:
            scope = rendered_scope(draft, game, stage, cancelled)
            if action != 'check' and scope != confirmed_scope:
                raise ValueError('草稿、游戏目录或导出图片已变化，请重新预览并确认')
        report = release_report(draft, action, info)
        if job_report:
            write_json(job_report, report)
        if action == 'check':
            info['reviewScope'] = scope
            info['partial'] = report['partial']
        else:
            write_json(stage/'report.json', report)
        installed = list(inventory(plugin)) if plugin and action != 'export' else []
        legacy = [p.name for p in (plugin/'ui_textures').glob('*.png')] if plugin else []
        info['conflicts'] = conflicts(info, installed, legacy)
        if action == 'check' and plugin:
            info['updateReview'] = update_review(plugin, installed, stage, info)
        if action == 'publish':
            if p.get('update') and not p.get('confirmedUpdate'):
                raise ValueError('请先预览并确认更新内容')
            if any(not item['winner'] for item in info['conflicts']):
                raise ValueError('Equal priority: resolve conflicting targets before publishing')
            if info['conflicts'] and p.get('confirmed') != info['conflicts']:
                raise ValueError('覆盖范围已变化，请重新预览并确认')
            if not plugin or not plugin.is_dir():
                raise ValueError('Select a game with EFF installed')
            from studio.textures.runtime import runtime
            if runtime(ctx, plugin, 'status', {})['state'] not in ('offline','connected','update','disconnected'):
                raise ValueError('Texture plugin is not ready')
            return install(plugin, stage, p.get('update', False), commit=commit,
                           confirmed_update=p.get('confirmedUpdate'))
        if action == 'export':
            dest = Path(p['output'])/identifier(draft['id'])
            if dest.exists():
                raise FileExistsError(dest)
            with TemporaryDirectory(dir=dest.parent) as scratch:
                copy = Path(scratch)/'package'
                shutil.copytree(stage, copy)
                commit()
                copy.rename(dest)
                info['path'] = str(dest)
        return info


def register(registry):
    def handler(action):
        def call(ctx, params):
            try:
                if action in ('save', 'publish', 'export', 'plugin', 'package', 'refresh'):
                    with ctx.lock_for('ui-textures'):
                        if action in ('package', 'publish'):
                            with LIBRARY_MUTATION_LOCK:
                                return dispatch(ctx, action, params or {})
                        return dispatch(ctx, action, params or {})
                return dispatch(ctx, action, params or {})
            except (OSError, KeyError, TypeError, ValueError, IniError, RuntimeError) as exc:
                raise invalid_params(str(exc)) from exc
        return call
    for action in ('list', 'pick', 'versions', 'search', 'thumbnail', 'detail', 'material', 'batch', 'sources', 'preview', 'load', 'save', 'check', 'export',
                   'publish', 'release', 'variant', 'package', 'status', 'plugin', 'refresh'):
        registry['textures.' + action] = handler(action)
