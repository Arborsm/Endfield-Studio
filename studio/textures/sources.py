"""Create an unbound worksheet. EFMI commands are data, never executable code."""
from collections import defaultdict
from dataclasses import dataclass, replace
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
from uuid import uuid4

from studio.core.mod_library.importer import safe_extract_archive
from studio.pipeline.efmi.command_parser import BranchTracker
from studio.pipeline.efmi.ini_parser import parse_ini
from studio.pipeline.efmi.model import IniSection
from studio.pipeline.efmi.expressions import eval_condition_default
from studio.pipeline.efmi.resources import collect_resources
from studio.textures.manifest import render

FORMATS = {'.png', '.dds', '.webp', '.tga'}


def natural(path):
    return [int(v) if i % 2 else v.casefold() for i, v in enumerate(re.split(r'(\d+)', str(path)))]


def _resolve(entries, section):
    """An unqualified reference must not fan out to every INI in an archive."""
    local = [entry for entry in entries if entry[0].source_ini == section.source_ini]
    same_namespace = [entry for entry in entries if section.namespace and
                      section.namespace.casefold() == entry[0].namespace.casefold()]
    candidates = local or same_namespace or entries
    return candidates[0][1] if len(candidates) == 1 else None


def evaluate_condition(expression, declared, values):
    # The general EFMI evaluator defaults missing variables to 0. That is unsafe
    # for a user's explicit export choice, including after draft edits.
    names = set(re.findall(r'\$[\w\\]+', expression.casefold()))
    if not names or not names.issubset(declared) or not names.issubset(values):
        return None
    operators = re.sub(r'\$[\w\\]+', '', expression)
    if re.search(r'[^\s0-9.+*/%()!<>=&|\-]', operators):
        return None
    return eval_condition_default(expression, values)


def _location(section, number):
    lines = [f'[{section.name}]', *section.lines]
    offset = number - section.source_line
    excerpt = '\n'.join(
        f'{"→" if i == offset else " "} {section.source_line+i}: {lines[i][:240]}'
        for i in range(max(0, offset-3), min(len(lines), offset+4))
    )
    return dict(line=number, excerpt=excerpt)


def _defaults(sections):
    defaults = defaultdict(list)
    for section in sections:
        if section.name.casefold() == 'constants':
            for line in section.lines:
                match = re.fullmatch(r'(?:global\s+)?(?:persist\s+)?(\$[\w\\]+)\s*=\s*(-?\d+)',
                                     line.partition(';')[0].strip(), re.I)
                if match:
                    name = match[1].casefold()
                    definition = (section, (section.source_ini, int(match[2])))
                    defaults[name].append(definition)
                    if section.namespace and '\\' not in name:
                        defaults[f'$\\{section.namespace.casefold()}\\{name[1:]}'].append(definition)
    return defaults


@dataclass(frozen=True)
class _Use:
    owner: IniSection
    resource: str
    # A guard retains its defining INI for variable lookup, even across run calls.
    guards: tuple = ()
    trace: tuple = ()
    excluded: tuple = ()


def _commands(section):
    stack = BranchTracker()
    for number, raw in enumerate(section.lines, section.source_line + 1):
        line = raw.partition(';')[0].strip()
        branch = re.fullmatch(r'(if|elif|else\s+if)\s+(.+)', line, re.I)
        if branch:
            if branch[1].lower() == 'if':
                stack.push_if(branch[2])
            else:
                stack.next_elif(branch[2])
        elif line.lower() == 'else':
            stack.next_else()
        elif line.lower() == 'endif':
            stack.pop_endif()
        elif '=' in line:
            lhs, rhs = (part.strip() for part in line.split('=', 1))
            ref = re.fullmatch(r'(?:(?:ref|res|reference|copy)\s+)?(Resource\S+)', rhs, re.I)
            if lhs.lower() == 'run' and rhs.lower().startswith('commandlist'):
                yield number, lhs, rhs.casefold(), stack.conditions
            elif ref or lhs.lower().startswith('resource'):
                yield number, lhs, ref[1].casefold() if ref else '', stack.conditions


def _symbol(section, name, prefix):
    name = name.casefold()
    if section.namespace and not name.startswith(prefix + '\\'):
        return prefix + '\\' + section.namespace.casefold() + '\\' + name[len(prefix):]
    return name


def _covers(guards, required):
    return all(any(s is owner and c == expr for s, c in guards) for owner, expr in required)


def _condition(guards, defaults, excluded=()):
    parts, known, unknown = [], {}, set()
    for _, expression in guards:
        if expression not in parts:
            parts.append(expression)
    for override in excluded:
        parts.append('!(' + ' && '.join(f'({c})' for _, c in override) + ')')
    for section, expression in (*guards, *(g for group in excluded for g in group)):
        for name in re.findall(r'\$[\w\\]+', expression.casefold()):
            value = _resolve(defaults[name], section)
            if value is None or (name in known and known[name] != value):
                unknown.add(name)
            else:
                known[name] = value
    for name in unknown:
        known.pop(name, None)
    known = {name: value for name, (_, value) in known.items()}
    expr = ' && '.join(f'({part})' if len(parts) > 1 else part for part in parts)
    return dict(condition=expr, defaults=known, variables=sorted(known.keys() | unknown),
                activeDefault=evaluate_condition(expr, known, known))


def references(sections, base, image_names):
    """Trace static file uses within one entry point; never replay game state across draws."""
    defaults = _defaults(sections)
    lists = defaultdict(list)
    commands = {}
    for index, section in enumerate(sections):
        name = section.name.casefold()
        if name.startswith('commandlist'):
            for symbol in {name, _symbol(section, name, 'commandlist')}:
                lists[symbol].append((section, index))
        commands[index] = list(_commands(section))
    callees = {_resolve(lists.get(rhs, []), sections[i]) for i, lines in commands.items()
               for _, lhs, rhs, _ in lines if lhs.lower() == 'run'}
    visited = set()
    order = 0

    def location(section, number):
        return f'{section.source_ini.relative_to(base).as_posix()}:{number} [{section.name}]'

    def walk(index, parents, inherited, calls):
        nonlocal order, budget
        visited.add(index)
        section = sections[index]
        for number, lhs, rhs, conditions in commands[index]:
            budget -= 1
            if budget < 0:
                raise ValueError('命令列表展开过多：' + location(section, number))
            guards = inherited + tuple((section, c) for c in conditions)
            site = location(section, number)
            if lhs.lower() == 'run':
                target = _resolve(lists.get(rhs, []), section)
                if target is None and not lists.get(rhs):
                    continue  # external framework command
                if target is None or target in parents or len(parents) >= 32:
                    error = '命令列表引用不唯一' if target is None else '命令列表循环或嵌套过深'
                    yield section, rhs, dict(section=section.name, alias=lhs, error=error,
                                             **_location(section, number))
                    continue
                yield from walk(target, parents | {target}, guards, calls + (site + ' run ' + rhs,))
                continue
            key = _symbol(section, rhs, 'resource') if rhs else ''
            sources = aliases.get(key, [_Use(section, rhs)] if rhs in image_names else [])
            budget -= len(sources)
            values = []
            for source in sources:
                merged = source.guards + tuple(g for g in guards if not any(
                    g[0] is old[0] and g[1] == old[1] for old in source.guards))
                if any(_covers(merged, group) for group in source.excluded):
                    continue
                trace = source.trace + tuple(call for call in calls if call not in source.trace)
                values.append(replace(source, guards=merged, trace=trace))
            if lhs.lower().startswith('resource'):
                dest = _symbol(section, lhs, 'resource')
                # Conditional writes shadow earlier values only on the taken branch.
                original = [_Use(section, lhs.casefold())] if lhs.casefold() in image_names else []
                prior = aliases.get(dest, original) if guards else []
                prior = [replace(old, excluded=old.excluded + (guards,)) for old in prior
                         if not _covers(old.guards, guards)]
                if len(prior) + len(values) > 256:
                    raise ValueError('资源别名分支过多：' + site)
                aliases[dest] = prior + [replace(v, trace=v.trace + (site + ' ' + lhs,)) for v in values]
                if rhs in image_names and key not in aliases:
                    pending[site + ' ' + lhs] = (section, rhs, number, lhs, guards, calls)
                continue
            for value in values:
                order += 1
                for step in value.trace:
                    pending.pop(step, None)
                yield value.owner, value.resource, dict(section=section.name, alias=lhs, branch=order,
                    ini=section.source_ini.relative_to(base).as_posix(), trace=list(value.trace),
                    entry=entry, **_location(section, number), **_condition(value.guards, defaults, value.excluded))

    for i in sorted(commands, key=lambda i: i in callees):
        if i in visited or not commands[i]:
            continue
        section = sections[i]
        entry = location(section, section.source_line)
        aliases, pending = {}, {}
        budget = 20000
        yield from walk(i, {i}, (), ())
        # Framework slots may be the final consumer, with no local ps-tN assignment.
        for owner, rhs, number, lhs, guards, calls in pending.values():
            order += 1
            yield owner, rhs, dict(section=owner.name, alias=lhs, branch=order, trace=list(calls),
                entry=entry, **_location(owner, number), **_condition(guards, defaults))


def import_sources(root: Path, sources, efmi=False):
    dest = root/'sources'
    dest.mkdir(parents=True, exist_ok=True)
    rows = []
    for source in sorted(map(Path, sources), key=natural):
        if not source.is_absolute() or not source.exists():
            raise ValueError(str(source))
        with TemporaryDirectory(dir=root) as tmp:
            if source.is_file() and source.suffix.lower() not in FORMATS:
                if not efmi:
                    raise ValueError(source.name)
                safe_extract_archive(source, Path(tmp))
                source = Path(tmp)
            base = source if source.is_dir() else source.parent
            paths = sorted(base.rglob('*'), key=natural) if source.is_dir() else [source]
            for path in paths:
                if path.is_symlink() or path.is_junction():
                    raise ValueError(str(path))
            if efmi:
                archive = root/'ini'/uuid4().hex
                for ini in paths:
                    if ini.is_file() and ini.suffix.lower() == '.ini':
                        saved = archive/ini.relative_to(base)
                        saved.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(ini, saved)
            sections = [s for p in paths if efmi and p.suffix.lower() == '.ini' and p.is_file()
                        for s in parse_ini(p)[1]]
            definitions = defaultdict(list)
            images = {}
            for index, section in enumerate(sections):
                if section.name.casefold().startswith('resource') and not section.name.startswith('Resource'):
                    section = replace(section, name='Resource' + section.name[8:])
                resources = collect_resources([section])
                if not resources:
                    continue
                for name in resources:
                    definitions[name.casefold()].append((section, index))
                filename = resources[section.name].filename
                if filename and Path(filename).suffix.lower() in FORMATS:
                    images[index] = filename
            uses = defaultdict(list)
            image_names = {name for name, entries in definitions.items() if any(i in images for _, i in entries)}
            for owner, name, meta in references(sections, base, image_names):
                candidates = definitions.get(name, [])
                index = _resolve(candidates, owner)
                ini = meta.pop('ini', owner.source_ini.relative_to(base).as_posix())
                if meta.get('error'):
                    rows.append(dict(id=uuid4().hex, ini=ini, name=name, **meta))
                    continue
                if index in images:
                    uses[index].append(dict(meta, ini=ini, importId=archive.name))
                elif index is None and any(i in images for _, i in candidates):
                    rows.append(dict(id=uuid4().hex, ini=ini, name=name, error='同名资源引用不唯一', **meta))
            seen = set()
            copies = {}

            def add(path, **meta):
                key = uuid4().hex
                row = dict(id=key, name=path.name, file=path.relative_to(base).as_posix(), **meta)
                rows.append(row)
                seen.add(path)
                if not path.is_file():
                    row['error'] = 'missing'
                    return
                try:
                    if path not in copies:
                        image = render(path)
                        out = dest/(key + path.suffix.lower())
                        shutil.copyfile(path, out)
                        copies[path] = dict(source=out.relative_to(root).as_posix(), width=image.width, height=image.height)
                    row.update(copies[path])
                except (ValueError, OSError, SyntaxError, NotImplementedError) as exc:
                    row['error'] = str(exc)

            for index, section in enumerate(sections):
                ini = section.source_ini.relative_to(base).as_posix()
                if section.name.lower().startswith(('customshader', 'shaderregex')):
                    rows.append(dict(id=uuid4().hex, ini=ini, section=section.name, name=section.name,
                                     error='shader', **_location(section, section.source_line)))
                if index not in images:
                    continue
                path = (section.source_ini.parent/images[index].replace('\\', '/')).resolve()
                if not path.is_relative_to(base.resolve()):
                    raise ValueError(images[index])
                for use in uses[index] or [dict(ini=ini, section=section.name, unreferenced=True,
                                               **_location(section, section.source_line))]:
                    add(path, resourceIni=ini, resource=section.name, **use)
            for path in paths:
                if path.is_file() and path.suffix.lower() in FORMATS and path not in seen:
                    add(path, unreferenced=efmi)
    return rows
