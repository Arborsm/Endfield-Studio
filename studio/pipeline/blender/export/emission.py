"""Verify RabbitFX inputs on actual EFF Parts and their surviving material rules."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
import json
from pathlib import Path
from typing import Any

from studio.pipeline.adapters.rabbitfx_textures import FX_MASK_MARKER, GLOW_MARKER
from studio.pipeline.blender.export.branch_coverage import bound_texture, part_origins, parts_cover
from studio.pipeline.blender.export.cutouts import parse_object_cutout_refs
from studio.pipeline.blender.export.textures import emissive_texture_is_nonblack
from studio.pipeline.efmi.material_decisions import EmissionDecision, decode_material_decision


_BRIGHTNESS = 'eiem_float._EmissionBrightness'
_MAP = 'eiem_texture._EmissionMap'


def _enabled(material: Any) -> bool:
    use = str(material.get('eiem_float._UseEmission', '')).casefold()
    keyword = str(material.get('eiem_keyword._EMISSION', '')).casefold()
    return use in ('1', '1.0', 'true') and keyword in ('1', '1.0', 'true')


def _prepare_active(material: Any, emission: EmissionDecision) -> bool:
    """Never enable a donor's white/default texture, or invent a scalar slot."""
    if not _enabled(material) or _BRIGHTNESS not in material:
        return False
    # RabbitFX uses the texture's own RGB. Inherited donor tint is not part
    # of this input; HSV in the source is a per-texel offset, not a tint.
    for key in ('eiem_value4._EmissionColor', 'eiem_color._EmissionColor'):
        if key in material:
            material[key] = '1,1,1,1'
            if emission.kind in ('static', 'toggle') and emission.brightness is not None:
                material[_BRIGHTNESS] = f'{emission.brightness:g}'
            return True
    return False


class EmissionCoverage:
    """Collect source-to-Part evidence before dedupe; settle it after rule emission."""

    def __init__(self) -> None:
        self.resources: set[str] = set()
        self._parts: dict[str, dict[str, Any]] = {}
        self._masks: dict[str, list[str]] = defaultdict(list)
        self._domains: dict[str, list[int]] = {}

    def collect(self, objects: list[Any], copies: list[dict], switches: list[dict],
                inputs: dict[str, str], transcodes: list[dict],
                resolve: Callable[[str], tuple[Path | None, str]], enabled: bool) -> None:
        """Inspect only the polygon's material, not unused Blender slots."""
        candidates = {}
        for obj in objects:
            raw = obj.get('efmi_material_decision_json')
            if not raw or not obj.data.polygons or not (GLOW_MARKER in raw or FX_MASK_MARKER in raw):
                continue
            decision = decode_material_decision(raw)
            if decision is None:
                continue
            material = obj.material_slots[obj.data.polygons[0].material_index].material
            if material is None:
                continue
            for diag in decision.diagnostics:
                if not diag.evidence or not diag.evidence[-1].startswith(FX_MASK_MARKER):
                    continue
                name = diag.evidence[-1][len(FX_MASK_MARKER):]
                refs = {res for _, res in parse_object_cutout_refs(obj)}
                cutoff = material.get('eiem_float._AlphaClipThreshold')
                applied = obj.get('efmi_cutout_applied') and refs == {name} and cutoff is not None
                self._masks[diag.evidence[0]].append(str(cutoff) if applied else '')
            if enabled and decision.emission and decision.emission.glow_resource:
                candidates[obj.name] = material, decision.emission
        if not candidates:
            return
        inputs.update((row['output'], row['source']) for row in transcodes)
        self._domains = {s['variable']: s['values'] for s in switches}
        origins = part_origins(candidates, copies, switches)
        paths = {}
        for name, (mat, emission) in candidates.items():
            resource = emission.glow_resource
            if resource not in paths:
                path, _ = resolve(resource)
                paths[resource] = str(path) if path else ''
            source = paths[resource]
            bound = bound_texture(mat, 'Emissive', inputs)
            if bound is None and str(mat.get('eiem_keyword._EMISSION', '')).lower() in ('0', '0.0', 'false'):
                state = 'reset'
            elif (source and source == bound and mat.get(_MAP) and emissive_texture_is_nonblack(mat[_MAP])
                  and _prepare_active(mat, emission)):
                state = 'active'
            else:
                state = 'missing'
            origin, box = origins[name]
            self._parts[name] = {
                'origin': origin, 'box': box, 'material': mat.name, 'state': state,
                'path': mat.get(_MAP, '') if state == 'active' else '',
            }

    def target(self, obj: Any, material: Any) -> dict | None:
        part = self._parts.get(obj.name)
        return part if part and part['material'] == material.name else None

    def _covered(self, emission: EmissionDecision, parts: list[dict], rules: dict) -> bool:
        if not parts or emission.kind == 'expr':
            return False
        variable = emission.variable
        split = emission.kind == 'toggle' and any(variable in p['box'] for p in parts)
        if split and set(self._domains.get(variable, ())) != {0, 1}:
            return False
        emitted = set(rules.get('rules', ()))
        active = False
        cells = []
        for part in parts:
            gate = part['state']
            if not part.get('target') or gate == 'missing':
                return False
            if gate == 'active':
                active = True
                if emission.kind != 'static' and (
                    rules.get('script_version', 0) < 2 or part.get('rule') not in emitted
                ):
                    return False
            elif not split or emission.off_brightness != 0:
                return False
            cells.append((part['box'], gate))
        if not split:
            return active
        # Project away only the brightness selector. Every other reachable
        # colour/opacity/pass cell must have both corresponding glow states.
        required = []
        for box, _ in cells:
            for value in (0, 1):
                state = 'active' if value == emission.on_value else 'reset'
                required.append(({**box, variable: (value,)}, state))
        return active and parts_cover(required, cells, self._domains)

    def reconcile(self, assignments: list[dict], adapters: list[dict], diagnostics: list[dict],
                  final: list[dict], rules: dict) -> None:
        if not self._parts and not self._masks:
            return
        by_origin = defaultdict(list)
        for row in final:
            part = row.get('glow_target')
            if part:
                by_origin[part['origin']].append(part)
        pending = defaultdict(list)
        for row in assignments:
            raw = row.get('material_decision')
            if raw and GLOW_MARKER in raw:
                payload = json.loads(raw)
                for diag in payload.get('diagnostics', ()):
                    for item in diag['evidence']:
                        if item.startswith(GLOW_MARKER):
                            pending[item].append(row)
        covered = {}
        for marker, rows in pending.items():
            emission = decode_material_decision(rows[0]['material_decision']).emission
            if emission and all(self._covered(emission, by_origin[row['object']], rules) for row in rows):
                targets = {p['target'] for row in rows for p in by_origin[row['object']] if p['state'] == 'active'}
                covered[marker] = {
                    'draw': marker[len(GLOW_MARKER):], 'map': emission.glow_resource,
                    'brightness': emission.brightness, 'control': emission.variable,
                    'on_value': emission.on_value, 'off_brightness': emission.off_brightness,
                    'materials': sorted(targets),
                }

        def settle(diag: dict) -> bool:
            evidence = diag.get('evidence') or []
            if diag.get('capability') != 'rabbitfx_effect' or not evidence:
                return False
            if evidence[-1].startswith(FX_MASK_MARKER) and evidence[0] in self._masks:
                cutoffs = self._masks[evidence[0]]
                actual = sorted(set(cutoffs) - {''})
                diag['applied_fallback'] = (
                    f'Native pixel cutout on {sum(bool(c) for c in cutoffs)}/{len(cutoffs)} Parts; '
                    f'_AlphaClipThreshold={"/".join(actual)} / 原生像素裁切'
                    if actual else 'No confirmed pixel cutout on this draw / 此绘制未确认像素裁切'
                )
            return evidence[-1] in covered

        summaries = [d for d in diagnostics if settle(d)]
        for row in assignments:
            raw = row.get('material_decision')
            if not raw or not (GLOW_MARKER in raw or FX_MASK_MARKER in raw):
                continue
            payload = json.loads(raw)
            payload['diagnostics'] = [d for d in payload['diagnostics'] if not settle(d)]
            row['material_decision'] = json.dumps(payload, ensure_ascii=False, separators=(',', ':'))
        if not summaries:
            return
        diagnostics[:] = [d for d in diagnostics if not (
            d.get('capability') == 'rabbitfx_effect' and d.get('evidence') and d['evidence'][-1] in covered
        )]
        diagnostics.append({
            'draw_name': f'{len(summaries)} draws', 'layer': 'RabbitFX',
            'capability': 'rabbitfx_effect', 'tier': 'approximate',
            'effect_summary': 'RabbitFX pixel replacement / RabbitFX 像素替换',
            'why_not_exact': 'RabbitFX overwrites shaded RGB; EFF uses native emission / RabbitFX 替换着色结果，EFF 使用原生自发光',
            'what_is_lost': 'Exact pixel replacement and sampling / 精确像素替换和采样',
            'applied_fallback': 'Verified GlowMap, alpha mask and brightness on exported materials / 已核实导出材质的发光贴图、透明遮罩和亮度',
            'evidence': [f'{d["draw_name"]}: {d["evidence"][0]}' for d in summaries],
        })
        for adapter in adapters:
            if adapter['name'] == 'rabbitfx_textures':
                adapter['evidence']['verified_emission'] = list(covered.values())
                adapter['applied'].append(f'Native GlowMap and brightness verified for {len(covered)} draws')
