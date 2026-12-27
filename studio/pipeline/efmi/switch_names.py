"""Resolve INI switch identities while declarations still have a source namespace."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
import re

from studio.pipeline.efmi.model import IniSection
from studio.pipeline.efmi.visibility import is_runtime_scope_variable

_TOKEN = re.compile(r'\$[\\\w]+')
_GLOBAL = re.compile(r'^global\s+((?:(?:locked|persist)\s+)*)(\$[\\\w]+)\b', re.I)
_GUARD = re.compile(r'^(?:if\b|elif\b|else\s+if\b|condition\s*=)', re.I)


def variable_tail(name: str) -> str:
    return '$' + name.rsplit('\\', 1)[1] if '\\' in name else name


def unique_switch_names(names: Iterable[str]) -> dict[str, str]:
    """Exact spellings always win; add a short alias only for one qualified owner."""
    result: dict[str, str] = {}
    owners: dict[str, str | None] = {}
    for name in names:
        folded = name.casefold()
        if folded in result:
            continue
        result[folded] = name
        if '\\' in name:
            tail = variable_tail(folded)
            owners[tail] = None if tail in owners else name
    for tail, owner in owners.items():
        if owner:
            result.setdefault(tail, owner)
    return result


def switch_aliases_for(parsed: object) -> dict[str, str]:
    """Parsed declarations win. For old summaries only use unambiguous evidence."""
    aliases = getattr(parsed, 'switch_aliases', None)
    if isinstance(aliases, dict) and aliases:
        return aliases
    names = [*(getattr(parsed, 'key_swaps', None) or {}), *(getattr(parsed, 'float_key_swaps', None) or {})]
    result = unique_switch_names(names)
    # Legacy summaries can store the key locally but its default under the full name.
    owners = unique_switch_names(name for name in (getattr(parsed, 'defaults', None) or {}) if '\\' in name)
    for short, full in owners.items():
        if '\\' not in short and short in result and '\\' not in result[short]:
            result.setdefault(full.casefold(), result[short])
    return result


def _qualified(name: str, namespace: str) -> str:
    if not namespace or '\\' in name:
        return name
    return f'$\\{namespace}\\{name[1:]}'


def bind_switch_names(sections: list[IniSection], preamble: dict[str, str]) -> dict[str, str]:
    """Bind before Key/Constants dictionaries discard duplicate local spellings.

    Only rewrite user control tokens, not paths, resource names, comments or
    framework variables. Use the draw-facing spelling for the stable control
    ID: local-only mods keep their short IDs, cross-file draws keep full IDs.
    """
    declarations: dict[str, str] = {}
    full_names: dict[str, str] = {}
    controls: set[str] = set()
    qualified_uses: dict[str, str] = {}
    local_uses: set[str] = set()
    owners: dict[str, set[str]] = defaultdict(set)

    def declare(name: str, namespace: str, control: bool) -> None:
        full = _qualified(name, namespace)
        if is_runtime_scope_variable(name) or is_runtime_scope_variable(full):
            return
        identity = full.casefold()
        declarations.setdefault(identity, name)
        full_names.setdefault(identity, full)
        owners[variable_tail(identity)].add(identity)
        if control:
            controls.add(identity)

    for section in sections:
        kind = section.name.casefold()
        if kind.startswith('key'):
            for key in section.kv:
                if _TOKEN.fullmatch(key):
                    declare(key, section.namespace, True)
        if kind.startswith(('resource', 'filter')):
            continue
        # A controller comparing its own value in an increment/wrap loop is
        # not a draw using the local spelling.
        writes = {key.casefold() for key in section.kv if key.startswith('$')}
        for raw in section.lines:
            if '$' not in raw:
                continue
            line = raw.partition(';')[0].strip()
            if kind == 'constants':
                decl = _GLOBAL.match(line)
                if decl:
                    declare(decl[2], section.namespace, 'persist' in decl[1].casefold())
                continue
            if kind.startswith('key'):
                continue
            # Menu writers can name the fully qualified switch while only
            # local guards drive geometry. A write is not a new control ID.
            guard = bool(_GUARD.match(line)) and kind != 'commandlistprocesstoggles'
            for name in _TOKEN.findall(line):
                if '\\' in name:
                    full = name.casefold()
                    owners[variable_tail(full)].add(full)
                    if guard and full not in writes:
                        qualified_uses.setdefault(full, name)
                elif guard and name.casefold() not in writes:
                    local_uses.add(_qualified(name, section.namespace).casefold())
    root_ns = preamble.get('namespace', '').strip('\\')
    for key in preamble:
        decl = _GLOBAL.match(key)
        if decl:
            declare(decl[2], root_ns, 'persist' in decl[1].casefold())

    # A local name with no declaration in its own scope may denote a single
    # external owner. Never collapse two declared owners (even with equal keys).
    control_tails = {variable_tail(name) for name in controls}
    resolved: dict[str, str] = {}
    aliases: dict[str, str] = {}
    for identity, name in declarations.items():
        tail = variable_tail(identity)
        ambiguous = len(owners[tail]) > 1
        if identity not in controls and not (ambiguous and tail in control_tails):
            continue
        if '\\' in identity and (ambiguous or (identity in qualified_uses and identity not in local_uses)):
            canonical = qualified_uses.get(identity, full_names[identity])
        elif identity in local_uses:
            canonical = variable_tail(name)
        else:
            canonical = name
        resolved[identity] = canonical
        aliases[identity] = canonical
        if not ambiguous:
            aliases[tail] = canonical
    if not resolved:
        return {}

    def rewrite(text: str, namespace: str) -> str:
        if '$' not in text:
            return text

        def replace(match: re.Match[str]) -> str:
            token = match[0]
            identity = _qualified(token, namespace).casefold()
            if identity in resolved:
                return resolved[identity]
            if '\\' not in token and identity not in declarations and not namespace:
                return aliases.get(token.casefold(), token)
            return token

        code, sep, comment = text.partition(';')
        return _TOKEN.sub(replace, code) + sep + comment

    for section in sections:
        if section.name.casefold().startswith(('resource', 'filter')):
            continue
        ns = section.namespace
        for i, raw in enumerate(section.lines):
            if '$' in raw and not raw.lstrip().startswith(';'):
                section.lines[i] = rewrite(raw, ns)
        if any('$' in key or '$' in value for key, value in section.kv.items()):
            fields = {}
            for key, value in section.kv.items():
                fields.setdefault(rewrite(key, ns), rewrite(value, ns))
            section.kv = fields
    for key, value in list(preamble.items()):
        if _GLOBAL.match(key):
            del preamble[key]
            preamble[rewrite(key, root_ns)] = rewrite(value, root_ns)
    return aliases
