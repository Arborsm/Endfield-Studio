"""Reconcile custom PS diagnostics with the geometry and materials actually exported.

A parser-dropped shader variant can be the *colour* pass, not dead code. Its
plain sibling keeps the geometry. Never apply a package-wide feature candidate
(or even another slot's enabled keyword) to that draw.
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING, Any

from studio.pipeline.efmi.command_parser import _shader_terms
from studio.pipeline.efmi.material_decisions import EffectTier
from studio.pipeline.efmi.rabbitfx_slots import LIBRARY_SLOTS
from studio.pipeline.efmi.shader_ir import ShaderStage
from studio.pipeline.efmi.shader_ir.hlsl_compiler import inline_local_includes
from studio.pipeline.efmi.shader_ir.hlsl_frontend import parse_hlsl

if TYPE_CHECKING:
    from studio.pipeline.adapters import AdapterContext
    from studio.pipeline.efmi.effect_planner import ModEffectPlan
    from studio.pipeline.efmi.model import DrawRange, ParsedMod
    from studio.pipeline.efmi.pass_graph import PassNode
    from studio.pipeline.efmi.shader_ir import ShaderAnalysis


def _fallback_draw(parsed: ParsedMod, node: PassNode) -> DrawRange | None:
    """Require one unambiguous retained draw, not a global first/count match."""
    variants = [
        v for v in parsed.shader_variants['dropped']
        if v['dropped'].casefold() == node.section.casefold()
        and (v['count'], v['first']) in node.draw_ranges
    ]
    if len(variants) != 1:
        return None
    variant = variants[0]
    positive, negative, rest = _shader_terms(variant['conditions'])
    if not positive or negative:
        return None
    draws = [
        d for d in parsed.components[variant['component']].draws
        if d.count == variant['count'] and d.first == variant['first']
    ]
    if len(draws) != 1 or tuple(sorted(draws[0].conditions)) != rest:
        return None
    return draws[0]


def _anisotropic_widths(path: Path) -> list[tuple[float, float]]:
    """Find live pairs of squared axis projections with unequal widths.

    Walk only the straight-line tail feeding the final RGB rewrite. The HLSL
    frontend inlines helpers; dead helpers, unused lobes and MRT1 do not count.
    No assumptions about function names, register numbers or lobe constants.
    """
    program = parse_hlsl(inline_local_includes(path))
    target = next((reg for reg, sem in program.reg_output_semantics.items()
                   if sem.upper() in ('SV_TARGET', 'SV_TARGET0')), None)
    if not target:
        return []
    live = {target}
    tail = []
    for ins in reversed(program.instructions):
        if ins.op in ('if', 'else', 'endif'):
            break
        if not ins.dst or ins.dst.name not in live:
            continue
        if ins.dst.name == target:
            if ins.dst.mask == 'w':
                continue
            if tail or ins.dst.mask != 'xyz':
                break
        elif ins.dst.mask != 'xyzw':
            return []  # Partial local writes would require a per-lane slice.
        live.remove(ins.dst.name)
        live.update(src.name for src in ins.srcs if src.kind == 'reg')
        tail.append(ins)
    if target not in live or not tail:
        return []

    # Recognise (dot(T,H)^2 / a^2 + dot(B,H)^2 / b^2), including
    # intermediates named by the author. T and B must share the projection H.
    constants = {}
    cross_axes = {}
    projections = {}
    squared = {}
    terms = {}
    widths = []
    assigned = set()
    for ins in reversed(tail):
        dst = ins.dst.name
        if dst in assigned:
            return []  # The facts below describe single-assignment locals only.
        assigned.add(dst)
        args = ins.srcs
        if ins.op == 'mov':
            src = args[0]
            if len(src.imm) == 1:
                constants[dst] = src.imm[0]
            for table in (constants, cross_axes, projections, squared, terms):
                if src.name in table:
                    table[dst] = table[src.name]
        elif ins.op == 'cross':
            cross_axes[dst] = tuple(arg.name for arg in args)
        elif ins.op == 'dp3':
            projections[dst] = (args[0].name, args[1].name)
        elif ins.op == 'mul':
            if args[0] == args[1]:
                squared[dst] = args[0]
            # A signed tangent frame scales the cross product by handedness.
            for arg in args:
                if arg.name in cross_axes:
                    cross_axes[dst] = cross_axes[arg.name]
        elif ins.op == 'div' and all(arg.name in squared for arg in args):
            num, den = (squared[arg.name] for arg in args)
            width = den.imm[0] if len(den.imm) == 1 else constants.get(den.name)
            if num.name in projections and width and width > 0:
                terms[dst] = (*projections[num.name], width)
        elif ins.op == 'add' and all(arg.name in terms for arg in args):
            (t, h, a), (b, other, c) = (terms[arg.name] for arg in args)
            if t and h and t in cross_axes.get(b, ()) and h == other and a != c:
                widths.append((a, c))
    return widths


def _reconcile_alpha(
    row: dict, analysis: ShaderAnalysis, draw: DrawRange, parts: list, planes: dict,
) -> None:
    from studio.pipeline.blender.export.cutouts import (
        extract_object_triangle_uvs,
        parse_object_cutout_refs,
    )
    from studio.pipeline.efmi.shader_probe import analyze_mask_histogram

    discard = analysis.discard
    slot = LIBRARY_SLOTS['FXMap'].removeprefix('ps-')
    if not (discard and discard.threshold is not None and discard.comparator == '<'
            and set(discard.condition_sources) - {f'resinfo:{slot}'} == {f'{slot}.w'}
            and f'discard.threshold={discard.threshold:g}' in row['evidence']):
        return
    resource = draw.texture_refs.get('FXMap')
    plane = planes.get(resource)
    if plane is None or any(parse_object_cutout_refs(o) != [([], resource)] for o, _ in parts):
        return
    thresholds = Counter()
    for obj, mat in parts:
        if not obj.get('efmi_cutout_applied'):
            continue
        threshold = mat.get('eiem_float._AlphaClipThreshold')
        if threshold is None or mat.get('eiem_float._EnableAlphaTest') not in (1, '1', '1.0'):
            return
        thresholds[str(threshold)] += 1
    applied = sum(thresholds.values())
    fallback = [f'{count} × baked _BaseMap.a (_AlphaClipThreshold={value})'
                for value, count in sorted(thresholds.items())]
    if applied < len(parts):
        fallback.append(f'{len(parts) - applied} × no additional pixel cutout')
    ops = sorted({s.op for s in analysis.samples if f't{s.slot}' == slot and 'w' in s.channels_used})
    evidence = [f'{slot}.w={resource}', f'pixel_cutout_parts={applied}/{len(parts)}',
                f'{slot} alpha reads: {", ".join(ops)}']
    # This is a coverage probe, not a proof of offset Load, sampler, mip or
    # texture compression equivalence. Never use it to dismiss a warning.
    uv = extract_object_triangle_uvs(parts[0][0])
    if uv is not None:
        hist = analyze_mask_histogram(plane, uv)
        evidence.append(f'UV0 probe: {hist.total_pixels} texels, '
                        f'coverage={hist.effective_min:g}..{hist.effective_max:g}')
        if not applied and hist.total_pixels and hist.effective_min >= discard.threshold:
            fallback.append('no sub-threshold texels in the UV0 probe')
    row.update(
        effect_summary=f'遮罩裁切 / Source mask discard {slot}.a < {discard.threshold:g}',
        why_not_exact='The source discard threshold is not an EFF material override. '
                      'The exported draw uses the UV cutout pipeline instead of the custom PS.',
        what_is_lost='Source pixel fetch and filtering are not replayed; edge coverage may differ.',
        applied_fallback='; '.join(fallback),
    )
    row['evidence'].extend(evidence)


def reconcile_shader_lighting(
    context: AdapterContext, plan: ModEffectPlan, rows: list[dict[str, Any]],
) -> None:
    """Replace speculative shader-only fallback text with verified draw evidence."""
    objects = context.extras.get('export_objects')
    if not objects:
        return
    for row in rows:
        lighting = (row['capability'] == 'light_angle_toon'
                    and row['tier'] == EffectTier.UNSUPPORTED.value)
        alpha = row['capability'] == 'alpha_test' and row['tier'] == EffectTier.APPROXIMATE.value
        if not lighting and not alpha:
            continue
        filename = row['draw_name']
        shader = next((s for s in plan.shaders if s.filename == filename), None)
        if not shader or shader.analysis.stage != ShaderStage.PS:
            continue
        nodes = [n for n in plan.pass_graph.nodes
                 if n.shader_files.get('ps', '').casefold() == filename.casefold()]
        if len(nodes) != 1 or not nodes[0].main_color_reachable or nodes[0].draw_calls != 1:
            continue
        node = nodes[0]
        if (node.phase == 2 or node.rt_writes or node.uav_writes
                or not node.write_masks.get(0, 15) & 7):
            continue
        if sum(n.section.casefold() == node.section.casefold() for n in plan.pass_graph.nodes) != 1:
            continue
        draw = _fallback_draw(context.parse(), node)
        if draw is None:
            continue
        parts = []
        for obj in objects:
            if (obj.get('efmi_component') == draw.component_id
                    and obj.get('efmi_draw_first') == draw.first
                    and obj.get('efmi_draw_count') == draw.count
                    and obj.get('efmi_mesh_name') == draw.mesh_name and obj.data.polygons):
                slot = obj.data.polygons[0].material_index
                parts.append((obj, obj.material_slots[slot].material))
        if not parts or any(mat is None for _, mat in parts):
            continue
        evidence = [node.id, f'C{draw.component_id} drawindexed={draw.count},{draw.first}',
                    f'fallback={draw.mesh_name}', f'exported_parts={len(parts)}']
        if draw.conditions:
            evidence.append('draw guards: ' + ' && '.join(draw.conditions))
        if alpha:
            _reconcile_alpha(row, shader.analysis, draw, parts,
                             context.extras.get('cutout_plane_cache', {}))
        else:
            donors = {mat.get('eiem_section') for _, mat in parts}
            if len(donors) != 1 or not all(donors):
                continue
            donor = donors.pop()
            evidence.append(f'donor={donor}')
            for key in ('_SilkStockings', '_Pantyhose', '_UseAnisotropy', '_UseSpecRampMap'):
                values = {str(mat.get('eiem_float.' + key, 'undeclared')) for _, mat in parts}
                evidence.append(f'{key}={"/".join(sorted(values))}')
            path = Path(plan.root) / filename
            widths = _anisotropic_widths(path) if path.suffix.lower() == '.hlsl' else []
            if not widths:
                continue
            evidence.append('SV_Target0.rgb axis widths: ' + ', '.join(
                f'({a:g}, {b:g})' for a, b in widths))
            row.update(
                effect_summary='各向异性高光 / Custom anisotropic final RGB lighting',
                why_not_exact='A 1D ramp or stocking albedo dye cannot reproduce separately '
                              'weighted tangent and bitangent projections on the shaded RGB.',
                what_is_lost='The custom directional sheen and final colour modulation are lost.',
                applied_fallback=f'Keep {donor} shading; no custom PS or ramp replacement.',
            )
            row['evidence'] = [e for e in row['evidence']
                               if not e.startswith('candidate_ramp_slot=')]
        row['evidence'].extend(evidence)
