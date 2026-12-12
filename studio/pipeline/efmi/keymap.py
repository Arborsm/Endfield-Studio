"""EFMI/3DMigoto key chord parser and EFF runtime key translation.

EFF's C++ runtime key parser (``reference/upstream/EFF/src/eiem_keys.h``) and
``EFF_Blender`` (``eiem_blender_controls.validate_switch_key`` /
``author_format3._key_chord``) accept a strict finite key vocabulary:
``A``-``Z``, ``0``-``9``, ``F1``-``F24``, ``NUMPAD0``-``NUMPAD9``, navigation
keys, the punctuation keys ``TILDE`` (``VK_OEM_3``), ``/`` (``VK_OEM_2``),
``COMMA``, ``SEMICOLON``, ``LEFTBRACKET``, ``RIGHTBRACKET``, ``QUOTE`` and
``BACKSLASH``, and numpad operators (``NUMPADPLUS``, ``NUMPADMINUS``,
``NUMPADMULTIPLY``, ``NUMPADDIVIDE``, ``NUMPADDECIMAL``).

3DMigoto / EFMI INIs write Win32 ``VK_*`` names, ASCII punctuation literals,
space-separated modifier lists, and negative modifier guards (``no_ctrl``,
``no_shift``, ``no_alt``, ``no_modifiers``). This module normalizes all of
those into canonical tokens compatible with EFF validation and fallback
allocation.
"""
from __future__ import annotations

import re

#: Positive modifier aliases recognized by 3DMigoto / Win32 / d3dx.ini.
_MODIFIER_ALIASES: dict[str, str] = {
    'CTRL': 'CTRL',
    'CONTROL': 'CTRL',
    'LCTRL': 'CTRL',
    'RCTRL': 'CTRL',
    'LCONTROL': 'CTRL',
    'RCONTROL': 'CTRL',
    'VK_CONTROL': 'CTRL',
    'VK_LCONTROL': 'CTRL',
    'VK_RCONTROL': 'CTRL',
    'SHIFT': 'SHIFT',
    'LSHIFT': 'SHIFT',
    'RSHIFT': 'SHIFT',
    'VK_SHIFT': 'SHIFT',
    'VK_LSHIFT': 'SHIFT',
    'VK_RSHIFT': 'SHIFT',
    'ALT': 'ALT',
    'LALT': 'ALT',
    'RALT': 'ALT',
    'MENU': 'ALT',
    'LMENU': 'ALT',
    'RMENU': 'ALT',
    'VK_MENU': 'ALT',
    'VK_LMENU': 'ALT',
    'VK_RMENU': 'ALT',
}

#: Negative modifier guards in 3DMigoto (stripped during EFF chord extraction).
_NEGATIVE_MODIFIER_TOKENS: frozenset[str] = frozenset({
    'NO_MODIFIERS',
    'NO_CTRL',
    'NO_CONTROL',
    'NO_LCTRL',
    'NO_RCTRL',
    'NO_LCONTROL',
    'NO_RCONTROL',
    'NO_VK_CONTROL',
    'NO_VK_LCONTROL',
    'NO_VK_RCONTROL',
    'NO_SHIFT',
    'NO_LSHIFT',
    'NO_RSHIFT',
    'NO_VK_SHIFT',
    'NO_VK_LSHIFT',
    'NO_VK_RSHIFT',
    'NO_ALT',
    'NO_LALT',
    'NO_RALT',
    'NO_MENU',
    'NO_LMENU',
    'NO_RMENU',
    'NO_VK_MENU',
    'NO_VK_LMENU',
    'NO_VK_RMENU',
    'NO_WIN',
    'NO_LWIN',
    'NO_RWIN',
})

#: EFMI / Win32 / d3dx virtual-key and punctuation names mapped to EFF tokens.
#: OEM punctuation keys map to the canonical names of EFF's ``input_keys.def``
#: (``SEMICOLON``, ``LEFTBRACKET``, ``RIGHTBRACKET``, ``BACKSLASH``, ``QUOTE``,
#: ``COMMA``), so ``validate_eff_key`` and ``EFF_Blender`` accept them directly.
EFMI_KEY_ALIASES: dict[str, str] = {
    # Navigation & editing keys
    'VK_UP': 'UP',
    'UP_ARROW': 'UP',
    'UPARROW': 'UP',
    'VK_DOWN': 'DOWN',
    'DOWN_ARROW': 'DOWN',
    'DOWNARROW': 'DOWN',
    'VK_LEFT': 'LEFT',
    'LEFT_ARROW': 'LEFT',
    'LEFTARROW': 'LEFT',
    'VK_RIGHT': 'RIGHT',
    'RIGHT_ARROW': 'RIGHT',
    'RIGHTARROW': 'RIGHT',
    'VK_HOME': 'HOME',
    'VK_END': 'END',
    'VK_INSERT': 'INSERT',
    'INS': 'INSERT',
    'VK_DELETE': 'DELETE',
    'DEL': 'DELETE',
    'VK_PRIOR': 'PAGEUP',
    'PGUP': 'PAGEUP',
    'PAGE_UP': 'PAGEUP',
    'VK_NEXT': 'PAGEDOWN',
    'PGDN': 'PAGEDOWN',
    'PAGE_DOWN': 'PAGEDOWN',
    'VK_SPACE': 'SPACE',
    'SPACEBAR': 'SPACE',
    'VK_RETURN': 'ENTER',
    'RETURN': 'ENTER',
    'RET': 'ENTER',
    'NUMPAD_ENTER': 'ENTER',
    'VK_ESCAPE': 'ESC',
    'ESCAPE': 'ESC',
    'VK_TAB': 'TAB',
    'VK_BACK': 'BACKSPACE',
    'BACK': 'BACKSPACE',
    'BACK_SPACE': 'BACKSPACE',
    'VK_CAPITAL': 'CAPSLOCK',
    'CAPITAL': 'CAPSLOCK',
    'CAPS_LOCK': 'CAPSLOCK',
    # Direct EFF OEM punctuation keys (exact VK match in eiem_keys.h)
    'VK_OEM_3': 'TILDE',
    'OEM_3': 'TILDE',
    '`': 'TILDE',
    '~': 'TILDE',
    'GRAVE': 'TILDE',
    'BACKTICK': 'TILDE',
    'ACCENT_GRAVE': 'TILDE',
    'VK_OEM_2': '/',
    'OEM_2': '/',
    '/': '/',
    '?': '/',
    'SLASH': '/',
    'FORWARDSLASH': '/',
    'QUESTION': '/',
    # Minus / Plus / Equals / Period / Multiply / Divide -> valid EFF operator keys
    'VK_OEM_MINUS': 'NUMPADMINUS',
    'OEM_MINUS': 'NUMPADMINUS',
    '-': 'NUMPADMINUS',
    '_': 'NUMPADMINUS',
    'MINUS': 'NUMPADMINUS',
    'HYPHEN': 'NUMPADMINUS',
    'UNDERSCORE': 'NUMPADMINUS',
    'VK_SUBTRACT': 'NUMPADMINUS',
    'SUBTRACT': 'NUMPADMINUS',
    'NUMPAD_MINUS': 'NUMPADMINUS',
    'VK_OEM_PLUS': 'NUMPADPLUS',
    'OEM_PLUS': 'NUMPADPLUS',
    '=': 'NUMPADPLUS',
    '+': 'NUMPADPLUS',
    'EQUALS': 'NUMPADPLUS',
    'EQUAL': 'NUMPADPLUS',
    'PLUS': 'NUMPADPLUS',
    'VK_ADD': 'NUMPADPLUS',
    'ADD': 'NUMPADPLUS',
    'NUMPAD_PLUS': 'NUMPADPLUS',
    'VK_OEM_PERIOD': 'NUMPADDECIMAL',
    'OEM_PERIOD': 'NUMPADDECIMAL',
    '.': 'NUMPADDECIMAL',
    '>': 'NUMPADDECIMAL',
    'PERIOD': 'NUMPADDECIMAL',
    'DOT': 'NUMPADDECIMAL',
    'VK_DECIMAL': 'NUMPADDECIMAL',
    'DECIMAL': 'NUMPADDECIMAL',
    'NUMPAD_PERIOD': 'NUMPADDECIMAL',
    'VK_MULTIPLY': 'NUMPADMULTIPLY',
    'MULTIPLY': 'NUMPADMULTIPLY',
    '*': 'NUMPADMULTIPLY',
    'ASTERISK': 'NUMPADMULTIPLY',
    'NUMPAD_ASTERIX': 'NUMPADMULTIPLY',
    'VK_DIVIDE': 'NUMPADDIVIDE',
    'DIVIDE': 'NUMPADDIVIDE',
    'NUMPAD_SLASH': 'NUMPADDIVIDE',
    # Remaining Win32 OEM punctuation keys
    'VK_OEM_COMMA': 'COMMA',
    ',': 'COMMA',
    '<': 'COMMA',
    'COMMA': 'COMMA',
    'VK_OEM_4': 'LEFTBRACKET',
    '[': 'LEFTBRACKET',
    '{': 'LEFTBRACKET',
    'LBRACKET': 'LEFTBRACKET',
    'LEFTBRACKET': 'LEFTBRACKET',
    'LEFT_BRACKET': 'LEFTBRACKET',
    'OPENBRACKET': 'LEFTBRACKET',
    'VK_OEM_6': 'RIGHTBRACKET',
    ']': 'RIGHTBRACKET',
    '}': 'RIGHTBRACKET',
    'RBRACKET': 'RIGHTBRACKET',
    'RIGHTBRACKET': 'RIGHTBRACKET',
    'RIGHT_BRACKET': 'RIGHTBRACKET',
    'CLOSEBRACKET': 'RIGHTBRACKET',
    'VK_OEM_1': 'SEMICOLON',
    ';': 'SEMICOLON',
    ':': 'SEMICOLON',
    'SEMICOLON': 'SEMICOLON',
    'COLON': 'SEMICOLON',
    'VK_OEM_7': 'QUOTE',
    "'": 'QUOTE',
    '"': 'QUOTE',
    'APOSTROPHE': 'QUOTE',
    'QUOTE': 'QUOTE',
    'VK_OEM_5': 'BACKSLASH',
    'VK_OEM_102': 'BACKSLASH',
    'OEM_102': 'BACKSLASH',
    '\\': 'BACKSLASH',
    '|': 'BACKSLASH',
    'BACKSLASH': 'BACKSLASH',
    'PIPE': 'BACKSLASH',
}
for _index in range(10):
    EFMI_KEY_ALIASES[f'VK_NUMPAD{_index}'] = f'NUMPAD{_index}'
    EFMI_KEY_ALIASES[f'NUMPAD_{_index}'] = f'NUMPAD{_index}'

_WORD_NUMBERS: dict[str, str] = {
    'ZERO': '0',
    'ONE': '1',
    'TWO': '2',
    'THREE': '3',
    'FOUR': '4',
    'FIVE': '5',
    'SIX': '6',
    'SEVEN': '7',
    'EIGHT': '8',
    'NINE': '9',
}
EFMI_KEY_ALIASES.update(_WORD_NUMBERS)

_KEY_SPLIT_RE = re.compile(r'[\s+]+')
_MODIFIERS = ('CTRL', 'SHIFT', 'ALT')


def normalize_key_token(token: str) -> str:
    """Translate one EFMI / 3DMigoto key token into its canonical EFF spelling."""
    upper = str(token or '').strip().upper()
    if not upper:
        return ''
    if upper in EFMI_KEY_ALIASES:
        return EFMI_KEY_ALIASES[upper]
    if upper.startswith('VK_'):
        stripped = upper[3:]
        return EFMI_KEY_ALIASES.get(stripped, stripped)
    if upper.startswith('KEY_'):
        stripped = upper[4:]
        return EFMI_KEY_ALIASES.get(stripped, stripped)
    return upper


def _tokenize_chord(raw_key: str) -> list[str]:
    """Split a 3DMigoto or EFF key chord while preserving standalone/trailing ``+`` keys."""
    text = str(raw_key or '').strip()
    if not text:
        return []
    if text == '+':
        return ['+']
    # Preserve `+` as a key token in `CTRL++`, `CTRL + +`, or 3DMigoto space-separated `ctrl +`
    if text.endswith('++') or re.search(r'\s\+$', text):
        prefix = text[:-1].rstrip(' +')
        head = [p for p in _KEY_SPLIT_RE.split(prefix) if p] if prefix else []
        return [*head, '+']
    if text.endswith('+'):
        # Trailing dangling separator like `CTRL+` with no key after `+`.
        prefix = text[:-1].strip()
        head = [p for p in _KEY_SPLIT_RE.split(prefix) if p] if prefix else []
        return [*head, '']
    return [p for p in _KEY_SPLIT_RE.split(text) if p]


def split_key_chord(raw_key: str) -> tuple[list[str], str]:
    """Split ``Ctrl + no_alt + VK_Up`` into ``(['CTRL'], 'UP')``.

    Handles positive modifiers (``ctrl``/``control``/``lctrl``, ``shift``, ``alt``)
    and negative 3DMigoto modifier guards (``no_ctrl``, ``no_shift``, ``no_alt``,
    ``no_modifiers``) in any position, preserving source modifier order.
    """
    raw_tokens = _tokenize_chord(raw_key)
    if not raw_tokens:
        return [], ''
    if raw_tokens[-1] == '':
        # Dangling '+' with no key (e.g. "CTRL+") must fail validation cleanly.
        mods = [
            _MODIFIER_ALIASES[t.upper()]
            for t in raw_tokens[:-1]
            if t.upper() in _MODIFIER_ALIASES
        ]
        return list(dict.fromkeys(mods)), '+' if not mods else 'CTRL'

    modifiers: list[str] = []
    key_candidates: list[str] = []
    for raw_tok in raw_tokens:
        upper = raw_tok.upper()
        if upper in _NEGATIVE_MODIFIER_TOKENS or (
            upper.startswith('NO_') and upper[3:] in _MODIFIER_ALIASES
        ):
            continue
        mod = _MODIFIER_ALIASES.get(upper)
        if mod is not None:
            if mod not in modifiers:
                modifiers.append(mod)
            continue
        key_candidates.append(raw_tok)

    if not key_candidates:
        if len(modifiers) >= 2:
            # Input like "CTRL + SHIFT" has no real key; expose last modifier as key
            # so validation rejects it cleanly instead of producing a bare modifier.
            return modifiers[:-1], modifiers[-1]
        return [], ''

    if len(key_candidates) > 1:
        # Multiple non-modifier keys in one chord are invalid in EFF; return a
        # multi-token marker so validate_eff_key rejects it cleanly.
        return modifiers, ' '.join(normalize_key_token(k) for k in key_candidates)

    key = normalize_key_token(key_candidates[0])
    return modifiers, key
