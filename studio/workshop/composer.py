"""Declarative EFF Format 3 Workshop Composer: INI synthesis, diff preview, validation,
in-place / copy / standalone ``type=logic`` export.
"""
from __future__ import annotations

import difflib
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

from studio.cli.analyze import check_ini_rules, check_material_edits
from studio.core.mod_library.junctions import create_mod_junction, remove_mod_junction
from studio.workshop.glow_flow import build_glow_flow_ini_and_assets, estimate_glow_vram
from studio.workshop.package_io import (
    EFFMAT_ALLOWED_KINDS,
    WORKSHOP_STATE_FILE,
    create_backup_snapshot,
    inspect_workshop_package,
    patch_effmat_bytes,
)
from studio.workshop.paint_baker import bake_painted_textures

BEGIN_MARKER = '; === STUDIO_WORKSHOP_BEGIN ==='
END_MARKER = '; === STUDIO_WORKSHOP_END ==='


def _slug(raw: str, fallback: str = 'Item') -> str:
    cleaned = re.sub(r'[^A-Za-z0-9_]', '', str(raw or ''))
    if not cleaned or cleaned[0].isdigit():
        cleaned = f'{fallback}{cleaned}'
    return cleaned[:48]


def _hex_to_rgba(hex_or_arr: Any, alpha: float = 1.0) -> tuple[float, float, float, float]:
    if isinstance(hex_or_arr, (list, tuple)) and len(hex_or_arr) >= 3:
        vals = [float(hex_or_arr[i]) for i in range(min(4, len(hex_or_arr)))]
        if max(vals[:3]) > 1.0:
            vals[:3] = [v / 255.0 for v in vals[:3]]
        a = vals[3] if len(vals) >= 4 else alpha
        return (vals[0], vals[1], vals[2], a)
    if isinstance(hex_or_arr, str):
        s = hex_or_arr.strip().lstrip('#')
        if len(s) == 6:
            try:
                return (
                    int(s[0:2], 16) / 255.0,
                    int(s[2:4], 16) / 255.0,
                    int(s[4:6], 16) / 255.0,
                    alpha,
                )
            except ValueError:
                pass
    return (1.0, 1.0, 1.0, alpha)


def _strip_workshop_block(ini_text: str) -> str:
    pattern = re.compile(
        r'\n?' + re.escape(BEGIN_MARKER) + r'.*?' + re.escape(END_MARKER) + r'\n?',
        re.DOTALL,
    )
    return pattern.sub('\n', ini_text).rstrip() + '\n'


def _ensure_mod_header_script_v3(ini_text: str) -> str:
    lines = ini_text.splitlines()
    out: list[str] = []
    in_mod = False
    saw_controls = False
    saw_sv = False
    inserted = False

    def flush_missing() -> None:
        nonlocal inserted
        if inserted:
            return
        if not saw_controls:
            out.append('controls=ini')
        if not saw_sv:
            out.append('script_version=3')
        inserted = True

    for raw in lines:
        s = raw.strip()
        if s.startswith('[') and s.endswith(']'):
            if in_mod:
                flush_missing()
            in_mod = s.lower() == '[mod]'
            out.append(raw)
            continue
        if in_mod and '=' in s and not s.startswith(';'):
            k, v = s.split('=', 1)
            kl = k.strip().lower()
            if kl == 'controls':
                saw_controls = True
                out.append('controls=ini')
                continue
            if kl == 'script_version':
                saw_sv = True
                try:
                    cur = int(v.strip())
                except ValueError:
                    cur = 0
                out.append(f'script_version={max(3, cur)}')
                continue
        out.append(raw)
    if in_mod:
        flush_missing()
    return '\n'.join(out) + '\n'


def _patch_existing_keys_and_replaces(
    ini_text: str,
    switch_edits: list[dict[str, Any]],
    replace_appends: dict[str, list[str]],
) -> str:
    key_map = {str(e.get('id') or ''): e for e in switch_edits if isinstance(e, dict) and e.get('id')}
    if not key_map and not replace_appends:
        return ini_text

    lines = ini_text.splitlines()
    out: list[str] = []
    cur_sec = ''
    for raw in lines:
        s = raw.strip()
        if s.startswith('[') and s.endswith(']'):
            cur_sec = s[1:-1].strip()
            out.append(raw)
            continue
        if cur_sec in key_map and '=' in s and not s.startswith(';'):
            k = s.split('=', 1)[0].strip().lower()
            ed = key_map[cur_sec]
            if k == 'key' and ed.get('key') is not None:
                out.append(f"key={ed['key']}")
                continue
            if k == 'label' and ed.get('label') is not None:
                out.append(f"label={ed['label']}")
                continue
            if k == 'group' and ed.get('group') is not None:
                out.append(f"group={ed['group']}")
                continue
        if cur_sec in replace_appends and '=' in s and not s.startswith(';'):
            k, v = s.split('=', 1)
            if k.strip().lower() == 'parts':
                existing = [p.strip() for p in re.split(r'[\s,]+', v) if p.strip()]
                # Drop stale PartWsGlow* from previous workshop saves before appending fresh ones.
                cleaned = [p for p in existing if not p.startswith('PartWsGlow')]
                for added in replace_appends[cur_sec]:
                    if added not in cleaned:
                        cleaned.append(added)
                out.append('parts=' + ', '.join(cleaned))
                continue
        out.append(raw)
    return '\n'.join(out) + '\n'


def _compile_workshop_sections(
    pkg_dir: Path,
    spec: dict[str, Any],
    pkg_info: dict[str, Any],
    *,
    write_files: bool,
    logic_only: bool = False,
    data_root: Path | None = None,
) -> dict[str, Any]:
    """Compile all Workshop modules into deterministic EFF Format 3 INI sections."""
    blocks: list[str] = []
    replace_appends: dict[str, list[str]] = {}
    written_files: list[str] = []
    material_file_patches: dict[str, dict[str, str | None]] = {}
    declared_constants: list[str] = []
    warnings: list[str] = []
    total_vram_mb = 0.0
    is_logic_target = logic_only or str(pkg_info.get('modType') or '').strip().lower() == 'logic'

    # 1. Material Overrides & Live Sliders (mod-local only)
    if not logic_only:
        mats_by_id = {m['id']: m for m in pkg_info.get('materials') or []}
        parts_by_id = {p['id']: p for p in pkg_info.get('parts') or []}
        for idx, ov in enumerate(spec.get('materialOverrides') or []):
            if not isinstance(ov, dict):
                continue
            part_id = str(ov.get('partId') or '').strip()
            mat_id = str(ov.get('materialId') or '').strip()
            when_expr = str(ov.get('whenExpr') or '').strip()
            is_official_base = part_id.startswith('base_')
            base_slot_token = re.sub(r'[^A-Za-z0-9_.-]', '', re.sub(r'^base_', '', part_id).strip()) if is_official_base else ''
            if not is_official_base and not mat_id and part_id in parts_by_id:
                mat_id = parts_by_id[part_id].get('materialId', '')
            mat_info = None if is_official_base else mats_by_id.get(mat_id)

            # Static EFFMAT edits (or conditional/official [Rule*] when whenExpr or base_* is set)
            static_edits = ov.get('staticEdits') if isinstance(ov.get('staticEdits'), dict) else {}
            if static_edits and (is_official_base or when_expr):
                do_lines: list[str] = []
                for k, v in static_edits.items():
                    if v is None:
                        continue
                    ks = str(k)
                    vs = str(v)
                    if ks.startswith('float.'):
                        do_lines.append(f'    target.material.float.{ks[6:]} = {vs}')
                    elif ks.startswith('color.'):
                        do_lines.append(f'    target.material.color.{ks[6:]} = {vs}')
                    elif ks.startswith('keyword.'):
                        bval = 'true' if vs.lower() in ('1', 'true', 'yes', 'on') else 'false'
                        do_lines.append(f'    target.material.keyword.{ks[8:]} = {bval}')
                if do_lines:
                    rsid = _slug(f'CondMat{idx}_{base_slot_token or part_id}', 'CondMat')
                    target_line = 'target=game.character.renderers\n' if is_official_base else f'target={part_id}.material_slots[0]\n'
                    where_line = f'where=target.name ~= "*{base_slot_token}*"\n' if (is_official_base and base_slot_token) else ''
                    when_line = f'when={when_expr}\n' if when_expr else ''
                    blocks.append(
                        f'[RuleWs{rsid}]\n'
                        f'{target_line}'
                        f'{where_line}'
                        f'{when_line}'
                        f'do=\n' + '\n'.join(do_lines) + '\n'
                    )
            elif static_edits and mat_info and mat_info.get('path'):
                rel = mat_info['path']
                bucket = material_file_patches.setdefault(rel, {})
                for k, v in static_edits.items():
                    prefix = str(k).split('.', 1)[0]
                    if prefix in EFFMAT_ALLOWED_KINDS:
                        bucket[str(k)] = None if v is None else str(v)

            # Live Ins sliders/color pickers
            for s_idx, slider in enumerate(ov.get('liveControls') or []):
                if not isinstance(slider, dict):
                    continue
                sid = _slug(slider.get('id') or f'Mat{idx}_{s_idx}', 'Mat')
                prop = str(slider.get('property') or '_EmissionBrightness').strip()
                kind = str(slider.get('kind') or 'float').strip().lower()
                label = str(slider.get('label') or prop).strip()
                target_ref = 'game.character.renderers' if is_official_base else (f'{part_id}.material_slots[0]' if part_id else mat_id)
                where_line = f'where=target.name ~= "*{base_slot_token}*"\n' if (is_official_base and base_slot_token) else ''
                when_line = f'when={when_expr}\n' if when_expr else ''
                if not target_ref:
                    continue
                if kind == 'color':
                    r, g, b, _a = _hex_to_rgba(slider.get('default', '#ffffff'))
                    vr, vg, vb = f'$ws_{sid.lower()}_r', f'$ws_{sid.lower()}_g', f'$ws_{sid.lower()}_b'
                    for ch_name, var_name, ch_val in (('R', vr, r), ('G', vg, g), ('B', vb, b)):
                        blocks.append(
                            f'[ParameterWs{sid}{ch_name}]\n'
                            f'variable={var_name}\n'
                            f'type=float\n'
                            f'default={ch_val:.3f}\n'
                            f'min=0\n'
                            f'max=1\n'
                            f'persist=true\n'
                            f'public=true\n'
                            f'label={label} {ch_name}\n'
                            f'ui.type=slider\n'
                        )
                    blocks.append(
                        f'[RuleWs{sid}]\n'
                        f'target={target_ref}\n'
                        f'{where_line}'
                        f'{when_line}'
                        f'do=target.material.color.{prop} = {vr}, {vg}, {vb}, 1\n'
                    )
                else:
                    var_name = f'$ws_{sid.lower()}'
                    lo = float(slider.get('min') if slider.get('min') is not None else 0.0)
                    hi = float(slider.get('max') if slider.get('max') is not None else 2.0)
                    dv = float(slider.get('default') if slider.get('default') is not None else 1.0)
                    blocks.append(
                        f'[ParameterWs{sid}]\n'
                        f'variable={var_name}\n'
                        f'type=float\n'
                        f'default={dv:.3f}\n'
                        f'min={lo:.3f}\n'
                        f'max={hi:.3f}\n'
                        f'persist=true\n'
                        f'public=true\n'
                        f'label={label}\n'
                        f'ui.type=slider\n'
                    )
                    blocks.append(
                        f'[RuleWs{sid}]\n'
                        f'target={target_ref}\n'
                        f'{where_line}'
                        f'{when_line}'
                        f'do=target.material.float.{prop} = {var_name}\n'
                    )

        # 2. Glow Flows (mod-local)
        for flow in spec.get('glowFlows') or []:
            if not isinstance(flow, dict) or flow.get('enabled') is False:
                continue
            res = build_glow_flow_ini_and_assets(
                pkg_dir, flow, pkg_info, write_files=write_files, data_root=data_root
            )
            blocks.extend(res['iniBlocks'])
            for rep_id, added in res['replaceAppends'].items():
                replace_appends.setdefault(rep_id, []).extend(added)
            for mat_rel, patches in (res.get('materialFilePatches') or {}).items():
                material_file_patches.setdefault(mat_rel, {}).update(patches)
            written_files.extend(res['writtenFiles'])
            declared_constants.extend(res.get('declaredVars') or [])
            total_vram_mb += float((res.get('vramEstimate') or {}).get('vramMb') or 0.0)

        # 2b. 3D Brush Painted UV Texture Layers (glow_mask / opacity / color / pbr_gloss)
        painted_layers = spec.get('paintedTextures') or []
        if painted_layers:
            paint_res = bake_painted_textures(
                pkg_dir,
                painted_layers,
                pkg_info,
                write_files=write_files,
                data_root=data_root,
            )
            blocks.extend(paint_res['iniBlocks'])
            for mat_rel, patches in (paint_res.get('materialFilePatches') or {}).items():
                material_file_patches.setdefault(mat_rel, {}).update(patches)
            written_files.extend(paint_res['writtenFiles'])
            warnings.extend(paint_res['warnings'])
            total_vram_mb += len(paint_res['iniBlocks']) * 1.0

        # 2c. Whole-Look Outfit Presets (single hotkey cycles multiple switches + state overrides)
        look_presets = [lp for lp in (spec.get('lookPresets') or []) if isinstance(lp, dict)]
        if len(look_presets) >= 2:
            preset_var = '$ws_look_preset'
            vals_csv = ','.join(str(i) for i in range(len(look_presets)))
            blocks.append(
                f'[ParameterWsLookPreset]\n'
                f'variable={preset_var}\n'
                f'type=int\n'
                f'default=0\n'
                f'min=0\n'
                f'max={len(look_presets) - 1}\n'
                f'persist=true\n'
                f'public=true\n'
                f'label=工坊整套外观方案\n'
            )
            lp_hotkey = str(spec.get('lookPresetHotkey') or 'ALT+Q').strip()
            if lp_hotkey:
                blocks.append(
                    f'[KeyWsLookPreset]\n'
                    f'key={lp_hotkey}\n'
                    f'type=cycle\n'
                    f'variable={preset_var}\n'
                    f'values={vals_csv}\n'
                    f'label=切换整套外观方案\n'
                )
            for idx, lp in enumerate(look_presets):
                sw_map = lp.get('switchValues') if isinstance(lp.get('switchValues'), dict) else {}
                do_assigns: list[str] = []
                for var_k, var_v in sw_map.items():
                    vname = str(var_k).strip()
                    if not vname:
                        continue
                    if not vname.startswith('$'):
                        vname = '$' + vname
                    try:
                        num = float(var_v)
                        val_str = str(int(num)) if num.is_integer() else f'{num:.3f}'
                    except (TypeError, ValueError):
                        continue
                    do_assigns.append(f'    {vname} = {val_str}')
                if do_assigns:
                    blocks.append(
                        f'[RuleWsLookPreset{idx}]\n'
                        f'on=parameter.changed({preset_var})\n'
                        f'when={preset_var} == {idx}\n'
                        f'do=\n' + '\n'.join(do_assigns) + '\n'
                    )

    # 3. 3D Bone Drag ([Interact*] + do=pull)
    for inter in spec.get('interacts') or []:
        if not isinstance(inter, dict) or inter.get('enabled') is False:
            continue
        iid = _slug(inter.get('id') or 'Handle', 'Handle')
        scope = 'global' if logic_only else str(inter.get('scope') or 'mod')
        label = str(inter.get('label') or iid).strip()
        shape = str(inter.get('shape') or 'sphere').strip().lower()
        var_en = f'$ws_interact_{iid.lower()}_en'
        inter_when = str(inter.get('whenExpr') or '').strip()
        cond_en = f'{var_en} && ({inter_when})' if inter_when else var_en
        blocks.append(
            f'[ParameterWsInteract{iid}En]\n'
            f'variable={var_en}\n'
            f'type=bool\n'
            f'default=true\n'
            f'persist=true\n'
            f'public=true\n'
            f'label={label} 启用\n'
        )
        lines = [f'[Interact{iid}]', f'scope={scope}']
        if shape == 'capsule':
            lines.append(f"bone_a={inter.get('boneA') or inter.get('bone') or 'Bip001_Head'}")
            lines.append(f"bone_b={inter.get('boneB') or inter.get('bone') or 'Bip001_Neck'}")
            off_a = inter.get('offsetA') or inter.get('offset') or [0, 0, 0]
            off_b = inter.get('offsetB') or [0, 0, 0]
            lines.append(f'offset_a={off_a[0]:.3f}, {off_a[1]:.3f}, {off_a[2]:.3f}')
            lines.append(f'offset_b={off_b[0]:.3f}, {off_b[1]:.3f}, {off_b[2]:.3f}')
            lines.append(f"radius={float(inter.get('radius') or 0.10):.3f}")
            lines.append(f"radius_b={float(inter.get('radiusB') or inter.get('radius') or 0.08):.3f}")
        else:
            lines.append(f"bone={inter.get('bone') or 'Bip001_Head'}")
            off = inter.get('offset') or [0, 0, 0]
            lines.append(f'offset={off[0]:.3f}, {off[1]:.3f}, {off[2]:.3f}')
            lines.append(f"radius={float(inter.get('radius') or 0.12):.3f}")
        trigger_key = str(inter.get('triggerKey') or inter.get('key') or '').strip()
        if trigger_key:
            lines.append(f'key={trigger_key}')
        else:
            lines.append(f"button={inter.get('button') or 'left'}")

        cursor_mode = str(inter.get('cursorMode') or '').strip().lower()
        if cursor_mode in ('cursor', 'crosshair', 'any'):
            lines.append(f'cursor_mode={cursor_mode}')
        elif not trigger_key:
            lines.append('cursor_mode=cursor')

        allow_in = str(inter.get('allowIn') or 'world, ui').strip()
        if allow_in:
            lines.append(f'allow_in={allow_in}')

        block_over_ui = str(inter.get('blockOverUi') or 'false').strip().lower()
        if block_over_ui in ('false', 'true', 'auto'):
            lines.append(f'block_over_ui={block_over_ui}')

        modifier_match = str(inter.get('modifierMatch') or '').strip().lower()
        if modifier_match in ('auto', 'exact', 'strict', 'loose', 'subset'):
            lines.append(f'modifier_match={modifier_match}')

        if inter.get('maxHitDistance') is not None:
            max_hit = max(0.2, min(100.0, float(inter.get('maxHitDistance') or 12.0)))
            lines.append(f'max_hit_distance={max_hit:.1f}')
        else:
            lines.append('max_hit_distance=12.0')

        if inter.get('dragSensitivity') is not None:
            sens = max(0.1, min(5.0, float(inter.get('dragSensitivity') or 1.0)))
            if abs(sens - 1.0) > 1e-3:
                lines.append(f'drag_sensitivity={sens:.2f}')

        lines.extend([
            f"capture={inter.get('capture') or 'drag'}",
            f"drag_space={inter.get('dragSpace') or 'actor'}",
            f"max_distance={float(inter.get('maxDistance') or 0.18):.3f}",
            f"spring_stiffness={float(inter.get('springStiffness') or 140):.1f}",
            f"spring_damping={float(inter.get('springDamping') or 16):.1f}",
            f"stroke_decay={float(inter.get('strokeDecay') or 1.0):.2f}",
            f'enabled={cond_en}',
        ])
        disable_in_combat = inter.get('disableInCombat')
        if disable_in_combat is True or (disable_in_combat is None and '!game.in_combat' not in inter_when):
            lines.append('when=!game.in_combat')
        blocks.append('\n'.join(lines) + '\n')

        if inter.get('pullEnabled', True):
            pull_bone = str(inter.get('pullTargetBone') or inter.get('bone') or inter.get('boneA') or 'Bip001_Head')
            pull_lines = [
                f'[RuleWsPull{iid}]',
                f'scope={scope}',
                'target=game.character.bone_pose',
                f'match.target={pull_bone}',
            ]
            if inter.get('pullChainRoot'):
                pull_lines.append(f"pull.chain_root={inter['pullChainRoot']}")
            pull_lines.extend([
                f"pull.mode={inter.get('pullMode') or 'rotate'}",
                f"pull.max_angle={float(inter.get('pullMaxAngle') or 25):.1f}",
                f"pull.max_translate={float(inter.get('pullMaxTranslate') or 0.08):.3f}",
                f'when={cond_en}',
                f"do=pull interact.{iid} weight={float(inter.get('pullWeight') if inter.get('pullWeight') is not None else 1.0):.2f}",
            ])
            blocks.append('\n'.join(pull_lines) + '\n')

    # 4. Look-At Mouse / Interact Rules
    for la in spec.get('lookAts') or []:
        if not isinstance(la, dict) or la.get('enabled') is False:
            continue
        lid = _slug(la.get('id') or 'LookAt', 'LookAt')
        scope = 'global' if logic_only else str(la.get('scope') or 'mod')
        label = str(la.get('label') or '视线追踪').strip()
        var_en = f'$ws_lookat_{lid.lower()}_en'
        blocks.append(
            f'[ParameterWsLookAt{lid}En]\n'
            f'variable={var_en}\n'
            f'type=bool\n'
            f'default=true\n'
            f'persist=true\n'
            f'public=true\n'
            f'label={label}\n'
        )
        src = str(la.get('source') or 'mouse').strip()
        w = float(la.get('weight') if la.get('weight') is not None else 0.65)
        ang = float(la.get('maxAngle') or 25)
        la_when = str(la.get('whenExpr') or '').strip()
        la_cond = f'{var_en} && ({la_when})' if la_when else var_en
        blocks.append(
            f'[RuleWsLookAt{lid}]\n'
            f'scope={scope}\n'
            f'target=game.character.bone_pose\n'
            f"match.target={la.get('targetBone') or 'Bip001_Head'}\n"
            f"look.smoothing={float(la.get('smoothing') or 0.18):.2f}\n"
            f"look.distance={float(la.get('distance') or 1.8):.2f}\n"
            f'look.max_angle={ang:.1f}\n'
            f'when={la_cond}\n'
            f'do=look_at {src} weight={w:.2f} max_angle={ang:.1f}\n'
        )

    # 5. Declarative Springs ([Spring*])
    for sp in spec.get('springs') or []:
        if not isinstance(sp, dict) or sp.get('enabled') is False:
            continue
        sid = _slug(sp.get('id') or 'Spring', 'Spring')
        var_name = str(sp.get('variable') or f'$ws_spring_{sid.lower()}').strip()
        if not var_name.startswith('$'):
            var_name = '$' + var_name
        blocks.append(
            f'[SpringWs{sid}]\n'
            f'variable={var_name}\n'
            f"input={sp.get('input') or '0'}\n"
            f"stiffness={float(sp.get('stiffness') or 90):.1f}\n"
            f"damping={float(sp.get('damping') or 14):.1f}\n"
            f"initial={float(sp.get('initial') or 0):.3f}\n"
            f"min={float(sp.get('min') or 0):.3f}\n"
            f"max={float(sp.get('max') if sp.get('max') is not None else 1):.3f}\n"
            f'public=true\n'
            f"label={sp.get('label') or sid}\n"
        )

    # 6. Face Expression Rules (target=game.character.face)
    for fr in spec.get('faceRules') or []:
        if not isinstance(fr, dict) or fr.get('enabled') is False:
            continue
        fid = _slug(fr.get('id') or 'Face', 'Face')
        scope = 'global' if logic_only else str(fr.get('scope') or 'mod')
        mode = str(fr.get('mode') or 'override')
        when_expr = str(fr.get('when') or 'true').strip()
        expr_preset = str(fr.get('expression') or '').strip()
        weight_expr = str(fr.get('weightExpr') or '1.0').strip()
        if expr_preset:
            do_line = f'do=expression {expr_preset} {weight_expr}'
        else:
            channel = str(fr.get('channel') or 'eye_happy_m_ctrl').strip()
            do_line = f'do=target.face.{channel} = clamp({weight_expr}, 0, 1)'
        blocks.append(
            f'[RuleWsFace{fid}]\n'
            f'scope={scope}\n'
            f'target=game.character.face\n'
            f'mode={mode}\n'
            f'when={when_expr}\n'
            f'{do_line}\n'
        )

    # 7. Outfit Dissolve ([Transition*])
    dissolve = spec.get('dissolve') if isinstance(spec.get('dissolve'), dict) else None
    if dissolve and dissolve.get('enabled'):
        scope = 'global' if logic_only else str(dissolve.get('scope') or 'mod')
        secs = max(0.1, float(dissolve.get('seconds') or 0.88))
        edge_w = max(0.01, float(dissolve.get('edgeWidth') or 0.08))
        intensity = max(0.1, float(dissolve.get('edgeIntensity') or 3.0))
        er, eg, eb, _ea = _hex_to_rgba(dissolve.get('edgeColor') or '#008cff')
        axis = dissolve.get('sweepAxis') or [0.0, -1.0, 0.0]
        kb_cond = 'event.source == "keyboard" && ' if dissolve.get('keyboardOnly') else ''
        blocks.append(
            '[ParameterWsDissolveEnabled]\n'
            'variable=$ws_dissolve_enabled\n'
            'type=bool\n'
            'default=true\n'
            'persist=true\n'
            'public=true\n'
            'label=换装消融过渡\n'
        )
        blocks.append(
            '[TransitionWsOutfit]\n'
            f'seconds={secs:.2f}\n'
            'show=begin\n'
            'hide=end\n'
            'keyword.VFX_CHARACTER_DISSOLVE=true\n'
            'texture._DissolveTex=game:assets/beyond/arts/effects/commonassets/arts/t_texture/mask/science/t_fx_flow_144_m.png\n'
            'progress=_DissolveScheduleOffset\n'
            'visible=0.75\n'
            'hidden=0.75\n'
            'float._UseCutOff=1\n'
            'float._UseDissolve=0.02\n'
            'float._DissolveEdgeSharp=1\n'
            f'float._DissolveEmissiveEdge={edge_w:.3f}\n'
            f'color._DissolveEmissiveColor={er * intensity * 30:.1f}, {eg * intensity * 30:.1f}, {eb * intensity * 30:.1f}, 1\n'
            'sweep.position=_CutOffPosY\n'
            'sweep.direction=_CutOffDirection\n'
            'sweep.space=world\n'
            f'sweep.axis={float(axis[0]):.2f}, {float(axis[1]):.2f}, {float(axis[2]):.2f}\n'
            'sweep.padding=0.05\n'
        )
        blocks.append(
            '[RuleWsOutfitDissolve]\n'
            f'scope={scope}\n'
            'on=part.visibility.changed\n'
            'target=event.part.material_slots\n'
            'enabled=$ws_dissolve_enabled\n'
            f'when={kb_cond}(target.shader == "HGRP/CharacterNPR" || target.shader == "HGRP/CharacterNPR_Skin" || target.shader == "HGRP/CharacterNPR_Hair")\n'
            'do=transition TransitionWsOutfit\n'
        )

    # 8. Surface Weather / Wetness / Snow
    weather = spec.get('weather') if isinstance(spec.get('weather'), dict) else None
    if weather and weather.get('enabled'):
        scope = 'global' if logic_only else str(weather.get('scope') or 'mod')
        blocks.append(
            '[ParameterWsWeatherOverride]\n'
            'variable=$ws_weather_on\n'
            'type=bool\n'
            'default=true\n'
            'persist=true\n'
            'public=true\n'
            'label=表面雨雪/湿润覆盖\n'
        )
        for p_id, var_n, key_n, lbl, def_v in (
            ('Wet', '$ws_wetness', 'wetness', '湿润强度', 0.8),
            ('Rain', '$ws_rain', 'rain', '雨痕水流强度', 0.8),
            ('Snow', '$ws_snow', 'snow', '积雪强度', 0.0),
        ):
            val = float(weather.get(key_n) if weather.get(key_n) is not None else def_v)
            blocks.append(
                f'[ParameterWs{p_id}]\n'
                f'variable={var_n}\n'
                f'type=float\n'
                f'default={val:.2f}\n'
                f'min=0\n'
                f'max=1\n'
                f'persist=true\n'
                f'public=true\n'
                f'label={lbl}\n'
                f'ui.type=slider\n'
            )
        blocks.append(
            '[RuleWsCharacterWetness]\n'
            f'scope={scope}\n'
            'target=game.character.renderers\n'
            'when=$ws_weather_on && $ws_wetness > 0\n'
            'do=target.per_draw.character_wetness = $ws_wetness\n'
        )
        blocks.append(
            '[RuleWsCharacterRain]\n'
            f'scope={scope}\n'
            'target=game.character.renderers\n'
            'when=$ws_weather_on && $ws_rain > 0\n'
            'do=target.per_draw.character_rain = $ws_rain\n'
        )
        blocks.append(
            '[RuleWsCharacterSnow]\n'
            f'scope={scope}\n'
            'target=game.character.renderers\n'
            'when=$ws_weather_on && $ws_snow > 0\n'
            'do=target.per_draw.character_snow = $ws_snow\n'
        )

    # 9. Colliders ([Collider*])
    for col in spec.get('colliders') or []:
        if not isinstance(col, dict) or col.get('enabled') is False:
            continue
        cid = _slug(col.get('id') or 'Col', 'Col')
        group = _slug(col.get('group') or 'body', 'body')
        if str(col.get('shape') or 'capsule').lower() == 'sphere':
            blocks.append(
                f'[ColliderWs{cid}]\n'
                f'group={group}\n'
                f"bone={col.get('bone') or col.get('boneA') or 'Bip001_Spine2'}\n"
                f"radius={float(col.get('radius') or col.get('radiusA') or 0.08):.3f}\n"
            )
        else:
            blocks.append(
                f'[ColliderWs{cid}]\n'
                f'group={group}\n'
                f"bone_a={col.get('boneA') or 'Bip001_L_Thigh'}\n"
                f"bone_b={col.get('boneB') or 'Bip001_L_Calf'}\n"
                f"extend_a={float(col.get('extendA') or 0.0):.3f}\n"
                f"extend_b={float(col.get('extendB') or 0.0):.3f}\n"
                f"radius_a={float(col.get('radiusA') or 0.10):.3f}\n"
                f"radius_b={float(col.get('radiusB') or 0.08):.3f}\n"
            )

    # 10. Secondary Physics ([ClothProfile*] + simulate [Rule*]) — EFF requires type=logic
    active_phys = [
        p for p in (spec.get('physicsProfiles') or [])
        if isinstance(p, dict) and p.get('enabled') is not False and (p.get('matchBones') or [])
    ]
    if active_phys and not is_logic_target:
        warnings.append(
            f'Skipped {len(active_phys)} ClothProfile physics rule(s) in skin mod (EFF requires type=logic; use "Export Logic Mod")'
        )
    for phys in (active_phys if is_logic_target else []):
        pid = _slug(phys.get('id') or 'Phys', 'Phys')
        scope = 'global'
        label = str(phys.get('label') or pid).strip()
        match_bones = [str(b).strip() for b in (phys.get('matchBones') or []) if str(b).strip()]
        var_en = f'$ws_phys_{pid.lower()}_en'
        var_w = f'$ws_phys_{pid.lower()}_blend'
        blocks.append(
            f'[ParameterWsPhys{pid}En]\n'
            f'variable={var_en}\n'
            f'type=bool\n'
            f'default=true\n'
            f'persist=true\n'
            f'public=true\n'
            f'label={label} 开关\n'
        )
        blocks.append(
            f'[ParameterWsPhys{pid}Blend]\n'
            f'variable={var_w}\n'
            f'type=float\n'
            f'default=1.0\n'
            f'min=0\n'
            f'max=1\n'
            f'persist=true\n'
            f'public=true\n'
            f'label={label} 权重\n'
            f'ui.type=slider\n'
        )
        prof_lines = [
            f'[ClothProfileWs{pid}]',
            f"gravity={float(phys.get('gravity') if phys.get('gravity') is not None else 0.2):.2f}",
            f"damping={float(phys.get('damping') if phys.get('damping') is not None else 0.18):.2f}",
            'animation_pose_ratio=1',
            f"world_inertia={float(phys.get('worldInertia') if phys.get('worldInertia') is not None else 0.35):.2f}",
            f"preview_world_inertia={float(phys.get('previewWorldInertia') if phys.get('previewWorldInertia') is not None else 0.45):.2f}",
            f"local_inertia={float(phys.get('localInertia') if phys.get('localInertia') is not None else 0.65):.2f}",
            f"angle_restoration={float(phys.get('angleRestoration') if phys.get('angleRestoration') is not None else 0.55):.2f}",
            f"angle_limit={float(phys.get('angleLimit') or 35):.1f}",
            'angle_limit_stiffness=0.55',
            f"max_distance={float(phys.get('maxDistance') or 0.04):.3f}",
        ]
        if phys.get('chain'):
            prof_lines.append('chain=true')
            if int(phys.get('chainDepth') or 0) > 0:
                prof_lines.append(f"chain_depth={int(phys['chainDepth'])}")
        if phys.get('colliders'):
            prof_lines.append(f"colliders={phys['colliders']}")
        blocks.append('\n'.join(prof_lines) + '\n')
        blocks.append(
            f'[RuleWsPhys{pid}]\n'
            f'scope={scope}\n'
            f'target=game.character.bones\n'
            f"match={', '.join(match_bones)}\n"
            f'when={var_en}\n'
            f'do=simulate ClothProfileWs{pid} {var_w}\n'
        )

    # 11. Audio Links ([Resource*] + [Audio*] + event [Rule*])
    for aud in spec.get('audioLinks') or []:
        if not isinstance(aud, dict) or aud.get('enabled') is False:
            continue
        aid = _slug(aud.get('id') or 'Sfx', 'Sfx')
        src_raw = str(aud.get('sourcePath') or '').strip()
        if not src_raw:
            continue
        src_p = Path(src_raw)
        ext = src_p.suffix.lower() or '.wav'
        rel_audio = f'assets/workshop_audio/{aid.lower()}{ext}'
        if write_files and src_p.is_file():
            dst = pkg_dir / rel_audio
            dst.parent.mkdir(parents=True, exist_ok=True)
            if src_p.resolve() != dst.resolve():
                shutil.copy2(src_p, dst)
            written_files.append(rel_audio)
        blocks.append(
            f'[ResourceWsAudio{aid}]\n'
            f'type=audio\n'
            f'path={rel_audio}\n'
        )
        blocks.append(
            f'[AudioWs{aid}]\n'
            f'resource=ResourceWsAudio{aid}\n'
            f"channel={aud.get('channel') or 'sfx'}\n"
            f"play_mode={aud.get('playMode') or 'oneshot'}\n"
            f"volume={float(aud.get('volume') if aud.get('volume') is not None else 0.85):.2f}\n"
            f"pitch={float(aud.get('pitch') if aud.get('pitch') is not None else 1.0):.2f}\n"
            f"pitch_jitter={float(aud.get('pitchJitter') or 0.04):.2f}\n"
            f"cooldown={float(aud.get('cooldown') or 0.15):.2f}\n"
            f"spatial={aud.get('spatial') or 'actor'}\n"
            f"duck_bgm={float(aud.get('duckBgm') or 0.0):.2f}\n"
            f"in_story={aud.get('inStory') or 'allow'}\n"
            f"in_menu={aud.get('inMenu') or 'allow'}\n"
        )
        trigger = str(aud.get('trigger') or 'interact.press').strip()
        target_name = str(aud.get('triggerTarget') or '').strip()
        if trigger == 'part.visibility.changed' and target_name and not logic_only:
            blocks.append(
                f'[RuleWsAudio{aid}]\n'
                f'on=part.visibility.changed({target_name})\n'
                f'when=event.visible\n'
                f'do=play AudioWs{aid}\n'
            )
        elif trigger.startswith('interact.') and target_name:
            blocks.append(
                f'[RuleWsAudio{aid}]\n'
                f'on={trigger}({target_name})\n'
                f'do=play AudioWs{aid}\n'
            )
        elif trigger == 'game.in_combat':
            blocks.append(
                f'[RuleWsAudio{aid}]\n'
                f"scope={'global' if logic_only else 'mod'}\n"
                f'target=AudioWs{aid}\n'
                f'when=game.in_combat\n'
                f'do=target.playing = true\n'
            )

    if declared_constants:
        const_lines = ['[ConstantsWsWorkshop]'] + [f'{v}=0' for v in dict.fromkeys(declared_constants)]
        # EFF uses [Constants] for raw track variables if not declared as Parameter/Spring;
        # declare them as hidden non-public Parameters so check_ini_rules & runtime both accept them cleanly!
        hidden_params: list[str] = []
        for idx, v in enumerate(dict.fromkeys(declared_constants)):
            pid = _slug(v.lstrip('$'), f'Var{idx}')
            hidden_params.append(
                f'[ParameterWsInternal{pid}]\n'
                f'variable={v}\n'
                f'type=float\n'
                f'default=0\n'
                f'public=false\n'
            )
        blocks = hidden_params + blocks

    return {
        'blocks': blocks,
        'replaceAppends': replace_appends,
        'writtenFiles': written_files,
        'materialFilePatches': material_file_patches,
        'estimatedVramMb': round(total_vram_mb, 2),
        'warnings': warnings,
    }


def _strip_named_sections(ini_text: str, section_names: list[str]) -> str:
    """Remove previously imported original INI sections when Workshop re-emits them."""
    targets = {str(n).strip() for n in section_names if str(n).strip()}
    if not targets:
        return ini_text
    out_lines: list[str] = []
    skipping = False
    for raw in ini_text.splitlines():
        m = re.match(r'^\s*\[([^\]]+)\]\s*$', raw)
        if m:
            sec = m.group(1).strip()
            skipping = sec in targets
            if skipping:
                continue
        if not skipping:
            out_lines.append(raw)
    return '\n'.join(out_lines).strip() + '\n'


def _build_next_ini(
    orig_ini_text: str,
    compiled: dict[str, Any],
    spec: dict[str, Any],
) -> str:
    cleaned = _strip_workshop_block(orig_ini_text)
    replaced = spec.get('replacedOriginalSections')
    if isinstance(replaced, list) and replaced:
        cleaned = _strip_named_sections(cleaned, replaced)
    if compiled['blocks']:
        cleaned = _ensure_mod_header_script_v3(cleaned)
    cleaned = _patch_existing_keys_and_replaces(
        cleaned,
        spec.get('switchEdits') or [],
        compiled['replaceAppends'],
    )
    if compiled['blocks']:
        ws_body = '\n'.join(b.rstrip() for b in compiled['blocks'])
        cleaned = f'{cleaned.rstrip()}\n\n{BEGIN_MARKER}\n{ws_body}\n{END_MARKER}\n'
    return cleaned


def _build_logic_mod_ini(mod_id: str, mod_name: str, compiled: dict[str, Any]) -> str:
    header = (
        '[Mod]\n'
        'format=3\n'
        f'id={_slug(mod_id, "WorkshopLogic")}\n'
        f'name={mod_name or mod_id}\n'
        'type=logic\n'
        'controls=ini\n'
        'script_version=3\n\n'
    )
    body = '\n'.join(b.rstrip() for b in compiled['blocks'])
    return header + body + '\n'


def preview_workshop_diff(
    pkg_dir: str | Path,
    spec: dict[str, Any],
    *,
    mode: str = 'inplace',
    data_root: Path | None = None,
) -> dict[str, Any]:
    """Build unified ``mod.ini`` diff, VRAM estimate, and static EFF Format 3 validation."""
    root = Path(pkg_dir).resolve()
    pkg_info = inspect_workshop_package(root)
    ini_path = Path(pkg_info['iniPath'])
    orig_ini = ini_path.read_text(encoding='utf-8', errors='replace')

    logic_only = mode == 'logic'
    compiled = _compile_workshop_sections(
        root, spec, pkg_info, write_files=False, logic_only=logic_only, data_root=data_root
    )

    if logic_only:
        logic_id = str(spec.get('logicModId') or f"{pkg_info['modId']}_WorkshopLogic")
        logic_name = str(spec.get('logicModName') or f"{pkg_info['modName']} (Workshop Logic)")
        next_ini = _build_logic_mod_ini(logic_id, logic_name, compiled)
        diff_lines = list(
            difflib.unified_diff([], next_ini.splitlines(), fromfile='(new logic mod)', tofile='mod.ini', lineterm='')
        )
    else:
        next_ini = _build_next_ini(orig_ini, compiled, spec)
        diff_lines = list(
            difflib.unified_diff(orig_ini.splitlines(), next_ini.splitlines(), fromfile='mod.ini (before)', tofile='mod.ini (after)', lineterm='')
        )

    # Validate proposed INI + material edits in an isolated temp dir
    val_root = Path(tempfile.mkdtemp(prefix='ws_validate_'))
    created_junctions: list[Path] = []
    try:
        for sub in ('meshes', 'textures', 'skeletons', 'animations', 'assets'):
            src_sub = root / sub
            if not src_sub.is_dir():
                continue
            dst_sub = val_root / sub
            linked = False
            if sys.platform == 'win32':
                try:
                    create_mod_junction(dst_sub, src_sub)
                    created_junctions.append(dst_sub)
                    linked = True
                except (OSError, ValueError, NotImplementedError):
                    linked = False
            if not linked:
                try:
                    dst_sub.symlink_to(src_sub, target_is_directory=True)
                    linked = True
                except OSError:
                    pass
            if not linked:
                shutil.copytree(src_sub, dst_sub)
        (val_root / 'mod.ini').write_text(next_ini, encoding='utf-8')
        for rel, edits in compiled['materialFilePatches'].items():
            src_mat = root / rel
            dst_mat = val_root / rel
            dst_mat.parent.mkdir(parents=True, exist_ok=True)
            if src_mat.is_file():
                dst_mat.write_bytes(patch_effmat_bytes(src_mat.read_bytes(), edits))
        ini_check = check_ini_rules(val_root)
        mat_check = check_material_edits(val_root)
    finally:
        for jp in created_junctions:
            try:
                remove_mod_junction(jp)
            except OSError:
                pass
        shutil.rmtree(val_root, ignore_errors=True)

    errors: list[str] = []
    if ini_check.get('status') == 'fail':
        errors.extend(str(f) for f in (ini_check.get('failures') or ['INI rules validation failed']))
    if mat_check.get('status') == 'fail':
        for bad in mat_check.get('bad_keys') or []:
            errors.append(f"Unsupported EFFMAT keys in {bad.get('file')}: {', '.join(bad.get('keys') or [])}")

    return {
        'mode': mode,
        'valid': len(errors) == 0,
        'errors': errors,
        'warnings': compiled.get('warnings') or [],
        'iniCheck': ini_check,
        'materialCheck': mat_check,
        'diff': '\n'.join(diff_lines),
        'sectionCount': len(compiled['blocks']),
        'materialFilesPatched': sorted(compiled['materialFilePatches'].keys()),
        'estimatedVramMb': compiled['estimatedVramMb'],
    }


def apply_workshop_spec(
    pkg_dir: str | Path,
    spec: dict[str, Any],
    *,
    mode: str = 'inplace',
    target_dir: str | Path | None = None,
    backup_label: str = '',
    data_root: Path | None = None,
) -> dict[str, Any]:
    """Apply a Workshop spec in-place (with backup), to a copy, or as a standalone ``type=logic`` mod."""
    src_root = Path(pkg_dir).resolve()
    pkg_info = inspect_workshop_package(src_root)
    mode = (mode or 'inplace').strip().lower()

    if mode == 'logic':
        if not target_dir:
            logic_id = _slug(str(spec.get('logicModId') or f"{pkg_info['modId']}_WorkshopLogic"), 'WorkshopLogic')
            dst_root = src_root.parent / logic_id
        else:
            dst_root = Path(target_dir).resolve()
        dst_root.mkdir(parents=True, exist_ok=True)
        compiled = _compile_workshop_sections(
            dst_root, spec, pkg_info, write_files=True, logic_only=True, data_root=data_root
        )
        logic_id = str(spec.get('logicModId') or dst_root.name)
        logic_name = str(spec.get('logicModName') or f"{pkg_info['modName']} (Workshop Logic)")
        next_ini = _build_logic_mod_ini(logic_id, logic_name, compiled)
        (dst_root / 'mod.ini').write_text(next_ini, encoding='utf-8')
        (dst_root / WORKSHOP_STATE_FILE).write_text(
            json.dumps(spec, ensure_ascii=False, indent=2), encoding='utf-8'
        )
        ini_check = check_ini_rules(dst_root)
        return {
            'ok': ini_check.get('status') != 'fail',
            'mode': 'logic',
            'outputDir': str(dst_root),
            'iniCheck': ini_check,
            'writtenFiles': ['mod.ini'] + compiled['writtenFiles'],
            'estimatedVramMb': compiled['estimatedVramMb'],
        }

    if mode == 'copy':
        dst_root = Path(target_dir).resolve() if target_dir else (src_root.parent / f'{src_root.name}_workshop')
        if dst_root.exists():
            shutil.rmtree(dst_root)
        shutil.copytree(src_root, dst_root)
        work_root = dst_root
    else:
        work_root = src_root

    work_info = pkg_info if mode == 'inplace' else inspect_workshop_package(work_root)
    ini_path = Path(work_info['iniPath'])
    orig_ini = ini_path.read_text(encoding='utf-8', errors='replace')

    # Pre-plan touched paths for atomic backup snapshot when saving inplace
    dry = _compile_workshop_sections(
        work_root, spec, work_info, write_files=False, logic_only=False, data_root=data_root
    )
    backup_meta = None
    if mode == 'inplace':
        rel_ini = ini_path.relative_to(work_root).as_posix()
        touched = [rel_ini, WORKSHOP_STATE_FILE] + list(dry['materialFilePatches'].keys())
        backup_meta = create_backup_snapshot(work_root, backup_label or 'Workshop apply', touched)

    compiled = _compile_workshop_sections(
        work_root, spec, work_info, write_files=True, logic_only=False, data_root=data_root
    )

    for rel, edits in compiled['materialFilePatches'].items():
        mat_p = work_root / rel
        if mat_p.is_file():
            mat_p.write_bytes(patch_effmat_bytes(mat_p.read_bytes(), edits))

    next_ini = _build_next_ini(orig_ini, compiled, spec)
    ini_path.write_text(next_ini, encoding='utf-8')
    (work_root / WORKSHOP_STATE_FILE).write_text(
        json.dumps(spec, ensure_ascii=False, indent=2), encoding='utf-8'
    )

    ini_check = check_ini_rules(work_root)
    mat_check = check_material_edits(work_root)
    ok = ini_check.get('status') != 'fail' and mat_check.get('status') != 'fail'

    return {
        'ok': ok,
        'mode': mode,
        'outputDir': str(work_root),
        'backup': backup_meta,
        'warnings': compiled.get('warnings') or [],
        'iniCheck': ini_check,
        'materialCheck': mat_check,
        'writtenFiles': [ini_path.name] + list(compiled['materialFilePatches'].keys()) + compiled['writtenFiles'],
        'estimatedVramMb': compiled['estimatedVramMb'],
    }
