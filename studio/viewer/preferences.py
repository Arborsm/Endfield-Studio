"""EFF preferences: only [Values] belongs to the viewer's variable editor."""
from __future__ import annotations

import json
import math
from pathlib import Path
import re
import tempfile

PREFERENCES = 'studio_preferences.json'
_MAX_BYTES = 512 * 1024
_OWNER = '; EFF Mod ID: '
_VARIABLE = re.compile(r'\$[A-Za-z_]\w*', re.ASCII)


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError('duplicate preference keys')
    return data


def _snapshot(path: Path, owner: str) -> dict[str, str]:
    if path.is_symlink() or not path.is_file():
        raise ValueError('invalid preference snapshot')
    with path.open('rb') as stream:
        raw = stream.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES:
        raise ValueError('preference snapshot too large')
    try:
        data = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique)
        if (isinstance(data, dict) and data.keys() == {'version', 'modId', 'values'}
                and type(data['version']) is int and data['version'] == 1 and data['modId'] == owner
                and isinstance(data['values'], dict) and len(data['values']) <= 4096
                and all(_VARIABLE.fullmatch(k) and type(v) in (int, float) and math.isfinite(v)
                        for k, v in data['values'].items())):
            return {k: str(v) for k, v in data['values'].items()}
    except (RecursionError, OverflowError) as exc:
        raise ValueError('invalid preference snapshot') from exc
    raise ValueError('invalid or foreign preference snapshot')


def _replace(path: Path, text: str) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, mode='w', encoding='utf-8', delete_on_close=False) as tmp:
        tmp.write(text)
        tmp.close()
        Path(tmp.name).replace(path)


def read_preferences(path: Path, owner: str) -> tuple[dict[str, str], list[str]]:
    """Accept the declared ID or the older EFF installation-qualified tag."""
    values = {}
    other = []
    if not path.is_file():
        snapshot = path.with_name(PREFERENCES)
        if snapshot.is_file():
            values = _snapshot(snapshot, owner)
        return values, other
    section = ''
    tagged = False
    for raw in path.read_text(encoding='utf-8-sig').splitlines():
        text = raw.strip()
        if text.startswith(_OWNER):
            name = text[len(_OWNER):]
            if tagged or (name != owner and not re.fullmatch(re.escape(owner) + r'_INSTANCE_[0-9a-fA-F]{64}', name)):
                raise ValueError('state.ini belongs to another Mod ID')
            tagged = True
            continue
        if text.startswith('['):
            section = text
        if section in ('[Stage]', '[Settings]'):
            other.append(raw)
        elif section in ('', '[Values]'):
            var, sep, raw_value = text.partition('=')
            if sep and _VARIABLE.fullmatch(var.strip()):
                values[var.strip()] = raw_value.strip()
    return values, other


def save_preferences(path: Path, owner: str, updates: dict) -> None:
    values, other = read_preferences(path, owner)
    for key, value in updates.items():
        var = key if key.startswith('$') else '$' + key
        if not _VARIABLE.fullmatch(var) or not isinstance(value, (float, int)) or not math.isfinite(value):
            raise ValueError(f'invalid EFF preference {var}')
        values[var] = str(int(value) if isinstance(value, bool) else value)
    lines = ['; EFF runtime preferences, not Mod actions', _OWNER + owner, '[Values]']
    lines.extend(f'{var}={values[var]}' for var in sorted(values))
    lines.extend(other)
    # A runtime poll should never observe half a three-channel update.
    _replace(path, '\n'.join(lines) + '\n')
    snapshot = path.with_name(PREFERENCES)
    if not (path.parent / 'studio_panel.json').is_file() and not snapshot.is_file():
        return
    # A sidecar never overrides a newer EFF save or another installation's ID.
    if snapshot.exists() or snapshot.is_symlink():
        try:
            _snapshot(snapshot, owner)
        except ValueError:
            return
    numbers = {}
    for key, value in values.items():
        try:
            n = float(value)
        except ValueError:
            continue
        if math.isfinite(n):
            numbers[key] = n
    payload = json.dumps({'version': 1, 'modId': owner, 'values': numbers}, ensure_ascii=False)
    if len(numbers) <= 4096 and len(payload.encode('utf8')) < _MAX_BYTES:
        _replace(snapshot, payload + '\n')
