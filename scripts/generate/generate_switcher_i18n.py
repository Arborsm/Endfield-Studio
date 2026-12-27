"""Generate embedded C++ catalogs for the EFF Mod Switcher plugin.

Sources of truth:
- ``config/characters.json`` for canonical character keys, tokens, and names
- ``locales/eff-mod-switcher/*.json`` for overlay/core UI messages

Generated files are committed so the DLL does not parse JSON at runtime.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
from collections.abc import Sequence
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[2]
OUT_DIR = (
    ROOT / 'plugins' / 'eff-mod-switcher' / 'src' / 'i18n' / 'generated'
)
LANGS = ('zh-CN', 'en-US')
TOKEN_RE = re.compile(r'^[a-z0-9_]+$')
BACKSLASH = chr(92)


def c_utf8_literal(text: str) -> str:
    """Return an ASCII-only C string literal containing UTF-8 octal escapes.

    Args:
        text: Source Unicode string to encode.

    Returns:
        Double-quoted C string literal safe for ASCII-only C++ translation
        units.
    """
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if ch == BACKSLASH:
            out.append(BACKSLASH * 2)
        elif ch == '"':
            out.append(BACKSLASH + '"')
        elif ch == '\n':
            out.append(BACKSLASH + 'n')
        elif ch == '\r':
            out.append(BACKSLASH + 'r')
        elif ch == '\t':
            out.append(BACKSLASH + 't')
        elif 32 <= code < 127:
            out.append(ch)
        else:
            out.extend((BACKSLASH + '%03o') % b for b in ch.encode('utf-8'))
    return '"' + ''.join(out) + '"'


def wide_literal(text: str) -> str:
    """Return an ASCII-only C++ wide string literal with UTF-16 escapes.

    Args:
        text: Source Unicode string to encode.

    Returns:
        ``L"..."`` wide string literal using ``\\uXXXX`` escapes for non-ASCII
        code points.
    """
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if ch == BACKSLASH:
            out.append(BACKSLASH * 2)
        elif ch == '"':
            out.append(BACKSLASH + '"')
        elif ch == '\n':
            out.append(BACKSLASH + 'n')
        elif ch == '\r':
            out.append(BACKSLASH + 'r')
        elif ch == '\t':
            out.append(BACKSLASH + 't')
        elif 32 <= code < 127:
            out.append(ch)
        elif code <= 0xFFFF:
            out.append((BACKSLASH + 'u%04X') % code)
        else:
            code -= 0x10000
            high = 0xD800 + (code >> 10)
            low = 0xDC00 + (code & 0x3FF)
            pair_fmt = BACKSLASH + 'u%04X' + BACKSLASH + 'u%04X'
            out.append(pair_fmt % (high, low))
    return 'L"' + ''.join(out) + '"'


def load_json(path: pathlib.Path) -> dict[str, Any]:
    """Read a UTF-8 JSON object from ``path`` (accepting optional BOM).

    Args:
        path: JSON file path to load.

    Returns:
        Parsed JSON dictionary.
    """
    return json.loads(path.read_text(encoding='utf-8-sig'))


FORM_SPECIFIC_TOKENS: dict[str, tuple[str, ...]] = {
    'zhuangfangyi_ult': (
        'chr_0030_zhuangfy_ult',
        'sk_actor_zhuangfy_02',
        'zhuangfy_body_02',
        'zhuangfy_body_03',
        'zhuangfy_face_02',
        'zhuangfy_hair_02',
        'zhuangfy_vfxbody',
        'zhuangfy_eyebrow_02',
        'zhuangfy_eyeshadow_02',
        'zhuangfy_hairshadow_02',
        'zhuangfy_iris_02',
        'zhuangfy_tail_02',
    ),
    'si_boss': (
        'eny_0134_jsspsi',
        'monster_boss_jsspsi',
        'boss_jsspsi',
    ),
}


def character_rows() -> list[tuple[str, str, str, str]]:
    """Build sorted ``(token, key, zh_name, en_name)`` rows for C++ lookup.

    Returns:
        Rows ordered longest-token-first for greedy path token matching.
    """
    data = load_json(ROOT / 'config' / 'characters.json')
    rows: dict[str, tuple[str, str, str, str]] = {}
    for item in data.get('characters', []):
        key = str(item.get('id') or '').strip().lower()
        if not key:
            continue
        names = item.get('display_names') or {}
        zh = str(names.get('zh-CN') or item.get('display_name') or key)
        en = str(names.get('en-US') or zh)
        aliases = item.get('aliases') or []
        candidates = [
            *FORM_SPECIFIC_TOKENS.get(key, ()),
            key,
            *(str(x).lower() for x in aliases),
        ]
        internal = str(item.get('internal') or '').lower()
        if internal:
            candidates.append(internal)
        match = re.fullmatch(r'chr_\d+_([a-z0-9_]+)', internal)
        if match:
            candidates.append(match.group(1))
        for token in candidates:
            token = token.strip().lower()
            if not TOKEN_RE.fullmatch(token) or len(token) < 2:
                continue
            rows.setdefault(token, (token, key, zh, en))
    return sorted(
        rows.values(),
        key=lambda row: (-len(row[0]), row[0], row[1]),
    )


def generate_character_table() -> str:
    """Render ``character_table.inc`` C++ initializer rows.

    Returns:
        Generated C++ source fragment ending with a trailing newline.
    """
    lines = [
        '// Generated by scripts/generate/generate_switcher_i18n.py; '
        'do not edit by hand.',
        '// Columns: path token, canonical character key, '
        'zh-CN display, en-US display.',
    ]
    for token, key, zh, en in character_rows():
        lines.append(
            '    { %s, %s, %s, %s },'
            % (
                c_utf8_literal(token),
                c_utf8_literal(key),
                wide_literal(zh),
                wide_literal(en),
            )
        )
    return '\n'.join(lines) + '\n'


def generate_catalog() -> str:
    """Render ``switcher_catalog.inc`` C++ message catalog rows.

    Returns:
        Generated C++ source fragment ending with a trailing newline.
    """
    catalogs: dict[str, dict[str, Any]] = {}
    for lang in LANGS:
        locale_path = ROOT / 'locales' / 'eff-mod-switcher' / f'{lang}.json'
        payload = load_json(locale_path)
        catalogs[lang] = payload.get('messages') or {}
    keys = sorted(set(catalogs['zh-CN']) | set(catalogs['en-US']))
    lines = [
        '// Generated by scripts/generate/generate_switcher_i18n.py; '
        'do not edit by hand.',
        '// Columns: message key, zh-CN UTF-8 text, en-US UTF-8 text.',
    ]
    for key in keys:
        zh = str(catalogs['zh-CN'].get(key, key))
        en = str(catalogs['en-US'].get(key, zh))
        lines.append(
            '    { %s, %s, %s },'
            % (
                c_utf8_literal(key),
                c_utf8_literal(zh),
                c_utf8_literal(en),
            )
        )
    return '\n'.join(lines) + '\n'


def outputs() -> dict[pathlib.Path, str]:
    """Compute all generated output paths and their expected contents.

    Returns:
        Mapping from target ``.inc`` file path to generated C++ text.
    """
    return {
        OUT_DIR / 'character_table.inc': generate_character_table(),
        OUT_DIR / 'switcher_catalog.inc': generate_catalog(),
    }


def main(argv: Sequence[str] | None = None) -> int:
    """Verify or write embedded C++ i18n tables for ``eff_mod_switcher``.

    Args:
        argv: Optional CLI argument sequence (defaults to ``sys.argv[1:]``).

    Returns:
        Process exit code (``0`` on success, ``1`` if ``--check`` finds drift).
    """
    parser = argparse.ArgumentParser()
    parser.add_argument(
        '--check',
        action='store_true',
        help='verify generated files are up to date',
    )
    args = parser.parse_args(argv)
    expected = outputs()
    stale: list[pathlib.Path] = []
    for path, content in expected.items():
        current = path.read_text(encoding='utf-8') if path.is_file() else None
        if current != content:
            stale.append(path)
    if args.check:
        if stale:
            for path in stale:
                print('STALE', path)
            return 1
        print('SWITCHER_I18N_GENERATED_OK')
        return 0
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for path, content in expected.items():
        path.write_text(content, encoding='utf-8', newline='\n')
        print('wrote', path)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
