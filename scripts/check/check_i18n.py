"""Validate translation catalog JSON, key parity, and named placeholders.

Checks both backend/plugin flat catalogs under ``locales/<namespace>/``
(``{placeholder}`` syntax with ``.one``/``.other`` plural suffixes) and Tauri
desktop nested catalogs under ``apps/studio-desktop/src/i18n/locales/``
(``{{placeholder}}`` syntax).
"""

from __future__ import annotations

import json
import pathlib
import re
import sys
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[2]
LANGS = ('zh-CN', 'en-US')
FRONTEND_LOCALES_DIR = (
    ROOT / 'apps' / 'studio-desktop' / 'src' / 'i18n' / 'locales'
)
FRONTEND_FILES = ('zh-CN.json', 'en.json')
KEY_RE = re.compile(r'[a-z0-9_\-]+(?:\.[a-z0-9_\-]+)+')
PLACEHOLDER_RE = re.compile(
    r'\{([A-Za-z_][A-Za-z0-9_]*)(?:![rsa])?(?::[^{}]*)?\}'
)
FRONTEND_PLACEHOLDER_RE = re.compile(r'\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}')


def logical_key(key: str) -> str:
    """Strip plural suffixes (``.one`` or ``.other``) from a catalog key.

    Args:
        key: Raw dotted message key from a flat locale catalog.

    Returns:
        Base logical key shared across singular and plural variants.
    """
    if key.endswith('.one') or key.endswith('.other'):
        return key.rsplit('.', 1)[0]
    return key


def load_catalog(namespace: str, lang: str) -> dict[str, str]:
    """Load and validate one flat ``locales/<namespace>/<lang>.json`` catalog.

    Args:
        namespace: Subdirectory name under ``locales/``.
        lang: Expected locale tag (for example ``zh-CN`` or ``en-US``).

    Returns:
        Mapping from canonical message keys to template strings.

    Raises:
        ValueError: If the ``locale`` header, ``messages`` object, or key format
            is invalid.
    """
    path = ROOT / 'locales' / namespace / f'{lang}.json'
    data = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(data, dict) or data.get('locale') != lang:
        raise ValueError(f'{path}: locale field mismatch')
    messages = data.get('messages')
    if not isinstance(messages, dict):
        raise ValueError(f'{path}: missing messages object')
    bad = [key for key in messages if not KEY_RE.fullmatch(str(key))]
    if bad:
        raise ValueError(f'{path}: non-canonical keys: {bad[:5]}')
    return {str(k): str(v) for k, v in messages.items()}


def validate_namespace(namespace: str) -> list[str]:
    """Check key and ``{placeholder}`` parity across a ``locales/`` namespace.

    Args:
        namespace: Subdirectory name under ``locales/``.

    Returns:
        List of human-readable validation error strings (empty when valid).
    """
    errors: list[str] = []
    try:
        catalogs = {lang: load_catalog(namespace, lang) for lang in LANGS}
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        return [str(exc)]

    logical = {
        lang: {logical_key(key) for key in catalog}
        for lang, catalog in catalogs.items()
    }
    for lang in LANGS:
        other = LANGS[1] if lang == LANGS[0] else LANGS[0]
        missing = sorted(logical[other] - logical[lang])
        if missing:
            errors.append(
                f'{namespace}: {lang} missing logical keys: {missing[:10]}'
            )

    for base in sorted(set.union(*logical.values())):
        placeholders: list[set[str]] = []
        for lang in LANGS:
            values = [
                value
                for key, value in catalogs[lang].items()
                if logical_key(key) == base
            ]
            found: set[str] = (
                set().union(*(PLACEHOLDER_RE.findall(v) for v in values))
                if values
                else set()
            )
            placeholders.append(found)
        if placeholders[0] != placeholders[1]:
            zh_vars = sorted(placeholders[0])
            en_vars = sorted(placeholders[1])
            errors.append(
                f'{namespace}: placeholder mismatch for {base}: '
                f'zh-CN={zh_vars} en-US={en_vars}'
            )
    return errors


def _flatten_nested_catalog(
    node: dict[str, Any],
    source_path: pathlib.Path,
    prefix: str = '',
) -> dict[str, str]:
    """Flatten a nested JSON object of strings into dotted message keys.

    Args:
        node: Mapping of nested sections or string leaf translations.
        source_path: File path used in error diagnostics.
        prefix: Accumulated dotted prefix for recursive calls.

    Returns:
        Flat mapping from dotted keys to translation strings.

    Raises:
        ValueError: If any leaf is neither a ``dict`` nor a ``str``.
    """
    flat: dict[str, str] = {}
    for raw_key, value in node.items():
        key = str(raw_key)
        dotted = f'{prefix}.{key}' if prefix else key
        if isinstance(value, dict):
            flat.update(_flatten_nested_catalog(value, source_path, dotted))
        elif isinstance(value, str):
            flat[dotted] = value
        else:
            raise ValueError(
                f'{source_path}: non-string translation value at {dotted!r}'
            )
    return flat


def load_frontend_catalog(filename: str) -> dict[str, str]:
    """Load and flatten one desktop frontend locale JSON file.

    Args:
        filename: Locale file name inside ``FRONTEND_LOCALES_DIR``.

    Returns:
        Flattened mapping of dotted i18n keys to translation templates.

    Raises:
        ValueError: If the root JSON payload is not an object.
    """
    path = FRONTEND_LOCALES_DIR / filename
    data = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(data, dict):
        raise ValueError(f'{path}: expected root JSON object')
    return _flatten_nested_catalog(data, path)


def validate_frontend_locales() -> tuple[list[str], int]:
    """Check key and ``{{placeholder}}`` parity for Studio Desktop locales.

    Returns:
        Tuple of ``(errors, key_count)`` where ``errors`` is empty on success.
    """
    errors: list[str] = []
    try:
        catalogs = {
            name: load_frontend_catalog(name) for name in FRONTEND_FILES
        }
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        return [str(exc)], 0

    zh_catalog = catalogs['zh-CN.json']
    en_catalog = catalogs['en.json']

    missing_in_zh = sorted(set(en_catalog) - set(zh_catalog))
    if missing_in_zh:
        errors.append(
            f'studio-desktop: zh-CN.json missing keys: {missing_in_zh[:10]}'
        )
    missing_in_en = sorted(set(zh_catalog) - set(en_catalog))
    if missing_in_en:
        errors.append(
            f'studio-desktop: en.json missing keys: {missing_in_en[:10]}'
        )

    shared_keys = sorted(set(zh_catalog) & set(en_catalog))
    for key in shared_keys:
        zh_vars = set(FRONTEND_PLACEHOLDER_RE.findall(zh_catalog[key]))
        en_vars = set(FRONTEND_PLACEHOLDER_RE.findall(en_catalog[key]))
        if zh_vars != en_vars:
            errors.append(
                f'studio-desktop: placeholder mismatch for {key}: '
                f'zh-CN={sorted(zh_vars)} en={sorted(en_vars)}'
            )
    return errors, len(shared_keys)


def main() -> int:
    """Run all backend, plugin, add-on, and desktop frontend i18n checks.

    Returns:
        Process exit code (``0`` when all catalogs are valid, ``1`` otherwise).
    """
    locale_root = ROOT / 'locales'
    namespaces = (
        sorted(p.name for p in locale_root.iterdir() if p.is_dir())
        if locale_root.is_dir()
        else []
    )
    if not namespaces:
        print('ERROR: no locale namespaces found', file=sys.stderr)
        return 1

    errors: list[str] = []
    for namespace in namespaces:
        errors.extend(validate_namespace(namespace))

    frontend_errors, frontend_keys = validate_frontend_locales()
    errors.extend(frontend_errors)

    if errors:
        for error in errors:
            print('ERROR:', error, file=sys.stderr)
        return 1

    print(
        f'I18N_CHECK_OK namespaces={len(namespaces)} '
        f'frontend_keys={frontend_keys}'
    )
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
