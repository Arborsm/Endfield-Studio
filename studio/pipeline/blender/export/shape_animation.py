"""Sample EFMI elapsed-time command blocks into native EFF scalar timelines.

Only a self-contained, repeatable active branch is a loop. The source toggle
selects autoplay; the native timeline owns play/stop and manual slider takeover.
We do not simulate input, Present scheduling, or enable/disable transitions.
"""
from __future__ import annotations

from collections import Counter
import math
from pathlib import Path
import re

from studio.core.effanim import encode_animation_samples_v1
from studio.pipeline.blender.export.conditions import (
    _RUNTIME_SCALAR, _compare_scalars, _eval_arith, _parse_boolean_ast,
)
from studio.pipeline.efmi.command_parser import BranchTracker
from studio.pipeline.efmi.ini_parser import parse_ini
from studio.pipeline.efmi.model import ParsedMod
from studio.pipeline.efmi.visibility import is_runtime_scope_variable

_RATE = 60
_DT = re.compile(r'(?:local\s+)?(\$\w+)\s*=\s*time\s*-\s*(\$\w+)')
_GATE = re.compile(r'if\s+(\$[a-z_]\w*)\s*==\s*1(?:\.0+)?', re.ASCII)
_ASSIGN = re.compile(r'(local\s+)?(\$\w+)\s*=\s*(.+)')


def _active_branch(lines: list[str], start: int) -> list[str]:
    depth = 0
    for i in range(start, len(lines)):
        line = lines[i]
        if not depth and (line in ('else', 'endif') or line.startswith('elif ')):
            return lines[start:i]
        if line.startswith('if '):
            depth += 1
        elif line == 'endif':
            depth -= 1
    return []


def _steady_branch(lines: list[str], delta: str) -> list[str]:
    # A monotonically increasing age used only to select a one-shot intro
    # never recurs. Extract its independent, indefinitely repeated else leg.
    if len(lines) >= 5 and lines[-1] == 'endif':
        inc = re.fullmatch(rf'(\$\w+)\s*=\s*\1\s*\+\s*{re.escape(delta)}', lines[0])
        if inc and re.fullmatch(rf'if\s+{re.escape(inc[1])}\s*<\s*\d+(?:\.\d+)?', lines[1]):
            split = 2 + len(_active_branch(lines, 2))
            if split < len(lines) and lines[split] == 'else':
                loop = lines[split + 1:-1]
                if all(inc[1] not in line for line in loop):
                    return loop
    return lines


def _compile(lines: list[str]):
    """Lower straight-line arithmetic and structured branches to forward jumps."""
    code = []
    branches = []
    persistent = set()
    for line in lines:
        if line.startswith(('if ', 'elif ')) or line == 'else':
            if line.startswith('if '):
                branches.append([])
            else:
                if not branches or not branches[-1] or code[branches[-1][-1]][1] is None:
                    return None
                code[branches[-1].pop()][2] = len(code) + 1
                branches[-1].append(len(code))
                code.append([None, None, None])
                if line == 'else':
                    continue
            condition = _parse_boolean_ast(line.split(None, 1)[1])
            if not condition or condition[0] != 'cmp':
                return None
            branches[-1].append(len(code))
            code.append([None, condition, None])
        elif line == 'endif' and branches:
            for jump in branches.pop():
                code[jump][2] = len(code)
        elif match := _ASSIGN.fullmatch(line):
            expr = _parse_boolean_ast(match[3])
            if not expr or expr[0] != 'truthy':
                return None
            if not match[1]:
                persistent.add(match[2])
            code.append([match[2], expr[1], None])
        else:
            return None
    if not branches:
        return code, sorted(persistent)
    return None


def _step(code, env) -> bool:
    pc = 0
    while pc < len(code):
        target, expr, jump = code[pc]
        if expr is None:
            pc = jump
            continue
        if target is None:
            _, op, left, right = expr
            lhs, rhs = _eval_arith(left, env), _eval_arith(right, env)
            if lhs is _RUNTIME_SCALAR or rhs is _RUNTIME_SCALAR:
                return False
            if not _compare_scalars(op, lhs, rhs):
                pc = jump
                continue
        else:
            value = _eval_arith(expr, env)
            if value is _RUNTIME_SCALAR or not math.isfinite(value):
                return False
            env[target] = value
        pc += 1
    return True


def _cycle(lines, delta, defaults, outputs):
    """Require recurrence of the entire persistent state, not just output extrema."""
    lines = _steady_branch(lines, delta)
    if not any(re.search(rf'{re.escape(delta)}\b', line) for line in lines):
        return {}
    compiled = _compile(lines)
    if not compiled:
        return {}
    code, state = compiled
    if not state or not set(state) <= defaults.keys():
        return {}
    env = {k: defaults[k] for k in set(re.findall(r'\$\w+', ' '.join(lines))) if k in defaults}
    local_keys = {match[2] for line in lines if (match := _ASSIGN.fullmatch(line)) and match[1]}
    tracks = {k: [] for k in state if k in outputs}
    if not tracks:
        return {}
    seen = {}
    for frame in range(30 * _RATE + 1):
        for key in local_keys:
            env.pop(key, None)
        env[delta] = 1 / _RATE if frame else 0.0
        if not _step(code, env):
            return {}
        for key, samples in tracks.items():
            samples.append(env[key])
        # Arithmetic noise on a wrap such as phase -= 2 must not hide a cycle.
        snapshot = tuple(round(env[key], 8) for key in state)
        if snapshot in seen:
            start = seen[snapshot]
            return {key: values[start:] for key, values in tracks.items()
                    if max(values[start:]) - min(values[start:]) > 1e-7}
        seen[snapshot] = frame
    return {}


def _command_blocks(parsed, variables):
    """Find update command lists that Present actually calls, not dormant scripts."""
    sections = parsed.all_sections or parsed.sections
    called = set()
    for section in sections:
        if section.name.casefold() != 'present':
            continue
        gates = []
        for raw in section.lines:
            line = raw.partition(';')[0].strip().casefold()
            if line.startswith('if '):
                condition = _GATE.fullmatch(line)
                gates.append(bool(condition and (is_runtime_scope_variable(condition[1])
                                                 or re.fullmatch(r'\$active\d+', condition[1]))))
            elif gates and line.startswith(('else', 'elif ')):
                gates[-1] = False
            elif gates and line == 'endif':
                gates.pop()
            elif all(gates) and (run := re.fullmatch(r'run\s*=\s*(commandlist\w+)', line)):
                called.add(run[1])
    for section in sections:
        if section.name.casefold() not in called and section.name.casefold() != 'present':
            continue
        lines = [line.casefold() for raw in section.lines if (line := raw.partition(';')[0].strip())]
        depth = 0
        for i, line in enumerate(lines):
            if line.startswith('if '):
                depth += 1
            elif line == 'endif':
                depth -= 1
            if depth:
                continue
            dt = _DT.fullmatch(line)
            if not dt or i + 2 >= len(lines) or not re.fullmatch(
                    rf'{re.escape(dt[2])}\s*=\s*time', lines[i + 1]):
                continue
            gate = _GATE.fullmatch(lines[i + 2])
            if not gate:
                continue
            body = _active_branch(lines, i + 3)
            outputs = {assignment[2] for raw in body if (assignment := _ASSIGN.fullmatch(raw))
                       and assignment[2] in variables}
            if outputs:
                yield gate[1], dt[1], body, outputs


def _control_writes(parsed, variables, parameters):
    """Follow timing through scalar aliases and branch guards, even if no clip can be baked."""
    dependencies: dict[str, set[str]] = {}
    timed = {name.casefold() for name in parsed.time_variables}
    stateful = set()
    for section in parsed.all_sections or parsed.sections:
        if not section.name.casefold().startswith(('commandlist', 'present')):
            continue
        guards = BranchTracker()
        for raw in section.lines:
            line = raw.partition(';')[0].strip().casefold()
            if line.startswith('if '):
                guards.push_if(line[3:])
            elif line.startswith('elif '):
                guards.next_elif(line[5:])
            elif line == 'else':
                guards.next_else()
            elif line == 'endif':
                guards.pop_endif()
            elif assign := _ASSIGN.fullmatch(line.removeprefix('post ')):
                var, value = assign[2], assign[3]
                conditions = guards.conditions
                source = ' '.join([value, *conditions])
                if re.search(r'(?<!\$)\btime\b', source):
                    timed.add(var)
                dependencies.setdefault(var, set()).update(re.findall(r'\$\w+', source))
                if (conditions and var in variables and '$efmi_shape_' + var[1:] in parameters
                        and set(re.findall(r'\$\w+', conditions[-1])) - {var}
                        and re.fullmatch(r'-?\d+(?:\.\d+)?', value)):
                    stateful.add(variables[var])
    changed = True
    while changed:
        before = len(timed)
        timed.update(key for key, refs in dependencies.items() if not refs.isdisjoint(timed))
        changed = len(timed) != before
    return {variables[key] for key in variables.keys() & timed}, stateful


def export_shape_cycles(parsed: ParsedMod, package: Path, channels: set[str]):
    """Write only tracks on verified, writable, in-range native shape parameters."""
    if not channels:
        return set(), set(), set()
    ini = package / 'mod.ini'
    _, sections = parse_ini(ini)
    parameters = {s.kv['variable']: s.kv for s in sections
                  if s.name.startswith('Parameter') and 'variable' in s.kv}
    taken = {v for sec in sections if sec.name.startswith('Animation')
             for key, v in sec.kv.items() if key.startswith('track.')}
    names = {s.name.casefold() for s in sections}
    occupied = {key.removeprefix('persist ').casefold() for s in sections if s.name == 'Constants'
                for key in s.kv}
    occupied.update(s.kv['variable'].casefold() for s in sections
                    if s.name.startswith(('Parameter', 'Spring')) and 'variable' in s.kv)
    variables = {'$' + name.casefold(): name for name in channels}
    defaults = {key.casefold(): float(value) for key, value in parsed.defaults.items()
                if isinstance(value, (int, float)) and math.isfinite(value)}
    animated, stateful = _control_writes(parsed, variables, parameters)
    sampled = set()
    blocks = []
    programs = list(_command_blocks(parsed, variables))
    writers = Counter(key for *_, outputs in programs for key in outputs)
    for gate, delta, body, outputs in programs:
        animated.update(variables[k] for k in outputs)
        if gate not in defaults or any(writers[key] != 1 for key in outputs):
            continue
        tracks = _cycle(body, delta, defaults, outputs)
        if not tracks:
            continue
        targets = ['$efmi_shape_' + key[1:] for key in tracks]
        if any(var not in parameters or var in taken for var in targets):
            continue
        valid = True
        for target, samples in zip(targets, tracks.values()):
            spec = parameters[target]
            if ('value' in spec or spec.get('type', 'float') != 'float' or 'min' not in spec or 'max' not in spec
                    or min(samples) < float(spec['min']) - 1e-6 or max(samples) > float(spec['max']) + 1e-6):
                valid = False
                break
        if not valid:
            continue
        token = 'EfmiShape_' + gate[1:]
        speed = '$efmi_speed_' + gate[1:]
        resource = 'ResourceSamples' + token
        animation = 'Animation' + token
        parameter = 'ParameterSpeed' + token
        if speed in occupied or any(name.casefold() in names for name in (resource, animation, parameter)):
            continue
        path = Path('animations') / (token + '.effanim')
        (package / path).parent.mkdir(exist_ok=True)
        (package / path).write_bytes(encode_animation_samples_v1(list(tracks.values())))
        # EFF interpolates over sample_count - 1 intervals. Include the seam.
        duration = (len(next(iter(tracks.values()))) - 1) / _RATE
        blocks.append(
            f'\n[{parameter}]\nvariable={speed}\ntype=float\ndefault=1\nmin=0.1\nmax=4\n'
            f'persist=true\npublic=true\nlabel={gate[1:]} speed\n'
            f'\n[{resource}]\ntype=animation-samples\npath={path.as_posix()}\n'
            f'\n[{animation}]\nlabel={gate[1:]}\nduration={duration:.12g}\nspeed=1\n'
            f'speed_variable={speed}\nloop=1\nautoplay={int(defaults[gate] == 1)}\nsamples={resource}\n'
            + ''.join(f'track.{i}={target}\n' for i, target in enumerate(targets))
        )
        names.update(s.casefold() for s in (resource, animation, parameter))
        taken.update(targets)
        sampled.update(variables[key] for key in tracks)
    if blocks:
        with ini.open('a', encoding='utf-8', newline='\n') as stream:
            stream.write('\n' + ''.join(blocks))
    return animated, sampled, stateful - animated
