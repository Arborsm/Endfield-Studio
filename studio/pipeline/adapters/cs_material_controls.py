"""``cs_material_controls`` adapter: RWTexture2D compute-shader controls & preset baking.

Detects 2D UAV compute shaders (``stage == 'cs'``, ``uav_texture_writes=True``,
``not uav_buffer_writes``) dispatched to modify material diffuse or lightmap
textures before component draws, and maps them to:

* **Continuous slider controls** (``uniform_tint`` / ``uniform_lightmap``):
  live EFF Format-3 ``script_version=2`` ``MaterialParamRule`` sliders
  (``_BaseColor.r/.g/.b`` for RGB tint, ``_Metallic`` / ``_Smoothness`` for
  lightmap adjustment), deduplicated to one clean slider group per
  ``(component_id, kind)`` and gated against ``load_official_material_caps``.
* **Discrete branch presets** (``discrete_presets``): offline baking via
  :func:`bake_discrete_cs_presets` using standalone D3D11 evaluation when
  available and exact analytical NumPy fallback otherwise.

Every approximation attaches an explicit :class:`EffectDiagnostic` so nothing
is dropped silently.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Any

import numpy as np

from studio.pipeline.adapters import Adapter, AdapterContext, register_adapter
from studio.pipeline.efmi.material_decisions import (
    EffectDiagnostic,
    EffectTier,
    MaterialDecision,
    MaterialParamRule,
)

__all__ = [
    'CsDispatchBinding',
    'CsMaterialScanResult',
    'CsShaderInfo',
    'bake_discrete_cs_presets',
    'scan_cs_material_controls',
]

_ASSIGN_RE = re.compile(r'^\s*([xyzwXYZW])(\d+)\s*=\s*(.+?)\s*$')
_RUN_RE = re.compile(r'^\s*run\s*=\s*(.+?)\s*$', re.IGNORECASE)
_CS_RE = re.compile(r'^\s*cs\s*=\s*(.+?)\s*$', re.IGNORECASE)
_CS_T0_RE = re.compile(r'^\s*cs-t0\s*=\s*(?:ref\s+)?(.+?)\s*$', re.IGNORECASE)
_CS_U0_RE = re.compile(r'^\s*cs-u0\s*=\s*(?:ref\s+)?(.+?)\s*$', re.IGNORECASE)
_DRAWINDEXED_RE = re.compile(
    r'^\s*drawindexed\s*=\s*(\d+)\s*,\s*(\d+)(?:\s*,\s*(-?\d+))?',
    re.IGNORECASE,
)
_IF_RE = re.compile(r'^\s*(if|elif)\s+(.+?)\s*$', re.IGNORECASE)
_ELSE_RE = re.compile(r'^\s*else\s*$', re.IGNORECASE)
_ENDIF_RE = re.compile(r'^\s*endif\s*$', re.IGNORECASE)
_EQ_BRANCH_RE = re.compile(
    r'(\$[A-Za-z_][A-Za-z0-9_\\]*)\s*==\s*([-+]?\d+(?:\.\d+)?)',
)
_VAR_RE = re.compile(r'^\$[A-Za-z_][A-Za-z0-9_\\]*$')
_NUM_RE = re.compile(r'^[-+]?\d+(?:\.\d+)?$')
_COMP_DRAW_SEC_RE = re.compile(r'^CommandList_Draw_Component(\d+)$', re.IGNORECASE)
_SHADER_ROLE_SUFFIX_RE = re.compile(r'_([A-Za-z][A-Za-z0-9]*)$')

_LIGHTMAP_HINT_RE = re.compile(
    r'lightmap|roughness|metallic|gloss|specular|(_lm\b)',
    re.IGNORECASE,
)
_TINT_HINT_RE = re.compile(
    r'color|tint|hue|albedo|diffuse|recolor|gray',
    re.IGNORECASE,
)


@dataclass(frozen=True)
class CsShaderInfo:
    """One analyzed 2D UAV compute shader declared by a ``[CustomShader*]`` section."""

    section_name: str
    shader_path: str
    resolved_path: Path
    kind: str  # 'uniform_tint' | 'uniform_lightmap'
    ini_params_rows: tuple[int, ...]
    uav_registers: tuple[str, ...]
    role_hint: str = ''


@dataclass(frozen=True)
class CsDispatchBinding:
    """One INI dispatch site invoking a 2D UAV compute shader."""

    section_name: str
    shader_section: str
    shader_path: str
    kind: str  # 'uniform_tint' | 'uniform_lightmap' | 'discrete_presets'
    param_row: int
    x_var: str = ''
    y_var: str = ''
    z_var: str = ''
    w_var: str = ''
    mode_var: str = ''
    defaults: dict[str, float] = field(default_factory=dict)
    presets: tuple[dict[str, Any], ...] = ()
    input_resource: str = ''
    output_resource: str = ''
    component_ids: tuple[int, ...] = ()
    draw_keys: tuple[tuple[int, int], ...] = ()
    group_label: str = ''


@dataclass(frozen=True)
class CsMaterialScanResult:
    """Complete scan result for CS material controls in one EFMI mod."""

    shaders: tuple[CsShaderInfo, ...]
    bindings: tuple[CsDispatchBinding, ...]
    draw_bindings: dict[tuple[int, int], tuple[CsDispatchBinding, ...]]
    slider_groups: tuple[CsDispatchBinding, ...]
    preset_bindings: tuple[CsDispatchBinding, ...]


def _strip_ini_comment(line: str) -> str:
    stripped = line.strip()
    if not stripped or stripped.startswith(';'):
        return ''
    if ';' in stripped:
        stripped = stripped.split(';', 1)[0].strip()
    return stripped


def _resolve_mod_path(raw_path: str, base_dir: Path, mod_root: Path) -> Path:
    normalized = raw_path.strip().strip('"').replace('\\', '/')
    while normalized.startswith('./'):
        normalized = normalized[2:]
    cand = (base_dir / normalized).resolve()
    if cand.is_file():
        return cand
    alt = (mod_root / normalized).resolve()
    if alt.is_file():
        return alt
    return cand


def _relative_label(path: Path, mod_root: Path) -> str:
    try:
        return path.resolve().relative_to(mod_root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _extract_role_hint(section_name: str) -> str:
    match = _SHADER_ROLE_SUFFIX_RE.search(section_name)
    if not match:
        return ''
    token = match.group(1)
    if token.lower() in ('cs', 'shader', 'main', 'pass', 'tex', 'uav', 'custom'):
        return ''
    return token


def _classify_cs_shader(
    section_name: str,
    shader_path: Path,
    ini_params_rows: tuple[int, ...],
    source_text: str,
) -> str:
    probe = f'{section_name} {shader_path.name}'
    if _LIGHTMAP_HINT_RE.search(probe):
        return 'uniform_lightmap'
    if _TINT_HINT_RE.search(probe):
        return 'uniform_tint'
    if source_text:
        if re.search(r'\b0\.2126\b.*\b0\.7152\b|\bTINT\b', source_text, re.IGNORECASE | re.DOTALL):
            return 'uniform_tint'
        if re.search(r'\bCONTROL\b\s*\*\s*2\.0\s*-\s*1\.0|\blightmap\b', source_text, re.IGNORECASE):
            return 'uniform_lightmap'
    if len(ini_params_rows) >= 2:
        return 'uniform_lightmap'
    return 'uniform_tint'


def _lookup_default(
    defaults_cf: Mapping[str, float],
    var_name: str,
    fallback: float,
) -> float:
    if not var_name:
        return fallback
    val = defaults_cf.get(var_name.casefold())
    if val is None:
        return fallback
    return float(val)


def _format_group_label(component_id: int, role_hint: str) -> str:
    if role_hint:
        return f'C{component_id} {role_hint}'
    return f'C{component_id}'


def _parse_branch_condition(cond_text: str) -> tuple[str, float] | None:
    match = _EQ_BRANCH_RE.search(cond_text)
    if not match:
        return None
    try:
        return match.group(1), float(match.group(2))
    except ValueError:
        return None


def _collect_cs_shaders(
    parsed: Any,
    mod_root: Path,
) -> dict[str, CsShaderInfo]:
    from studio.pipeline.efmi.shader_ir import ShaderStage, analyze_shader_file

    analysis_cache: dict[Path, Any] = {}
    shaders: dict[str, CsShaderInfo] = {}

    for sec in getattr(parsed, 'sections', ()) or ():
        if not sec.name.casefold().startswith('customshader'):
            continue
        raw_cs = ''
        for raw_line in getattr(sec, 'lines', ()) or ():
            line = _strip_ini_comment(raw_line)
            match = _CS_RE.match(line)
            if match:
                raw_cs = match.group(1).strip()
                break
        if not raw_cs:
            continue
        base_dir = sec.source_ini.parent if getattr(sec, 'source_ini', None) else mod_root
        resolved = _resolve_mod_path(raw_cs, base_dir, mod_root)
        if not resolved.is_file():
            continue
        if resolved not in analysis_cache:
            try:
                analysis_cache[resolved] = analyze_shader_file(resolved)
            except Exception:
                analysis_cache[resolved] = None
        analysis = analysis_cache[resolved]
        if analysis is None:
            continue
        if analysis.stage != ShaderStage.CS:
            continue
        if not analysis.uav_texture_writes or analysis.uav_buffer_writes:
            continue
        source_text = ''
        try:
            raw_bytes = resolved.read_bytes()
            if raw_bytes[:4] != b'DXBC':
                source_text = raw_bytes.decode('utf-8-sig', errors='replace')
        except OSError:
            pass
        rows = tuple(sorted(int(r) for r in (analysis.ini_params_reads or ())))
        kind = _classify_cs_shader(sec.name, resolved, rows, source_text)
        shaders[sec.name.casefold()] = CsShaderInfo(
            section_name=sec.name,
            shader_path=_relative_label(resolved, mod_root),
            resolved_path=resolved,
            kind=kind,
            ini_params_rows=rows,
            uav_registers=tuple(analysis.uav_registers or ()),
            role_hint=_extract_role_hint(sec.name),
        )
    return shaders


def _extract_dispatch_bindings(
    parsed: Any,
    shaders: Mapping[str, CsShaderInfo],
) -> tuple[list[CsDispatchBinding], dict[str, list[int]]]:
    defaults_cf: dict[str, float] = {}
    for k, v in (getattr(parsed, 'defaults', {}) or {}).items():
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            defaults_cf[str(k).casefold()] = float(v)

    bindings: list[CsDispatchBinding] = []
    bindings_by_section: dict[str, list[int]] = defaultdict(list)

    for sec in getattr(parsed, 'sections', ()) or ():
        if sec.name.casefold().startswith('customshader'):
            continue
        assigns: dict[int, dict[str, str]] = defaultdict(dict)
        input_res = ''
        output_res = ''
        branch_stack: list[tuple[str, float] | None] = []
        # Accumulate discrete literal dispatches per shader section inside this INI section.
        discrete_presets: dict[str, list[dict[str, Any]]] = defaultdict(list)
        discrete_meta: dict[str, tuple[CsShaderInfo, int, str, str]] = {}
        seen_uniform: set[str] = set()

        for raw_line in getattr(sec, 'lines', ()) or ():
            line = _strip_ini_comment(raw_line)
            if not line:
                continue
            if_match = _IF_RE.match(line)
            if if_match:
                kw = if_match.group(1).lower()
                cond = _parse_branch_condition(if_match.group(2))
                if kw == 'elif' and branch_stack:
                    branch_stack.pop()
                branch_stack.append(cond)
                continue
            if _ELSE_RE.match(line):
                if branch_stack:
                    branch_stack.pop()
                branch_stack.append(None)
                continue
            if _ENDIF_RE.match(line):
                if branch_stack:
                    branch_stack.pop()
                continue

            t0_match = _CS_T0_RE.match(line)
            if t0_match:
                val = t0_match.group(1).strip()
                if val.lower() != 'null':
                    input_res = val
                continue
            u0_match = _CS_U0_RE.match(line)
            if u0_match:
                val = u0_match.group(1).strip()
                if val.lower() != 'null':
                    output_res = val
                continue
            assign_match = _ASSIGN_RE.match(line)
            if assign_match:
                chan = assign_match.group(1).lower()
                row = int(assign_match.group(2))
                rhs = assign_match.group(3).strip()
                assigns[row][chan] = rhs
                continue

            run_match = _RUN_RE.match(line)
            if not run_match:
                continue
            target_cf = run_match.group(1).strip().casefold()
            shader = shaders.get(target_cf)
            if shader is None:
                continue

            matching_rows = [r for r in shader.ini_params_rows if r in assigns]
            if matching_rows:
                primary_row = matching_rows[0]
            elif shader.ini_params_rows:
                primary_row = shader.ini_params_rows[0]
            elif assigns:
                primary_row = min(assigns)
            else:
                primary_row = 87

            row_map = assigns.get(primary_row, {})
            rx = row_map.get('x', '')
            ry = row_map.get('y', '')
            rz = row_map.get('z', '')
            rw = row_map.get('w', '')

            next_row_map = assigns.get(primary_row + 1, {})
            mode_rhs = next_row_map.get('x', '') if shader.kind == 'uniform_lightmap' else rw

            x_var = rx if _VAR_RE.match(rx) else ''
            y_var = ry if _VAR_RE.match(ry) else ''
            z_var = rz if _VAR_RE.match(rz) else ''
            w_var = rw if _VAR_RE.match(rw) else ''
            mode_var = mode_rhs if _VAR_RE.match(mode_rhs) else ''

            has_slider_vars = any((x_var, y_var, z_var))
            if has_slider_vars:
                # Keep one uniform dispatch record per (section, shader) pair.
                if target_cf in seen_uniform:
                    continue
                seen_uniform.add(target_cf)
                default_fallback = 1.0 if shader.kind == 'uniform_tint' else 0.5
                var_defaults: dict[str, float] = {}
                for vname in (x_var, y_var, z_var, w_var):
                    if vname:
                        var_defaults[vname] = _lookup_default(defaults_cf, vname, default_fallback)
                if mode_var:
                    var_defaults[mode_var] = _lookup_default(defaults_cf, mode_var, 0.0)
                idx = len(bindings)
                bindings.append(CsDispatchBinding(
                    section_name=sec.name,
                    shader_section=shader.section_name,
                    shader_path=shader.shader_path,
                    kind=shader.kind,
                    param_row=primary_row,
                    x_var=x_var,
                    y_var=y_var,
                    z_var=z_var,
                    w_var=w_var,
                    mode_var=mode_var,
                    defaults=var_defaults,
                    input_resource=input_res,
                    output_resource=output_res,
                ))
                bindings_by_section[sec.name.casefold()].append(idx)
                continue

            # Literal numeric tuple dispatch -> collect as discrete preset entry.
            if all(_NUM_RE.match(v) for v in (rx, ry, rz) if v) and any((rx, ry, rz)):
                param_dict: dict[int, tuple[float, float, float, float]] = {}
                rows_to_capture = shader.ini_params_rows or (primary_row,)
                for row in rows_to_capture:
                    rm = assigns.get(row)
                    if not rm:
                        continue
                    vals = []
                    for ch in ('x', 'y', 'z', 'w'):
                        raw_val = rm.get(ch, '0')
                        vals.append(float(raw_val) if _NUM_RE.match(raw_val) else 0.0)
                    param_dict[row] = (vals[0], vals[1], vals[2], vals[3])
                active_branch = next(
                    (b for b in reversed(branch_stack) if b is not None),
                    None,
                )
                discrete_presets[target_cf].append({
                    'branch_var': active_branch[0] if active_branch else '',
                    'branch_value': active_branch[1] if active_branch else float(len(discrete_presets[target_cf])),
                    'params': param_dict,
                    'shader_kind': shader.kind,
                })
                discrete_meta[target_cf] = (shader, primary_row, input_res, output_res)

        for target_cf, presets in discrete_presets.items():
            shader, primary_row, inp, outp = discrete_meta[target_cf]
            idx = len(bindings)
            bindings.append(CsDispatchBinding(
                section_name=sec.name,
                shader_section=shader.section_name,
                shader_path=shader.shader_path,
                kind='discrete_presets',
                param_row=primary_row,
                presets=tuple(presets),
                input_resource=inp,
                output_resource=outp,
            ))
            bindings_by_section[sec.name.casefold()].append(idx)

    return bindings, bindings_by_section


def _collect_section_draw_ranges(
    sec_name_cf: str,
    sec_by_name: Mapping[str, Any],
    visited: set[str] | None = None,
) -> list[tuple[int, int]]:
    """Return ``(count, first)`` tuples issued directly or via called sections."""
    seen = set() if visited is None else set(visited)
    if sec_name_cf in seen:
        return []
    seen.add(sec_name_cf)
    sec = sec_by_name.get(sec_name_cf)
    if sec is None:
        return []
    ranges: list[tuple[int, int]] = []
    for raw_line in getattr(sec, 'lines', ()) or ():
        line = _strip_ini_comment(raw_line)
        if not line:
            continue
        dm = _DRAWINDEXED_RE.match(line)
        if dm:
            ranges.append((int(dm.group(1)), int(dm.group(2))))
            continue
        rm = _RUN_RE.match(line)
        if rm:
            target = rm.group(1).strip().casefold()
            if target.startswith(('commandlist\\rabbitfx', 'commandlist\\efmi')):
                continue
            ranges.extend(_collect_section_draw_ranges(target, sec_by_name, seen))
    return ranges


def _trace_component_draws(
    parsed: Any,
    bindings: list[CsDispatchBinding],
    bindings_by_section: Mapping[str, list[int]],
) -> tuple[dict[tuple[int, int], list[int]], dict[int, set[int]]]:
    """Trace each component's draw command list to map CS binding indices to draws."""
    sec_by_name = {sec.name.casefold(): sec for sec in (getattr(parsed, 'sections', ()) or ())}

    draw_to_binding_indices: dict[tuple[int, int], list[int]] = defaultdict(list)
    binding_to_components: dict[int, set[int]] = defaultdict(set)

    # Index component draws by (component_id, count, first) and mesh_name.
    draws_by_range: dict[tuple[int, int, int], list[int]] = defaultdict(list)
    draws_by_mesh: dict[tuple[int, str], list[int]] = defaultdict(list)
    components = getattr(parsed, 'components', {}) or {}
    for cid, comp in components.items():
        for src_idx, draw in enumerate(getattr(comp, 'draws', ()) or ()):
            draws_by_range[(cid, int(draw.count), int(draw.first))].append(src_idx)
            mesh_name = str(getattr(draw, 'mesh_name', '') or '').strip().casefold()
            if mesh_name:
                draws_by_mesh[(cid, mesh_name)].append(src_idx)

    # Map each component ID to its root draw CommandList sections.
    roots_by_cid: dict[int, list[str]] = defaultdict(list)
    for sec in getattr(parsed, 'sections', ()) or ():
        cm = _COMP_DRAW_SEC_RE.match(sec.name)
        if cm:
            cid = int(cm.group(1))
            if cid in components:
                roots_by_cid[cid].append(sec.name.casefold())

    def _attach(cid: int, src_idx: int, b_indices: list[int]) -> None:
        key = (cid, src_idx)
        target = draw_to_binding_indices[key]
        for b_idx in b_indices:
            if b_idx not in target:
                target.append(b_idx)
            binding_to_components[b_idx].add(cid)

    def _walk(
        cid: int,
        sec_cf: str,
        pending: list[int],
        stack: set[str],
    ) -> None:
        if sec_cf in stack:
            return
        sec = sec_by_name.get(sec_cf)
        if sec is None:
            return
        stack.add(sec_cf)
        local_pending = list(pending)
        try:
            for raw_line in getattr(sec, 'lines', ()) or ():
                line = _strip_ini_comment(raw_line)
                if not line:
                    continue
                dm = _DRAWINDEXED_RE.match(line)
                if dm:
                    if local_pending:
                        count, first = int(dm.group(1)), int(dm.group(2))
                        for src_idx in draws_by_range.get((cid, count, first), ()):
                            _attach(cid, src_idx, local_pending)
                        # Consume pending bindings once the draw uses them.
                        local_pending = []
                    continue
                rm = _RUN_RE.match(line)
                if not rm:
                    continue
                target_cf = rm.group(1).strip().casefold()
                if 'superrestore' in target_cf:
                    local_pending = []
                    continue
                if target_cf in bindings_by_section:
                    for b_idx in bindings_by_section[target_cf]:
                        if b_idx not in local_pending:
                            local_pending.append(b_idx)
                    # Note: wrapper CommandListSuperSet_* itself executes the CS
                    # before returning; do not clear pending here.
                    continue
                target_sec = sec_by_name.get(target_cf)
                if target_sec is None:
                    continue
                if target_cf.startswith('customshader'):
                    if local_pending:
                        ranges = _collect_section_draw_ranges(target_cf, sec_by_name)
                        matched_any = False
                        for count, first in ranges:
                            for src_idx in draws_by_range.get((cid, count, first), ()):
                                _attach(cid, src_idx, local_pending)
                                matched_any = True
                        if matched_any:
                            local_pending = []
                    continue
                # Recurse into called draw helper CommandLists (e.g. CommandListArdeliaSilk005Draw).
                before_len = len(local_pending)
                sub_pending = list(local_pending)
                _walk_helper(cid, target_cf, sub_pending, stack)
                if target_cf.endswith('draw') and before_len == len(local_pending):
                    for src_idx in draws_by_mesh.get((cid, target_cf), ()):
                        if local_pending:
                            _attach(cid, src_idx, local_pending)
        finally:
            stack.discard(sec_cf)

    def _walk_helper(
        cid: int,
        sec_cf: str,
        local_pending: list[int],
        stack: set[str],
    ) -> None:
        if sec_cf in stack:
            return
        sec = sec_by_name.get(sec_cf)
        if sec is None:
            return
        stack.add(sec_cf)
        try:
            for raw_line in getattr(sec, 'lines', ()) or ():
                line = _strip_ini_comment(raw_line)
                if not line:
                    continue
                dm = _DRAWINDEXED_RE.match(line)
                if dm:
                    if local_pending:
                        count, first = int(dm.group(1)), int(dm.group(2))
                        for src_idx in draws_by_range.get((cid, count, first), ()):
                            _attach(cid, src_idx, local_pending)
                        local_pending.clear()
                    continue
                rm = _RUN_RE.match(line)
                if not rm:
                    continue
                target_cf = rm.group(1).strip().casefold()
                if 'superrestore' in target_cf:
                    local_pending.clear()
                    continue
                if target_cf in bindings_by_section:
                    for b_idx in bindings_by_section[target_cf]:
                        if b_idx not in local_pending:
                            local_pending.append(b_idx)
                    continue
                if target_cf.startswith('customshader'):
                    if local_pending:
                        ranges = _collect_section_draw_ranges(target_cf, sec_by_name)
                        matched_any = False
                        for count, first in ranges:
                            for src_idx in draws_by_range.get((cid, count, first), ()):
                                _attach(cid, src_idx, local_pending)
                                matched_any = True
                        if matched_any:
                            local_pending.clear()
                    continue
                if target_cf in sec_by_name:
                    _walk_helper(cid, target_cf, local_pending, stack)
        finally:
            stack.discard(sec_cf)

    for cid in sorted(roots_by_cid):
        for root_cf in roots_by_cid[cid]:
            root_pending = list(bindings_by_section.get(root_cf, ()))
            _walk(cid, root_cf, root_pending, set())

    # If a binding sits directly in a CustomShader/CommandList that wasn't
    # reached through CommandList_Draw_Component*, keep it reported with no
    # draw keys rather than silently dropping it.
    return draw_to_binding_indices, binding_to_components


def scan_cs_material_controls(context: AdapterContext) -> CsMaterialScanResult:
    """Scan an EFMI mod for RWTexture2D compute-shader material controls."""
    mod_root = Path(context.mod_root)
    parsed = context.parse()

    shaders_map = _collect_cs_shaders(parsed, mod_root)
    if not shaders_map:
        return CsMaterialScanResult(
            shaders=(),
            bindings=(),
            draw_bindings={},
            slider_groups=(),
            preset_bindings=(),
        )

    raw_bindings, bindings_by_section = _extract_dispatch_bindings(parsed, shaders_map)
    if not raw_bindings:
        return CsMaterialScanResult(
            shaders=tuple(sorted(shaders_map.values(), key=lambda s: s.section_name.casefold())),
            bindings=(),
            draw_bindings={},
            slider_groups=(),
            preset_bindings=(),
        )

    draw_to_indices, binding_to_cids = _trace_component_draws(
        parsed, raw_bindings, bindings_by_section,
    )

    # Enrich each binding with its traced component_ids, draw_keys, and label.
    binding_draw_keys: dict[int, list[tuple[int, int]]] = defaultdict(list)
    for draw_key, indices in draw_to_indices.items():
        for idx in indices:
            binding_draw_keys[idx].append(draw_key)

    enriched: list[CsDispatchBinding] = []
    for idx, b in enumerate(raw_bindings):
        cids = tuple(sorted(binding_to_cids.get(idx, ())))
        dkeys = tuple(sorted(set(binding_draw_keys.get(idx, ()))))
        shader = shaders_map.get(b.shader_section.casefold())
        role = shader.role_hint if shader else _extract_role_hint(b.shader_section)
        label = _format_group_label(cids[0], role) if cids else (role or b.shader_section)
        enriched.append(CsDispatchBinding(
            section_name=b.section_name,
            shader_section=b.shader_section,
            shader_path=b.shader_path,
            kind=b.kind,
            param_row=b.param_row,
            x_var=b.x_var,
            y_var=b.y_var,
            z_var=b.z_var,
            w_var=b.w_var,
            mode_var=b.mode_var,
            defaults=dict(b.defaults),
            presets=b.presets,
            input_resource=b.input_resource,
            output_resource=b.output_resource,
            component_ids=cids,
            draw_keys=dkeys,
            group_label=label,
        ))

    # Deduplicate continuous slider controls to ONE canonical binding per (component_id, kind).
    canonical_by_group: dict[tuple[int, str], CsDispatchBinding] = {}
    preset_bindings: list[CsDispatchBinding] = []
    for b in enriched:
        if b.kind == 'discrete_presets':
            preset_bindings.append(b)
            continue
        if b.component_ids:
            for cid in b.component_ids:
                gkey = (cid, b.kind)
                if gkey not in canonical_by_group:
                    shader = shaders_map.get(b.shader_section.casefold())
                    role = shader.role_hint if shader else _extract_role_hint(b.shader_section)
                    canonical_by_group[gkey] = CsDispatchBinding(
                        section_name=b.section_name,
                        shader_section=b.shader_section,
                        shader_path=b.shader_path,
                        kind=b.kind,
                        param_row=b.param_row,
                        x_var=b.x_var,
                        y_var=b.y_var,
                        z_var=b.z_var,
                        w_var=b.w_var,
                        mode_var=b.mode_var,
                        defaults=dict(b.defaults),
                        presets=b.presets,
                        input_resource=b.input_resource,
                        output_resource=b.output_resource,
                        component_ids=(cid,),
                        draw_keys=tuple(k for k in b.draw_keys if k[0] == cid),
                        group_label=_format_group_label(cid, role),
                    )
        else:
            # Untraced slider binding kept once per (section_name, kind).
            gkey = (-1, f'{b.kind}:{b.shader_section.casefold()}')  # type: ignore[assignment]
            canonical_by_group.setdefault(gkey, b)

    # Map every controlled draw to its canonical (component_id, kind) binding(s)
    # so all draws on the same component share the exact same slider variables.
    draw_bindings: dict[tuple[int, int], tuple[CsDispatchBinding, ...]] = {}
    for draw_key, indices in sorted(draw_to_indices.items()):
        cid = draw_key[0]
        seen_kinds: set[str] = set()
        per_draw: list[CsDispatchBinding] = []
        for idx in indices:
            orig = enriched[idx]
            if orig.kind == 'discrete_presets':
                per_draw.append(orig)
                continue
            if orig.kind in seen_kinds:
                continue
            seen_kinds.add(orig.kind)
            canon = canonical_by_group.get((cid, orig.kind), orig)
            per_draw.append(canon)
        if per_draw:
            draw_bindings[draw_key] = tuple(per_draw)

    slider_groups = tuple(
        canonical_by_group[k]
        for k in sorted(canonical_by_group, key=lambda item: (item[0], str(item[1])))
    )

    return CsMaterialScanResult(
        shaders=tuple(sorted(shaders_map.values(), key=lambda s: s.section_name.casefold())),
        bindings=tuple(enriched),
        draw_bindings=draw_bindings,
        slider_groups=slider_groups,
        preset_bindings=tuple(preset_bindings),
    )


def _get_or_scan(context: AdapterContext) -> CsMaterialScanResult:
    cached = context.extras.get('cs_material_scan')
    if isinstance(cached, CsMaterialScanResult):
        return cached
    scan = scan_cs_material_controls(context)
    context.extras['cs_material_scan'] = scan
    return scan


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


def _official_cap_flags(context: AdapterContext) -> tuple[bool, bool, bool]:
    """Return ``(has_base_color, has_metallic, has_smoothness)`` from official caps."""
    official_pkg = context.official_package
    if not official_pkg:
        return True, True, True
    from studio.pipeline.efmi.official_mat_caps import load_official_material_caps

    caps = load_official_material_caps(Path(official_pkg))
    if not caps:
        return True, True, True
    values = caps.values()
    has_base_color = any('_BaseColor' in c.value4s for c in values)
    has_metallic = any('_Metallic' in c.floats for c in values)
    has_smoothness = any('_Smoothness' in c.floats for c in values)
    return has_base_color, has_metallic, has_smoothness


def _evidence(context: AdapterContext) -> dict[str, Any]:
    scan = scan_cs_material_controls(context)
    context.extras['cs_material_scan'] = scan
    return {
        'shader_count': len(scan.shaders),
        'binding_count': len(scan.bindings),
        'slider_group_count': len(scan.slider_groups),
        'preset_binding_count': len(scan.preset_bindings),
        'kinds': sorted({b.kind for b in scan.bindings}),
        'shaders': [
            {
                'section': s.section_name,
                'shader_path': s.shader_path,
                'kind': s.kind,
                'ini_params_rows': list(s.ini_params_rows),
                'uav_registers': list(s.uav_registers),
            }
            for s in scan.shaders
        ],
        'slider_groups': [
            {
                'component_ids': list(b.component_ids),
                'kind': b.kind,
                'group_label': b.group_label,
                'section': b.section_name,
                'shader_section': b.shader_section,
                'vars': [b.x_var, b.y_var, b.z_var, b.w_var],
            }
            for b in scan.slider_groups
        ],
    }


def _preconditions(context: AdapterContext) -> dict[str, bool]:
    evidence = context.extras.get('evidence') or {}
    return {'has_cs_material_controls': int(evidence.get('binding_count', 0)) > 0}


def _apply(
    context: AdapterContext,
) -> tuple[list[str], list[str], list[str], list[str], list[str]]:
    scan = _get_or_scan(context)
    decisions = _decide(context)
    applied: list[str] = []
    downgrade: list[str] = []
    warnings: list[str] = []
    diagnostics: list[dict[str, Any]] = []

    for group in scan.slider_groups:
        if group.kind == 'uniform_tint':
            applied.append(
                f'{group.group_label}: uniform_tint ({group.shader_path}) -> '
                f'_BaseColor RGB sliders ({group.x_var}, {group.y_var}, {group.z_var})'
            )
        elif group.kind == 'uniform_lightmap':
            applied.append(
                f'{group.group_label}: uniform_lightmap ({group.shader_path}) -> '
                f'_Metallic/_Smoothness sliders ({group.x_var}, {group.y_var})'
            )
    for preset in scan.preset_bindings:
        applied.append(
            f'{preset.section_name}: discrete_presets ({preset.shader_path}) -> '
            f'{len(preset.presets)} preset(s) eligible for offline bake'
        )

    seen_diags: set[tuple[str, str, str]] = set()
    for decision in decisions:
        for diag in decision.diagnostics:
            key = (diag.layer, diag.capability, diag.applied_fallback)
            if key in seen_diags:
                continue
            seen_diags.add(key)
            diagnostics.append(_serialize_diagnostic(diag))
            line = (
                f'[{diag.tier}] {diag.layer} ({diag.capability}): '
                f'{diag.effect_summary} — {diag.why_not_exact} | '
                f'lost: {diag.what_is_lost} | fallback: {diag.applied_fallback}'
            )
            if diag.tier == EffectTier.APPROXIMATE.value:
                downgrade.append(line)
            elif diag.tier == EffectTier.UNSUPPORTED.value:
                downgrade.append(line)
                warnings.append(line)

    if diagnostics:
        context.extras['adapter_diagnostics'] = diagnostics
    return applied, [], [], downgrade, warnings


def _decide(context: AdapterContext) -> list[MaterialDecision]:
    scan = _get_or_scan(context)
    if not scan.draw_bindings:
        return []

    has_base_color, has_metallic, has_smoothness = _official_cap_flags(context)
    parsed = context.parse()
    components = getattr(parsed, 'components', {}) or {}
    decisions: list[MaterialDecision] = []

    for (cid, src_idx), bindings in sorted(scan.draw_bindings.items()):
        comp = components.get(cid)
        draws = getattr(comp, 'draws', ()) if comp is not None else ()
        draw_name = (
            getattr(draws[src_idx], 'mesh_name', '')
            if 0 <= src_idx < len(draws)
            else ''
        ) or f'component{cid}_draw{src_idx}'

        rules: list[MaterialParamRule] = []
        diags: list[EffectDiagnostic] = []

        for binding in bindings:
            group_label = binding.group_label or f'C{cid}'
            if binding.kind == 'uniform_tint':
                if not has_base_color:
                    continue
                channels = (
                    ('r', binding.x_var, binding.defaults.get(binding.x_var, 1.0)),
                    ('g', binding.y_var, binding.defaults.get(binding.y_var, 1.0)),
                    ('b', binding.z_var, binding.defaults.get(binding.z_var, 1.0)),
                )
                emitted_any = False
                for comp_ch, var_name, default_val in channels:
                    if not var_name:
                        continue
                    rules.append(MaterialParamRule(
                        target_prop='_BaseColor',
                        prop_kind='color',
                        component=comp_ch,
                        expr=f'clamp({var_name}, 0, 1)',
                        variable=var_name,
                        default=float(default_val),
                        min_val=0.0,
                        max_val=1.0,
                        ui_label=f'{group_label} Tint {comp_ch.upper()}',
                    ))
                    emitted_any = True
                if emitted_any:
                    diags.append(EffectDiagnostic(
                        draw_name=draw_name,
                        layer=binding.shader_section,
                        capability='static_color_tex_op',
                        tier=EffectTier.APPROXIMATE.value,
                        effect_summary=f'Compute-shader RGB tint ({binding.shader_path})',
                        why_not_exact=(
                            'EFF Format-3 has no runtime RWTexture2D compute-shader dispatch'
                        ),
                        what_is_lost=(
                            'Original CS grayscale tint filter modes '
                            '(Multiply/LinearLight/Overlay/Screen)'
                        ),
                        applied_fallback=(
                            f'Live _BaseColor RGB multiply sliders ({group_label} Tint R/G/B)'
                        ),
                        evidence=(
                            f'{binding.section_name} -> {binding.shader_section}',
                            f'shader={binding.shader_path}',
                            f'vars=({binding.x_var},{binding.y_var},{binding.z_var})',
                        ),
                    ))
            elif binding.kind == 'uniform_lightmap':
                emitted_any = False
                if has_metallic and binding.x_var:
                    rules.append(MaterialParamRule(
                        target_prop='_Metallic',
                        prop_kind='float',
                        expr=f'clamp({binding.x_var}, 0, 1)',
                        variable=binding.x_var,
                        default=float(binding.defaults.get(binding.x_var, 0.5)),
                        min_val=0.0,
                        max_val=1.0,
                        ui_label=f'{group_label} Metallic',
                    ))
                    emitted_any = True
                if has_smoothness and binding.y_var:
                    rules.append(MaterialParamRule(
                        target_prop='_Smoothness',
                        prop_kind='float',
                        expr=f'clamp({binding.y_var}, 0, 1)',
                        variable=binding.y_var,
                        default=float(binding.defaults.get(binding.y_var, 0.5)),
                        min_val=0.0,
                        max_val=1.0,
                        ui_label=f'{group_label} Smoothness',
                    ))
                    emitted_any = True
                if emitted_any:
                    diags.append(EffectDiagnostic(
                        draw_name=draw_name,
                        layer=binding.shader_section,
                        capability='detail_normal_specular',
                        tier=EffectTier.APPROXIMATE.value,
                        effect_summary=f'Compute-shader LightMap adjustment ({binding.shader_path})',
                        why_not_exact=(
                            'EFF Format-3 has no runtime RWTexture2D compute-shader dispatch'
                        ),
                        what_is_lost=(
                            'Per-texel LightMap offset/override channels (B/A and mode switch)'
                        ),
                        applied_fallback=(
                            f'Live _Metallic/_Smoothness sliders '
                            f'({group_label} Metallic/Smoothness)'
                        ),
                        evidence=(
                            f'{binding.section_name} -> {binding.shader_section}',
                            f'shader={binding.shader_path}',
                            f'vars=({binding.x_var},{binding.y_var})',
                        ),
                    ))

        if rules or diags:
            decisions.append(MaterialDecision(
                component_id=cid,
                source_index=src_idx,
                source='cs_material_controls',
                param_rules=tuple(rules),
                diagnostics=tuple(diags),
            ))

    return decisions


def _normalize_base_rgba(arr: np.ndarray) -> np.ndarray:
    raw = np.asarray(arr)
    if np.issubdtype(raw.dtype, np.integer):
        info = np.iinfo(raw.dtype)
        scale = float(info.max) if info.max > 0 else 1.0
        f = raw.astype(np.float32) / np.float32(scale)
    else:
        f = np.nan_to_num(raw.astype(np.float32, copy=False), nan=0.0, posinf=1.0, neginf=0.0)
    if f.ndim == 2:
        f = np.concatenate(
            [np.repeat(f[:, :, None], 3, axis=2), np.ones((*f.shape, 1), dtype=np.float32)],
            axis=2,
        )
    elif f.ndim == 3 and f.shape[2] == 3:
        f = np.concatenate(
            [f, np.ones((f.shape[0], f.shape[1], 1), dtype=np.float32)],
            axis=2,
        )
    elif f.ndim == 3 and f.shape[2] >= 4:
        f = f[:, :, :4]
    else:
        raise ValueError(f'Expected HxWx(3|4) or HxW array, got shape {raw.shape}')
    return np.ascontiguousarray(np.clip(f, 0.0, 1.0), dtype=np.float32)


def _normalize_preset_ini_params(
    raw: Mapping[int, tuple[float, float, float, float]] | tuple[float, ...],
) -> dict[int, tuple[float, float, float, float]]:
    if isinstance(raw, Mapping):
        out: dict[int, tuple[float, float, float, float]] = {}
        for row, vec in raw.items():
            vals = [float(x) for x in vec]
            while len(vals) < 4:
                vals.append(0.0)
            out[int(row)] = (vals[0], vals[1], vals[2], vals[3])
        return out
    vals = [float(x) for x in raw]
    while len(vals) < 4:
        vals.append(0.0)
    return {87: (vals[0], vals[1], vals[2], vals[3])}


def _eval_tint_numpy(
    base: np.ndarray,
    ini_params: Mapping[int, tuple[float, float, float, float]],
) -> np.ndarray:
    row = 87 if 87 in ini_params else (min(ini_params) if ini_params else 87)
    tr, tg, tb, mode = ini_params.get(row, (1.0, 1.0, 1.0, 1.0))
    tint = np.array([tr, tg, tb], dtype=np.float32).reshape(1, 1, 3)
    gray = (
        base[:, :, 0] * np.float32(0.2126)
        + base[:, :, 1] * np.float32(0.7152)
        + base[:, :, 2] * np.float32(0.0722)
    )
    base_gray = np.repeat(gray[:, :, None], 3, axis=2)
    mode_int = int(round(mode))
    if mode_int == 1:
        colored = base_gray * tint
    elif mode_int == 2:
        colored = base_gray + np.float32(2.0) * tint - np.float32(1.0)
    elif mode_int == 3:
        low = np.float32(2.0) * base_gray * tint
        high = np.float32(1.0) - np.float32(2.0) * (np.float32(1.0) - base_gray) * (np.float32(1.0) - tint)
        colored = np.where(base_gray < np.float32(0.5), low, high)
    elif mode_int == 4:
        colored = np.float32(1.0) - (np.float32(1.0) - base_gray) * (np.float32(1.0) - tint)
    else:
        colored = base_gray * tint
    out = np.concatenate([np.clip(colored, 0.0, 1.0), base[:, :, 3:4]], axis=2)
    return np.ascontiguousarray(out, dtype=np.float32)


def _eval_lightmap_numpy(
    base: np.ndarray,
    ini_params: Mapping[int, tuple[float, float, float, float]],
) -> np.ndarray:
    ctrl_row = 87 if 87 in ini_params else (min(ini_params) if ini_params else 87)
    ctrl_vec = ini_params.get(ctrl_row, (0.5, 0.5, 0.5, 0.5))
    mode_row = ctrl_row + 1
    mode = float(ini_params[mode_row][0]) if mode_row in ini_params else 0.0
    control = np.array(ctrl_vec, dtype=np.float32).reshape(1, 1, 4)
    if mode < 0.5:
        out = np.clip(base + (control * np.float32(2.0) - np.float32(1.0)), 0.0, 1.0)
    else:
        out = np.broadcast_to(np.clip(control, 0.0, 1.0), base.shape).copy()
    return np.ascontiguousarray(out, dtype=np.float32)


def bake_discrete_cs_presets(
    shader_path: str | Path,
    base_rgba: np.ndarray,
    preset_params: Mapping[int, Mapping[int, tuple[float, float, float, float]] | tuple[float, ...]],
    *,
    kind: str = 'uniform_tint',
    cache_dir: Path | None = None,
) -> dict[int, np.ndarray]:
    """Bake discrete compute-shader parameter presets onto ``base_rgba``.

    Attempts standalone offscreen D3D11 evaluation (``evaluate_uv_shader_d3d11``
    with ``stage='cs'``) first when available, falling back cleanly to exact
    analytical NumPy evaluation for ``component_color`` (modes 1–4: Multiply,
    LinearLight, Overlay, Screen on Rec.709 grayscale) and ``component_lightmap``
    (mode 0 offset ``base + (ctrl * 2 - 1)`` / mode 1 direct override ``ctrl``).
    """
    if kind not in ('uniform_tint', 'uniform_lightmap'):
        raise ValueError(f"kind must be 'uniform_tint' or 'uniform_lightmap', got {kind!r}")

    from studio.pipeline.efmi.shader_probe import (
        d3d11_offscreen_available,
        evaluate_uv_shader_d3d11,
    )

    base = _normalize_base_rgba(base_rgba)
    height, width = int(base.shape[0]), int(base.shape[1])

    path = Path(shader_path)
    shader_source: str | bytes | None = None
    if path.is_file():
        raw_bytes = path.read_bytes()
        shader_source = raw_bytes if raw_bytes[:4] == b'DXBC' else raw_bytes.decode('utf-8-sig', errors='replace')

    use_d3d11 = shader_source is not None and d3d11_offscreen_available()
    baked: dict[int, np.ndarray] = {}

    for preset_id, raw_params in sorted(preset_params.items()):
        ini_params = _normalize_preset_ini_params(raw_params)
        if use_d3d11 and shader_source is not None:
            res = evaluate_uv_shader_d3d11(
                shader_source,
                width=width,
                height=height,
                textures={0: base},
                ini_params=ini_params,
                stage='cs',
                cache_dir=cache_dir,
            )
            if res.rgba is not None:
                baked[int(preset_id)] = np.ascontiguousarray(res.rgba, dtype=np.float32)
                continue
        if kind == 'uniform_tint':
            baked[int(preset_id)] = _eval_tint_numpy(base, ini_params)
        else:
            baked[int(preset_id)] = _eval_lightmap_numpy(base, ini_params)

    return baked


register_adapter(Adapter(
    name='cs_material_controls',
    description=(
        'detect RWTexture2D compute-shader material tint/lightmap controls and '
        'emit live EFF Format-3 sliders plus offline discrete preset baking'
    ),
    evidence=_evidence,
    preconditions=_preconditions,
    apply=_apply,
    decide=_decide,
))
