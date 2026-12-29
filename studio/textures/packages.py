"""Keep author projects separate from immutable published revisions."""
from configparser import ConfigParser, Error as IniError
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from uuid import uuid4

from studio.paths import Work
from studio.textures.reports import FrameError
from studio.textures.updates import update_review
from studio.textures.manifest import child, identifier, render, validate, read_ini, coordinates, same_geometry


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(uuid4().hex + '.tmp')
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), 'utf-8')
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def write_ini(path, ini):
    with path.open('w', encoding='utf-8') as file:
        ini.write(file)


def project(data: Path, key: str):
    return child(data / Work.TEXTURE_PROJECTS, identifier(key))


def select_variant(rule):
    """Resolve the same choice for Studio's preview and the portable static export."""
    from studio.textures.sources import evaluate_condition
    frames = rule['frames']
    fallback = rule.get('fallback')
    if rule.get('variant') == 'fixed':
        if len(frames) == 1 and not fallback:  # Older drafts kept only the selected frame.
            return frames[0]
    elif rule.get('variant') == 'conditions':
        values = rule.get('values', {})
        if not frames or not values or any(type(v) is not int for v in values.values()):
            raise ValueError('请为已声明的条件变量填写整数')
        chosen = None
        for option in sorted(frames, key=lambda f: f.get('branch', 0)):
            result = evaluate_condition(option.get('condition', ''), option.get('defaults', {}), values)
            if result is None:
                raise ValueError('条件或变量不支持，请改为手动、固定或排除：' + option.get('condition', ''))
            if result and chosen is None:
                chosen = option
        if chosen:
            return chosen
        if fallback == '@original':
            return dict(original=True, id='original', name='使用原图')
    else:
        raise ValueError('请选择固定或条件方案')
    selected = next((f for f in frames if f['id'] == fallback), None)
    if not selected:
        raise ValueError('指定的方案不存在，请重新选择')
    return selected


def prepare(root, draft, output, cancelled=lambda: False, on_frame=None):
    ini = ConfigParser(interpolation=None)
    ini['Mod'] = {k: draft[k] for k in ('id', 'name', 'author', 'version', 'priority') if k in draft}
    ini['Mod'].update(format='1', revision=uuid4().hex)
    (output/'textures').mkdir(parents=True)
    if draft.get('cover'):
        render(child(root, draft['cover'])).save(output/'cover.png')
        ini['Mod']['cover'] = 'cover.png'
    masters = {}
    for rule in draft['rules']:
        if rule.get('group') and rule.get('master'):
            if rule['group'] in masters:
                raise ValueError('Only one master per sync group')
            masters[rule['group']] = rule
    for rule in draft['rules']:
        key = identifier(rule['id'])
        section = 'Texture.' + key
        ini.add_section(section)
        fields = ini[section]
        for field in ('type', 'scope', 'target', 'name', 'width', 'height', 'page', 'control', 'all',
                      'border', 'rect', 'uv', 'ppu', 'texture', 'textureWidth', 'textureHeight',
                      'group', 'master', 'playback', 'order', 'interval_seconds', 'rank'):
            if field in rule:
                fields[field] = str(rule[field])
        if 'pivot' in rule:
            fields['pivot'] = ','.join(map(str, coordinates(rule['pivot'], 2)))
        frames = rule['frames']
        master = rule
        if rule.get('variant') in ('conditions', 'fixed'):
            if rule.get('group'):
                raise ValueError('请先将同步组拆开再固定方案')
            chosen = select_variant(rule)
            frames = [chosen]
            fields['fixed_item'] = '@original' if chosen.get('original') else identifier(chosen['id'])
            master = dict(rule, frames=frames)
        elif any(f.get('condition') for f in frames) and rule.get('variant') != 'carousel':
            if rule.get('variant') != 'manual' or rule.get('playback') != 'manual':
                raise ValueError('请明确选择手动方案、固定图、条件或合并轮播')
            if rule.get('group') and masters.get(rule['group'], {}).get('playback') != 'manual':
                raise ValueError('手动方案不能跟随自动轮播的同步组')
        if rule.get('group'):
            master = masters.get(rule['group'])
            if not master:
                raise ValueError('Select a master for the sync group')
            if len(frames) != len(master['frames']):
                raise ValueError('Fill every sync row or explicitly use the original')
            for field, default in [('playback', 'on_enter'), ('order', 'sequential'), ('interval_seconds', 10)]:
                fields[field] = str(master.get(field, default))
        for n, frame in enumerate(frames, 1):
            if cancelled():
                raise InterruptedError('Publish cancelled')
            if on_frame:
                on_frame(rule, frame)
            item = identifier(frame['id'])
            fields[f'item.{n}'] = identifier(master['frames'][n-1]['id'])
            name = '@original'
            if not frame.get('original'):
                name = f'textures/{key}/{item}.png'
                path = child(output, name)
                path.parent.mkdir(exist_ok=True)
                size = (int(fields['width']), int(fields['height']))
                try:
                    render(child(root, frame['source']), size, frame.get('fit', 'contain'), frame.get('region')).save(path)
                except (ValueError, OSError, SyntaxError, NotImplementedError, KeyError) as exc:
                    raise FrameError(rule, frame, exc) from exc
            fields['file' if len(frames) == 1 else f'frame.{n}'] = name
    if any('\n' in v or '\r' in v for section in ini.values() for v in section.values()):
        raise ValueError('Multiline values are not supported')
    write_ini(output/'texture.ini', ini)
    return validate(output)


def activate(stage, dest, update=False):
    """Stage and destination share a volume. A failed rollback must retain the backup."""
    info = validate(stage)
    dest.parent.mkdir(parents=True, exist_ok=True)
    old = None
    if dest.exists():
        if not update or validate(dest)['id'] != info['id']:
            raise FileExistsError(dest)
        old = stage.parent.parent / ('.previous-' + uuid4().hex)
        dest.rename(old)
    try:
        stage.rename(dest)
    except BaseException:
        if old:
            old.rename(dest)
        raise
    if old:
        shutil.rmtree(old, ignore_errors=True)
    return info


def inventory(plugin):
    for active, folder in ((True, 'mods'), (False, 'disabled_mods'), (None, 'texture_mods')):
        base = child(plugin, folder + ('/.textures' if active is not None else ''))
        if not base.is_dir():
            continue
        for package in base.iterdir():
            if package.name.startswith('.') or not package.is_dir():
                continue
            try:
                info = validate(package)
            except (OSError, ValueError, KeyError, SyntaxError, IniError) as error:
                info = {'error': str(error)}
            yield dict(info, folder=package.name, active=active, path=str(package))


def install(plugin, source, update=False, new_id=None, priority=None, *, commit=lambda: None,
            confirmed_update=None, disabled=False):
    info = validate(source)
    key = identifier(new_id or info['id'])
    existing = [p for p in inventory(plugin) if p.get('id', '').lower() == key.lower() and p['active'] is not None]
    if len(existing) > 1 or existing and not update:
        raise FileExistsError(key)
    if disabled and (not new_id or update):
        raise ValueError('仅另存新包时可直接停用')
    if update and not existing:
        raise ValueError('原包已移除，请重新预览')
    base = 'disabled_mods' if disabled else 'mods'
    dest = Path(existing[0]['path']) if existing else child(plugin, f'{base}/.textures/{key}')
    with TemporaryDirectory(dir=plugin) as temp:
        stage = Path(temp)/'package'
        shutil.copytree(source, stage, symlinks=True)
        if (new_id or priority is not None or not info.get('revision') or
                existing and existing[0].get('revision') == info['revision']):
            ini = read_ini(stage/'texture.ini')
            ini['Mod']['id'] = key
            if priority is not None:
                ini['Mod']['priority'] = str(int(priority))
            ini['Mod']['revision'] = uuid4().hex
            write_ini(stage/'texture.ini', ini)
            report = child(stage, 'report.json')
            if report.is_file():
                try:
                    receipt = json.loads(report.read_text('utf-8'))
                except ValueError:
                    receipt = None
                if isinstance(receipt, dict) and receipt.get('package') == info['id']:
                    receipt.update(package=key, revision=ini['Mod']['revision'])
                    write_json(report, receipt)
        if update and confirmed_update is not None:
            if confirmed_update != update_review(plugin, existing, stage, validate(stage), preview=False):
                raise ValueError('待更新内容或原包已变化，请重新预览')
        commit()
        result = activate(stage, dest, bool(existing))
        return dict(result, path=str(dest), folder=dest.name,
                    active=existing[0]['active'] if existing else not disabled)


def toggle(plugin, key, enabled):
    matches = [p for p in inventory(plugin) if p.get('id') == key and p['active'] is not None]
    if len(matches) != 1:
        raise ValueError(f'Missing or duplicate package: {key}')
    entry = matches[0]
    if entry['active'] == enabled:
        return
    base = 'mods' if enabled else 'disabled_mods'
    dest = child(plugin, base + '/.textures/' + entry['folder'])
    if dest.exists():
        raise FileExistsError(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    Path(entry['path']).rename(dest)


def model_links(plugin, errors=None):
    """One local pair per model. Never read deployment instructions from a mod."""
    links = {}
    for file in child(plugin, 'ui_texture_state/links').glob('*.json'):
        try:
            doc = json.loads(child(file.parent, file.name).read_text('utf-8'))
            key = identifier(doc['textureId'])
            model = doc['modelId']
            if (file.stem != key or not isinstance(model, str) or not model or model.startswith('.')
                    or '/' in model or chr(92) in model or model.casefold() in links
                    or not isinstance(doc.get('results'), dict) or not doc['results'].get('textureRevision')
                    or not isinstance(doc.get('textureEnabled'), bool)):
                raise ValueError('invalid or duplicate link')
            links[model.casefold()] = doc
        except (KeyError, TypeError, ValueError, OSError) as exc:
            message = f'贴图关联文件异常：{file.name} ({exc})'
            if errors is None:
                raise ValueError(message) from exc
            errors.append(message)
    return links


def _model_path(plugin, model):
    if not model or model.startswith('.') or '/' in model or '\\' in model:
        raise ValueError('Choose a top-level EFF model package')
    folders = [child(plugin, f'{base}/{model}') for base in ('mods', 'disabled_mods', 'mod_library')]
    found = [path for path in folders if path.exists()]
    if len(found) != 1:
        raise ValueError('关联模型不存在或同名目录不唯一')
    folder = found[0]
    entries = [child(folder, entry) for entry in ('mod.ini', 'mod.ini.off')]
    if sum(entry.is_file() for entry in entries) != 1:
        raise ValueError('关联模型必须有唯一的 mod.ini 或 mod.ini.off')
    return folder


def _texture_entry(plugin, key):
    packages = [item for item in inventory(plugin) if item.get('id') == key and item['active'] is not None]
    if len(packages) != 1:
        raise ValueError('关联贴图包缺失、损坏或 ID 重复')
    return packages[0]


def _link_report(info, folder):
    return dict(format=1, textureId=info['id'], modelId=folder.name, linked=True,
                textureEnabled=info['active'], modelEnabled=folder.parent.name=='mods' and (folder/'mod.ini').is_file(),
                results=dict(model=folder.parent.name, textureRevision=info.get('revision',''),
                             bindings=len(info['rules'])))


def link_model(plugin, key, model):
    record = child(plugin, 'ui_texture_state/links/' + identifier(key) + '.json')
    if not model:
        record.unlink(missing_ok=True)
        return
    if record.is_file():
        raise ValueError('该贴图包已有关联，请先解除关联')
    folder = _model_path(plugin, model)
    existing = model_links(plugin).get(model.casefold())
    if existing and existing['textureId'] != key:
        raise ValueError('该模型已关联其他贴图包，请先解除关联')
    info = _texture_entry(plugin, key)
    write_json(record, _link_report(info, folder))


def _check_model_conflicts(root, plugin, src, data_root):
    from studio.core.mod_library.scanner import scan_eff_library
    from studio.core.mod_profiles import normalized_character
    entries = scan_eff_library(root, plugin, force=True, data_root=data_root)['entries']
    target = next((entry for entry in entries if Path(entry['path']) == src.resolve()), None)
    if not target:
        raise ValueError('模型库中找不到关联模型，请刷新后重试')
    character = normalized_character(target['char_id'])
    for entry in entries:
        if (character and entry['active'] and entry is not target
                and normalized_character(entry['char_id']) == character):
            raise ValueError(f"请先停用同角色模型：{entry['folder_name']}")


def linked_toggle(plugin, key, enabled, *, from_model=False, root=None, data_root=None):
    record = child(plugin, 'ui_texture_state/links/' + identifier(key) + '.json')
    if not record.is_file():
        if from_model:
            raise ValueError('关联关系已变化，请刷新模组库')
        return toggle(plugin, key, enabled)
    link, = [link for link in model_links(plugin).values() if link['textureId'] == key]
    info = _texture_entry(plugin, key)
    src = _model_path(plugin, link['modelId'])
    if enabled and root is not None:
        _check_model_conflicts(root, plugin, src, data_root)
    if enabled and from_model and not info['active'] and conflicts(info, list(inventory(plugin))):
        raise ValueError('关联贴图存在覆盖，请到贴图页预览冲突后联动启用')
    base = 'mods' if enabled else 'disabled_mods'
    dst = child(plugin, f'{base}/{src.name}')
    texture_src = Path(info['path'])
    texture_dst = child(plugin, f"{base}/.textures/{info['folder']}")
    moves = []
    if src != dst:
        moves.append((src, dst))
    if enabled and (src/'mod.ini.off').is_file():
        moves.append((dst/'mod.ini.off', dst/'mod.ini'))
    if texture_src != texture_dst:
        moves.append((texture_src, texture_dst))
    for _, target in moves:
        if target.exists():
            raise FileExistsError(target)
    completed = []
    try:
        for source, target in moves:
            target.parent.mkdir(parents=True, exist_ok=True)
            source.rename(target)
            completed.append((source, target))
        write_json(record, _link_report(dict(info, active=enabled), dst))
    except BaseException:
        for source, target in reversed(completed):
            target.rename(source)
        raise


def overlaps(left, right):
    """Possible control overlap. Only the plugin can confirm actual visible hits."""
    if any(str(left[k]) != str(right[k]) for k in ('type', 'name', 'width', 'height')):
        return False
    if any(left.get(k) and right.get(k) and left[k] != right[k] for k in ('texture', 'rect', 'texturewidth', 'textureheight')):
        return False
    if not same_geometry(left, right, overlap=True):
        return False
    return (left['scope'] == 'resource' or right['scope'] == 'resource'
            or (left['page'], left['control']) == (right['page'], right['control']))


def conflicts(info, others, legacy=()):
    warnings = []
    for index, rule in enumerate(info['rules']):
        if rule['name']+'.png' in legacy:
            warnings.append(dict(target=rule['name'], source='ui_textures', winner=info['id']))
        for other in [info, *others]:
            if other is not info and (not other.get('active') or other.get('error') or other['id'] == info['id']):
                continue
            for candidate in other['rules'][:index] if other is info else other['rules']:
                if not overlaps(rule, candidate):
                    continue
                a = info['priority'], rule['scope'] == 'control', int(rule.get('rank', 0))
                b = other['priority'], candidate['scope'] == 'control', int(candidate.get('rank', 0))
                warnings.append(dict(target=rule['name'], source=other['id'], binding=rule['id'],
                                     otherBinding=candidate['id'], group=rule.get('group'),
                                     winningBinding=None if a == b else rule['id'] if a > b else candidate['id'],
                                     winner=None if a == b else info['id'] if a > b else other['id']))
    return warnings


def edit_package(data, source):
    """Rehydrate a portable package into an independent project without replacing a draft."""
    info = validate(source)
    key = info['id']
    dest = project(data, key)
    if (dest/'draft.json').exists():
        raise FileExistsError('Open the existing draft before updating this package')
    draft = {k: info.get(k, '') for k in ('id', 'name', 'author', 'version', 'priority')}
    rows, rules = [], []
    for spec in info['rules']:
        rule = {k: spec[k] for k in ('id', 'name', 'type', 'scope', 'page', 'control', 'target',
                'rect', 'texture', 'border', 'uv', 'group', 'playback', 'order') if k in spec}
        for field in ('width','height','master','all','interval_seconds','rank'):
            if field in spec:
                rule[field] = int(spec[field])
        if 'pivot' in spec:
            rule['pivot'] = list(coordinates(spec['pivot'], 2))
        if 'ppu' in spec:
            rule['ppu'] = float(spec['ppu'])
        for field in ('textureWidth','textureHeight'):
            if field.lower() in spec:
                rule[field] = int(spec[field.lower()])
        frames = []
        for item, name in zip(spec['items'], spec['files'], strict=True):
            frame = dict(id=item, name=Path(name).name, width=rule['width'], height=rule['height'])
            if name == '@original':
                frame.update(source='', original=True)
            else:
                row = uuid4().hex
                target = child(dest, f'sources/{row}.png')
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(child(source, name), target)
                frame.update(source=target.relative_to(dest).as_posix(), rowId=row)
                rows.append(dict(frame, id=row))
            frames.append(frame)
        rules.append(dict(rule, frames=frames))
    if info.get('cover'):
        draft['cover'] = f'sources/{uuid4().hex}.png'
        dest.joinpath('sources').mkdir(exist_ok=True, parents=True)
        shutil.copyfile(child(source, info['cover']), child(dest, draft['cover']))
    draft.update(rows=rows, rules=rules)
    write_json(dest/'draft.json', draft)
    return draft
