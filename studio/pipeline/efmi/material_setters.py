"""File-backed KatFXMatcap Clear/Set material bindings at indexed draw sites."""
from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field
from dataclasses import replace
from itertools import product
import re

from studio.pipeline.efmi.component_scan import resolve_section_name


@dataclass
class MaterialSelection:
    condition: str
    textures: dict[str, str]

    variants: list[tuple[str, dict]] = field(default_factory=list)

    def draws(self, draw):
        selected = replace(draw, texture_refs={**draw.texture_refs, **self.textures})

        def variant_copy(source, conditions, textures):
            return replace(
                source,
                conditions=conditions,
                texture_refs=textures,
                material_variant=True,
                geometry_conditions=list(draw.conditions),
            )

        if self.variants:
            return [variant_copy(selected, [*draw.conditions, guard], {**selected.texture_refs, **changes})
                    for guard, changes in self.variants]
        if not self.condition:
            return [selected]
        return [
            variant_copy(selected, [*draw.conditions, self.condition], selected.texture_refs),
            variant_copy(draw, [*draw.conditions, f'!({self.condition})'], draw.texture_refs),
        ]


def _read_setter(section, resources):
    lines = [line for raw in section.lines if (line := raw.partition(';')[0].strip())]
    clear = r'run\s*=\s*CommandList\\KatFXMatcap\\Clear'
    commit = r'run\s*=\s*CommandList\\KatFXMatcap\\Set'
    if not lines or not re.fullmatch(clear, lines[0], re.I):
        return None
    body = lines[1:]
    condition = ''
    if body and body[-1].casefold() == 'endif':
        guard = re.fullmatch(r'if\s+(!?\$[\\\w]+)', body[0], re.I)
        if not guard:
            return None
        condition = guard[1]
        body = body[1:-1]
    if not body or not re.fullmatch(commit, body[-1], re.I):
        return None
    textures = {}
    kinds = {'diffuse': 'Diffuse', 'normalmap': 'NormalMap', 'lightmap': 'LightMap'}
    for line in body[:-1]:
        bind = re.fullmatch(r'Resource\\KatFXMatcap\\(Diffuse|NormalMap|LightMap)\s*=\s*(?:(?:ref|res|reference)\s+)?(Resource[\\\w]+)', line, re.I)
        if not bind:
            return None
        resource = resources.get(bind[2])
        if resource is None or not resource.normalized_filename:
            return None
        textures[kinds[bind[1].casefold()]] = bind[2]
    return MaterialSelection(condition, textures) if textures else None


def guarded_texture_draw_sites(sections, resources):
    """Follow per-draw aliases consumed by guarded TextureOverride.this writes."""
    aliases = {}
    roles = {'diffuse': 'Diffuse', 'normal': 'NormalMap', 'normalmap': 'NormalMap',
             'lightmap': 'LightMap', 'parameters': 'LightMap'}
    for section in sections:
        if not section.name.casefold().startswith('textureoverride'):
            continue
        lines = [raw.partition(';')[0].strip() for raw in section.lines]
        commands = [line for line in lines if line and not re.match(r'(hash|match_priority)\s*=', line, re.I)]
        if len(commands) != 3 or commands[2].casefold() != 'endif':
            continue
        guard = re.fullmatch(r'if\s+(\$\w+)', commands[0], re.I)
        alias = re.fullmatch(r'this\s*=\s*(?:ref|res|reference)\s+(Resource\w+)', commands[1], re.I)
        if guard and alias:
            name = alias[1].casefold()
            role = next((value for key, value in roles.items() if name.endswith(key)), None)
            if role:
                aliases[name] = (guard[1].casefold(), role)
    sites = {}
    if not aliases:
        return sites
    for section in sections:
        selected, flags, committed = {}, {}, {}
        for i, raw in enumerate(section.lines):
            line = raw.partition(';')[0].strip()
            if not line:
                continue
            if re.fullmatch(r'run\s*=\s*CommandList\\EFMIv1\\OverrideTextures', line, re.I):
                committed = {role: selected[name] for name, (flag, role) in aliases.items()
                             if flags.get(flag) and name in selected}
            elif re.match(r'drawindexed(?:instanced)?\s*=', line, re.I):
                if committed:
                    sites[id(section), i] = MaterialSelection('', committed)
            elif re.match(r'(?:if\s|elif\s|else\b|endif\b|run\s*=)', line, re.I):
                selected, flags, committed = {}, {}, {}
            else:
                lhs, sep, rhs = line.partition('=')
                name = lhs.strip().casefold()
                if not sep:
                    continue
                if name.startswith('$'):
                    flags[name] = rhs.strip() == '1'
                elif name in aliases:
                    selected.pop(name, None)
                    source = re.fullmatch(r'(?:ref|res|reference)\s+(Resource\w+)', rhs.strip(), re.I)
                    if source and source[1] in resources and resources[source[1]].normalized_filename:
                        selected[name] = source[1]
    return sites


def committed_alias_sites(sections, section_map, resources, defaults, key_swaps):
    """Follow staged texture aliases through a commit helper into a pixel shader."""
    transfers = {}
    active_aliases = set()
    roles = {'diffuse': 'Diffuse', 'lightmap': 'LightMap', 'normalmap': 'NormalMap', 'materialmask': 'Mask'}
    for section in sections:
        copies = {}
        sampled = set()
        for raw in section.lines:
            line = raw.partition(';')[0].strip()
            copy = re.fullmatch(r'(Resource\w+)\s*=\s*(?:ref|res|reference)\s+(Resource\w+)', line, re.I)
            if copy:
                copies[copy[1].casefold()] = copy[2].casefold()
            call = re.fullmatch(r'run\s*=\s*(CommandList\S+)', line, re.I)
            target = resolve_section_name(section_map, call[1]) if call else None
            if target and copies:
                for statement in target.lines:
                    bind = re.fullmatch(r'ps-t\d+\s*=\s*(?:(?:ref|res|reference)\s+)?(Resource\w+)',
                                        statement.partition(';')[0].strip(), re.I)
                    if bind:
                        sampled.add(bind[1].casefold())
        mapping = {copies[dest]: role for dest in sorted(sampled & copies.keys())
                   for suffix, role in roles.items() if copies[dest].endswith(suffix)}
        if mapping:
            transfers[id(section)] = mapping
            active_aliases.update(sampled & copies.keys())
    sites = {}
    if not transfers:
        return sites
    declared = {key.casefold(): key for key in defaults}
    for section in sections:
        pending = {}
        stack = []
        committed = None
        for i, raw in enumerate(section.lines):
            line = raw.partition(';')[0].strip()
            branch = re.fullmatch(r'(if|elif|else if)\s+(.+)', line, re.I)
            if branch:
                if branch[1].casefold() == 'if':
                    stack.append(branch[2])
                elif stack:
                    stack[-1] = branch[2]
                continue
            if line.casefold() == 'else' and stack:
                stack[-1] = ''
            elif line.casefold() == 'endif' and stack:
                stack.pop()
            assign = re.fullmatch(r'(Resource\w+)\s*=\s*(?:ref|res|reference)\s+(Resource\w+)', line, re.I)
            if assign and assign[2] in resources and resources[assign[2]].normalized_filename:
                pending.setdefault(assign[1].casefold(), []).append((tuple(stack), assign[2]))
            call = re.fullmatch(r'run\s*=\s*(CommandList\S+)', line, re.I)
            if call:
                target = resolve_section_name(section_map, call[1])
                mapping = transfers.get(id(target), {})
                if not mapping:
                    if target:
                        cleared = {match[1].casefold() for raw_target in target.lines
                                   if (match := re.fullmatch(r'(Resource\w+)\s*=\s*null',
                                                            raw_target.partition(';')[0].strip(), re.I))}
                        if cleared & active_aliases:
                            committed = None
                        for name in cleared:
                            pending.pop(name, None)
                    continue
                textures, variants = {}, {}
                axes = set()
                for alias, role in mapping.items():
                    for guards, resource in pending.get(alias, []):
                        if not guards:
                            textures[role] = resource
                        elif len(guards) == 1:
                            check = re.fullmatch(r'(\$\w+)\s*==\s*(-?\d+)', guards[0])
                            if check and check[1].casefold() in declared:
                                variable = declared[check[1].casefold()]
                                value = int(check[2])
                                axes.add(variable)
                                variants.setdefault((variable, value), {})[role] = resource
                branches = []
                if len(axes) == 1:
                    branches = [(f'{variable} == {value}', changes)
                                for (variable, value), changes in sorted(variants.items())]
                    fallback = ' && '.join(f'{variable} != {value}' for variable, value in sorted(variants))
                    axis = next(iter(axes))
                    domain = set(key_swaps.get(axis, {}).get('values', []))
                    if not domain or domain.difference(value for _, value in variants):
                        branches.append((fallback, {}))
                committed = MaterialSelection('', textures, branches) if textures or branches else None
                pending.clear()
            elif committed and re.match(r'drawindexed(?:instanced)?\s*=', line, re.I):
                sites[id(section), i] = committed
    return sites


def _delegated_material(section, section_map, resources):
    lines = [line.partition(';')[0].strip() for line in section.lines]
    lines = [line for line in lines if line]
    if not lines or not re.fullmatch(r'run\s*=\s*CommandList\\KatFXMatcap\\Clear', lines[0], re.I):
        return None
    staged, textures = {}, {}
    roles = {'resourced': 'Diffuse', 'resourcen': 'NormalMap', 'resourcel': 'LightMap'}
    for line in lines[1:]:
        if re.match(r'(?:if|elif|else|endif)\b', line, re.I):
            return None
        assign = re.fullmatch(r'(Resource[DNL])\s*=\s*(?:ref|res|reference)\s+(Resource\w+)', line, re.I)
        if assign:
            resource = resources.get(assign[2])
            if not resource or not resource.normalized_filename:
                return None
            staged[assign[1].casefold()] = assign[2]
        call = re.fullmatch(r'run\s*=\s*(CommandList\S+)', line, re.I)
        target = resolve_section_name(section_map, call[1]) if call else None
        if not target:
            continue
        for raw in target.lines:
            statement = raw.partition(';')[0].strip()
            if re.match(r'(?:if|elif|else|endif)\b', statement, re.I):
                break
            slot = re.fullmatch(r'ps-t\d+\s*=\s*(?:(?:ref|res|reference)\s+)?(Resource[DNL])', statement, re.I)
            if slot and slot[1].casefold() in staged:
                alias = slot[1].casefold()
                textures[roles[alias]] = staged[alias]
    return MaterialSelection('', textures) if textures else None


def _staged_alias_role(raw_name: str) -> str | None:
    leaf = raw_name.rsplit('\\', 1)[-1] if '\\' in raw_name else raw_name
    low = leaf.casefold()
    for suffix, role in (
        ('diffuse', 'Diffuse'),
        ('albedo', 'Diffuse'),
        ('basemap', 'Diffuse'),
        ('normalmap', 'NormalMap'),
        ('normal', 'NormalMap'),
        ('lightmap', 'LightMap'),
        ('parameters', 'LightMap'),
    ):
        if low.endswith(suffix):
            return role
    short = re.fullmatch(r'(?:Resource)?(?:Current|Active|Pending|Slot|Selected|Mat|Tex)?([DNLM])', leaf)
    if short:
        return {'D': 'Diffuse', 'N': 'NormalMap', 'L': 'LightMap', 'M': 'LightMap'}[short.group(1)]
    return None


def direct_sampler_sites(sections, section_map, resources, key_swaps):
    """Trace named material inputs sampled directly by a binding command."""
    sampled = {}
    cleared = {}
    for section in sections:
        for raw in section.lines:
            statement = raw.partition(';')[0].strip()
            bind = re.fullmatch(r'ps-t\d+\s*=\s*(?:(?:ref|res|reference)\s+)?(Resource\w+)', statement, re.I)
            if bind:
                role = _staged_alias_role(bind[1])
                if role:
                    sampled.setdefault(id(section), {})[bind[1].casefold()] = role
            reset = re.fullmatch(r'(Resource\w+)\s*=\s*null', statement, re.I)
            if reset:
                cleared.setdefault(id(section), set()).add(reset[1].casefold())
    if not sampled:
        return {}
    aliases = {alias for mapping in sampled.values() for alias in mapping}
    variables = {v.casefold(): v for v in key_swaps}
    sites = {}
    for section in sections:
        pending, stack, current = {}, [], None
        for index, raw in enumerate(section.lines):
            line = raw.partition(';')[0].strip()
            branch = re.fullmatch(r'(if|elif|else if)\s+(.+)', line, re.I)
            if branch:
                if branch[1].lower() == 'if':
                    stack.append([])
                if stack:
                    stack[-1].append(branch[2])
                continue
            if line.lower() == 'else' and stack:
                stack[-1].append(None)
                continue
            if line.lower() == 'endif' and stack:
                stack.pop()
                continue
            clear_inline = re.fullmatch(r'(Resource\w+)\s*=\s*null', line, re.I)
            if clear_inline and clear_inline[1].casefold() in aliases:
                alias = clear_inline[1].casefold()
                if not stack:
                    pending.pop(alias, None)
                else:
                    pending.setdefault(alias, []).append((tuple(tuple(frame) for frame in stack), None))
                continue
            assign = re.fullmatch(r'(Resource\w+)\s*=\s*(?:ref|res|reference)\s+(Resource\w+)', line, re.I)
            if assign and assign[1].casefold() in aliases:
                alias = assign[1].casefold()
                resource = resources.get(assign[2])
                val = assign[2] if (resource and resource.normalized_filename) else None
                if not stack:
                    if val is None:
                        pending.pop(alias, None)
                    else:
                        pending[alias] = [((), val)]
                else:
                    pending.setdefault(alias, []).append((tuple(tuple(frame) for frame in stack), val))
                continue
            call = re.fullmatch(r'run\s*=\s*(CommandList\S+)', line, re.I)
            if call:
                target = resolve_section_name(section_map, call[1])
                mapping = sampled.get(id(target))
                if mapping:
                    current = _sample_material_choices(mapping, pending, variables, key_swaps)
                resets = cleared.get(id(target), set()) & aliases
                for alias in resets:
                    pending.pop(alias, None)
                if resets and not mapping:
                    current = None
            elif current and re.match(r'drawindexed(?:instanced)?\s*=', line, re.I):
                sites[id(section), index] = current
    return sites


_PASS_STATE_VARS = frozenset({
    '$pass',
    '$lod_level',
    '$lod_detected',
    '$mesh_lod',
    '$object_detected',
    '$mod_enabled',
    '$slot_active',
    '$active',
})


def _resolve_var(name: str, variables: dict[str, str]) -> str | None:
    return variables.get(name.casefold())


def _frame_is_non_switch_pass_guard(frame, variables) -> bool:
    for condition in frame:
        if condition is None:
            continue
        vars_in_cond = re.findall(r'\$[\\\w]+', condition)
        if any(_resolve_var(v, variables) is not None for v in vars_in_cond):
            return False
        if any(v.casefold() not in _PASS_STATE_VARS for v in vars_in_cond):
            return False
    return True


def _sample_material_choices(mapping, pending, variables, switches, extra_domains=None):
    assignments, axes = [], set()
    observed: dict[str, set[int]] = {}
    for alias, role in mapping.items():
        for frames, resource in pending.get(alias, ()):
            checks, used = [], set()
            for frame in frames:
                if _frame_is_non_switch_pass_guard(frame, variables):
                    continue
                for index, condition in enumerate(frame):
                    if condition is None:
                        continue
                    terms = []
                    for expression in condition.split('&&'):
                        term = re.fullmatch(r'\s*(\$[\\\w]+)\s*==\s*(-?\d+)\s*', expression)
                        variable = _resolve_var(term[1], variables) if term else None
                        if variable is None:
                            break
                        val = int(term[2])
                        terms.append((variable, val))
                        used.add(variable)
                        observed.setdefault(variable, set()).add(val)
                    else:
                        checks.append((terms, index == len(frame) - 1))
                        continue
                    break
                else:
                    continue
                break
            else:
                axes.update(used)
                assignments.append((role, resource, checks))
    if not assignments:
        return None
    names = sorted(axes)
    domains = {}
    for name in names:
        vals = switches.get(name, {}).get('values')
        if not vals and extra_domains:
            vals = extra_domains.get(name.casefold())
        if not vals:
            obs = observed.get(name, set())
            vals = sorted(obs | ({0} if 0 not in obs else set()))
        domains[name] = list(vals)
    variants = []
    for values in product(*(domains[name] for name in names)):
        state = dict(zip(names, values))
        textures = {}
        for role, resource, checks in assignments:
            if all(all(state[name] == value for name, value in terms) == expected
                   for terms, expected in checks):
                if resource is None:
                    textures.pop(role, None)
                else:
                    textures[role] = resource
        if not names:
            return MaterialSelection('', textures) if textures else None
        guard = ' && '.join(f'{name} == {state[name]}' for name in names)
        variants.append((guard, textures))
    if not any(t for _, t in variants):
        return None
    return MaterialSelection('', {}, variants)


def _resolve_resource_name(raw_name: str, resources: dict, section_ns: str = '') -> str | None:
    if raw_name in resources and resources[raw_name].normalized_filename:
        return raw_name
    if section_ns and '\\' not in raw_name and raw_name.lower().startswith('resource'):
        qualified = f'Resource\\{section_ns}\\{raw_name[8:]}'
        if qualified in resources and resources[qualified].normalized_filename:
            return qualified
    return None


def _match_mapping_alias(raw_name: str, mapping: dict[str, str], section_ns: str = '') -> str | None:
    low = raw_name.casefold()
    if low in mapping:
        return low
    if section_ns and '\\' not in low and low.startswith('resource'):
        qualified = f'resource\\{section_ns.casefold()}\\{low[8:]}'
        if qualified in mapping:
            return qualified
    return None


def _self_contained_sampler_setter(section, section_map, resources, defaults, key_swaps, extra_domains):
    """Parse a CommandList that stages Resource[*Current]D/L/N (inline or via helper) and binds ps-t*."""
    mapping = {}
    for raw in section.lines:
        statement = raw.partition(';')[0].strip()
        bind = re.fullmatch(r'ps-t\d+\s*=\s*(?:(?:ref|res|reference)\s+)?(Resource[\\\w]+)', statement, re.I)
        if bind:
            role = _staged_alias_role(bind[1])
            if role:
                mapping[bind[1].casefold()] = role
    if not mapping:
        return None
    variables = {v.casefold(): v for v in defaults}
    for v in key_swaps:
        variables[v.casefold()] = v
    pending = {}

    def _walk(lines, base_stack, section_ns: str, depth: int):
        stack = list(base_stack)
        for raw in lines:
            line = raw.partition(';')[0].strip()
            if not line:
                continue
            branch = re.fullmatch(r'(if|elif|else if)\s+(.+)', line, re.I)
            if branch:
                if branch[1].lower() == 'if':
                    stack.append([])
                if stack:
                    stack[-1].append(branch[2])
                continue
            if line.lower() == 'else' and stack:
                stack[-1].append(None)
                continue
            if line.lower() == 'endif' and stack:
                stack.pop()
                continue
            assign = re.fullmatch(r'(Resource[\\\w]+)\s*=\s*(?:ref|res|reference)\s+(Resource[\\\w]+)', line, re.I)
            if assign:
                alias = _match_mapping_alias(assign[1], mapping, section_ns)
                if alias is not None:
                    val = _resolve_resource_name(assign[2], resources, section_ns)
                    if not stack:
                        if val is None:
                            pending.pop(alias, None)
                        else:
                            pending[alias] = [((), val)]
                    else:
                        pending.setdefault(alias, []).append((tuple(tuple(frame) for frame in stack), val))
                continue
            if depth < 1:
                call = re.fullmatch(r'run\s*=\s*(CommandList\S+)', line, re.I)
                if call and not re.fullmatch(r'CommandList\\EFMIv1\\OverrideTextures', call[1], re.I):
                    helper = resolve_section_name(section_map, call[1])
                    if helper is not None and helper is not section:
                        helper_ns = ''
                        if '\\' in call[1]:
                            parts = call[1].split('\\')
                            if len(parts) >= 3:
                                helper_ns = '\\'.join(parts[1:-1])
                        _walk(helper.lines, stack, helper_ns, depth + 1)

    _walk(section.lines, [], '', 0)
    if not pending:
        return None
    return _sample_material_choices(mapping, pending, variables, key_swaps, extra_domains)


def _is_texture_reset_section(section) -> bool:
    for raw in section.lines:
        line = raw.partition(';')[0].strip()
        if not line:
            continue
        if re.fullmatch(r'run\s*=\s*CommandList\\KatFXMatcap\\Clear', line, re.I):
            return True
        if re.fullmatch(r'ps-t\d+\s*=\s*(?:(?:ref|res|reference)\s+)?Resource(?:Saved|Backup)\w*', line, re.I):
            return True
        reset = re.fullmatch(r'(Resource[\\\w]+)\s*=\s*null', line, re.I)
        if reset and _staged_alias_role(reset[1]):
            return True
    return False


def material_draw_sites(sections, section_map, resources, defaults, key_swaps):
    from studio.pipeline.efmi.panel_cycles import panel_cycle_domains
    extra_domains = {
        name.casefold(): list(range(first, last + 1))
        for name, (first, last) in panel_cycle_domains(sections).items()
    }
    setters = {}
    resetters = set()
    for s in sections:
        if not s.name.casefold().startswith('commandlist'):
            continue
        selection = (
            _read_setter(s, resources)
            or _delegated_material(s, section_map, resources)
            or _self_contained_sampler_setter(s, section_map, resources, defaults, key_swaps, extra_domains)
        )
        if selection:
            setters[id(s)] = selection
        elif _is_texture_reset_section(s):
            resetters.add(id(s))
    sites = guarded_texture_draw_sites(sections, resources)
    sites.update(direct_sampler_sites(sections, section_map, resources, key_swaps))
    sites.update(committed_alias_sites(sections, section_map, resources, defaults, key_swaps))
    if not setters:
        return sites
    for section in sections:
        current = None
        branches = []
        for index, raw in enumerate(section.lines):
            line = raw.partition(';')[0].strip()
            if not line:
                continue
            branch = re.fullmatch(r'(if|elif|else if)\s+(.+)', line, re.I)
            if branch and branch[1].casefold() == 'if':
                branches.append((current, [branch[2]], []))
                continue
            if branches and (branch or line.casefold() == 'else'):
                initial, guards, exits = branches[-1]
                exits.append(current)
                guards.append(branch[2] if branch else None)
                current = initial
                continue
            if branches and line.casefold() == 'endif':
                initial, guards, exits = branches.pop()
                exits.append(current)
                if guards[-1] is not None:
                    guards.append(None)
                    exits.append(initial)
                current = _merge_material_branches(guards, exits)
                continue
            if re.match(r'^drawindexed(?:instanced)?\s*=', line, re.I):
                if current:
                    sites[id(section), index] = current
                continue
            call = re.fullmatch(r'run\s*=\s*(CommandList\S+)', line, re.I)
            if not call:
                continue
            if re.fullmatch(r'CommandList\\KatFXMatcap\\Clear', call[1], re.I):
                current = None
                continue
            target = resolve_section_name(section_map, call[1]) if call else None
            if target is not None and id(target) in setters:
                current = setters[id(target)]
            elif target is not None and id(target) in resetters:
                current = None
    return sites


def _split_conjunction(expr: str) -> list[str]:
    """Split a top-level ``A && B`` guard string into normalized atomic conjuncts."""
    parts: list[str] = []
    depth = 0
    start = 0
    i = 0
    n = len(expr)
    while i < n:
        ch = expr[i]
        if ch == '(':
            depth += 1
        elif ch == ')':
            depth = max(0, depth - 1)
        elif depth == 0 and expr[i:i + 2] == '&&':
            tok = expr[start:i].strip()
            if tok:
                parts.append(tok)
            i += 2
            start = i
            continue
        i += 1
    tail = expr[start:].strip()
    if tail:
        parts.append(tail)
    return parts


def _strip_outer_parens(term: str) -> str:
    t = term.strip()
    while len(t) >= 2 and t[0] == '(' and t[-1] == ')':
        depth = 0
        wraps = True
        for idx, ch in enumerate(t):
            if ch == '(':
                depth += 1
            elif ch == ')':
                depth -= 1
                if depth == 0 and idx < len(t) - 1:
                    wraps = False
                    break
        if wraps and depth == 0:
            t = t[1:-1].strip()
        else:
            break
    return t


def _simplify_predicates(predicates: list[str]) -> list[str] | None:
    """Deduplicate conjuncts and prune ``G && !G`` contradictions; return ``None`` if unsatisfiable."""
    pos: set[str] = set()
    neg: set[str] = set()
    ordered: list[str] = []
    seen: set[str] = set()
    for raw in predicates:
        for tok in _split_conjunction(raw):
            inner = _strip_outer_parens(tok)
            if not inner:
                continue
            if inner.startswith('!'):
                atom = _strip_outer_parens(inner[1:])
                if atom in pos:
                    return None
                neg.add(atom)
                canon = f'!({atom})'
            else:
                if inner in neg:
                    return None
                pos.add(inner)
                canon = f'({inner})'
            if canon not in seen:
                seen.add(canon)
                ordered.append(canon)
    return ordered


_MAX_MATERIAL_VARIANTS = 256


def _merge_material_branches(guards, exits):
    if all(selection == exits[0] for selection in exits):
        return exits[0]
    excluded = []
    variants = []
    for guard, selection in zip(guards, exits):
        terms = [*excluded, *([f'({guard})'] if guard else [])]
        changes = [('', {})]
        if selection:
            changes = [(extra, {**selection.textures, **overrides})
                       for extra, overrides in selection.variants] or [('', selection.textures)]
            if selection.condition:
                changes = [(selection.condition, selection.textures),
                           (f'!({selection.condition})', {})]
        for extra, textures in changes:
            predicates = _simplify_predicates([*terms, *([extra] if extra else [])])
            if predicates is None:
                continue
            variants.append((' && '.join(predicates), textures))
        if guard:
            excluded.append(f'!({guard})')
    if not variants or not any(tex for _, tex in variants):
        return None
    if len(variants) > _MAX_MATERIAL_VARIANTS:
        # Collapse identical texture outcomes to prevent pathological exponential blowup
        deduped: list[tuple[str, dict]] = []
        seen_tex: set[tuple] = set()
        for cond, tex in variants:
            tkey = tuple(sorted(tex.items()))
            if tkey not in seen_tex:
                seen_tex.add(tkey)
                deduped.append((cond, tex))
        variants = deduped
    return MaterialSelection('', {}, variants)


_COMP_ID_COND_RE = re.compile(r'\$\\EFMIv1\\component_id\s*==\s*(\d+)', re.I)
_THIS_RES_RE = re.compile(r'^this\s*=\s*(?:(?:ref|res|reference)\s+)?(Resource[^\s;]+)', re.I)
_RUN_CMD_RE = re.compile(r'^run\s*=\s*(CommandList[^\s;]+)', re.I)
_SCOPE_ASSIGN_RE = re.compile(r'^(\$[\\\w]+)\s*=\s*(-?\d+)$')
_VAR_EQ_INT_RE = re.compile(r'(\$[\\\w]+)\s*==\s*(-?\d+)')


def _component_scope_var_map(draw_sections, draw_section_to_cids, section_map, key_swaps):
    """Map non-switch draw-section scope variables (e.g. `$texture_scope = 1`) to unique component IDs."""
    if not draw_section_to_cids:
        return {}
    switch_vars = {k.casefold() for k in (key_swaps or ())}
    by_name = ({s.name.casefold(): s for s in draw_sections}
               if isinstance(draw_sections, list)
               else {k.casefold(): v for k, v in (draw_sections or {}).items()})
    candidates: dict[tuple[str, int], set[int]] = {}
    for sec_name, cids in draw_section_to_cids.items():
        if len(cids) != 1:
            continue
        cid = next(iter(cids))
        sec = by_name.get(sec_name.casefold()) or section_map.get(sec_name.casefold())
        if sec is None:
            continue
        depth = 0
        for raw in sec.lines:
            line = raw.partition(';')[0].strip()
            if not line:
                continue
            low = line.lower()
            if low.startswith('if '):
                depth += 1
                continue
            if low == 'endif' and depth > 0:
                depth -= 1
                continue
            if depth > 0:
                continue
            m = _SCOPE_ASSIGN_RE.match(line)
            if not m:
                continue
            var_cf = m.group(1).casefold()
            val = int(m.group(2))
            if val == 0 or var_cf in switch_vars or var_cf.startswith('$\\efmiv1\\'):
                continue
            candidates.setdefault((var_cf, val), set()).add(cid)
    return {key: next(iter(cids)) for key, cids in candidates.items() if len(cids) == 1}


def _kind_from_section_suffix(section_name: str) -> str | None:
    low = section_name.casefold()
    if low.endswith(('-d', '_d', 'diffuse')):
        return 'Diffuse'
    if low.endswith(('-n', '_n', 'normal', 'normalmap')):
        return 'NormalMap'
    if low.endswith(('-l', '_l', '-m', '_m', 'lightmap')):
        return 'LightMap'
    return None


def _collect_this_assignments(lines, section_name, resources, infer_texture_kind, var_lookup, scope_vars=None):
    """Collect (kind, var_or_none, val_or_none, res_name) from a TextureOverride or helper."""
    out = []
    stack = []
    fallback_kind = _kind_from_section_suffix(section_name)
    for raw in lines:
        line = raw.partition(';')[0].strip()
        if not line:
            continue
        br = re.fullmatch(r'(if|elif|else if)\s+(.+)', line, re.I)
        if br:
            if br[1].lower() == 'if':
                stack.append(br[2])
            elif stack:
                stack[-1] = br[2]
            continue
        if line.lower() == 'else' and stack:
            stack[-1] = ''
            continue
        if line.lower() == 'endif' and stack:
            stack.pop()
            continue
        tm = _THIS_RES_RE.match(line)
        if not tm:
            continue
        res_name = tm[1]
        res = resources.get(res_name)
        if not res or not res.normalized_filename:
            continue
        kind = infer_texture_kind(res_name) or fallback_kind
        if kind not in ('Diffuse', 'NormalMap', 'LightMap', 'Emissive', 'Mask'):
            continue
        switch_cond = None
        unsupported = False
        for cond in stack:
            if not cond:
                unsupported = True
                break
            if _COMP_ID_COND_RE.search(cond):
                continue
            vars_in = [v.casefold() for v in re.findall(r'\$[\\\w]+', cond)]
            if vars_in and all(v in _PASS_STATE_VARS or (scope_vars and v in scope_vars) for v in vars_in):
                continue
            eq = re.fullmatch(r'(\$[\\\w]+)\s*==\s*(-?\d+)', cond)
            if eq and eq[1].casefold() in var_lookup and switch_cond is None:
                switch_cond = (var_lookup[eq[1].casefold()], int(eq[2]))
            else:
                unsupported = True
                break
        if unsupported:
            continue
        if switch_cond is None:
            out.append((kind, None, None, res_name))
        else:
            out.append((kind, switch_cond[0], switch_cond[1], res_name))
    return out


def harvest_component_id_texture_overrides(
    sections, section_map, resources, components, infer_texture_kind, defaults, key_swaps,
    draw_sections=None, draw_section_to_cids=None,
):
    """Harvest [TextureOverride*] sections that dispatch `this = Resource...` by `component_id` or draw-section scope variable."""
    var_lookup = {k.casefold(): k for k in defaults}
    for k in key_swaps:
        var_lookup[k.casefold()] = k

    scope_map = _component_scope_var_map(draw_sections, draw_section_to_cids, section_map, key_swaps)
    scope_vars = {var_cf for var_cf, _ in scope_map}

    unconditional: dict[tuple[int, str], str] = {}
    conditional: dict[tuple[int, str, str], dict[int, str]] = {}

    for section in sections:
        if not section.name.casefold().startswith('textureoverride'):
            continue
        stack = []
        for raw in section.lines:
            line = raw.partition(';')[0].strip()
            if not line:
                continue
            br = re.fullmatch(r'(if|elif|else if)\s+(.+)', line, re.I)
            if br:
                if br[1].lower() == 'if':
                    stack.append(br[2])
                elif stack:
                    stack[-1] = br[2]
                continue
            if line.lower() == 'else' and stack:
                stack[-1] = ''
                continue
            if line.lower() == 'endif' and stack:
                stack.pop()
                continue
            cids = []
            for cond in stack:
                for cm in _COMP_ID_COND_RE.finditer(cond):
                    cids.append(int(cm.group(1)))
            if not cids and scope_map:
                for cond in stack:
                    for vm in _VAR_EQ_INT_RE.finditer(cond):
                        mapped = scope_map.get((vm.group(1).casefold(), int(vm.group(2))))
                        if mapped is not None:
                            cids.append(mapped)
            if not cids:
                continue
            cid = cids[-1]
            if cid not in components:
                continue
            call = _RUN_CMD_RE.match(line)
            if call:
                target = resolve_section_name(section_map, call[1])
                if target is None:
                    continue
                items = _collect_this_assignments(
                    target.lines, target.name, resources, infer_texture_kind, var_lookup, scope_vars,
                )
            elif _THIS_RES_RE.match(line):
                items = _collect_this_assignments(
                    [*(f'if {c}' for c in stack if c), line, *('endif' for c in stack if c)],
                    section.name, resources, infer_texture_kind, var_lookup, scope_vars,
                )
            else:
                continue
            for kind, var, val, res_name in items:
                if var is None:
                    unconditional.setdefault((cid, kind), res_name)
                else:
                    conditional.setdefault((cid, kind, var), {}).setdefault(val, res_name)

    for (cid, kind), res_name in sorted(unconditional.items()):
        comp = components[cid]
        comp.texture_refs.setdefault(kind, res_name)
        for draw in comp.draws:
            draw.texture_refs.setdefault(kind, res_name)

    # Apply switch-conditional texture variants (e.g., color swaps) per component.
    by_comp_kind: dict[tuple[int, str], tuple[str, dict[int, str]]] = {}
    for (cid, kind, var), mapping in sorted(conditional.items()):
        if (cid, kind) in unconditional or (cid, kind) in by_comp_kind:
            continue
        by_comp_kind[(cid, kind)] = (var, mapping)

    for (cid, kind), (var, mapping) in sorted(by_comp_kind.items()):
        comp = components[cid]
        default_val = defaults.get(var)
        default_res = mapping.get(default_val) or mapping[min(mapping)]
        comp.texture_refs.setdefault(kind, default_res)
        domain = set(key_swaps.get(var, {}).get('values', []))
        missing_vals = domain.difference(mapping.keys()) if domain else set()
        new_draws = []
        for draw in comp.draws:
            if kind in draw.texture_refs or any(var.casefold() in c.casefold() for c in draw.conditions):
                new_draws.append(draw)
                continue
            for val, res_name in sorted(mapping.items()):
                new_draws.append(replace(
                    draw,
                    conditions=[*draw.conditions, f'{var} == {val}'],
                    texture_refs={**draw.texture_refs, kind: res_name},
                ))
            if missing_vals:
                fallback = ' && '.join(f'{var} != {val}' for val in sorted(mapping))
                new_draws.append(replace(draw, conditions=[*draw.conditions, fallback]))
        comp.draws = new_draws
