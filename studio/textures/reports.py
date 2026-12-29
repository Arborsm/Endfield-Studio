"""Worksheet validation and per-binding release receipts."""
from collections import defaultdict
from hashlib import file_digest, sha256
import json


class FrameError(ValueError):
    def __init__(self, rule, frame, exc):
        self.failed_frame = (rule['id'], frame['id'])
        super().__init__(f"{rule['name']} / {frame.get('name', frame['id'])}: {exc}")


def row_id(frame):
    return frame.get('rowId') or frame['id']


def check_scope(draft, action, confirmation):
    rows = draft.get('rows', [])
    by_id = {row['id']: row for row in rows}
    if len(by_id) != len(rows):
        raise ValueError('工作单包含重复素材 ID')
    selected = set()
    for rule in draft['rules']:
        for frame in rule['frames']:
            if frame.get('original'):
                continue
            key = row_id(frame)
            row = by_id.get(key)
            if row and (row.get('excluded') or row.get('error') or row.get('source') != frame.get('source')):
                raise ValueError('绑定引用了已排除、不可用或已更改的素材：' + row['name'])
            if not row and (rows or frame.get('rowId')):
                raise ValueError('工作单缺少绑定的素材：' + key)
            selected.add(key)
    pending = [r['name'] for r in rows if not r.get('excluded') and r['id'] not in selected]
    if pending:
        raise ValueError('Unbound: ' + ', '.join(pending))
    partial = any(row.get('excluded') for row in rows)
    if action != 'check' and partial and confirmation is None:
        raise ValueError('请重新预览并确认导出范围和排除项')


def rendered_scope(draft, game, stage, cancelled):
    # Check the rendered copies that will be committed, never reread mutable sources.
    # The generated manifest's semantics come from the draft; its revision is random.
    payload = json.dumps([draft, str(game)], sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    scope = sha256(payload.encode())
    for path in sorted(stage.rglob('*.png')):
        if cancelled():
            raise InterruptedError('已取消')
        with path.open('rb') as stream:
            entry = [path.relative_to(stage).as_posix(), file_digest(stream, 'sha256').hexdigest()]
        scope.update(json.dumps(entry, ensure_ascii=False).encode())
    return scope.hexdigest()


def release_report(draft, action, info=None, *, error=None, cancelled=False):
    uses = defaultdict(list)
    for index, rule in enumerate(draft['rules']):
        binding = info['rules'][index] if info else {}
        fixed = binding.get('fixed_item')
        for frame in rule['frames']:
            key = row_id(frame)
            status, reason = 'exported', None
            if cancelled:
                status = 'cancelled'
            elif error is not None:
                if getattr(error, 'failed_frame', None) == (rule['id'], frame['id']):
                    status, reason = 'failed', str(error)
                else:
                    status = 'not_exported'
            elif fixed == '@original' or frame.get('original'):
                status, reason = 'original', '使用原图'
            elif fixed and frame['id'] != fixed:
                status, reason = 'not_selected', '本次固定方案未选中此项'
            elif fixed:
                status = 'fixed'
                reason = '按变量选定单图' if rule.get('variant') == 'conditions' else '手动选定单图'
            elif action == 'check':
                status = 'ready'
            uses[key].append(dict(target=rule['name'], binding=rule['id'], item=frame['id'],
                                  scope=rule.get('scope'), control=rule.get('control'),
                                  size=[rule.get('width'), rule.get('height')], region=frame.get('region'),
                                  status=status, reason=reason, fit=frame.get('fit', 'contain')))
    rows = []
    for row in draft.get('rows', []):
        targets = uses.get(row['id'], [])
        outcomes = {target['status'] for target in targets}
        reason = row.get('error')
        if row.get('excluded'):
            status = 'excluded'
            reason = reason or '用户排除'
        elif not targets:
            status = 'cancelled' if cancelled else 'unbound'
            reason = reason or ('已取消' if cancelled else '尚未绑定目标')
        elif 'failed' in outcomes:
            status, reason = 'failed', str(error)
        elif len(outcomes) > 1:
            status = 'mixed'
        else:
            status = targets[0]['status']
            reason = reason or targets[0]['reason']
        source = {k: row[k] for k in ('id', 'name', 'ini', 'section', 'line', 'entry', 'trace', 'resource',
                                       'resourceIni', 'alias', 'file', 'condition', 'width', 'height') if k in row}
        rows.append(dict(source, status=status, reason=reason, uses=targets))
    return dict(action=action, package=draft['id'], revision=info.get('revision') if info else None,
                partial=any(r['status'] == 'excluded' for r in rows), cancelled=cancelled,
                error=str(error) if error is not None else None, rows=rows)
