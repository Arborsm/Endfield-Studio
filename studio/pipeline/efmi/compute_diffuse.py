"""Identify panel-selected inputs to an untinted, same-coordinate RGBA layer shader."""
from itertools import product
from pathlib import Path
import re

from studio.pipeline.efmi.component_scan import build_section_map, resolve_section_name
from studio.pipeline.efmi.panel_cycles import panel_cycle_domains
from studio.pipeline.efmi.texture_selectors import compute_bindings_at_run


def _layer_registers(source):
    code = re.sub(r'//[^\n]*|/\*.*?\*/', '', source, flags=re.S)
    code = re.sub(r'\s+', '', code)
    markers = ('floatalphaBlend=saturate(front.a);',
               'float3rgb=lerp(back.rgb,front.rgb,alphaBlend);',
               'floata=saturate(alphaBlend+back.a*(1.0-alphaBlend));',
               'returnfloat4(rgb,a);')
    if ''.join(markers) not in code:
        return None
    match = re.search(r'float4(\w+)=(\w+)\[dtid\.xy\];((?:\1=ProcessLayer\(\1,\w+,\w+,dtid\.xy,\w+\);)+)(\w+)\[dtid\.xy\]=\1;\}$', code)
    if not match:
        return None
    registers = dict(re.findall(r'(?:RW)?Texture2D<float4>(\w+):register\(([tu]\d+)\);', code))
    layers = re.findall(r'ProcessLayer\(\w+,(\w+),\w+,dtid\.xy,\w+\)', match[3])
    names = [match[2], *layers, match[4]]
    if not all(name in registers for name in names):
        return None
    return tuple('cs-' + registers[name] for name in names)


def _uv_overlay_registers(source):
    """Read the final UV layer's bindings from a projection shader."""
    source = re.sub(r'//[^\n]*|/\*.*?\*/', '', source, flags=re.S)
    compact = re.sub(r'\s+', '', source)
    blend = ('floatalphaBlend=saturate(front.a*opacity);'
             'float3rgb=lerp(back.rgb,front.rgb,alphaBlend);returnfloat4(rgb,back.a);')
    if blend not in compact:
        return None
    base = re.search(r'float4(\w+)=(\w+)\[dtid\.xy\];', compact)
    if not base:
        return None
    color = re.escape(base[1])
    final = re.search(rf'{color}=ProcessLayerUV\({color},(\w+),\w+,uv,(\w+),(\w+)\);'
                      rf'(\w+)\[dtid\.xy\]={color};\}}$', compact)
    if not final:
        return None
    registers = dict(re.findall(r'(?:RW)?Texture2D<float4>(\w+):register\(([tu]\d+)\);', compact))
    opacity = re.search(rf'#define\s+{re.escape(final[3])}\s+IniParams\[(\d+)\]\.([xyzw])\b', source)
    tint = re.search(rf'#define\s+{re.escape(final[2])}\s+IniParams\[(\d+)\]', source)
    if not opacity or not tint or not all(k in registers for k in (base[2], final[1], final[4])):
        return None
    return {'base': 'cs-' + registers[base[2]], 'layer': 'cs-' + registers[final[1]],
            'output': 'cs-' + registers[final[4]], 'opacity': opacity[2] + opacity[1],
            'tint': 'w' + tint[1]}


def _drop_inactive_axes(rows):
    """Remove a selector only if all its values give identical recipes at every other state."""
    if not rows:
        return rows
    for axis in tuple(rows[0]['conditions']):
        groups = {}
        for row in rows:
            remaining = tuple((key, value) for key, value in row['conditions'].items() if key != axis)
            payload = {key: value for key, value in row.items() if key != 'conditions'}
            if remaining in groups and groups[remaining] != payload:
                break
            groups[remaining] = payload
        else:
            rows = [dict(conditions=dict(state), **payload) for state, payload in groups.items()]
    return rows


def _copied_output(body, shader_body):
    """Only follow an immediate copy, never across a rebind or another dispatch."""
    copies = []
    dispatch = re.split(r'^dispatch\s*=', shader_body, flags=re.I | re.M)
    if len(dispatch) != 2:
        return None
    for code, marker, cleanup in (
        (body, r'run\s*=\s*CustomShader\S+', dispatch[1]),
        (shader_body, r'dispatch\s*=.*', ''),
    ):
        lines = [line for line in code.splitlines() if line]
        for previous, line in zip(lines, lines[1:]):
            match = re.fullmatch(r'(Resource[\\\w]+)\s*=\s*copy\s+(cs-u\d+)', line, re.I)
            if match and re.fullmatch(marker, previous, re.I):
                slot = match[2].casefold()
                if re.search(rf'^(?:post\s+)?{slot}\s*=', cleanup, re.I | re.M):
                    continue
                copies.append((slot, match[1].casefold()))
    return copies[0] if len(copies) == 1 else None


def panel_diffuse_recipes(parsed):
    """Return output-resource recipes with source file paths and switch conditions."""
    outputs = {value.casefold() for comp in parsed.components.values() for draw in comp.draws
               for value in draw.runtime_texture_slots.values()}
    if not outputs:
        return {}
    sections = parsed.all_sections
    index = build_section_map(sections)
    domains = {key.casefold(): value for key, value in panel_cycle_domains(sections).items()}
    resources = {key.casefold(): value for key, value in parsed.resources.items()}
    defaults = {}
    declared_names = {}
    for section in sections:
        if section.name.casefold() != 'constants':
            continue
        for line in section.lines:
            m = re.fullmatch(r'global\s+(?:persist\s+)?\$(\w+)(?:\s*=\s*(-?\d+))?', line.partition(';')[0].strip(), re.I)
            if m:
                key = ('$\\' + section.namespace + '\\' if section.namespace else '$') + m[1]
                defaults[key.casefold()] = int(m[2] or 0)
                declared_names[key.casefold()] = key
    recipes = {}
    ambiguous = set()
    for section in sections:
        if not section.name.casefold().startswith('commandlist'):
            continue
        body = '\n'.join(line.partition(';')[0].strip() for line in section.lines)
        writes = {m.casefold() for m in re.findall(r'^cs-u\d+\s*=\s*(Resource[\\\w]+)\s*$', body, re.I | re.M)}
        calls = re.findall(r'^run\s*=\s*(CustomShader[\\\w]+)\s*$', body, re.I | re.M)
        if len(calls) != 1:
            continue
        shader = resolve_section_name(index, calls[0])
        if not shader or not shader.source_ini or 'cs' not in shader.kv:
            continue
        shader_body = '\n'.join(line.partition(';')[0].strip() for line in shader.lines)
        shader_writes = re.findall(r'^cs-u\d+\s*=\s*(Resource[\\\w]+)\s*$', shader_body, re.I | re.M)
        copied = _copied_output(body, shader_body)
        if copied and copied[1] in outputs:
            writes.add(copied[1])
        else:
            copied = None
        if not outputs.intersection(writes | {name.casefold() for name in shader_writes}):
            continue
        path = shader.source_ini.parent / shader.kv['cs'].replace('\\', '/')
        if not path.is_file():
            continue
        source = path.read_text(encoding='utf-8-sig', errors='replace')
        registers = _layer_registers(source)
        overlay = None if registers else _uv_overlay_registers(source)
        if overlay:
            registers = overlay['base'], overlay['layer'], overlay['output']
            body += '\n' + shader_body
            # Only coordinate and normal maps may remain bound alongside the final UV layer.
            code = re.sub(r'//[^\n]*|/\*.*?\*/', '', source, flags=re.S)
            geometry = re.findall(r'float[34]\s+(?:currentPosData|N_base)\s*=\s*(?:normalize\()?(\w+)\.SampleLevel', code)
            textures = dict(re.findall(r'Texture2D<float4>\s+(\w+)\s*:\s*register\((t\d+)\)', code))
            permitted = set(registers) | {'cs-' + textures[name] for name in geometry if name in textures}
        if not registers:
            continue
        variables = sorted({v.casefold() for v in re.findall(r'\$[\\\w]+', body)} & domains.keys())
        if not variables and not copied:
            continue
        states = [range(domains[v][0], domains[v][1] + 1) for v in variables]
        result = {}
        try:
            for values in product(*states):
                conditions = dict(zip(variables, values))
                extra = {}
                if overlay:
                    def helper(owner, name):
                        namespace = (owner or section).namespace
                        local = re.fullmatch(r'(CommandList|CustomShader)(\w+)', name, re.I)
                        if namespace and local:
                            scoped = '\\'.join((local[1], namespace, local[2])).casefold()
                            if scoped in index:
                                return index[scoped]
                        return resolve_section_name(index, name)

                    parameters = {}
                    [slots] = compute_bindings_at_run(section.lines, calls[0], defaults | conditions,
                                                      at_dispatch=True, resolve_helper=helper,
                                                      parameters=parameters)
                    if set(slots) - permitted or parameters.get(overlay['tint']) != 0:
                        raise ValueError('additional bound projection, layer, or tint')
                    opacity = parameters.get(overlay['opacity']) if overlay['layer'] in slots else 1
                    if opacity is None:
                        raise ValueError('unknown layer opacity')
                    extra = {'preserve_base_alpha': True, 'opacity': opacity}
                elif copied:
                    [slots] = compute_bindings_at_run(
                        section.lines, calls[0], defaults | conditions,
                        require_untinted=True, at_dispatch=True,
                        resolve_helper=lambda owner, name: resolve_section_name(index, name),
                    )
                else:
                    [slots] = compute_bindings_at_run(section.lines, calls[0], defaults | conditions,
                                                      require_untinted=True)
                if copied and copied[0] == registers[-1]:
                    target = copied[1]
                else:
                    target = slots[registers[-1]].casefold()
                if target not in outputs:
                    raise ValueError('output mismatch')
                paths = []
                for slot in registers[:-1]:
                    resource = slots.get(slot)
                    if resource is None:
                        paths.append(None)
                        continue
                    filename = resources[resource.casefold()].normalized_filename
                    if not filename or not (parsed.root / filename).is_file():
                        raise ValueError('missing source texture')
                    paths.append(str((parsed.root / filename).resolve()))
                if not paths[0]:
                    raise ValueError('unbound base')
                source_conditions = {declared_names.get(key, key): value for key, value in conditions.items()}
                result.setdefault(target, []).append({'conditions': source_conditions, 'inputs': paths, **extra})
        except (KeyError, ValueError):
            continue
        for target, variants in result.items():
            if overlay:
                variants = _drop_inactive_axes(variants)
                if not variants[0]['conditions']:
                    continue
            if target in recipes and recipes[target] != variants:
                ambiguous.add(target)
            recipes[target] = variants
    return {target: rows for target, rows in recipes.items() if target not in ambiguous}
