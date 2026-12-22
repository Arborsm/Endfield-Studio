"""Analysis of 3DMigoto/EFMI ``[ShaderRegex*]`` pattern/replace patches."""
from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
import re

from studio.pipeline.efmi.shader_ir.dataflow import analyze_program
from studio.pipeline.efmi.shader_ir.dxbc_frontend import parse_dxbc_asm
from studio.pipeline.efmi.shader_ir.ir import CoordSpace, RegexPatchAnalysis

# 3DMigoto regex backreference tokens inside replace blocks: \1, ${name}, $1, etc.
_BACKREF_LINE_RE = re.compile(r'^(?:\\\d+|\$\{?[A-Za-z_]\w*\}?|\$\d+)\s*$')
_INLINE_BACKREF_RE = re.compile(r'\\\d+|\$\{[^}]+\}')
_DCL_TEX_RE = re.compile(r'\bdcl_resource_\w+(?:\s*\([^)]*\))?\s+t(\d+)\b', re.I)
_DCL_CB_RE = re.compile(r'\bdcl_constantbuffer\s+cb(\d+)\b', re.I)
_DCL_UAV_RE = re.compile(r'\bdcl_uav_\w+(?:\s*\([^)]*\))?\s+u(\d+)\b', re.I)
_OUT_WRITE_RE = re.compile(r'^\s*[a-z_]+\s+o(\d+)(?:\.([xyzw]+))?\s*,', re.I)
_TEX_REF_RE = re.compile(r'\bt(\d+)\b', re.I)
_LIGHT_HINT_RE = re.compile(r'\b(?:dp3|dp4)\b|light|shadow|sun|irradiance|lambert|brdf|specular|fresnel', re.I)
_VIEW_HINT_RE = re.compile(r'view|camera|eye_?pos|cam_?pos|fresnel|rim', re.I)
_DEPTH_HINT_RE = re.compile(r'depth|zbuf|scene_?z', re.I)
_TIME_HINT_RE = re.compile(r'time|frame|elapsed|\bsincos\b', re.I)
_VERTEX_HINT_RE = re.compile(r'\bvs_\d+_\d+\b|dcl_output_siv.*position|position\d*', re.I)
_BLEND_OR_TONE_RE = re.compile(r'tonemap|gamma|aces|blend|exposure|fog|bloom|emission|outline', re.I)


_NAMED_CAPTURE_RE = re.compile(r'\(\?(?:P)?<([A-Za-z_]\w*)>([^()]+)\)')
_DISCARD_ASM_RE = re.compile(r'\bdiscard_(?:nz|z)\b', re.I)


def _expand_escaped_lines(lines: Sequence[str]) -> list[str]:
    out: list[str] = []
    for raw in lines:
        expanded = raw.replace('\\n', '\n')
        out.extend(expanded.splitlines())
    return out


def _extract_named_captures(pattern_lines: Sequence[str]) -> dict[str, str]:
    captures: dict[str, str] = {}
    joined = '\n'.join(pattern_lines)
    for m in _NAMED_CAPTURE_RE.finditer(joined):
        name, body = m.group(1), m.group(2).strip()
        if re.fullmatch(r'[vorcbts]\d+', body, re.I):
            captures[name] = body
    return captures


def _substitute_named_captures(lines: Sequence[str], captures: dict[str, str]) -> list[str]:
    if not captures:
        return list(lines)
    out: list[str] = []
    for ln in lines:
        cur = ln
        for name, reg in captures.items():
            cur = cur.replace(f'${{{name}}}', reg)
        out.append(cur)
    return out


def _normalize_asm_line(line: str) -> str:
    """Strip comments, regex backrefs, and extra whitespace for diffing."""
    clean = line.split('//', 1)[0].split(';', 1)[0].strip()
    if not clean or _BACKREF_LINE_RE.match(clean):
        return ''
    clean = _INLINE_BACKREF_RE.sub('r99', clean).strip()
    return re.sub(r'\s+', ' ', clean)


def _extract_net_added_lines(
    pattern_lines: Sequence[str],
    replace_lines: Sequence[str],
) -> list[str]:
    """Return normalized instructions present in ``replace`` beyond ``pattern``."""
    pat_counts: Counter[str] = Counter()
    for raw in pattern_lines:
        norm = _normalize_asm_line(raw)
        if norm:
            pat_counts[norm.lower()] += 1

    added: list[str] = []
    for raw in replace_lines:
        norm = _normalize_asm_line(raw)
        if not norm:
            continue
        key = norm.lower()
        if pat_counts[key] > 0:
            pat_counts[key] -= 1
            continue
        added.append(norm)
    return added


def _parse_decl_slots(decl_lines: Sequence[str]) -> tuple[tuple[int, ...], tuple[int, ...], tuple[int, ...]]:
    tex_slots: set[int] = set()
    cb_slots: set[int] = set()
    uav_slots: set[int] = set()
    for line in decl_lines:
        clean = line.split('//', 1)[0]
        for m in _DCL_TEX_RE.finditer(clean):
            tex_slots.add(int(m.group(1)))
        for m in _DCL_CB_RE.finditer(clean):
            cb_slots.add(int(m.group(1)))
        for m in _DCL_UAV_RE.finditer(clean):
            uav_slots.add(int(m.group(1)))
    return tuple(sorted(tex_slots)), tuple(sorted(cb_slots)), tuple(sorted(uav_slots))


def _classify_hook_stage(
    section_name: str,
    pattern_lines: Sequence[str],
    net_added: Sequence[str],
    base_dxbc_asm: str | None,
) -> tuple[str, list[str]]:
    evidence: list[str] = []
    sec_low = section_name.lower()
    joined_pat = '\n'.join(pattern_lines)
    joined_add = '\n'.join(net_added)
    joined_base = base_dxbc_asm or ''

    if re.search(r'\bvs_\d+_\d+\b', joined_base, re.I) or 'vs' in sec_low.split('_') or _VERTEX_HINT_RE.search(joined_pat):
        if re.search(r'o0\b', joined_add + '\n' + joined_pat) or 'vs_' in joined_base.lower() or 'vertex' in sec_low:
            evidence.append('hook_stage=vertex (VS header/signature or vertex position rewrite)')
            return 'vertex', evidence

    writes_final_output = any(_OUT_WRITE_RE.match(ln) for ln in net_added) or any(
        _OUT_WRITE_RE.match(_normalize_asm_line(ln)) for ln in pattern_lines
    )
    if writes_final_output or _BLEND_OR_TONE_RE.search(joined_add) or _BLEND_OR_TONE_RE.search(joined_pat):
        evidence.append('hook_stage=post_lighting (modifies final SV_Target/oN write or blend/tonemap)')
        return 'post_lighting', evidence

    has_tex_op = any(
        re.match(r'^(?:sample|ld|resinfo)\b', ln, re.I) for ln in net_added
    ) or any(
        re.match(r'^(?:sample|ld)\b', _normalize_asm_line(ln), re.I) for ln in pattern_lines
    )
    if has_tex_op or _TEX_REF_RE.search(joined_add) or _TEX_REF_RE.search(joined_pat):
        evidence.append('hook_stage=material_input (patches texture read or material temp register)')
        return 'material_input', evidence

    return 'unknown', evidence


def analyze_shader_regex(
    section_name: str,
    pattern_lines: Sequence[str],
    replace_lines: Sequence[str],
    decl_lines: Sequence[str] = (),
    *,
    base_dxbc_asm: str | None = None,
) -> RegexPatchAnalysis:
    """Analyze a ``[ShaderRegex*]`` patch via net-diff + DXBC IR dataflow."""
    if not any(ln.strip() for ln in replace_lines) and not any(ln.strip() for ln in decl_lines):
        return RegexPatchAnalysis(
            section_name=section_name,
            hook_stage='match_only',
            added_slots=(),
            added_cb_slots=(),
            coord_spaces=(),
            depends_on_view=False,
            depends_on_light=False,
            depends_on_depth=False,
            depends_on_time=False,
            modifies_lighting_or_blend=False,
            is_static_bakeable=False,
            confidence='high',
            evidence=(
                'match-only ShaderRegex (no Pattern.replace or InsertDeclarations; shader instructions unmodified)',
            ),
        )

    evidence: list[str] = []
    exp_pattern = _expand_escaped_lines(pattern_lines)
    captures = _extract_named_captures(exp_pattern)
    exp_replace = _substitute_named_captures(_expand_escaped_lines(replace_lines), captures)

    added_slots, added_cb_slots, added_uav_slots = _parse_decl_slots(decl_lines)
    if added_slots:
        evidence.append(f'added texture slots: {",".join(f"t{s}" for s in added_slots)}')
    if added_cb_slots:
        evidence.append(f'added cbuffer slots: {",".join(f"cb{s}" for s in added_cb_slots)}')
    if added_uav_slots:
        evidence.append(f'added UAV slots: {",".join(f"u{s}" for s in added_uav_slots)}')

    net_added = _extract_net_added_lines(exp_pattern, exp_replace)
    if net_added:
        evidence.append(f'net added instructions: {len(net_added)}')
    else:
        evidence.append('no net added instructions detected after stripping backreferences')

    hook_stage, stage_ev = _classify_hook_stage(section_name, exp_pattern, net_added, base_dxbc_asm)
    evidence.extend(stage_ev)

    # Build assembly program for dataflow:
    # - When base_dxbc_asm is provided, try substituting pattern/replace context,
    #   or append decl_lines + net_added before `ret` so full signatures propagate!
    if base_dxbc_asm:
        asm_text = _build_patched_asm(base_dxbc_asm, decl_lines, exp_pattern, exp_replace, net_added)
        confidence = 'high'
    else:
        stage_hdr = 'vs_5_0' if hook_stage == 'vertex' else 'ps_5_0'
        synth_lines = [stage_hdr]
        synth_lines.extend(decl_lines)
        # Seed minimal semantic hints if referenced in pattern/replace
        joined = '\n'.join((*exp_pattern, *exp_replace))
        if re.search(r'\bv0\b', joined) and not any('dcl_input' in d.lower() for d in decl_lines):
            if hook_stage == 'vertex':
                synth_lines.append('dcl_input_siv v0.xyz, position')
            else:
                synth_lines.append('dcl_input_ps_siv linear noperspective v0.xyzw, position')
        synth_lines.extend(net_added)
        asm_text = '\n'.join(synth_lines)
        confidence = 'medium' if net_added else 'low'

    prog = parse_dxbc_asm(asm_text, filename=section_name)
    analysis = analyze_program(prog)

    # Aggregate facts from dataflow over net added (or patched) asm.
    coord_spaces_set: set[CoordSpace] = set()
    for samp in analysis.samples:
        if base_dxbc_asm is None or not added_slots or samp.slot in added_slots:
            coord_spaces_set.add(samp.coord_space)
    coord_spaces = tuple(sorted(coord_spaces_set, key=lambda c: c.value))

    net_text = '\n'.join((*net_added, *decl_lines))
    dep_view = any(o.depends_on_view for o in analysis.outputs) or bool(_VIEW_HINT_RE.search(net_text))
    dep_light = any(o.depends_on_light for o in analysis.outputs) or bool(_LIGHT_HINT_RE.search(net_text))
    dep_depth = any(o.depends_on_depth for o in analysis.outputs) or bool(_DEPTH_HINT_RE.search(net_text))
    dep_time = (
        any(o.depends_on_time for o in analysis.outputs)
        or bool(analysis.text_time_indices)
        or bool(_TIME_HINT_RE.search(net_text))
    )

    if base_dxbc_asm is not None and not net_added:
        dep_view = dep_light = dep_depth = dep_time = False

    has_screen_or_mixed = any(cs in (CoordSpace.SCREEN, CoordSpace.MIXED) for cs in coord_spaces)
    if has_screen_or_mixed:
        evidence.append('samples in screen/mixed coordinate space')
    if dep_view:
        evidence.append('depends on view/camera vector')
    if dep_light:
        evidence.append('depends on lighting/dot-product computation')
    if dep_depth:
        evidence.append('depends on depth buffer or depth comparison')
    if dep_time:
        evidence.append('depends on time/frame variable')

    has_discard_asm = bool(_DISCARD_ASM_RE.search(net_text))
    if has_discard_asm:
        evidence.append('injects discard_nz/discard_z pixel rejection')
    if re.search(r'\bv0\.z\b', net_text, re.I) or 'peel' in section_name.lower():
        dep_depth = True

    modifies_lighting_or_blend = (
        hook_stage == 'post_lighting'
        or dep_light
        or dep_view
        or has_discard_asm
        or bool(_BLEND_OR_TONE_RE.search(net_text))
        or (any(_OUT_WRITE_RE.match(ln) for ln in net_added) and (dep_light or dep_view or dep_depth or has_screen_or_mixed))
    )
    if modifies_lighting_or_blend:
        evidence.append('modifies lighting, shading, or blend output')

    is_static_bakeable = (
        hook_stage == 'material_input'
        and not dep_view
        and not dep_light
        and not dep_depth
        and not dep_time
        and not has_screen_or_mixed
        and not modifies_lighting_or_blend
        and not added_uav_slots
    )
    if is_static_bakeable:
        evidence.append('static bakeable (no view/light/depth/time/screen/vertex dependencies)')

    return RegexPatchAnalysis(
        section_name=section_name,
        hook_stage=hook_stage,
        added_slots=added_slots,
        added_cb_slots=added_cb_slots,
        coord_spaces=coord_spaces,
        depends_on_view=dep_view,
        depends_on_light=dep_light,
        depends_on_depth=dep_depth,
        depends_on_time=dep_time,
        modifies_lighting_or_blend=modifies_lighting_or_blend,
        is_static_bakeable=is_static_bakeable,
        confidence=confidence,
        evidence=tuple(evidence),
    )


def _build_patched_asm(
    base_dxbc_asm: str,
    decl_lines: Sequence[str],
    pattern_lines: Sequence[str],
    replace_lines: Sequence[str],
    net_added: Sequence[str],
) -> str:
    """Apply simple literal patch or splice declarations + net added lines before ``ret``."""
    lines = base_dxbc_asm.splitlines()
    # Try literal substitution first when pattern has no regex syntax.
    pat_text = '\n'.join(pattern_lines).strip()
    rep_text = '\n'.join(replace_lines).strip()
    if pat_text and '\\' not in pat_text and '$' not in pat_text and pat_text in base_dxbc_asm:
        patched = base_dxbc_asm.replace(pat_text, rep_text, 1)
        lines = patched.splitlines()
    else:
        # Insert net_added right before the last `ret` instruction.
        ret_idx = next(
            (i for i in range(len(lines) - 1, -1, -1) if lines[i].strip().lower() == 'ret'),
            len(lines),
        )
        lines = lines[:ret_idx] + list(net_added) + lines[ret_idx:]

    if decl_lines:
        # Insert declarations after header line (ps_5_0 / vs_5_0 / cs_5_0).
        ins_idx = next(
            (i + 1 for i, ln in enumerate(lines) if re.match(r'^\s*(?:ps|vs|cs)_\d+_\d+\s*$', ln, re.I)),
            0,
        )
        lines = lines[:ins_idx] + list(decl_lines) + lines[ins_idx:]
    return '\n'.join(lines)


__all__ = ['analyze_shader_regex']
