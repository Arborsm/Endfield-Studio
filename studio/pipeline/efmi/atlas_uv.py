"""Recognize a split-atlas compute pass whose UV0 change can be baked offline."""
from __future__ import annotations

import math
import re
from pathlib import Path

from studio.pipeline.efmi.model import ParsedMod

_RUN = re.compile(r'^run\s*=\s*(\w+)$', re.M)
_MODE = re.compile(r'^(?:if|elif)\s+(\$\w+)\s*==\s*(\d+)$', re.M)
_ATLAS_TRIPLE = re.compile(
    r'^ps-t17\s*=\s*(resource\w+)\n'
    r'^ps-t18\s*=\s*(resource\w+)\n'
    r'^ps-t19\s*=\s*(resource\w+)$',
    re.M,
)
_COPY_TO_VERTEX = re.compile(
    r'^cs-u3\s*=\s*reference\s+(resource\w+)\n(.*?)'
    r'^(resource\w+)\s*=\s*copy\s+\1\n'
    r'^vs-cb3\s*=\s*reference\s+\3\n'
    r'^run\s*=\s*(commandlist\w+)$',
    re.M | re.S,
)


def _commands(lines: list[str]) -> str:
    return '\n'.join(
        line.strip().casefold() for raw in lines if (line := raw.split(';', 1)[0]).strip()
    )


def _is_inverse_atlas_shader(path: Path) -> bool:
    try:
        source = path.read_text(encoding='utf-8-sig')
    except (OSError, UnicodeError):
        return False
    code = re.sub(r'//[^\n]*|/\*.*?\*/', '', source, flags=re.S)
    code = re.sub(r'\s+', '', code)
    return all(token in code for token in (
        'register(b12){float4InverseUV;};',
        'RWStructuredBuffer<uint4>',
        'register(u3);',
        'if(id.x==10)',
        'asuint(float4(old.xy*InverseUV.xy,old.zw*InverseUV.xy+InverseUV.zw))',
    ))


def _selector(body: str, slot: str) -> dict[tuple[str, int], set[str]]:
    """Read mode-to-resource bindings for one slot, including nested variants."""
    parts = _MODE.split(body)
    matches: dict[tuple[str, int], set[str]] = {}
    for index in range(1, len(parts), 3):
        var, mode, branch = parts[index:index + 3]
        bindings = re.findall(
            rf'^{re.escape(slot)}\s*=\s*(?:reference\s+)?(resource\w+)$', branch, re.M,
        )
        matches.setdefault((var, int(mode)), set()).update(bindings)
    return {key: options for key, options in matches.items() if options}


def assign_inverse_atlas_uv(parsed: ParsedMod) -> None:
    """Mark draws that use a split texture and run the associated UV pass.

    Leave other compute shaders and draws without a provable binding unchanged.
    """
    # Scope this recognizer to unqualified commands within the primary INI.
    sections = {s.name.casefold(): s for s in parsed.sections}
    commands = {
        name: _commands(s.lines)
        for name, s in sections.items()
        if name.startswith('commandlist')
    }
    recognized = set()
    for name, section in sections.items():
        cs = section.kv.get('cs')
        if not name.startswith('customshader') or not cs or not section.source_ini:
            continue
        path = (section.source_ini.parent / cs.replace('\\', '/')).resolve()
        if path.is_relative_to(parsed.root.resolve()) and _is_inverse_atlas_shader(path):
            recognized.add(name)
    if not recognized:
        return

    candidates = {}
    success_guards = {}
    for producer, body in commands.items():
        route = _COPY_TO_VERTEX.search(body)
        if not route or len(recognized.intersection(_RUN.findall(route[2]))) != 1:
            continue
        success = re.search(r'^if\s+(\$\w+)\n\Z', route[2], re.M)
        if success:
            success_guards[producer] = success[1]
        texture_commands = commands.get(route[4], '')
        ordered_triples = _ATLAS_TRIPLE.findall(texture_commands)
        diffuse = _selector(texture_commands, 'ps-t17')
        lights = _selector(texture_commands, 'ps-t18')
        normals = _selector(texture_commands, 'ps-t19')
        constants = {}
        for setup in _RUN.findall(body[:route.start()]):
            constants.update(_selector(commands.get(setup, ''), 'cs-cb12'))
        modes = (diffuse.keys() | normals.keys()) & constants.keys()
        for key in modes:
            if len(constants[key]) != 1:
                continue
            section = sections.get(next(iter(constants[key])))
            try:
                coeff = (
                    tuple(float(value) for value in section.kv['data'].split())
                    if section
                    else ()
                )
            except (KeyError, ValueError):
                continue
            if (
                len(coeff) == 4
                and all(math.isfinite(value) for value in coeff)
                and min(coeff[:2]) > 0
            ):
                textures = {('Diffuse', item) for item in diffuse.get(key, ())}
                textures.update(('NormalMap', item) for item in normals.get(key, ()))
                triples = [
                    (d, light, n)
                    for d, light, n in ordered_triples
                    if d in diffuse.get(key, ())
                    and light in lights.get(key, ())
                    and n in normals.get(key, ())
                ]
                if len(lights.get(key, ())) == len(normals.get(key, ())) == 1:
                    light, = lights[key]
                    normal, = normals[key]
                    triples = [(d, light, normal) for d in diffuse.get(key, ())]
                candidates[producer, key[0], key[1]] = (textures, coeff, triples)

    transforms: dict[tuple[str, str, str], set] = {}
    companions: dict[tuple[str, str], set[tuple[str, str]]] = {}
    diffuse_overrides: dict[tuple[str, str], set[str]] = {}
    for body in commands.values():
        parts = re.split(r'^if\s+(\$\w+)$', body, flags=re.M)
        for index in range(1, len(parts), 2):
            guard, branch = parts[index:index + 2]
            for mode in re.finditer(r'^(\$\w+)\s*=\s*(\d+)$', branch, re.M):
                rest = branch[mode.end():]
                # Choose only the next command, before the mode can change.
                variable = re.escape(mode[1])
                run = re.match(
                    rf'\s*(?:(?!{variable}\s*=)\$\w+\s*=\s*-?\d+\s+)*run\s*=\s*(\w+)',
                    rest,
                )
                recipe = candidates.get((run[1], mode[1], int(mode[2]))) if run else None
                if recipe:
                    textures, coeff, triples = recipe
                    for kind, resource in textures:
                        transforms.setdefault((guard, kind, resource), set()).add(coeff)
                    success = success_guards.get(run[1])
                    override = None
                    if (
                        success
                        and not rest[run.end():].strip()
                        and parts[index + 2:index + 3] == [success]
                    ):
                        override = re.match(
                            r'\nps-t17\s*=\s*(resource\w+)\n'
                            r'ps-t\d+\s*=\s*reference\s+ps-t17\nendif\b',
                            parts[index + 3],
                        )
                    for diffuse, light, normal in triples:
                        companions.setdefault((guard, diffuse), set()).add((light, normal))
                        if override:
                            diffuse_overrides.setdefault((guard, diffuse), set()).add(override[1])
                            transforms.setdefault((guard, 'Diffuse', override[1]), set()).add(coeff)
                            companions.setdefault((guard, override[1]), set()).add((light, normal))

    resource_names = {name.casefold(): name for name in parsed.resources}
    for component in parsed.components.values():
        for draw in component.draws:
            possibilities = {
                affine
                for cond in draw.conditions
                for kind, resource in draw.texture_refs.items()
                for affine in transforms.get((cond.casefold(), kind, resource.casefold()), ())
            }
            if len(possibilities) == 1:
                draw.inverse_atlas_uv = possibilities.pop()
                diffuse = draw.texture_refs.get('Diffuse', '').casefold()
                matches = {
                    pair
                    for cond in draw.conditions
                    for pair in companions.get((cond.casefold(), diffuse), ())
                }
                if len(matches) == 1:
                    overrides = {
                        name for cond in draw.conditions
                        for name in diffuse_overrides.get((cond.casefold(), diffuse), ())
                    }
                    if len(overrides) == 1 and (override := overrides.pop()) in resource_names:
                        draw.texture_refs['Diffuse'] = resource_names[override]
                    light, normal = matches.pop()
                    if light in resource_names and normal in resource_names:
                        draw.texture_refs['LightMap'] = resource_names[light]
                        draw.texture_refs['NormalMap'] = resource_names[normal]
