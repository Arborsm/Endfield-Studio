"""Link Core/Modules packages for the raw EFMI draw interpreter."""
from collections import defaultdict
from pathlib import Path
import re

from studio.core.modular_ini import modular_inis
from .ini_parser import parse_ini
from .model import IniSection


def package_sections(root: Path) -> tuple[Path, list[IniSection]] | None:
    core, modules = modular_inis(root)
    if not core and not modules:
        return None
    sections = []
    primary = None
    resolved_root = root.resolve()
    for is_module, paths in ((False, core), (True, modules)):
        for path in paths:
            _, group = parse_ini(path)
            if is_module and primary is None and any(
                s.name.lower().startswith('textureoverride') for s in group
            ):
                primary = path
            for sec in group:
                filename = sec.kv.get('filename')
                if filename and not re.match(r'^(?:[a-zA-Z]:|[\\/])', filename):
                    candidate = (path.parent / filename.replace('\\', '/')).resolve()
                    if candidate.is_relative_to(resolved_root):
                        sec.kv['filename'] = candidate.relative_to(resolved_root).as_posix()
                    else:
                        relative = path.parent.relative_to(root) / filename.replace('\\', '/')
                        sec.kv['filename'] = relative.as_posix()
            sections.extend(group)
    if primary is None:
        raise ValueError(f'{root}: Core + Modules: no enabled module with a TextureOverride')
    _scope_duplicates(root, sections)
    return primary, sections


_SYMBOL = re.compile(r'(?<![\w$\\])(?:CommandList|Resource|CustomShader)[\w.\\-]+', re.I)


def _scope_duplicates(root: Path, sections: list[IniSection]) -> None:
    """Disambiguate local names before building the flat section map."""
    definitions = defaultdict(dict)
    owners = {}
    for sec in sections:
        parts = sec.source_ini.relative_to(root).parts
        owner = sec.namespace.casefold() or '/'.join(parts[:2]).casefold()
        owners[sec.source_ini] = owner
        if _SYMBOL.fullmatch(sec.name) or sec.name.lower().startswith('textureoverride'):
            definitions[sec.name.casefold()][owner] = sec.name
    local = defaultdict(dict)
    qualified = {}
    for key, names in definitions.items():
        if len(names) < 2:
            continue
        for index, (owner, name) in enumerate(names.items()):
            alias = f'{name}_Module{index}'
            while alias.casefold() in definitions:
                alias += '_'
            local[owner][key] = alias
            m = re.fullmatch(r'(commandlist|resource|customshader)(.+)', key)
            if m:
                qualified['\\'.join((m[1], owner, m[2]))] = alias
    for sec in sections:
        names = local[owners[sec.source_ini]]
        sec.name = names.get(sec.name.casefold(), sec.name)

        def replace(m):
            key = m[0].casefold()
            return names.get(key, qualified.get(key, m[0]))

        for i, line in enumerate(sec.lines):
            code, sep, comment = line.partition(';')
            key, eq, _ = code.partition('=')
            if eq and key.strip().lower() not in ('filename', 'cs', 'vs', 'ps'):
                sec.lines[i] = _SYMBOL.sub(replace, code) + sep + comment
        for key in ('run', 'post run', 'ib', 'vb0', 'vb1', 'vb2', 'vb3'):
            if key in sec.kv:
                sec.kv[key] = _SYMBOL.sub(replace, sec.kv[key])


_REGISTER = re.compile(
    r'CommandList\\((?:.+?\\)?Core)\\DrawCallbackTempHolder\s*=\s*ref\s+(CommandList[\w.-]+)', re.I
)


def link_draw_callbacks(sections: list[IniSection]) -> set[str]:
    """Replay a local draw at registration, retaining the surrounding guards."""
    linked = set()
    targets = {(s.namespace.casefold(), s.name.casefold()): s.name for s in sections
               if s.name.lower().startswith('commandlist')}
    for sec in sections:
        if not sec.name.lower().startswith('textureoverride'):
            continue
        pending = None
        for i, raw in enumerate(sec.lines):
            code = raw.partition(';')[0].strip()
            if not code:
                continue
            if pending and re.sub(r'\s*=\s*', '=', code).casefold() == pending[0]:
                sec.lines[i] = 'run = ' + pending[1]
                sec.kv['run'] = pending[1]
                linked.add(sec.name)
            pending = None
            match = _REGISTER.fullmatch(code)
            if match:
                target = targets.get((sec.namespace.casefold(), match[2].casefold()))
                if target:
                    pending = (f'run=commandlist\\{match[1]}\\setdrawcallback'.casefold(), target)
    return linked
