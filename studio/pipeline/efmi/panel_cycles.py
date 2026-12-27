"""Recover finite integer and float switch domains from panel click handlers."""
from __future__ import annotations

import re
from collections.abc import Iterable

from studio.pipeline.efmi.component_scan import build_section_map, resolve_section_name
from studio.pipeline.efmi.model import IniSection

_VAR = r'\$[\\\w]+'
_INC_RHS = r'(?:(?P=var)\s*\+\s*1|1\s*\+\s*(?P=var))'

_WRAP = re.compile(
    rf'^if\s+(?P<var>{_VAR})\s*(?:==|>=)\s*(?P<last>-?\d+)\n'
    rf'(?P=var)\s*=\s*(?P<first>-?\d+)\nelse\n'
    rf'(?P=var)\s*=\s*{_INC_RHS}\nendif$',
    re.MULTILINE | re.IGNORECASE,
)

_LT_WRAP = re.compile(
    rf'^if\s+(?P<var>{_VAR})\s*(?P<op><|<=)\s*(?P<bound>-?\d+)\n'
    rf'(?P=var)\s*=\s*{_INC_RHS}\nelse\n'
    rf'(?P=var)\s*=\s*(?P<first>-?\d+)\nendif$',
    re.MULTILINE | re.IGNORECASE,
)

_POST_INCREMENT = re.compile(
    rf'^(?P<var>{_VAR})\s*=\s*{_INC_RHS}\n'
    rf'if\s+(?P=var)\s*(?P<op>>|>=)\s*(?P<bound>-?\d+)\n'
    rf'(?P=var)\s*=\s*(?P<first>-?\d+)\nendif$',
    re.MULTILINE | re.IGNORECASE,
)

_SIGNED_STEP_WRAP = re.compile(
    rf'^(?P<var>{_VAR})\s*=\s*(?P=var)\s*\+\s*(?P<step>{_VAR})\n'
    rf'if\s+(?P=var)\s*>\s*(?P<last>-?\d+)\n'
    rf'(?P=var)\s*=\s*(?P<first>-?\d+)\n'
    rf'(?:elif|else\s+if)\s+(?P=var)\s*<\s*(?P=first)\n'
    rf'(?P=var)\s*=\s*(?P=last)\nendif$',
    re.MULTILINE | re.IGNORECASE,
)

_ROW_COMMENT_RE = re.compile(
    r'^;\s*Row\s+\d+\s*:\s*[^—\-–]+(?:—|--|–|-)\s*(.+)$', re.IGNORECASE
)


def _explicit_cycles(body: str):
    branch = rf'(?:if|elif|else\s+if)\s+({_VAR})\s*==\s*(-?\d+)\n({_VAR})\s*=\s*(-?\d+)'
    pattern = (
        rf'^if\s+{_VAR}\s*==\s*-?\d+\n{_VAR}\s*=\s*-?\d+\n'
        rf'(?:{branch}\n)*else\n({_VAR})\s*=\s*(-?\d+)\nendif$'
    )
    for match in re.finditer(pattern, body, re.MULTILINE | re.IGNORECASE):
        variable, fallback = match.groups()[-2:]
        edges: dict[int, int] = {}
        for tested, value, assigned, target in re.findall(
            branch, match[0], re.IGNORECASE
        ):
            if (
                tested.casefold() != variable.casefold()
                or assigned.casefold() != variable.casefold()
                or int(value) in edges
            ):
                break
            edges[int(value)] = int(target)
        else:
            states = set(edges.values()) | {int(fallback)}
            untested = states - edges.keys()
            if (
                len(untested) != 1
                or states != set(edges) | untested
                or max(states) - min(states) + 1 != len(states)
            ):
                continue
            (start,) = untested
            edges[start] = int(fallback)
            visited: set[int] = set()
            state = start
            while state not in visited:
                visited.add(state)
                state = edges[state]
            if state == start and visited == states:
                yield variable, (min(states), max(states))


_DIR_HEAD = re.compile(rf'^if\s+({_VAR})\s*==\s*(-?\d+)$', re.IGNORECASE)
_DIR_ARM = re.compile(rf'^elif\s+({_VAR})\s*==\s*(-?\d+)$', re.IGNORECASE)
_DIR_GUARD = re.compile(rf'^if\s+{_VAR}\s*(?:>=|<=|>|<|==|!=)\s*-?\d+(?:\.\d+)?$', re.IGNORECASE)
_DIR_ASSIGN = re.compile(rf'^({_VAR})\s*=\s*(-?\d+)$', re.IGNORECASE)


def _directional_cycles(body: str):
    """Detect bidirectional wrap cycles whose branches nest direction guards.

    EFMI skill-wheel outfit cyclers write their state machine as::

        if $x == 0
        if $dir >= 0
        $x = 1
        else
        $x = 4
        endif
        elif $x == 1
        ...
        else
        $x = 0
        endif

    Every ``if/elif`` arm body is a ``if $dir >= 0 / $x = forward / else /
    $x = backward / endif`` nest (left/right mouse buttons walk the cycle in
    opposite directions), which the flat ``_explicit_cycles`` template cannot
    match.  The chain is accepted when the forward edges form a single closed
    loop covering every tested state exactly once and the states are contiguous.
    """
    lines = [line for line in body.split(chr(10)) if line]
    idx = 0
    while idx < len(lines):
        head = _DIR_HEAD.fullmatch(lines[idx])
        if not head:
            idx += 1
            continue
        variable = head.group(1)
        var_cf = variable.casefold()
        pos = idx
        forward: dict[int, int] = {}
        backward: dict[int, int] = {}
        direction_var = None
        valid = True
        saw_else = False
        while pos < len(lines):
            if pos == idx:
                arm = head
            else:
                arm = _DIR_ARM.fullmatch(lines[pos])
                if arm and arm.group(1).casefold() != var_cf:
                    valid = False
                    break
            if lines[pos].casefold() == 'else':
                saw_else = True
                # flat reset arm: `else` `$x = R` `endif`
                if (
                    pos + 2 < len(lines)
                    and _DIR_ASSIGN.fullmatch(lines[pos + 1])
                    and _DIR_ASSIGN.fullmatch(lines[pos + 1]).group(1).casefold() == var_cf
                    and lines[pos + 2].casefold() == 'endif'
                ):
                    pos += 3
                    break
                valid = False
                break
            if not arm:
                valid = False
                break
            tested = int(arm.group(2))
            if tested in forward:
                valid = False
                break
            # arm body must be exactly the 5-line direction nest
            if pos + 5 >= len(lines) + 1 and pos + 5 > len(lines):
                valid = False
                break
            if pos + 5 > len(lines) - 0 and pos + 5 >= len(lines):
                # not enough lines for guard/x=f/else/x=b/endif
                valid = False
                break
            guard = lines[pos + 1] if pos + 1 < len(lines) else ''
            if not _DIR_GUARD.fullmatch(guard):
                valid = False
                break
            guard_var = guard.split()[1].casefold()
            if direction_var is None:
                direction_var = guard_var
            elif direction_var != guard_var:
                valid = False
                break
            f_assign = _DIR_ASSIGN.fullmatch(lines[pos + 2]) if pos + 2 < len(lines) else None
            mid = lines[pos + 3].casefold() if pos + 3 < len(lines) else ''
            b_assign = _DIR_ASSIGN.fullmatch(lines[pos + 4]) if pos + 4 < len(lines) else None
            close = lines[pos + 5].casefold() if pos + 5 < len(lines) else ''
            if (
                not f_assign
                or f_assign.group(1).casefold() != var_cf
                or mid != 'else'
                or not b_assign
                or b_assign.group(1).casefold() != var_cf
                or close != 'endif'
            ):
                valid = False
                break
            forward[tested] = int(f_assign.group(2))
            backward[tested] = int(b_assign.group(2))
            pos += 6
        if not valid or not saw_else or len(forward) < 2:
            idx += 1
            continue
        states = set(forward)
        # forward edges must form one closed loop over exactly the tested states
        if set(forward.values()) != states:
            idx += 1
            continue
        start = next(iter(states))
        visited: set[int] = set()
        state = start
        while state not in visited:
            visited.add(state)
            state = forward.get(state, -1)
            if state not in states and state != start:
                break
        if state != start or visited != states:
            idx += 1
            continue
        lo, hi = min(states), max(states)
        if hi - lo + 1 != len(states):
            idx += 1
            continue
        yield variable, (lo, hi)
        idx = max(pos, idx + 1)


def _coupled_pair_cycles(body: str):
    """Detect coupled multi-variable toggles like ``CommandListToggleOuterPair``.

    Matches::

        if $a == 0 || $b == 0
            $a = 1
            $b = 1
        else
            $a = 0
            $b = 0
        endif
    """
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    idx = 0
    while idx < len(lines):
        line = lines[idx]
        if not line.lower().startswith('if '):
            idx += 1
            continue
        cond = line[3:].strip()
        or_atoms = [
            re.fullmatch(rf'\(?\s*({_VAR})\s*==\s*(-?\d+)\s*\)?', part.strip())
            for part in cond.split('||')
        ]
        if len(or_atoms) < 2 or not all(or_atoms):
            idx += 1
            continue
        cond_vars = [m.group(1) for m in or_atoms if m is not None]
        cond_vals = {int(m.group(2)) for m in or_atoms if m is not None}
        if len(cond_vals) != 1:
            idx += 1
            continue
        val_a = next(iter(cond_vals))
        pos = idx + 1
        then_writes: dict[str, int] = {}
        while pos < len(lines) and lines[pos].casefold() != 'else':
            wm = re.fullmatch(rf'({_VAR})\s*=\s*(-?\d+)', lines[pos])
            if not wm:
                then_writes = {}
                break
            then_writes[wm.group(1)] = int(wm.group(2))
            pos += 1
        if not then_writes or pos >= len(lines) or lines[pos].casefold() != 'else':
            idx += 1
            continue
        pos += 1
        else_writes: dict[str, int] = {}
        while pos < len(lines) and lines[pos].casefold() != 'endif':
            wm = re.fullmatch(rf'({_VAR})\s*=\s*(-?\d+)', lines[pos])
            if not wm:
                else_writes = {}
                break
            else_writes[wm.group(1)] = int(wm.group(2))
            pos += 1
        if (
            not else_writes
            or pos >= len(lines)
            or lines[pos].casefold() != 'endif'
        ):
            idx += 1
            continue
        then_set = set(then_writes.values())
        else_set = set(else_writes.values())
        if (
            len(then_set) == 1
            and len(else_set) == 1
            and {v.casefold() for v in then_writes}
            == {v.casefold() for v in else_writes}
            == {v.casefold() for v in cond_vars}
        ):
            val_b = next(iter(then_set))
            val_else = next(iter(else_set))
            if val_else == val_a and abs(val_b - val_a) == 1:
                lo, hi = min(val_a, val_b), max(val_a, val_b)
                yield tuple(then_writes.keys()), (lo, hi)
        idx = pos + 1


def _commands(section: IniSection) -> list[str]:
    return [
        line
        for raw in section.lines
        if (line := raw.partition(';')[0].strip().casefold())
    ]


def _grid_button(lines: list[str], choice: str):
    for line in lines:
        match = re.fullmatch(
            rf'local\s+({_VAR})\s*=\s*({_VAR})\s*\*\s*({_VAR})\s*\+\s*({_VAR})',
            line,
        )
        if not match:
            continue
        index, row, width, column = map(re.escape, match.groups())
        if not any(
            re.fullmatch(rf'{re.escape(choice)}\s*=\s*{index}', item)
            for item in lines
        ):
            continue
        rollover = (
            rf'^{column}\s*=\s*{column}\s*\+\s*1\nif\s+{column}\s*==\s*{width}\n'
            rf'{column}\s*=\s*0\n{row}\s*=\s*{row}\s*\+\s*1\nendif$'
        )
        if re.search(rollover, '\n'.join(lines), re.MULTILINE):
            return match[2], match[4]
    return None


def _grid_domains(sections: list[IniSection]):
    index = build_section_map(sections)
    lookup = {key.casefold(): value for key, value in index.items()}
    move = re.compile(rf'({_VAR})\s*=\s*({_VAR})')
    for section in sections:
        if not section.name.casefold().startswith('commandlist'):
            continue
        lines = _commands(section)
        for start, line in enumerate(lines):
            assignment = move.fullmatch(line)
            if not assignment:
                continue
            choice, variable = assignment.groups()
            restore = re.compile(
                rf'{re.escape(variable)}\s*=\s*{re.escape(choice)}'
            )
            stop = next(
                (
                    i
                    for i in range(start + 1, len(lines))
                    if restore.fullmatch(lines[i])
                ),
                None,
            )
            if stop is None:
                continue
            calls = []
            for item in lines[start + 1 : stop]:
                call = re.fullmatch(r'run\s*=\s*(\S+)', item)
                if call:
                    calls.append(call[1])
                elif not re.fullmatch(r'ps-t\d+\s*=\s*resource[\\\w]+', item):
                    break
            else:
                if len(calls) < 2 or len(set(calls)) != 1:
                    continue

                def local_target(name: str, owner: IniSection = section):
                    if (
                        owner.namespace
                        and '\\' not in name
                        and name.startswith('commandlist')
                    ):
                        scoped = '\\'.join((
                            'commandlist',
                            owner.namespace.casefold(),
                            name[11:],
                        ))
                        if scoped in lookup:
                            return lookup[scoped]
                    return lookup.get(name) or resolve_section_name(index, name)

                button = local_target(calls[0])
                counters = (
                    _grid_button(_commands(button), choice) if button else None
                )
                if not counters:
                    continue
                for item in lines[:start]:
                    init = re.fullmatch(r'run\s*=\s*(\S+)', item)
                    helper = local_target(init[1]) if init else None
                    if helper and all(
                        any(
                            re.fullmatch(rf'{re.escape(c)}\s*=\s*0', cmd)
                            for cmd in _commands(helper)
                        )
                        for c in counters
                    ):
                        yield variable, (0, len(calls) - 1)
                        break


def _propagate_namespace_aliases(
    sections: list[IniSection], bounds: dict[str, set[tuple[int, int]]]
) -> None:
    """Propagate domains between ``$var`` and ``$\\Ns\\var`` for unique owners."""
    owners: dict[str, set[str]] = {}
    declared_ns_spelling: dict[str, str] = {}
    for section in sections:
        if section.namespace:
            declared_ns_spelling.setdefault(
                section.namespace.casefold(), section.namespace
            )
        if section.name.casefold() != 'constants':
            continue
        for raw in section.lines:
            decl = re.match(
                r'\s*global\s+(?:(?:persist|locked)\s+)*\$(\w+)\b',
                raw.partition(';')[0],
                re.IGNORECASE,
            )
            if decl:
                owners.setdefault(decl[1].casefold(), set()).add(
                    section.namespace.casefold()
                )
    for name, domains in list(bounds.items()):
        parts = name.split('\\')
        if len(parts) >= 3 and parts[0] == '$':
            ns_cf = '\\'.join(parts[1:-1]).casefold()
            leaf = parts[-1]
            leaf_cf = leaf.casefold()
            if owners.get(leaf_cf) == {ns_cf}:
                bounds.setdefault('$' + leaf, set()).update(domains)
        elif '\\' not in name and name.startswith('$'):
            leaf = name[1:]
            leaf_owners = owners.get(leaf.casefold(), set())
            if len(leaf_owners) == 1:
                ns_cf = next(iter(leaf_owners))
                if ns_cf:
                    ns_orig = declared_ns_spelling.get(ns_cf, ns_cf)
                    bounds.setdefault(f'$\\{ns_orig}\\{leaf}', set()).update(
                        domains
                    )


def panel_cycle_domains(
    sections: Iterable[IniSection],
) -> dict[str, tuple[int, int]]:
    """Return consistent wrap/increment domains observed in executable INI lines."""
    section_list = list(sections)
    bounds: dict[str, set[tuple[int, int]]] = {}
    for variable, domain in _grid_domains(section_list):
        bounds.setdefault(variable, set()).add(domain)
    for section in section_list:
        if not section.name.casefold().startswith(('commandlist', 'present')):
            continue
        lines = (line.partition(';')[0].strip() for line in section.lines)
        body = '\n'.join(line for line in lines if line)
        for match in re.finditer(
            r'^(\$[\\\w]+)\s*=\s*1\s*-\s*\1$',
            body,
            re.MULTILINE | re.IGNORECASE,
        ):
            bounds.setdefault(match[1], set()).add((0, 1))
        for variable, domain in _explicit_cycles(body):
            bounds.setdefault(variable, set()).add(domain)
        for variable, domain in _directional_cycles(body):
            bounds.setdefault(variable, set()).add(domain)
        for group_vars, domain in _coupled_pair_cycles(body):
            for variable in group_vars:
                bounds.setdefault(variable, set()).add(domain)
        for match in re.finditer(
            r'^(\$[\\\w]+)\s*=\s*(?:\1\s*\+\s*1|1\s*\+\s*\1)\s*\n'
            r'\1\s*=\s*\1\s*%\s*(\d+)$',
            body,
            re.MULTILINE | re.IGNORECASE,
        ):
            if int(match[2]) > 1:
                bounds.setdefault(match[1], set()).add((0, int(match[2]) - 1))
        for match in re.finditer(
            r'^(\$[\\\w]+)\s*=\s*\(\s*(?:\1\s*\+\s*1|1\s*\+\s*\1)\s*\)\s*%\s*(\d+)$',
            body,
            re.MULTILINE | re.IGNORECASE,
        ):
            if int(match[2]) > 1:
                bounds.setdefault(match[1], set()).add((0, int(match[2]) - 1))
        for match in _WRAP.finditer(body):
            first, last = int(match['first']), int(match['last'])
            if first < last:
                bounds.setdefault(match['var'], set()).add((first, last))
        for match in _LT_WRAP.finditer(body):
            first = int(match['first'])
            bound = int(match['bound'])
            last = bound if match['op'] == '<' else bound + 1
            if first < last:
                bounds.setdefault(match['var'], set()).add((first, last))
        for match in _POST_INCREMENT.finditer(body):
            first = int(match['first'])
            bound = int(match['bound'])
            last = bound if match['op'] == '>' else bound - 1
            if first < last:
                bounds.setdefault(match['var'], set()).add((first, last))
        for match in _SIGNED_STEP_WRAP.finditer(body):
            first, last = int(match['first']), int(match['last'])
            if first < last and match['var'].casefold() != match['step'].casefold():
                bounds.setdefault(match['var'], set()).add((first, last))
    _propagate_namespace_aliases(section_list, bounds)
    return {
        var: next(iter(options))
        for var, options in sorted(bounds.items())
        if len(options) == 1
    }


def panel_float_domains(
    sections: Iterable[IniSection],
) -> dict[str, tuple[float, ...]]:
    """Recover stepped float domains from GUI slider ``if/elif/else`` chains."""
    number_re = r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)'
    assign_re = re.compile(rf'^({_VAR})\s*=\s*({number_re})$')
    results: dict[str, tuple[float, ...]] = {}
    for section in sections:
        if not section.name.casefold().startswith(('commandlist', 'present')):
            continue
        lines = [
            s
            for raw in section.lines
            if (s := raw.partition(';')[0].strip())
        ]
        idx = 0
        while idx < len(lines):
            if not lines[idx].lower().startswith('if '):
                idx += 1
                continue
            pos = idx
            var_name = ''
            arm_vals: list[float] = []
            valid = True
            saw_else = False
            while pos < len(lines):
                header = lines[pos]
                low = header.lower()
                if pos == idx:
                    if not low.startswith('if '):
                        valid = False
                        break
                elif low.startswith(('elif ', 'else if ')):
                    if saw_else:
                        valid = False
                        break
                elif low == 'else':
                    if saw_else:
                        valid = False
                        break
                    saw_else = True
                elif low == 'endif':
                    break
                else:
                    valid = False
                    break
                if pos + 1 >= len(lines):
                    valid = False
                    break
                am = assign_re.fullmatch(lines[pos + 1])
                if not am:
                    valid = False
                    break
                lhs, rhs = am.group(1), float(am.group(2))
                if not var_name:
                    var_name = lhs
                elif lhs.casefold() != var_name.casefold():
                    valid = False
                    break
                arm_vals.append(rhs)
                pos += 2
            if (
                valid
                and pos < len(lines)
                and lines[pos].lower() == 'endif'
                and saw_else
                and len(arm_vals) >= 3
                and any(not v.is_integer() for v in arm_vals)
            ):
                deduped = tuple(dict.fromkeys(arm_vals))
                if len(deduped) >= 3:
                    results.setdefault(var_name, deduped)
                    if '\\' in var_name:
                        results.setdefault(
                            '$' + var_name.rsplit('\\', 1)[-1], deduped
                        )
                idx = pos + 1
            else:
                idx += 1
    return results


def panel_row_labels_and_couplings(
    sections: Iterable[IniSection],
) -> tuple[dict[str, str], list[tuple[str, ...]]]:
    """Extract row comment labels and coupled multi-variable toggle groups."""
    labels: dict[str, str] = {}
    couplings: list[tuple[str, ...]] = []
    section_list = list(sections)
    for section in section_list:
        if not section.name.casefold().startswith(('commandlist', 'present')):
            continue
        body = '\n'.join(
            s
            for raw in section.lines
            if (s := raw.partition(';')[0].strip())
        )
        for group_vars, _ in _coupled_pair_cycles(body):
            norm = tuple(
                '$' + v.rsplit('\\', 1)[-1] if '\\' in v else v
                for v in group_vars
            )
            if len(norm) >= 2 and norm not in couplings:
                couplings.append(norm)

        pending_label = ''
        row_depth = 0
        row_vars: list[str] = []
        for raw in section.lines:
            stripped = raw.strip()
            if not stripped:
                continue
            cm = _ROW_COMMENT_RE.match(stripped)
            if cm:
                if pending_label and row_vars:
                    dedup = tuple(dict.fromkeys(row_vars))
                    for rv in dedup:
                        labels.setdefault(rv, pending_label)
                    if len(dedup) >= 2 and dedup not in couplings:
                        couplings.append(dedup)
                pending_label = cm.group(1).strip()
                row_depth = 0
                row_vars = []
                continue
            if not pending_label or stripped.startswith(';'):
                continue
            code = stripped.partition(';')[0].strip()
            low = code.lower()
            if low.startswith('if '):
                row_depth += 1
            elif low == 'endif':
                row_depth = max(0, row_depth - 1)
                if row_depth == 0 and row_vars:
                    dedup = tuple(dict.fromkeys(row_vars))
                    for rv in dedup:
                        labels.setdefault(rv, pending_label)
                    if len(dedup) >= 2 and dedup not in couplings:
                        couplings.append(dedup)
                    pending_label = ''
                    row_vars = []
                continue
            wm = re.match(rf'^({_VAR})\s*=(?!=)', code)
            if wm:
                var = wm.group(1)
                short = '$' + var.rsplit('\\', 1)[-1] if '\\' in var else var
                row_vars.append(short)
    return labels, couplings
