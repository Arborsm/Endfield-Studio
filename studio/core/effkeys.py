"""Qt-free EFF hotkey validation, formatting, and default-key resolution."""
from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from typing import Any

from studio.pipeline.efmi.keymap import split_key_chord

_MODIFIER_ORDER = ('CTRL', 'SHIFT', 'ALT', 'WIN')

EFF_KEY_ALIASES: dict[str, str] = {
    'SLASH': '/',
    'CONTROL': 'CTRL',
    'LEFTCONTROL': 'LEFTCTRL',
    'RIGHTCONTROL': 'RIGHTCTRL',
    'GRAVE': 'TILDE',
    'MENU': 'APPS',
    'PAD_MENU': 'PAD_START',
    'PAD_VIEW': 'PAD_BACK',
    'PAD_CROSS': 'PAD_A',
    'PAD_CIRCLE': 'PAD_B',
    'PAD_SQUARE': 'PAD_X',
    'PAD_TRIANGLE': 'PAD_Y',
    'PAD_L1': 'PAD_LB',
    'PAD_R1': 'PAD_RB',
    'PAD_L2': 'PAD_LT',
    'PAD_R2': 'PAD_RT',
    'PAD_L3': 'PAD_LS',
    'PAD_R3': 'PAD_RS',
    'MOUSELEFT': 'MOUSE1',
    'MOUSERIGHT': 'MOUSE2',
    'MOUSEMIDDLE': 'MOUSE3',
    'MOUSEX1': 'MOUSE4',
    'MOUSEX2': 'MOUSE5',
}

#: Exact special-key vocabulary accepted by ``ssice-a/EFF`` v2.0.25
#: (``tools/nativepack/input_keys.def``) and ``EFF_Blender`` v0.50.42+.
#: ``input_keys.def`` is unchanged through EFF v2.0.37.
EFF_SPECIAL_KEYS = frozenset({
    'BACKSPACE', 'TAB', 'CLEAR', 'ENTER', 'MAINENTER', 'NUMPADENTER',
    'LEFTSHIFT', 'RIGHTSHIFT', 'LEFTCTRL', 'RIGHTCTRL',
    'LEFTALT', 'RIGHTALT', 'LEFTWIN', 'RIGHTWIN',
    'PAUSE', 'CAPSLOCK', 'KANA', 'IMEON', 'JUNJA', 'FINAL', 'HANJA', 'IMEOFF',
    'ESC', 'CONVERT', 'NONCONVERT', 'ACCEPT', 'MODECHANGE', 'SPACE',
    'PAGEUP', 'PAGEDOWN', 'END', 'HOME', 'LEFT', 'UP', 'RIGHT', 'DOWN',
    'SELECT', 'PRINT', 'EXECUTE', 'PRINTSCREEN', 'INSERT', 'DELETE', 'HELP',
    'APPS', 'SLEEP',
    'NUMPADMULTIPLY', 'NUMPADPLUS', 'NUMPADSEPARATOR', 'NUMPADMINUS',
    'NUMPADDECIMAL', 'NUMPADDIVIDE', 'NUMLOCK', 'SCROLLLOCK',
    'BROWSERBACK', 'BROWSERFORWARD', 'BROWSERREFRESH', 'BROWSERSTOP',
    'BROWSERSEARCH', 'BROWSERFAVORITES', 'BROWSERHOME',
    'VOLUMEMUTE', 'VOLUMEDOWN', 'VOLUMEUP',
    'MEDIANEXT', 'MEDIAPREVIOUS', 'MEDIASTOP', 'MEDIAPLAYPAUSE',
    'MAIL', 'MEDIASELECT', 'LAUNCHAPP1', 'LAUNCHAPP2',
    'SEMICOLON', 'EQUAL', 'COMMA', 'MINUS', 'PERIOD', '/', 'SLASH', 'TILDE',
    'LEFTBRACKET', 'BACKSLASH', 'RIGHTBRACKET', 'QUOTE', 'OEM102',
    'MOUSE1', 'MOUSE2', 'MOUSE3', 'MOUSE4', 'MOUSE5',
    'WHEELUP', 'WHEELDOWN', 'WHEELLEFT', 'WHEELRIGHT',
    'PAD_A', 'PAD_B', 'PAD_X', 'PAD_Y', 'PAD_LB', 'PAD_RB',
    'PAD_BACK', 'PAD_START', 'PAD_LS', 'PAD_RS',
    'PAD_DPAD_UP', 'PAD_DPAD_DOWN', 'PAD_DPAD_LEFT', 'PAD_DPAD_RIGHT',
    'PAD_LT', 'PAD_RT',
    'PAD_LS_UP', 'PAD_LS_DOWN', 'PAD_LS_LEFT', 'PAD_LS_RIGHT',
    'PAD_RS_UP', 'PAD_RS_DOWN', 'PAD_RS_LEFT', 'PAD_RS_RIGHT',
    'PAD_GUIDE', 'PAD_SHARE',
})

_DISPLAY_NAMES = {
    'CTRL': 'Ctrl',
    'SHIFT': 'Shift',
    'ALT': 'Alt',
    'WIN': 'Win',
    'PAGEUP': 'PageUp',
    'PAGEDOWN': 'PageDown',
    'BACKSPACE': 'Backspace',
    'CAPSLOCK': 'CapsLock',
    'INSERT': 'Insert',
    'DELETE': 'Delete',
    'HOME': 'Home',
    'END': 'End',
    'LEFT': 'Left',
    'RIGHT': 'Right',
    'UP': 'Up',
    'DOWN': 'Down',
    'SPACE': 'Space',
    'ENTER': 'Enter',
    'MAINENTER': 'MainEnter',
    'NUMPADENTER': 'NumpadEnter',
    'ESC': 'Esc',
    'TAB': 'Tab',
    'TILDE': '~',
    'NUMPADPLUS': 'Numpad+',
    'NUMPADMINUS': 'Numpad-',
    'NUMPADMULTIPLY': 'Numpad*',
    'NUMPADDIVIDE': 'Numpad/',
    'NUMPADDECIMAL': 'Numpad.',
}


def switch_control_id(namespace: str, variable: str) -> str:
    """Stable ID shared with EFF_Blender's `$switch_<eiem_control_id>` name."""
    return hashlib.sha256(f'{namespace}\0{variable}'.encode('utf-8')).hexdigest()[:16]


def canonical_primary_eff_key(key: str) -> str | None:
    """Validate and canonicalize one non-modifier key token against EFF v2.0.25 rules."""
    up = EFF_KEY_ALIASES.get(key.upper(), key.upper())
    if (
        re.fullmatch(r'[A-Z0-9]', up)
        or re.fullmatch(r'NUMPAD[0-9]', up)
        or re.fullmatch(r'F(?:[1-9]|1[0-9]|2[0-4])', up)
        or up in EFF_SPECIAL_KEYS
    ):
        return '/' if up == 'SLASH' else up
    if m := re.fullmatch(r'JOY_BUTTON([0-9]+)', up):
        num = int(m.group(1))
        return f'JOY_BUTTON{num}' if 1 <= num <= 256 else None
    if m := re.fullmatch(r'JOY_AXIS([0-9]+)_(NEG|POS)', up):
        num = int(m.group(1))
        return f'JOY_AXIS{num}_{m.group(2)}' if 1 <= num <= 32 else None
    if m := re.fullmatch(r'JOY_HAT([0-9]+)_(UP|RIGHT|DOWN|LEFT)', up):
        num = int(m.group(1))
        return f'JOY_HAT{num}_{m.group(2)}' if 1 <= num <= 16 else None
    if m := re.fullmatch(r'VK(0X[0-9A-F]+|[0-9]+)', up):
        raw_num = m.group(1)
        num = int(raw_num[2:], 16) if raw_num.startswith('0X') else int(raw_num)
        return f'VK{num}' if 1 <= num <= 0xFE else None
    return None


def normalize_switch_chord(raw: str) -> str:
    """Normalize EFMI/d3dx spellings (``ALT LEFT``, ``no_ctrl =``, ``VK_OEM_PERIOD``) to EFF chords."""
    modifiers, key = split_key_chord(raw)
    return '+'.join(modifiers + [key]) if key else ''


def validate_eff_key(raw: str) -> str | None:
    """Validate and normalize a hotkey string using EFF & EFF_Blender's exact runtime vocabulary."""
    modifiers, key = split_key_chord(raw)
    if not key:
        return None
    norm_mods = [EFF_KEY_ALIASES.get(m.upper(), m.upper()) for m in modifiers]
    if any(m not in _MODIFIER_ORDER for m in norm_mods):
        return None
    if len(set(norm_mods)) != len(norm_mods):
        return None
    canonical_key = canonical_primary_eff_key(key)
    if canonical_key is None:
        return None
    ordered = [m for m in _MODIFIER_ORDER if m in norm_mods]
    return '+'.join(ordered + [canonical_key])


def format_eff_key_display(key: str) -> str:
    """Format canonical EFF key (e.g. ``CTRL+NUMPADDECIMAL`` -> ``Ctrl+Numpad.``) like the in-game panel."""
    if not key:
        return ''
    out_parts: list[str] = []
    for p in key.split('+'):
        up = p.upper()
        if up in _DISPLAY_NAMES:
            out_parts.append(_DISPLAY_NAMES[up])
        elif re.fullmatch(r'NUMPAD[0-9]', up):
            out_parts.append('Numpad' + up[6:])
        else:
            out_parts.append(p)
    return '+'.join(out_parts)


def _clean_switch_label(variable: str) -> str:
    raw = variable.lstrip('$')
    if '\\' in raw:
        raw = raw.rsplit('\\', 1)[-1]
    raw = re.sub(r'^(?:ui_show_|zfgui_show_)', '', raw, flags=re.IGNORECASE)
    raw = re.sub(r'^draw_(?:component_|c)\d+_(?:[0-9a-f]{8}_)?', '', raw, flags=re.IGNORECASE)
    raw = re.sub(r'^swapvar_', '', raw, flags=re.IGNORECASE)
    raw = raw.strip('_ ')
    return raw or ('EFMI_' + variable.lstrip('$').replace('\\', '_'))


def allocate_switch_label(variable: str, occupied: set[str], preferred: str = '') -> str:
    """Allocate a unique UTF-8-bounded collection/switch label."""
    default_col_name = _clean_switch_label(variable)
    desired_label = preferred or default_col_name

    def fit_utf8(text: str, max_bytes: int = 58) -> str:
        if len(text.encode('utf-8')) <= max_bytes:
            return text
        out_chars: list[str] = []
        used_bytes = 0
        for ch in text:
            byte_len = len(ch.encode('utf-8'))
            if used_bytes + byte_len > max_bytes:
                break
            out_chars.append(ch)
            used_bytes += byte_len
        return ''.join(out_chars) or default_col_name

    base_col = fit_utf8(desired_label, 58)
    col_name = base_col
    suffix = 2
    while col_name in occupied:
        tag = f'_{suffix}'
        col_name = fit_utf8(desired_label, 58 - len(tag)) + tag
        suffix += 1
    return col_name


def declared_switch_key(raw: str, validate: Any = validate_eff_key) -> str | None:
    """Return the canonical key an author binding requests, if it is valid."""
    candidate = normalize_switch_chord(raw) or str(raw or '')
    if not candidate:
        return None
    try:
        return validate(candidate)
    except (RuntimeError, ValueError):
        return None


def declared_switch_keys(
    raws: Iterable[str], validate: Any = validate_eff_key
) -> frozenset[str]:
    """Canonical author-declared keys that auto allocation must leave alone."""
    return frozenset(
        key
        for key in (declared_switch_key(raw, validate) for raw in raws)
        if key
    )


def resolve_default_eff_keys(switches: list[dict[str, Any]]) -> None:
    """Assign preview bindings in the same order as the Blender exporter."""
    switches.sort(key=lambda item: switch_order(item['variable']))
    raws = [str(item.get('source_key', '') or '') for item in switches]
    reserved = declared_switch_keys(raws)
    used: set[str] = set()
    labels = {'EFF Switches'}
    for item, raw in zip(switches, raws):
        item['label'] = allocate_switch_label(item['variable'], labels)
        labels.add(item['label'])
        key = allocate_switch_key(raw, used, validate_eff_key, reserved)
        item['default_eff_key'] = key
        item['key_auto_mapped'] = key != validate_eff_key(raw)


def switch_order(variable: str) -> tuple[int, str, str]:
    suffix = re.search(r'(\d+)$', variable)
    return (int(suffix.group()) if suffix else 9999, variable.casefold(), variable)


RESERVED_SWITCH_KEYS = frozenset({
    'F9',
    'F10',
    'F11',
    'F12',
    'INSERT',
    'INS',
    'HOME',
    'END',
    'ESCAPE',
    'ESC',
    'PRINTSCREEN',
    'ALT+F4',
})
FALLBACK_SWITCH_KEYS = tuple(
    [f'{mod}+{i}' for mod in ('CTRL+SHIFT', 'SHIFT+ALT') for i in range(1, 10)]
    + [
        f'{mod}+{letter}'
        for mod in ('CTRL+SHIFT', 'SHIFT+ALT')
        for letter in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
    ]
    + [f'{mod}+F{i}' for mod in ('CTRL', 'SHIFT') for i in range(1, 9)]
    + [f'{mod}+{i}' for mod in ('ALT', 'CTRL', 'SHIFT') for i in range(1, 10)]
    + [f'F{i}' for i in (*range(4, 9), *range(13, 25))]
    + [f'CTRL+ALT+{i}' for i in range(1, 10)]
    + [f'CTRL+ALT+{letter}' for letter in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ']
)


def allocate_switch_key(
    raw: str,
    used: set[str],
    validate: Any,
    reserved: Iterable[str] = (),
) -> str:
    """Allocate a non-conflicting EFF hotkey from ``raw`` or the fallback pool.

    ``reserved`` lists author-declared canonical keys (``declared_switch_keys``):
    the raw binding is always tried first so a switch keeps its own declaration,
    while automatic fallback allocation skips keys that a later real declaration
    has claimed.
    """
    reserved_keys = frozenset(reserved)

    def _candidate(candidate: str, *, honour_reserved: bool) -> str:
        if not candidate:
            return ''
        try:
            key = validate(candidate)
        except (RuntimeError, ValueError):
            return ''
        if not key or key in used or key.upper() in RESERVED_SWITCH_KEYS:
            return ''
        if honour_reserved and key in reserved_keys:
            return ''
        return key

    normalized = normalize_switch_chord(raw) or raw
    key = _candidate(normalized, honour_reserved=False)
    if not key:
        for candidate in FALLBACK_SWITCH_KEYS:
            key = _candidate(candidate, honour_reserved=True)
            if key:
                break
    if not key:
        raise RuntimeError('no available EFF fallback switch key')
    used.add(key)
    return key
