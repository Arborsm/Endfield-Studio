"""EFF KeySwitch parsing, validation, and persistence."""
from __future__ import annotations

from pathlib import Path
import re
from typing import Any

from studio.core.effkeys import (
    EFF_KEY_ALIASES,
    EFF_SPECIAL_KEYS,
    canonical_primary_eff_key,
)
from studio.core.mod_library.scanner import find_mod_inis
from studio.i18n import tr

EFF_RESERVED_KEYS = {'F9', 'F10', 'F11', 'F12', 'INSERT', 'INS', 'HOME', 'END', 'ESCAPE', 'ESC', 'ALT+F4'}

_MODIFIER_ORDER = ('CTRL', 'SHIFT', 'ALT', 'WIN')


def validate_eff_key_expr(raw: str) -> str | None:
    parts = [
        EFF_KEY_ALIASES.get(p.strip().upper(), p.strip().upper())
        for p in re.split(r'[\s+]+', str(raw or '').strip())
        if p.strip()
    ]
    if not parts:
        return None
    mods = parts[:-1]
    if any(m not in _MODIFIER_ORDER for m in mods) or len(set(mods)) != len(mods):
        return None
    canonical = canonical_primary_eff_key(parts[-1])
    if canonical is None:
        return None
    ordered = [m for m in _MODIFIER_ORDER if m in mods]
    return '+'.join(ordered + [canonical])


def load_eff_mod_switches(mod_dir: Path) -> dict[str, Any]:
    """Read [KeySwitchN] entries and key_switch_enabled directly from an EFF mod's mod.ini / mod.ini.off."""
    live, off = find_mod_inis(Path(mod_dir))
    ini_path = live[0] if live else (off[0] if off else None)
    if ini_path is None:
        return {'ini_path': '', 'key_switch_enabled': True, 'switches': []}

    text = ini_path.read_text(encoding='utf-8', errors='replace')
    switches: list[dict[str, Any]] = []
    key_switch_enabled = True
    cur_sec = ''
    cur: dict[str, Any] | None = None

    def flush() -> None:
        nonlocal cur
        if cur is not None:
            if cur['section'].startswith('KeySwitch') or cur['variable']:
                switches.append(cur)
            cur = None

    for raw in text.splitlines():
        if raw[:1] in (' ', '\t'):
            continue
        s = raw.strip()
        if s.startswith('[') and s.endswith(']'):
            flush()
            cur_sec = s[1:-1].strip()
            if cur_sec.startswith('Key'):
                cur = {'section': cur_sec, 'key': '', 'label': cur_sec, 'type': 'cycle', 'variable': '', 'values': ''}
            continue
        if '=' not in s or s.startswith((';', '#')):
            continue
        k, v = s.split('=', 1)
        k = k.strip()
        v = v.strip()
        if cur_sec == 'Mod' and k.lower() == 'key_switch_enabled':
            key_switch_enabled = v.lower() not in ('0', 'false')
        elif cur is not None:
            kl = k.lower()
            if kl == 'key':
                cur['key'] = v
            elif kl == 'label':
                cur['label'] = v
            elif kl == 'type':
                cur['type'] = v
            elif k.startswith('$'):
                cur['variable'] = k
                cur['values'] = v
    flush()
    return {
        'ini_path': str(ini_path),
        'key_switch_enabled': key_switch_enabled,
        'switches': switches,
    }


def save_eff_mod_switches(
    ini_path: Path,
    edits: dict[str, dict[str, str]],
    key_switch_enabled: bool | None = None,
) -> Path:
    """Safely update key= and label= inside [KeySwitchN] sections (and optional key_switch_enabled) in-place."""
    ini = Path(ini_path)
    if not ini.is_file():
        raise RuntimeError(tr('library.errors.ini_missing', path=ini))
    raw_text = ini.read_text(encoding='utf-8', errors='replace')
    newline = '\r\n' if '\r\n' in raw_text else '\n'
    lines = raw_text.splitlines()

    # Validate keys before writing
    used_keys: set[str] = set()
    for sec, cfg in edits.items():
        k_raw = str(cfg.get('key') or '').strip()
        if k_raw:
            norm = validate_eff_key_expr(k_raw)
            if not norm:
                raise RuntimeError(tr('library.errors.invalid_key', section=sec, key=k_raw))
            if norm in EFF_RESERVED_KEYS:
                raise RuntimeError(tr('library.errors.reserved_key_conflict', section=sec, key=norm))
            if norm in used_keys:
                raise RuntimeError(tr('library.errors.duplicate_key', key=norm))
            used_keys.add(norm)
            cfg['key'] = norm

    out_lines: list[str] = []
    cur_sec = ''
    sec_has_label = False
    sec_has_key = False
    mod_has_kse = False

    def finalize_section() -> None:
        nonlocal sec_has_label, sec_has_key, mod_has_kse
        if cur_sec == 'Mod' and key_switch_enabled is not None and not mod_has_kse:
            out_lines.append(f'key_switch_enabled={1 if key_switch_enabled else 0}')
        elif cur_sec in edits:
            cfg = edits[cur_sec]
            if not sec_has_key and cfg.get('key'):
                out_lines.append(f"key={cfg['key']}")
            if not sec_has_label and cfg.get('label'):
                out_lines.append(f"label={cfg['label']}")
        sec_has_label = False
        sec_has_key = False
        mod_has_kse = False

    for line in lines:
        s = line.strip()
        if s.startswith('[') and s.endswith(']'):
            finalize_section()
            cur_sec = s[1:-1].strip()
            out_lines.append(line)
            continue
        if cur_sec == 'Mod' and key_switch_enabled is not None and s.lower().startswith('key_switch_enabled='):
            mod_has_kse = True
            out_lines.append(f'key_switch_enabled={1 if key_switch_enabled else 0}')
            continue
        if cur_sec in edits and '=' in s and not s.startswith(';'):
            k = s.split('=', 1)[0].strip().lower()
            cfg = edits[cur_sec]
            if k == 'key' and cfg.get('key'):
                sec_has_key = True
                out_lines.append(f"key={cfg['key']}")
                continue
            if k == 'label' and cfg.get('label') is not None:
                sec_has_label = True
                out_lines.append(f"label={cfg['label']}")
                continue
        out_lines.append(line)
    finalize_section()

    ini.write_text(newline.join(out_lines) + newline, encoding='utf-8')
    return ini
