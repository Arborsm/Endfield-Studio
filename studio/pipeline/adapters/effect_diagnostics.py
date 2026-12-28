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

__all__ = ['format_effect_diagnostic', 'reconcile_cs_sliders', 'reconcile_studio_panel']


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
    plan = analyze_mod_effects(
        Path(context.mod_root), official_package=official,
        shader_cache=context.extras.setdefault('shader_analysis_cache', {}),
    )
    context.extras['effect_plan'] = plan
    return plan


def _evidence(context: AdapterContext) -> dict[str, Any]:
    plan = _compute_plan(context)
    shader_count = len(getattr(plan, 'shaders', ()) or ())
    regex_count = len(getattr(plan, 'regex_plans', ()) or ())
    multi_layer_count = len(getattr(plan, 'multi_layer_plans', ()) or ())
    raw_diagnostics = tuple(getattr(plan, 'diagnostics', ()) or ())
    serialized = [_serialize_diagnostic(diag) for diag in raw_diagnostics]
    if context.extras.get('export_objects'):
        from studio.pipeline.adapters.shader_lighting import reconcile_shader_lighting

        reconcile_shader_lighting(context, plan, serialized)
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
    helpers = (getattr(plan, 'summary', None) or {}).get('rig_helpers')
    return {
        **({'rig_helpers': helpers} if helpers else {}),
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
        if diag['tier'] == 'disabled':
            continue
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


def reconcile_shape_exports(reports: list[dict], packed: list[dict], indexed: list[dict]) -> None:
    """Match the final mesh/driver proof to its exact shader, not a channel name."""
    if not (packed or indexed):
        return
    effects = next((r for r in reports if r['name'] == 'effect_diagnostics' and r['enabled']
                    and not r.get('failed')), None)
    if not effects:
        return
    proofs = {}
    for proof in [*packed, *indexed]:
        key = proof['shader'].replace('\\', '/').casefold()
        # Never settle two different kernels on a case-insensitive path collision.
        proofs[key] = proof if key not in proofs else None
    rows = effects['evidence'].get('diagnostics', [])
    for row in rows:
        if row['capability'] != 'vertex_displacement':
            continue
        proof = proofs.get(row['draw_name'].replace('\\', '/').casefold())
        if not proof:
            continue
        if not proof.get('verified', True) or not proof['channels'] or not proof['parts']:
            if proof.get('reason'):
                row['evidence'].append(proof['reason'])
            continue
        channels = ', '.join(proof['channels'])
        row['evidence'].append(f"verified_parts={len(proof['parts'])}")
        loss = []
        fallback = f'Shape keys: {channels}'
        if 'driver' in proof:
            fallback += f"; {proof['driver']} == {proof['state']}"
        else:
            if proof['missing']:
                loss.append('Unverified channels: ' + ', '.join(proof['missing']))
            if proof['sampled']:
                fallback += '; sampled tracks: ' + ', '.join(proof['sampled'])
                loss.append('60 Hz loop at authored defaults; no menu triggers, intro/exit or live timing changes')
            manual = sorted(set(proof['animated']) - set(proof['sampled']))
            if manual:
                loss.append('Manual instead of timed: ' + ', '.join(manual))
            if proof['stateful']:
                loss.append('Conditional writes not replayed: ' + ', '.join(proof['stateful']))
            if proof['equivalent']:
                row['evidence'].append('equivalent_source=' + proof['equivalent'])
        row.update(
            tier=EffectTier.APPROXIMATE.value,
            effect_summary='顶点位移已转为形态键 / Vertex displacement exported as shape keys',
            why_not_exact='Native mesh interpolation replaces runtime GPU buffer edits.',
            what_is_lost='; '.join(loss) or 'No replay of the original compute pass.',
            applied_fallback=fallback,
        )
    _refresh_effects(effects, rows)


_SliderKey = tuple[tuple[int, int], MaterialParamRule]


def reconcile_cs_sliders(
    reports: list[dict[str, Any]],
    draw_diagnostics: list[dict[str, Any]],
    candidates: dict[_SliderKey, Any],
    emitted: dict[_SliderKey, Any],
) -> None:
    """Settle draw and shader reports after the INI writer selects its winners."""
    active = {r['name']: r for r in reports if r['enabled'] and not r.get('failed')}
    cs = active.get('cs_material_controls')
    if not cs or not candidates:
        return

    # Match by draw *and* exact parameter rule, never by variable alone. A
    # shared variable can drive different shaders, or just an unrelated rule.
    by_draw: dict[EffectDiagnostic, list[str]] = {}
    by_shader: dict[str, dict[str, EffectDiagnostic]] = {}
    modes: dict[EffectDiagnostic, set[str]] = {}
    modes_by_shader: dict[str, set[str]] = {}
    emitted_presets: set[str] = set()
    missing: dict[EffectDiagnostic, set[str]] = {}
    covered: dict[EffectDiagnostic, set[str]] = {}
    losses: dict[EffectDiagnostic, str] = {}
    for key, candidate in candidates.items():
        shader = candidate.binding.shader_path
        diag = candidate.diagnostic
        channels = by_draw.setdefault(diag, [])
        rule = key[1]
        prop = rule.target_prop + (f'.{rule.component}' if rule.component else '')
        if key not in emitted:
            missing.setdefault(diag, set()).add(prop)
            continue
        covered.setdefault(diag, set()).add(prop)
        variable = emitted[key].variable
        description = emitted[key].projection
        if description:
            modes.setdefault(diag, set()).add(description)
            modes_by_shader.setdefault(shader.casefold(), set()).add(description)
        if candidate.binding.presets:
            emitted_presets.add(variable)
        control = f'{rule.ui_label}: {prop} ({variable})'
        channels.append(control)
        by_shader.setdefault(shader.casefold(), {})[control] = diag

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
        if diag in modes:
            fallback += ' — ' + '; '.join(sorted(modes[diag]))
        loss = diag.what_is_lost
        absent = missing.get(diag, set()) - covered[diag]
        if absent:
            loss += ' No winning rule for ' + ', '.join(sorted(absent)) + '.'
        losses[diag] = loss
        notes[key] = (fallback, loss)
        group = (diag.layer, fallback)
        if group not in groups:
            groups[group] = _serialize_diagnostic(diag)
            groups[group]['applied_fallback'] = fallback
            groups[group]['what_is_lost'] = loss
    kept = []
    for row in draw_diagnostics:
        key = (row['draw_name'], row['layer'], row['capability'], tuple(row['evidence']))
        if key in notes:
            if not notes[key]:
                continue
            row['applied_fallback'], row['what_is_lost'] = notes[key]
        kept.append(row)
    draw_diagnostics[:] = kept
    cs['evidence']['emitted_slider_group_count'] = len(groups)
    cs['evidence']['emitted_preset_selectors'] = sorted(emitted_presets)
    cs['evidence']['emitted_modes'] = sorted({name for group in modes.values() for name in group})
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
        shader = row['draw_name'].replace('\\', '/').casefold()
        controls = by_shader.get(shader)
        if controls:
            fallback = 'Live EFF Format 3 sliders: ' + ', '.join(controls)
            if shader in modes_by_shader:
                fallback += ' — ' + '; '.join(sorted(modes_by_shader[shader]))
            row.update(
                tier=EffectTier.APPROXIMATE.value,
                effect_summary='计算着色器已转为实时材质滑条 / CS exported as live material sliders',
                why_not_exact='Uniform material parameters replace per-texel RWTexture2D dispatch.',
                what_is_lost='; '.join(dict.fromkeys(losses[diag] for diag in controls.values())),
                applied_fallback=fallback,
            )
            row['evidence'].append('adapter=cs_material_controls')
    _refresh_effects(effects, rows)


def _refresh_effects(effects: dict, rows: list[dict]) -> None:
    effects['evidence']['diagnostics'] = rows
    effects['evidence']['diagnostic_count'] = len(rows)
    effects['evidence']['tier_counts'] = dict(sorted(Counter(row['tier'] for row in rows).items()))
    effects['diagnostics'] = rows
    effects['downgrade'], effects['warnings'] = _messages(rows)


def _panel_diagnostic(rows: list[dict], panel: dict) -> dict:
    """One presentation per sidecar, with the underlying shader proof intact."""
    paths = sorted({r['draw_name'].replace('\\', '/') for r in rows if r.get('draw_name')}
                   | set(panel.get('source_paths', ())))
    evidence = list(dict.fromkeys(item for row in rows for item in row.get('evidence', ())))
    evidence.extend(f'shader={path}' for path in paths)
    if panel.get('disabled'):
        return {
            'draw_name': 'studio_panel', 'layer': 'panel', 'capability': 'ui_panel',
            'tier': 'disabled',
            'effect_summary': '已关闭外观面板生成 / Appearance panel generation disabled',
            'why_not_exact': '--no-studio-panel skips the panel and artwork; native control export is unchanged.',
            'what_is_lost': '', 'applied_fallback': '', 'evidence': evidence,
        }
    path = panel['path']
    original = bool(panel.get('canvas_hotspots'))
    variants = panel.get('canvas_variants', 0)
    total = panel.get('control_count', panel['widget_count'])
    coverage = panel.get('canvas_control_count', 0)
    if variants:
        title = f'条件换页已恢复 / Conditional layouts recovered ({variants + 1})'
    elif original:
        title = '原版布局已恢复 / Authored layout recovered'
    else:
        title = '流式布局回退 / Flow layout fallback'
    evidence.extend((f'canvas_controls={coverage}/{total}', f'canvas_variants={variants}'))
    for view in panel.get('variant_layouts', ()):
        evidence.append(f"{view['variable']}={view['value']:g}: {view['hotspots']} hotspots, {view['widgets']} widgets")
    losses = []
    if not original:
        losses.append('Original panel geometry and artwork placement')
    elif coverage < total:
        losses.append(f'{total - coverage} controls available only in Flow')
    if panel.get('page_inputs') and not variants:
        losses.append('Local page navigation (' + ', '.join(panel['page_inputs']) + ')')
    if panel.get('layout_transitions'):
        losses.append('Timed layout transitions')
        evidence.extend(f'transition={var}' for var in panel['layout_transitions'])
        evidence.extend(f'expanded_stop={var}:{value:g}' for var, value in panel.get('opening_stops', {}).items())
    timed = panel.get('timed_shaders', {})
    if timed:
        losses.append('Timed HLSL effects: ' + ', '.join(timed))
        evidence.extend(f"clock={path}: {', '.join(lanes)}" for path, lanes in timed.items())
    if panel.get('scroll_inputs'):
        losses.append('Original scrolling interaction')
        evidence.extend(f'scroll={var}' for var in panel['scroll_inputs'])
    if original:
        captured = {p.casefold() for p in (*panel.get('canvas_shaders', ()), *timed)}
        omitted = [p for p in paths if p.casefold() not in captured]
        if omitted:
            losses.append('Additional overlay passes outside Canvas: ' + ', '.join(omitted))
    return {
        'draw_name': path, 'layer': 'panel', 'capability': 'ui_panel',
        'tier': EffectTier.APPROXIMATE.value, 'effect_summary': title,
        'why_not_exact': 'Native controls replace the source overlay; custom shaders and scripts are not executed.',
        'what_is_lost': '; '.join(losses) or 'Source overlay styling and input handling are approximated.',
        'applied_fallback': (f"{path} — {panel['widget_count']} widgets, {coverage}/{total} controls on "
                             'Canvas, all in Flow — EFF Mod Switcher (END) / Studio 3D Viewer'),
        'evidence': evidence,
    }


def reconcile_studio_panel(reports: list[dict], diagnostics: list[dict], panel: dict) -> None:
    """Report the emitted presentation or an explicit opt-out, separately from native controls."""
    disabled = bool(panel.get('disabled'))
    if not disabled and not panel.get('widget_count'):
        return
    effects = [r for r in reports if r['name'] == 'effect_diagnostics' and r['enabled'] and not r.get('failed')]
    groups = [diagnostics, *(r['evidence'].get('diagnostics', []) for r in effects)]
    ui = [row for rows in groups for row in rows if row.get('capability') == 'ui_panel']
    if not ui and not disabled:
        return
    merged = _panel_diagnostic(ui, panel)
    for rows in groups:
        first = next((i for i, row in enumerate(rows) if row.get('capability') == 'ui_panel'), None)
        if first is not None:
            rows[first:] = [merged, *(row for row in rows[first + 1:] if row.get('capability') != 'ui_panel')]
    if disabled and not any(row is merged for row in diagnostics):
        diagnostics.append(merged)
    for adapter in effects:
        rows = adapter['evidence'].get('diagnostics', [])
        if any(row is merged for row in rows):
            _refresh_effects(adapter, rows)
            if not disabled:
                adapter['applied'].append(merged['applied_fallback'])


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
