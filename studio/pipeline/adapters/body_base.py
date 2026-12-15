"""``body_base`` adapter: fill the lower body the author never draws.

EFMI keeps the official renderer for every draw the mod never issues, so a
mod that draws only its own leotard still shows official bare skin underneath.
EFF replaces the whole target renderer instead: any region the mod never draws
becomes a hole.  The base Part (``studio.pipeline.efmi.vanilla_base``) fills it
with the mod's own skin geometry.

Whether a base is needed is a question about the *source* mod, not about the
exported package, so this adapter answers it from the mod itself: the draw plan
(``studio.pipeline.efmi.draw_plan``) says which author draws run in every user
switch state, and the mod's own vertex buffers say how far down each draw
reaches.  The base is skipped when, in every state, some author draw reaches
below the lowest point of the official body mesh — adding one then could only
duplicate (and z-fight) geometry the author already draws.
"""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from studio.pipeline.adapters import Adapter, AdapterContext, register_adapter
from studio.pipeline.efmi.draw_plan import DrawPlan, build_draw_plan
from studio.pipeline.efmi.vanilla_base import _DEFAULT_ASSET_MARKERS

__all__ = ['lower_body_coverage']

#: A draw counts as reaching the body's lower edge when its lowest vertex is at
#: least this far below the official body's lowest vertex.
_EDGE_TOLERANCE = 0.01

#: Past this many states the plan is sampled, so "covered in every state" can
#: no longer be proven from the sample; the adapter then says so instead.
_EXHAUSTIVE_STATE_LIMIT = 4096


class LowerBodyCoverage:
    """Which switch states leave the lower body undrawn, and why."""

    def __init__(
        self,
        plan: DrawPlan,
        uncovered: list[str],
        uncovered_z: dict[str, tuple[float, float]] | None = None,
    ) -> None:
        self.plan = plan
        #: State keys in which no author draw reaches the body's lower edge.
        #: Under truncation these are the uncovered *sampled* states.
        self.uncovered = uncovered
        #: Per uncovered state, the ``z`` band (lowest, highest) of the
        #: official body that no author draw in that state reaches.
        self.uncovered_z = uncovered_z or {}

    @property
    def exhaustive(self) -> bool:
        return not self.plan.truncated

    @property
    def fully_covered(self) -> bool:
        """True only when every state is provably covered."""
        return self.exhaustive and not self.uncovered

    def evidence(self) -> dict[str, Any]:
        return {
            'state_count': len(self.plan.state_keys),
            'total_state_count': self.plan.total_state_count,
            'sampled': self.plan.truncated,
            'uncovered_state_count': len(self.uncovered),
            'uncovered_states': self.uncovered[:16],
            'uncovered_z': {
                key: [round(low, 4), round(high, 4)]
                for key, (low, high) in self.uncovered_z.items()
            },
            'switch_domains': self.plan.switch_domains,
            'non_user': self.plan.non_user,
        }


def _draw_z_ranges(
    parsed: Any, mod_root: Path
) -> dict[tuple[int, int], tuple[float, float]]:
    """Return ``{(component_id, draw ordinal): (z_min, z_max)}`` for every draw.

    Each draw is decoded from the binding active at that draw.  A command list
    may rebind another component's ``ib``/``vb0`` before issuing it; using the
    component default would measure the wrong surface.  Draw ordinals, rather
    than ``(first, count)``, key the result because two such draws may use the
    same range of different buffers.
    """
    import numpy as np

    from studio.pipeline.efmi.buffers import load_draw_mesh_buffers

    ranges: dict[tuple[int, int], tuple[float, float]] = {}
    cache: dict = {}
    for cid, comp in sorted(parsed.components.items()):
        if not comp.draws:
            continue
        for draw_index, draw in enumerate(comp.draws):
            try:
                buffers = load_draw_mesh_buffers(mod_root, parsed, comp, draw, cache)
            except (KeyError, OSError, ValueError):
                # A draw whose buffers cannot be decoded (procedural or
                # runtime-generated geometry) contributes no known geometry.
                continue
            indices = buffers['ib']
            heights = buffers['positions'][:, 2]
            span = indices[draw.first:draw.first + draw.count]
            span = span[(span >= 0) & (span < len(heights))]
            if span.size == 0:
                continue
            z = heights[span]
            ranges[(cid, draw_index)] = (float(z.min()), float(z.max()))
    return ranges


def lower_body_coverage(
    parsed: Any,
    mod_root: Path,
    body_bottom: float,
    *,
    max_states: int = _EXHAUSTIVE_STATE_LIMIT,
) -> LowerBodyCoverage:
    """Return the switch states in which no author draw covers ``body_bottom``.

    ``body_bottom`` is the lowest ``z`` of the official body mesh.  A state is
    covered when at least one draw the author makes in that state reaches at
    least ``_EDGE_TOLERANCE`` below it.  DrawPlan and the exporter share the
    same runtime-gate folding: geometry the plan keeps visible is the geometry
    the conversion can emit, so it counts here.  For an uncovered state the
    result also records the band of the body left undrawn.
    """
    z_ranges = _draw_z_ranges(parsed, Path(mod_root))
    reaching = {
        key for key, span in z_ranges.items() if span[0] < body_bottom - _EDGE_TOLERANCE
    }
    # Only a draw that reaches below the body can cover a state, so the
    # question depends on those draws' switches alone: the plan is built over
    # them and no other switch multiplies the states.  A mod whose switches
    # number in the hundreds of thousands of states (Si Ink Mist, Tangtang)
    # is then still answered exhaustively instead of from a sample.
    narrowed = _reaching_draws_only(parsed, reaching)
    plan = build_draw_plan(narrowed, max_states=max_states)
    # Every draw left in the narrowed plan reaches below the body, so a state
    # is covered exactly when the plan shows one of them in it.
    uncovered = [
        key for key in plan.state_keys
        if not any(
            draw.source_index is not None
            for component in plan.components.values()
            for draw in component.states.get(key, ())
        )
    ]
    return LowerBodyCoverage(
        plan, uncovered, _undrawn_bands(parsed, z_ranges, body_bottom, uncovered, max_states)
    )


def _state_values(key: str) -> dict[str, str]:
    return dict(item.split('=', 1) for item in key.split(',') if '=' in item)


def _undrawn_bands(
    parsed: Any,
    z_ranges: Mapping[tuple[int, int], tuple[float, float]],
    body_bottom: float,
    uncovered: list[str],
    max_states: int,
) -> dict[str, tuple[float, float]]:
    """Return, per uncovered state, the body band from its bottom to the
    lowest point any author draw reaches in that state.

    An uncovered state names only the switches of the reaching draws; the
    whole plan's states that agree with it on those switches are the ones it
    stands for, and the band is the widest of theirs.  A state the whole plan
    does not list (it was sampled) gets no band.
    """
    if not uncovered:
        return {}
    full = build_draw_plan(parsed, max_states=max_states)
    lowest: dict[str, float] = {}
    for key in full.state_keys:
        reached = [
            z_ranges[(cid, draw.source_index)][0]
            for cid, component in full.components.items()
            for draw in component.states.get(key, ())
            if draw.source_index is not None and (cid, draw.source_index) in z_ranges
        ]
        if reached:
            lowest[key] = min(reached)
    bands: dict[str, tuple[float, float]] = {}
    for key in uncovered:
        want = _state_values(key).items()
        matched = [
            low for full_key, low in lowest.items()
            if want <= _state_values(full_key).items()
        ]
        if matched:
            bands[key] = (body_bottom, max(body_bottom, max(matched)))
    return bands


def _reaching_draws_only(parsed: Any, reaching: set[tuple[int, int]]) -> Any:
    """Return a shallow copy of ``parsed`` cut down to the ``reaching`` draws.

    The copy keeps each component (its flags steer the solver) with only the
    draws in ``reaching``; colour bindings and cutout references, which gate
    no draw, are dropped so their switches do not enter the plan.
    """
    import copy
    import dataclasses

    components: dict[int, Any] = {}
    for cid, comp in parsed.components.items():
        clone = copy.copy(comp)
        clone.draws = [
            dataclasses.replace(draw, cutout_refs=[])
            for index, draw in enumerate(comp.draws) if (cid, index) in reaching
        ]
        clone.color_bindings = {}
        components[cid] = clone
    narrowed = copy.copy(parsed)
    narrowed.components = components
    return narrowed


def _mod_ini(package: Path) -> Path | None:
    for candidate in (package / 'mod.ini', package / 'mod.ini.off'):
        if candidate.is_file():
            return candidate
    return None


def _target_assets(package: Path) -> list[tuple[str, list[str]]]:
    """Return ``[(official body asset, [part names])]`` the package replaces."""
    from studio.pipeline.efmi.vanilla_base import _kv, _read_ini

    mod_ini = _mod_ini(package)
    if mod_ini is None:
        return []
    _header, sections, _crlf = _read_ini(mod_ini)
    targets: list[tuple[str, list[str]]] = []
    for section in sections:
        if not section.name.startswith('Replace'):
            continue
        asset = _kv(section, 'target.asset')
        if not asset or not any(marker in asset for marker in _DEFAULT_ASSET_MARKERS):
            continue
        parts = [name.strip() for name in (_kv(section, 'parts') or '').split(',') if name.strip()]
        targets.append((asset, parts))
    return targets


def _evidence(context: AdapterContext) -> dict[str, Any]:
    from studio.pipeline.efmi.vanilla_base import _native_mesh_bounds

    official = Path(context.official_package)
    bodies: dict[str, Any] = {}
    for asset, _parts in _target_assets(Path(context.package)):
        bounds = _native_mesh_bounds(official / 'meshes' / f'{asset}.mesh')
        bodies[asset] = (
            None if bounds is None else [round(bounds[0], 4), round(bounds[1], 4)]
        )
    return {
        'official_body_z': bodies,
        'taken_over_components': sorted(
            cid
            for cid, comp in context.parse().components.items()
            if getattr(comp, 'taken_over', False)
        ),
    }


def _preconditions(context: AdapterContext) -> dict[str, bool]:
    evidence = context.extras['evidence']
    return {
        'body_target_present': bool(evidence['official_body_z']),
        'official_body_mesh_readable': any(
            span is not None for span in evidence['official_body_z'].values()
        ),
    }


def _texture_set(by_name: Mapping[str, Any], material: str) -> tuple[str, ...]:
    from studio.pipeline.efmi.vanilla_base import _kv

    section = by_name.get(material)
    if section is None:
        return ()
    return tuple(sorted(
        line.split('=', 1)[1].strip()
        for line in section.lines
        if line.strip().startswith('texture.')
    ))


def _unlike_skin_warnings(
    package: Path, added: Mapping[str, str]
) -> list[str]:
    """Warn when a base Part copies geometry whose textures are not the skin's.

    The base reuses its source Part's material.  When that Part is a stocking
    or a leg shell rather than bare skin, the base shows that texture over the
    whole lower body.  The skin's textures are the ones most Parts of the same
    target share.
    """
    from collections import Counter

    from studio.pipeline.efmi.vanilla_base import _kv, _read_ini

    mod_ini = _mod_ini(package)
    if mod_ini is None:
        return []
    _header, sections, _crlf = _read_ini(mod_ini)
    by_name = {section.name: section for section in sections}
    by_asset = {asset: parts for asset, parts in _target_assets(package)}
    warnings: list[str] = []
    for asset, part in added.items():
        parts = [name for name in by_asset.get(asset, ()) if name != part]
        votes = Counter(
            _texture_set(by_name, _kv(by_name[name], 'material'))
            for name in parts
            if name in by_name
        )
        if not votes:
            continue
        skin = max(votes, key=lambda key: (votes[key], key))
        source = by_name.get(part)
        copied = _texture_set(by_name, _kv(source, 'material')) if source else ()
        if copied and copied != skin:
            warnings.append(
                f'{asset}: base Part {part} carries textures {list(copied)} '
                f'instead of the skin textures {list(skin)}'
            )
    return warnings


def _apply(context: AdapterContext) -> tuple[list[str], list[str], list[str], list[str], list[str]]:
    from studio.pipeline.efmi.vanilla_base import add_body_base_part

    parsed = context.parse()
    official = Path(context.official_package)
    # The registry hands over the evidence it recorded; the coverage facts are
    # added to that same dict so the report shows what the decision rested on.
    evidence = context.extras['evidence']
    plans: dict[str, LowerBodyCoverage] = {}

    def coverage(asset: str, body_bottom: float) -> str | None:
        result = lower_body_coverage(parsed, Path(context.mod_root), body_bottom)
        plans[asset] = result
        evidence.setdefault('lower_body_coverage', {})[asset] = result.evidence()
        if result.fully_covered:
            return 'author draws reach below the official body in every switch state'
        return None

    rows = add_body_base_part(
        Path(context.package),
        official,
        mesh_reader=context.extras.get('mesh_reader'),
        coverage=coverage,
    )
    applied: list[str] = []
    added: dict[str, str] = {}
    downgrade: list[str] = []
    for row in rows:
        if row.get('skipped'):
            applied.append(f"{row['target']}: skipped ({row['skipped']})")
            continue
        applied.append(f"{row['target']}: added {row['part']} from {row['source_part']}")
        added[row['target']] = row['part']
        downgrade.append(
            f"{row['target']}: {row['part']} is a whole-mesh copy of "
            f"{row['source_part']}, visible wherever {row['source_part']} is not"
        )
    for asset, result in plans.items():
        if result.fully_covered:
            continue
        if result.exhaustive:
            bands = sorted(set(result.uncovered_z.values()))
            band_text = (
                f', z {bands[0][0]:.4f}-{bands[0][1]:.4f} left undrawn'
                if len(bands) == 1
                else ''
            )
            downgrade.append(
                f'{asset}: lower body undrawn in {len(result.uncovered)} of '
                f'{result.plan.total_state_count} switch states{band_text}'
            )
        else:
            downgrade.append(
                f'{asset}: only {len(result.plan.state_keys)} of '
                f'{result.plan.total_state_count} switch states were checked; '
                f'the base is not narrowed to the states that need it'
            )
    warnings = _unlike_skin_warnings(Path(context.package), added)
    return applied, list(added.values()), [], downgrade, warnings


register_adapter(Adapter(
    name='body_base',
    description=(
        'add the mod skin Part that covers the official body lower edge '
        'in switch states where the author draws nothing there'
    ),
    evidence=_evidence,
    preconditions=_preconditions,
    apply=_apply,
))
