"""Review a same-ID replacement against the exact installed package."""
from hashlib import file_digest, sha256
import json
from pathlib import Path

from studio.textures.manifest import child, identifier


def _snapshot(root, *, incoming=False):
    # Local review only: no persistent texture index or content-based target lookup.
    files = {}
    for path in root.rglob('*'):
        name = path.relative_to(root).as_posix()
        if not child(root, name).is_file():
            continue
        if incoming and name in ('texture.ini', 'report.json'):
            # The generated revision and report change between check and publish.
            continue
        with path.open('rb') as stream:
            files[name.casefold()] = file_digest(stream, 'sha256').hexdigest()
    return files


def _key(rule):
    return 'g/' + rule['group'] if rule.get('group') else 'b/' + rule['id']


def _position(plugin, package, key):
    path = child(plugin, f'ui_texture_state/progress/{package}/{key}.txt')
    if not path.is_file():
        return None
    try:
        with path.open('r', encoding='ascii') as stream:
            current, elapsed, paused, restored = stream.readline(256).split()
            if not elapsed.isdecimal() or paused not in ('0', '1') or restored not in ('0', '1'):
                return ''
            return identifier(current)
    except (OSError, ValueError):
        return ''


def _progress(plugin, package, before, after):
    old = {_key(r): r for r in before}
    new = {_key(r): r for r in after}
    for key, rule in old.items():
        current = _position(plugin, package, key)
        if current is None:
            continue
        target = new.get(key)
        if not current:
            effect = 'unknown'
        elif not target:
            effect = 'detached'
        elif current in target['items']:
            effect = 'retained'
        else:
            effect = 'removed'
        yield dict(key=key, current=current, effect=effect,
                   before=rule['items'].index(current)+1 if current in rule['items'] else None,
                   after=target['items'].index(current)+1 if effect == 'retained' else None)


def update_review(plugin, installed, source, incoming, *, preview=True):
    matches = [p for p in installed if p['active'] is not None and
               p.get('id', '').casefold() == incoming['id'].casefold()]
    if not matches:
        return None
    if len(matches) != 1:
        raise ValueError('同 ID 的已安装包不唯一，请先处理重复包')
    old = matches[0]
    baseline = _snapshot(Path(old['path']))
    replacement = _snapshot(source, incoming=True)
    manifest = {k: v for k, v in incoming.items() if k not in ('revision', 'conflicts', 'reviewScope', 'partial')}
    snapshot = [str(Path(old['path']).resolve()), baseline, manifest, replacement]
    token = sha256(json.dumps(snapshot, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    if not preview:
        return token
    previous = {r['id']: r for r in old['rules']}
    changes = []
    for rule in incoming['rules']:
        prior = previous.pop(rule['id'], None)
        if not prior:
            kind = 'added'
        elif prior != rule or any(baseline.get(f.casefold()) != replacement.get(f.casefold()) for f in rule['files']):
            kind = 'modified'
        else:
            kind = 'unchanged'
        changes.append(dict(id=rule['id'], name=rule['name'], kind=kind,
                            previousName=prior['name'] if prior else None))
    for rule in previous.values():
        changes.append(dict(id=rule['id'], name=rule['name'], kind='removed'))
    return dict(token=token, changes=changes, active=old['active'], version=old.get('version'),
                priority=old['priority'], progress=list(_progress(plugin, old['id'], old['rules'], incoming['rules'])))
