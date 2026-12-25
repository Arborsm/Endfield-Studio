"""``effect_diagnostics`` adapter: report shader, regex, and multi-layer effects.

Bridges :func:`studio.pipeline.efmi.effect_planner.analyze_mod_effects` into the
adapter registry and ``conversion-report.json``.  Every ``ShaderOverride``,
``ShaderRegex``, ``MultiLayerGroup``, and postprocess effect decision produces
structured diagnostics so no downgraded or unsupported effect is dropped
silently.

Imports of ``studio.pipeline.efmi.effect_planner`` are deferred into hook
bodies to keep adapter registration free of circular-import fragility.
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

from studio.pipeline.adapters import Adapter, AdapterContext, register_adapter
from studio.pipeline.efmi.material_decisions import EffectDiagnostic, EffectTier, MaterialParamRule

__all__ = ['format_effect_diagnostic', 'reconcile_cs_sliders']


def _serialize_diagnostic(diag: EffectDiagnostic) -> dict[str, Any]:
    return {
        'draw_name': diag.draw_name,
        'layer': diag.layer,
        'capability': diag.capability,
        'tier': diag.tier,
        'effect_summary': diag.effect_summary,
        'why_not_exact': diag.why_not_exact,
        'what_is_lost': diag.what_is_lost,
        'applied_fallback': diag.applied_fallback,
        'evidence': list(diag.evidence),
    }


def format_effect_diagnostic(diag: EffectDiagnostic | dict[str, Any]) -> str:
    """Format one :class:`EffectDiagnostic` as a single non-silent report line."""
    if isinstance(diag, dict):
        tier = str(diag.get('tier', ''))
        draw_name = str(diag.get('draw_name', ''))
        layer = str(diag.get('layer', ''))
        capability = str(diag.get('capability', ''))
        effect_summary = str(diag.get('effect_summary', ''))
        why_not_exact = str(diag.get('why_not_exact', ''))
        what_is_lost = str(diag.get('what_is_lost', ''))
        applied_fallback = str(diag.get('applied_fallback', ''))
    else:
        tier = diag.tier
        draw_name = diag.draw_name
        layer = diag.layer
        capability = diag.capability
        effect_summary = diag.effect_summary
        why_not_exact = diag.why_not_exact
        what_is_lost = diag.what_is_lost
        applied_fallback = diag.applied_fallback

    if draw_name and layer:
        target = f'{draw_name}/{layer}'
    else:
        target = draw_name or layer or '<unknown>'
    return (
        f'[{tier}] {target} ({capability}): {effect_summary} — '
        f'{why_not_exact} | lost: {what_is_lost} | fallback: {applied_fallback}'
    )


def _compute_plan(context: AdapterContext) -> Any:
    from studio.pipeline.efmi.effect_planner import analyze_mod_effects

    official = Path(context.official_package) if context.official_package else None
    plan = analyze_mod_effects(Path(context.mod_root), official_package=official)
    context.extras['effect_plan'] = plan
    return plan


def _evidence(context: AdapterContext) -> dict[str, Any]:
    plan = _compute_plan(context)
    shader_count = len(getattr(plan, 'shaders', ()) or ())
    regex_count = len(getattr(plan, 'regex_plans', ()) or ())
    multi_layer_count = len(getattr(plan, 'multi_layer_plans', ()) or ())
    raw_diagnostics = tuple(getattr(plan, 'diagnostics', ()) or ())
    serialized = [_serialize_diagnostic(diag) for diag in raw_diagnostics]
    dense_keys = context.extras.get('dense_shape_keys')
    if dense_keys:
        exported = {name for keys in dense_keys.values() for name in keys}
        by_shader: dict[str, set[str]] = {}
        root = Path(context.mod_root).resolve()
        for item in context.parse().dense_morphs:
            try:
                shader = item.shader.resolve().relative_to(root).as_posix().casefold()
            except ValueError:
                # The planner only discovers in-tree shaders. An external
                # kernel must not settle a namesake inside the mod.
                continue
            by_shader.setdefault(shader, set()).update(
                var.lstrip('$').rsplit('\\', 1)[-1] for var in item.drivers
            )
        for row in serialized:
            channels = by_shader.get(row['draw_name'].replace('\\', '/').casefold())
            if row['capability'] == 'vertex_displacement' and channels and channels <= exported:
                row.update(
                    tier=EffectTier.APPROXIMATE.value,
                    effect_summary='密集 Morph 已转换为原生形态键 / Dense morph exported as shape keys',
                    why_not_exact='Native shape interpolation replaces the compute shader.',
                    what_is_lost='No per-dispatch tangent-frame orthogonalization or packed quantization.',
                    applied_fallback='Shape keys: ' + ', '.join(sorted(channels)),
                )
    tier_counts = dict(sorted(Counter(diag['tier'] for diag in serialized).items()))
    return {
        'shader_count': shader_count,
        'regex_count': regex_count,
        'multi_layer_count': multi_layer_count,
        'diagnostic_count': len(serialized),
        'tier_counts': tier_counts,
        'diagnostics': serialized,
    }


def _preconditions(context: AdapterContext) -> dict[str, bool]:
    evidence = context.extras.get('evidence') or {}
    total = (
        int(evidence.get('shader_count', 0))
        + int(evidence.get('regex_count', 0))
        + int(evidence.get('multi_layer_count', 0))
    )
    return {'has_shader_or_regex_effects': total > 0}


def _messages(serialized: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    downgrade: list[str] = []
    warnings: list[str] = []
    for diag in serialized:
        line = format_effect_diagnostic(diag)
        downgrade.append(line)
        if diag['tier'] == EffectTier.UNSUPPORTED.value:
            warnings.append(line)
    return downgrade, warnings


def _apply(
    context: AdapterContext,
) -> tuple[list[str], list[str], list[str], list[str], list[str]]:
    # Whole-mod analyses have no draw identity. They neither apply edits nor
    # authorize attaching a shader plan to every draw in a component.
    serialized = context.extras['evidence']['diagnostics']
    context.extras['adapter_diagnostics'] = serialized
    return [], [], [], *_messages(serialized)


_SliderKey = tuple[tuple[int, int], MaterialParamRule]


def reconcile_cs_sliders(
    reports: list[dict[str, Any]],
    draw_diagnostics: list[dict[str, Any]],
    candidates: dict[_SliderKey, tuple[str, EffectDiagnostic]],
    emitted: dict[_SliderKey, str],
) -> None:
    """Settle draw and shader reports after the INI writer selects its winners."""
    active = {r['name']: r for r in reports if r['enabled'] and not r.get('failed')}
    cs = active.get('cs_material_controls')
    if not cs or not candidates:
        return

    # Match by draw *and* exact parameter rule, never by variable alone. A
    # shared variable can drive different shaders, or just an unrelated rule.
    by_draw: dict[EffectDiagnostic, list[str]] = {}
    by_shader: dict[str, dict[str, str]] = {}
    for key, (shader, diag) in candidates.items():
        channels = by_draw.setdefault(diag, [])
        if key not in emitted:
            continue
        rule = key[1]
        prop = rule.target_prop + (f'.{rule.component}' if rule.component else '')
        control = f'{rule.ui_label}: {prop} ({emitted[key]})'
        channels.append(control)
        by_shader.setdefault(shader.casefold(), {})[control] = diag.what_is_lost

    # Provisional per-draw notes were copied out of the serialized decisions
    # before material selection. Never advertise suppressed channels there.
    notes = {}
    groups = {}
    for diag, channels in by_draw.items():
        key = (diag.draw_name, diag.layer, diag.capability, diag.evidence)
        if not channels:
            notes[key] = None
            continue
        fallback = 'Live EFF Format 3 sliders: ' + ', '.join(channels)
        notes[key] = fallback
        group = (diag.layer, fallback)
        if group not in groups:
            groups[group] = _serialize_diagnostic(diag)
            groups[group]['applied_fallback'] = fallback
    kept = []
    for row in draw_diagnostics:
        key = (row['draw_name'], row['layer'], row['capability'], tuple(row['evidence']))
        if key in notes:
            if not notes[key]:
                continue
            row['applied_fallback'] = notes[key]
        kept.append(row)
    draw_diagnostics[:] = kept
    cs['evidence']['emitted_slider_group_count'] = len(groups)
    if not groups:
        return
    cs['applied'] = [f'{layer}: {fallback}' for layer, fallback in groups]
    cs['diagnostics'] = list(groups.values())
    cs['downgrade'], cs['warnings'] = _messages(cs['diagnostics'])

    effects = active.get('effect_diagnostics')
    if not effects or not effects.get('diagnostics'):
        return
    rows = effects['evidence']['diagnostics']
    for row in rows:
        if not (
            row['tier'] == EffectTier.UNSUPPORTED.value and row['layer'] == 'pass'
            and row['capability'] == 'static_color_tex_op'
            and row['applied_fallback'].startswith('planned:bake_uv_cs(')
        ):
            continue
        controls = by_shader.get(row['draw_name'].replace('\\', '/').casefold())
        if controls:
            row.update(
                tier=EffectTier.APPROXIMATE.value,
                effect_summary='计算着色器已转为实时材质滑条 / CS exported as live material sliders',
                why_not_exact='Uniform material parameters replace per-texel RWTexture2D dispatch.',
                what_is_lost='; '.join(dict.fromkeys(controls.values())),
                applied_fallback='Live EFF Format 3 sliders: ' + ', '.join(controls),
            )
            row['evidence'].append('adapter=cs_material_controls')
    effects['evidence']['tier_counts'] = dict(sorted(Counter(row['tier'] for row in rows).items()))
    effects['diagnostics'] = rows
    effects['downgrade'], effects['warnings'] = _messages(rows)


register_adapter(Adapter(
    name='effect_diagnostics',
    description=(
        'analyze ShaderOverride, ShaderRegex, MultiLayerGroup, and postprocess '
        'effects and emit structured diagnostics explaining every downgrade or loss'
    ),
    evidence=_evidence,
    preconditions=_preconditions,
    apply=_apply,
))
