"""Prove a bounded morph's discrete maximum-endpoint resource bindings."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from filecmp import cmp
from itertools import product
from math import prod
from pathlib import Path
import re

from studio.pipeline.efmi.component_scan import build_section_map, resolve_section_name
from studio.pipeline.efmi.expressions import eval_condition_default
from studio.pipeline.efmi.interpolated_morphs import InterpolatedMorph, interpolated_pass
from studio.pipeline.efmi.model import IniSection, ParsedMod


_BRANCH = re.compile(r'(if|elif|else if)\s+(.+)', re.I)
_ASSIGN = re.compile(r'(Resource[\\.\w-]+)\s*=\s*(?:(?:ref|res|reference|copy)\s+)?(\S+)', re.I)
_RUN = re.compile(r'run\s*=\s*(\S+)', re.I)
_ATOM = re.compile(r'(?<![\w.$])(?:(\$[\\\w]+)\s*(==|!=|<=|>=|<|>)\s*([01](?:\.0*)?)|'
                   r'([01](?:\.0*)?)\s*(==|!=|<=|>=|<|>)\s*(\$[\\\w]+))(?![\d.])')
_VAR = re.compile(r'\$[\\\w]+')
_MAX_CALL_DEPTH = 32
_MAX_SECTION_VISITS = 2048
_MAX_REPLAY_STATES = 128


class _ReplayLimit(ValueError):
    """An incomplete command trace cannot justify an endpoint conversion."""


def driver_key(name: str) -> str:
    return '$' + name.lstrip('$').rsplit('\\', 1)[-1].casefold()


@dataclass(frozen=True)
class MorphEndpoint:
    driver: str
    channel: str
    # Keys are case-folded resource names as they appear on draw bindings.
    rest: dict[str, str]
    full: dict[str, str]
    final_keys: dict[Path, Path]
    conditions: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Command:
    kind: str
    name: str
    source: str
    guards: tuple[str, ...]


def _present_commands(sections: list[IniSection]):
    """Flatten ordered pre-phase initialization, retaining exact branch guards."""
    from studio.pipeline.efmi.command_parser import BranchTracker

    lookup = build_section_map(sections)
    visits = 0

    def walk(section, guards, parents):
        nonlocal visits
        visits += 1
        if id(section) in parents or len(parents) >= _MAX_CALL_DEPTH or visits > _MAX_SECTION_VISITS:
            raise _ReplayLimit
        tracker = BranchTracker()
        for raw in section.lines:
            line = raw.partition(';')[0].strip()
            branch = _BRANCH.fullmatch(line)
            if branch:
                if branch[1].lower() == 'if':
                    tracker.push_if(branch[2])
                else:
                    tracker.next_elif(branch[2])
            elif line.casefold() == 'else':
                tracker.next_else()
            elif line.casefold() == 'endif':
                tracker.pop_endif()
            elif match := _RUN.fullmatch(line.removeprefix('pre ')):
                # An external framework's namespaced call may share the leaf
                # of the calling list. Do not resolve it back into this mod.
                if '\\' in match[1] and match[1].casefold() not in lookup:
                    continue
                target = resolve_section_name(lookup, match[1])
                if target is None:
                    continue
                path = (*guards, *tracker.conditions)
                if target.name.casefold().startswith('customshader'):
                    yield _Command('shader', target.name.casefold(), '', path)
                else:
                    yield from walk(target, path, parents | {id(section)})
            elif match := _ASSIGN.fullmatch(line.removeprefix('pre ')):
                yield _Command('alias', match[1].casefold(), match[2].casefold(), (*guards, *tracker.conditions))
            elif match := re.fullmatch(r'(\$[\\\w]+)\s*=\s*(\$[\\\w]+)', line):
                yield _Command('cache', match[1].casefold(), match[2].casefold(), (*guards, *tracker.conditions))

    for section in sections:
        if section.name.casefold() in ('constants', 'present'):
            yield from walk(section, (), set())


def _guard(guards: tuple[str, ...], driver: str, value: float, env: dict[str, int | float]) -> bool | None:
    """Specialize only endpoint predicates; other state is deliberately unknown."""
    unknown = False
    for guard in guards:
        def substitute(match):
            variable = match[1] or match[6]
            if driver_key(variable) != driver:
                return match[0]
            return str(int(bool(eval_condition_default(match[0], {variable: value}))))

        # Replace only complete predicates. A prefix of `$x == 1 - .2`
        # would incorrectly certify an interior threshold as an endpoint.
        unsupported = any(guard[:m.start()].rstrip()[-1:] not in ('', '(', '!', '&', '|')
                          or guard[m.end():].lstrip()[:1] not in ('', ')', '&', '|')
                          for m in _ATOM.finditer(guard) if driver_key(m[1] or m[6]) == driver)
        if unsupported:
            unknown = True
            continue
        expr = _VAR.sub(lambda m: str(env.get(m[0].casefold(), m[0])), _ATOM.sub(substitute, guard))
        # A remaining reference might vary inside the open interval. Never
        # infer that a sampled vector stands for that entire interval.
        if not re.fullmatch(r'[\d\s!=<>&|().+-]+', expr):
            unknown = True
        else:
            verdict = eval_condition_default(expr, {})
            if verdict is False:
                return False
            unknown |= verdict is None
    return None if unknown else True


def _shader_outputs(section: IniSection, curve: InterpolatedMorph) -> set[str]:
    """Recognize the UAV and its copies to drawable buffers following dispatch."""
    outputs = {curve.output.casefold()}
    dispatched = False
    for raw in section.lines:
        line = raw.partition(';')[0].strip()
        if re.match(r'dispatch\s*=', line, re.I):
            dispatched = True
        if dispatched and (match := _ASSIGN.fullmatch(line)) and match[2].casefold() in outputs:
            outputs.add(match[1].casefold())
    return outputs


def discover_morph_endpoints(parsed: ParsedMod) -> list[MorphEndpoint]:
    """Resolve resources sampled at rest, in (0,1), and at the closed endpoint.

    Only a file-backed swap with proven in-between bindings is converted.
    Unknown guards retain *both* outcomes; an unrelated switch must not be
    silently frozen to its declared default. The draw plan then applies the
    returned binding changes to each of its existing finite draw cells.
    """
    sections = parsed.all_sections or parsed.sections
    curves: dict[str, dict[str, tuple[InterpolatedMorph, set[str]]]] = defaultdict(dict)
    names_by_channel: dict[str, set[str]] = defaultdict(set)
    for section in sections:
        if not (curve := interpolated_pass(parsed.root, section, parsed.resources)):
            continue
        key = driver_key(curve.driver)
        names_by_channel[curve.channel.casefold()].add(curve.driver.casefold())
        curves[key][section.name.casefold()] = curve, _shader_outputs(section, curve)
    if not curves:
        return []

    from studio.pipeline.efmi.resources import collect_resources

    declared = collect_resources(sections)
    # Use declared files rather than the parser's default-state aliases.
    resources = {name.casefold(): res for name, res in declared.items()}
    names = {name.casefold(): name for name in declared}
    canonical: dict[int, str] = {}
    for name, res in resources.items():
        canonical.setdefault(id(res), name)
    try:
        commands = list(_present_commands(sections))
    except _ReplayLimit:
        return []
    endpoints = []
    # A backwards slice retains subsequent overwrites and intermediate aliases,
    # but does not multiply in switches used only by unrelated Present commands.
    from studio.pipeline.efmi.draw_plan import collect_switch_domains
    for driver, passes in curves.items():
        channel = next(iter(passes.values()))[0].channel
        if len(names_by_channel[channel.casefold()]) != 1:
            continue
        final_keys = {curve.files[0]: curve.files[-1] for curve, _outputs in passes.values()}
        produced = {name: curve.files[0] for curve, outputs in passes.values() for name in outputs}

        def canonical_name(name):
            return canonical[id(resources[name])] if name in resources else name

        related = {canonical_name(cmd.name) for cmd in commands if cmd.kind == 'alias' and (
            canonical_name(cmd.source) in produced
            or any(driver_key(var) == driver for guard in cmd.guards for var in _VAR.findall(guard))
        )}
        # Follow both aliases that provide a source and aliases that consume a
        # conditional binding. Unchanged file resources have no writes to visit.
        previous = set()
        while related != previous:
            previous = set(related)
            for cmd in commands:
                if cmd.kind == 'alias':
                    dst, src = canonical_name(cmd.name), canonical_name(cmd.source)
                    if dst in related or src in related:
                        related.update((dst, src))
        replay_commands = []
        for idx, cmd in enumerate(commands):
            if cmd.kind == 'shader' and cmd.name in passes:
                # A dispatch cache guarded by `last != driver` may reuse its
                # previous result; an arbitrary unknown guard cannot.
                if cmd.guards:
                    for cache in commands[idx + 1:]:
                        if cache.kind != 'cache' or driver_key(cache.source) != driver or cache.guards != cmd.guards:
                            continue
                        guard = re.sub(r'[\s()]', '', cmd.guards[-1]).casefold()
                        if guard in (f'{cache.name}!={cache.source}', f'{cache.source}!={cache.name}'):
                            cmd = _Command('shader', cmd.name, '', cmd.guards[:-1])
                            break
                replay_commands.append(cmd)
            elif cmd.kind == 'alias' and canonical_name(cmd.name) in related:
                replay_commands.append(cmd)
        guards = [guard for cmd in replay_commands for guard in cmd.guards]
        domains = {var: values for var, values in collect_switch_domains(parsed, guards).items()
                   if driver_key(var) != driver}
        # The domain is the backwards slice of these aliases, not all of the
        # mod's keys. Reject an oversized product before enumerating anything:
        # sampling would drop non-default outfits and fabricate exclusivity.
        combinations = prod(map(len, domains.values()))
        if combinations > _MAX_REPLAY_STATES:
            continue

        def replay(value, env):
            state = {key: {key} if resources[key].filename else {None} for key in related if key in resources}
            armed = set()
            for cmd in replay_commands:
                verdict = _guard(cmd.guards, driver, value, env)
                if verdict is False:
                    continue
                if cmd.kind == 'shader':
                    if verdict is True:
                        armed.update(passes[cmd.name][1])
                    continue
                dst, src = resources.get(cmd.name), resources.get(cmd.source)
                if dst is None:
                    continue
                old = state[canonical[id(dst)]]
                new = ({cmd.source} if cmd.source in armed else
                       state[canonical[id(src)]] if src is not None else {None})
                state[canonical[id(dst)]] = new if verdict is True else old | new
            return state

        groups = {}
        geometry_proven = False
        for values in product(*domains.values()):
            env = {name.casefold(): value for name, value in zip(domains, values)}
            rest_state, middle_state, full_state = (replay(value, env) for value in (0, 0.5, 1))
            rest, full = {}, {}
            for key, candidates in full_state.items():
                bases = rest_state[key]
                if candidates == bases or len(candidates) != 1 or len(bases) != 1:
                    continue
                base, end = next(iter(bases)), next(iter(candidates))
                if base is None or end is None or base not in resources or end not in resources:
                    continue
                base_file, end_file = resources[base].normalized_filename, resources[end].normalized_filename
                if not base_file or not end_file or base_file == end_file:
                    continue
                middle = middle_state[key]
                base_path = (parsed.root / base_file).resolve()
                has_curve = base_path in final_keys
                if has_curve:
                    if not middle or not all(produced.get(source) == base_path for source in middle):
                        continue
                elif middle != bases:
                    continue
                left, right = parsed.root / base_file, parsed.root / end_file
                if not left.is_file() or not right.is_file():
                    continue
                # A byte-identical non-morph resource is interchangeable.
                if not has_curve and cmp(left, right, shallow=False):
                    continue
                geometry_proven |= has_curve
                for name, res in resources.items():
                    if canonical[id(res)] == key:
                        rest[name], full[name] = names[base], names[end]
            # Coalesce replay cells with the same binding, preserving their OR.
            signature = tuple(sorted((name, rest[name], full[name]) for name in full))
            groups.setdefault(signature, []).append(' && '.join(f'{var} == {value!r}' for var, value in zip(domains, values)))
        if geometry_proven:
            for signature, cells in groups.items():
                conditions = (' || '.join(f'({cell})' for cell in cells),) if len(cells) < combinations else ()
                endpoints.append(MorphEndpoint(driver, channel,
                    {name: base for name, base, _ in signature}, {name: end for name, _, end in signature},
                    final_keys, conditions))
    return endpoints
