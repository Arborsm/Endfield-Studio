"""Reverse-import existing EFF Format 3 effects from ``mod.ini`` into an editable WorkshopSpec.

When a user opens an EFF mod that was authored manually or converted externally
(without ``.studio-workshop-state.json``), this module parses existing
``[Interact*]``, ``[Spring*]``, ``[Transition*]``, ``[ClothProfile*]``,
``[Collider*]``, ``[Audio*]``, and ``[Rule*]`` sections into Workshop's structured
spec so the user can inspect 3D Gizmos, edit parameters, and save back cleanly
without duplicating original INI sections.
"""
from __future__ import annotations

import re
from typing import Any

from studio.pipeline.efmi.ini_parser import IniSection


def _float(val: Any, default: float) -> float:
    try:
        return float(str(val).strip())
    except (TypeError, ValueError):
        return default


def _int(val: Any, default: int) -> int:
    try:
        return int(float(str(val).strip()))
    except (TypeError, ValueError):
        return default


def _bool(val: Any, default: bool = False) -> bool:
    s = str(val or '').strip().lower()
    if s in ('1', 'true', 'yes', 'on'):
        return True
    if s in ('0', 'false', 'no', 'off'):
        return False
    return default


def _vec3(val: Any, default: tuple[float, float, float] = (0.0, 0.0, 0.0)) -> list[float]:
    parts = [p.strip() for p in str(val or '').split(',') if p.strip()]
    if len(parts) >= 3:
        try:
            return [float(parts[0]), float(parts[1]), float(parts[2])]
        except ValueError:
            pass
    return [default[0], default[1], default[2]]


def _rgba_to_hex(val: Any, default: str = '#38bdf8') -> str:
    s = str(val or '').strip()
    if s.startswith('#') and len(s) in (4, 7):
        return s
    parts = [p.strip() for p in s.split(',') if p.strip()]
    if len(parts) >= 3:
        try:
            r, g, b = (max(0, min(255, int(round(float(parts[i]) * 255)))) for i in range(3))
            return f'#{r:02x}{g:02x}{b:02x}'
        except ValueError:
            pass
    return default


def _parse_kv_call_args(arg_str: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for token in re.split(r'\s*,\s*', arg_str.strip()):
        if '=' in token:
            k, v = token.split('=', 1)
            out[k.strip()] = v.strip().strip('"\'')
    return out


def _strip_prefix(name: str, prefix: str) -> str:
    return name[len(prefix):] if name.startswith(prefix) and len(name) > len(prefix) else name


def import_existing_effects_from_ini(
    sections: list[IniSection],
    parts_info: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Parse existing author-written EFF Format 3 effect sections into a WorkshopSpec dict.

    Returns ``None`` if no editable effect sections are present in ``mod.ini``.
    Records every imported INI section name in ``replacedOriginalSections`` so
    ``composer.py`` can cleanly replace them on save without creating duplicates.
    """
    imported_sections: set[str] = set()
    params_by_var: dict[str, IniSection] = {}
    for sec in sections:
        if sec.name.startswith('Parameter'):
            var = str(sec.kv.get('variable') or '').strip()
            if var:
                params_by_var[var] = sec

    # 1. [Interact*] + pull rules
    interacts_by_id: dict[str, dict[str, Any]] = {}
    for sec in sections:
        if not sec.name.startswith('Interact'):
            continue
        iid = _strip_prefix(sec.name, 'Interact')
        shape = str(sec.kv.get('shape') or 'sphere').strip().lower()
        if shape not in ('sphere', 'capsule'):
            shape = 'sphere'
        bone = str(sec.kv.get('bone') or sec.kv.get('bone_a') or 'Bip001_Head').strip()
        bone_b = str(sec.kv.get('bone_b') or '').strip()
        raw_key = str(sec.kv.get('key') or sec.kv.get('trigger') or '').strip()
        raw_cursor = str(sec.kv.get('cursor_mode') or '').strip().lower()
        if raw_cursor not in ('cursor', 'crosshair', 'any'):
            req_cur = str(sec.kv.get('require_cursor') or '').strip().lower()
            raw_cursor = 'cursor' if req_cur in ('1', 'true', 'yes') else ('any' if req_cur in ('0', 'false', 'no') else 'auto')
        raw_when = str(sec.kv.get('when') or '').strip()
        disable_in_combat = '!game.in_combat' in raw_when
        item: dict[str, Any] = {
            'id': iid,
            'label': str(sec.kv.get('label') or iid).strip(),
            'enabled': True,
            'scope': str(sec.kv.get('scope') or 'mod').strip().lower() or 'mod',
            'shape': shape,
            'bone': bone,
            'boneA': bone if shape == 'capsule' else '',
            'boneB': bone_b,
            'offset': _vec3(sec.kv.get('offset') or sec.kv.get('offset_a')),
            'offsetB': _vec3(sec.kv.get('offset_b')),
            'radius': _float(sec.kv.get('radius') or sec.kv.get('radius_a'), 0.12),
            'radiusB': _float(sec.kv.get('radius_b'), 0.10),
            'button': str(sec.kv.get('button') or 'left').strip().lower(),
            'triggerKey': raw_key,
            'cursorMode': raw_cursor,
            'allowIn': str(sec.kv.get('allow_in') or 'world, ui').strip(),
            'blockOverUi': str(sec.kv.get('block_over_ui') or 'false').strip().lower(),
            'maxHitDistance': _float(sec.kv.get('max_hit_distance'), 12.0),
            'dragSensitivity': _float(sec.kv.get('drag_sensitivity'), 1.0),
            'modifierMatch': str(sec.kv.get('modifier_match') or 'auto').strip().lower(),
            'disableInCombat': disable_in_combat,
            'capture': str(sec.kv.get('capture') or 'drag').strip().lower(),
            'dragSpace': str(sec.kv.get('drag_space') or 'actor').strip().lower(),
            'maxDistance': _float(sec.kv.get('max_distance'), 0.18),
            'springStiffness': _float(sec.kv.get('spring_stiffness'), 140.0),
            'springDamping': _float(sec.kv.get('spring_damping'), 16.0),
            'strokeDecay': _float(sec.kv.get('stroke_decay'), 1.0),
            'pullEnabled': False,
            'pullTargetBone': bone,
            'pullMode': 'rotate',
            'pullMaxAngle': 24.0,
            'pullMaxTranslate': 0.06,
            'pullWeight': 1.0,
        }
        interacts_by_id[iid] = item
        imported_sections.add(sec.name)

    # 2. [Spring*]
    springs: list[dict[str, Any]] = []
    for sec in sections:
        if not sec.name.startswith('Spring'):
            continue
        sid = _strip_prefix(sec.name, 'Spring')
        var = str(sec.kv.get('variable') or f'$ws_spring_{sid.lower()}').strip()
        springs.append({
            'id': sid,
            'variable': var,
            'label': str(sec.kv.get('label') or sid).strip(),
            'enabled': True,
            'input': str(sec.kv.get('input') or '0').strip(),
            'stiffness': _float(sec.kv.get('stiffness'), 90.0),
            'damping': _float(sec.kv.get('damping'), 14.0),
            'initial': _float(sec.kv.get('initial'), 0.0),
            'min': _float(sec.kv.get('min'), 0.0),
            'max': _float(sec.kv.get('max'), 1.0),
        })
        imported_sections.add(sec.name)

    # 3. [Transition*] -> dissolve
    dissolve: dict[str, Any] = {
        'enabled': False,
        'seconds': 0.72,
        'edgeColor': '#38bdf8',
        'edgeWidth': 0.08,
        'edgeIntensity': 3.5,
        'sweepAxis': [0, -1, 0],
        'keyboardOnly': False,
    }
    for sec in sections:
        if not sec.name.startswith('Transition'):
            continue
        dissolve = {
            'enabled': True,
            'seconds': _float(sec.kv.get('seconds') or sec.kv.get('duration'), 0.72),
            'edgeColor': _rgba_to_hex(sec.kv.get('edge_color') or sec.kv.get('color'), '#38bdf8'),
            'edgeWidth': _float(sec.kv.get('edge_width'), 0.08),
            'edgeIntensity': _float(sec.kv.get('edge_intensity'), 3.5),
            'sweepAxis': _vec3(sec.kv.get('sweep_axis'), (0.0, -1.0, 0.0)),
            'keyboardOnly': _bool(sec.kv.get('keyboard_only'), False),
        }
        imported_sections.add(sec.name)
        break

    # 4. [Collider*]
    colliders: list[dict[str, Any]] = []
    for sec in sections:
        if not sec.name.startswith('Collider'):
            continue
        cid = _strip_prefix(sec.name, 'Collider')
        shape = str(sec.kv.get('shape') or 'capsule').strip().lower()
        if shape not in ('sphere', 'capsule'):
            shape = 'capsule'
        colliders.append({
            'id': cid,
            'group': str(sec.kv.get('group') or 'body').strip(),
            'enabled': True,
            'shape': shape,
            'bone': str(sec.kv.get('bone') or '').strip(),
            'boneA': str(sec.kv.get('bone_a') or sec.kv.get('bone') or '').strip(),
            'boneB': str(sec.kv.get('bone_b') or '').strip(),
            'radius': _float(sec.kv.get('radius') or sec.kv.get('radius_a'), 0.09),
            'radiusA': _float(sec.kv.get('radius_a') or sec.kv.get('radius'), 0.09),
            'radiusB': _float(sec.kv.get('radius_b') or sec.kv.get('radius_a'), 0.075),
            'extendA': _float(sec.kv.get('extend_a'), 0.0),
            'extendB': _float(sec.kv.get('extend_b'), 0.0),
        })
        imported_sections.add(sec.name)

    # 5. [ClothProfile*]
    cloth_by_id: dict[str, dict[str, Any]] = {}
    for sec in sections:
        if not sec.name.startswith('ClothProfile'):
            continue
        pid = _strip_prefix(sec.name, 'ClothProfile')
        cloth_by_id[pid] = {
            'id': pid,
            'label': str(sec.kv.get('label') or pid).strip(),
            'enabled': True,
            'scope': str(sec.kv.get('scope') or 'global').strip().lower() or 'global',
            'matchBones': [],
            'gravity': _float(sec.kv.get('gravity'), 0.2),
            'damping': _float(sec.kv.get('damping'), 0.18),
            'worldInertia': _float(sec.kv.get('world_inertia'), 0.35),
            'previewWorldInertia': _float(sec.kv.get('preview_world_inertia'), 0.45),
            'localInertia': _float(sec.kv.get('local_inertia'), 0.65),
            'angleRestoration': _float(sec.kv.get('angle_restoration'), 0.55),
            'angleLimit': _float(sec.kv.get('angle_limit'), 32.0),
            'maxDistance': _float(sec.kv.get('max_distance'), 0.04),
            'chain': _bool(sec.kv.get('chain'), True),
            'chainDepth': _int(sec.kv.get('chain_depth'), 2),
        }
        imported_sections.add(sec.name)

    # 6. [Audio*]
    audios_by_id: dict[str, dict[str, Any]] = {}
    for sec in sections:
        if not sec.name.startswith('Audio'):
            continue
        aid = _strip_prefix(sec.name, 'Audio')
        audios_by_id[aid] = {
            'id': aid,
            'enabled': True,
            'sourcePath': str(sec.kv.get('path') or sec.kv.get('file') or '').replace('\\', '/').strip(),
            'channel': str(sec.kv.get('channel') or 'sfx').strip().lower(),
            'playMode': str(sec.kv.get('play_mode') or 'oneshot').strip().lower(),
            'volume': _float(sec.kv.get('volume'), 0.85),
            'pitch': _float(sec.kv.get('pitch'), 1.0),
            'pitchJitter': _float(sec.kv.get('pitch_jitter'), 0.05),
            'cooldown': _float(sec.kv.get('cooldown'), 0.15),
            'spatial': str(sec.kv.get('spatial') or 'actor').strip().lower(),
            'duckBgm': _float(sec.kv.get('duck_bgm'), 0.0),
            'inStory': str(sec.kv.get('in_story') or 'allow').strip().lower(),
            'inMenu': str(sec.kv.get('in_menu') or 'allow').strip().lower(),
            'trigger': 'interact.press',
            'triggerTarget': '',
        }
        imported_sections.add(sec.name)

    # 7. Parse [Rule*] for pull, look_at, face, weather, cloth_profile, audio.play, and live sliders
    look_ats: list[dict[str, Any]] = []
    face_rules: list[dict[str, Any]] = []
    weather: dict[str, Any] = {'enabled': False, 'wetness': 0.0, 'rain': 0.0, 'snow': 0.0}
    mat_overrides_by_part: dict[str, dict[str, Any]] = {}
    parts_by_id = {p['id']: p for p in parts_info}

    for sec in sections:
        if not sec.name.startswith('Rule'):
            continue
        target = str(sec.kv.get('target') or '').strip()
        do_val = str(sec.kv.get('do') or '').strip()
        when_val = str(sec.kv.get('when') or '').strip()
        match_val = str(sec.kv.get('match') or '').strip()
        if not do_val:
            continue

        # 7a. pull(interact=..., ...)
        m_pull = re.search(r'pull\s*\(([^)]+)\)', do_val)
        if m_pull:
            args = _parse_kv_call_args(m_pull.group(1))
            ref = args.get('interact') or ''
            if ref in interacts_by_id:
                it = interacts_by_id[ref]
                it['pullEnabled'] = True
                if match_val:
                    first_bone = match_val.split(',')[0].strip().replace('**/', '')
                    it['pullTargetBone'] = first_bone or it['bone']
                if args.get('mode') in ('rotate', 'translate', 'both'):
                    it['pullMode'] = args['mode']
                if 'max_angle' in args:
                    it['pullMaxAngle'] = _float(args['max_angle'], it['pullMaxAngle'])
                if 'max_translate' in args:
                    it['pullMaxTranslate'] = _float(args['max_translate'], it['pullMaxTranslate'])
                if 'weight' in args:
                    it['pullWeight'] = _float(args['weight'], it['pullWeight'])
                imported_sections.add(sec.name)
                continue

        # 7b. look_at(...)
        m_la = re.search(r'look_at\s*\(([^)]+)\)', do_val)
        if m_la:
            args = _parse_kv_call_args(m_la.group(1))
            bone_match = match_val.split(',')[0].strip().replace('**/', '') if match_val else 'Bip001_Head'
            look_ats.append({
                'id': _strip_prefix(sec.name, 'Rule'),
                'label': str(sec.kv.get('label') or _strip_prefix(sec.name, 'Rule')).strip(),
                'enabled': True,
                'scope': str(sec.kv.get('scope') or 'mod').strip().lower() or 'mod',
                'targetBone': bone_match or 'Bip001_Head',
                'source': args.get('source', 'mouse'),
                'smoothing': _float(args.get('smoothing'), 0.18),
                'distance': _float(args.get('distance'), 1.8),
                'maxAngle': _float(args.get('max_angle'), 25.0),
                'weight': _float(args.get('weight'), 0.65),
            })
            imported_sections.add(sec.name)
            continue

        # 7c. Face expression rule (target=game.character.face)
        if target == 'game.character.face':
            m_face = re.search(r'(channel|expression)\s*=\s*([^\s,\n]+)', do_val)
            m_wt = re.search(r'weight\s*=\s*([^\n]+)', do_val)
            ch = m_face.group(2).strip('"\'') if (m_face and m_face.group(1) == 'channel') else ''
            expr = m_face.group(2).strip('"\'') if (m_face and m_face.group(1) == 'expression') else ''
            if ch or expr:
                face_rules.append({
                    'id': _strip_prefix(sec.name, 'Rule'),
                    'enabled': True,
                    'scope': str(sec.kv.get('scope') or 'mod').strip().lower() or 'mod',
                    'channel': ch or 'eye_happy_m_ctrl',
                    'expression': expr,
                    'mode': 'override',
                    'weightExpr': (m_wt.group(1).strip() if m_wt else '1.0'),
                    'when': when_val or 'true',
                })
                imported_sections.add(sec.name)
                continue

        # 7d. Surface weather per_draw
        m_weather = re.search(r'per_draw\.character_(wetness|rain|snow)\s*=\s*([^\s\n]+)', do_val)
        if m_weather:
            kind = m_weather.group(1)
            rhs = m_weather.group(2).strip()
            val = _float(rhs, -1.0)
            if val < 0 and rhs in params_by_var:
                val = _float(params_by_var[rhs].kv.get('default'), 0.6)
                imported_sections.add(params_by_var[rhs].name)
            weather['enabled'] = True
            weather[kind] = max(0.0, min(1.0, val if val >= 0 else 0.6))
            imported_sections.add(sec.name)
            continue

        # 7e. ClothProfile rule binding
        m_cp = re.search(r'cloth_profile\s*\(\s*([^)]+)\s*\)', do_val)
        if m_cp:
            args = _parse_kv_call_args(m_cp.group(1))
            ref = args.get('profile') or m_cp.group(1).strip().strip('"\'')
            ref_id = _strip_prefix(ref, 'ClothProfile')
            if ref_id in cloth_by_id:
                bones = [b.strip() for b in match_val.split(',') if b.strip()]
                if bones:
                    cloth_by_id[ref_id]['matchBones'] = bones
                imported_sections.add(sec.name)
                continue

        # 7f. Audio play trigger rule
        m_aud = re.search(r'audio\.play\s*\(\s*([^)]+)\s*\)', do_val)
        if m_aud:
            ref = m_aud.group(1).strip().strip('"\'').split(',')[0].strip()
            ref_id = _strip_prefix(ref, 'Audio')
            if ref_id in audios_by_id:
                if 'interact.' in when_val:
                    m_tr = re.search(r'interact\.([A-Za-z0-9_]+)\.(pressed|released|stroke)', when_val)
                    if m_tr:
                        audios_by_id[ref_id]['trigger'] = (
                            'interact.release' if m_tr.group(2) == 'released' else 'interact.press'
                        )
                        audios_by_id[ref_id]['triggerTarget'] = m_tr.group(1)
                elif 'game.in_combat' in when_val:
                    audios_by_id[ref_id]['trigger'] = 'game.in_combat'
                    audios_by_id[ref_id]['triggerTarget'] = ''
                elif target.startswith('Part'):
                    audios_by_id[ref_id]['trigger'] = 'part.visibility.changed'
                    audios_by_id[ref_id]['triggerTarget'] = target
                imported_sections.add(sec.name)
                continue

        # 7g. Live material float slider rule: target=PartX.material_slots[0], do=target.material.float._Prop = $var
        m_mat_f = re.match(r'^target\.material\.float\.([A-Za-z0-9_]+)\s*=\s*(\$[A-Za-z0-9_]+)$', do_val)
        if m_mat_f and '.material_slots' in target:
            prop, var_name = m_mat_f.group(1), m_mat_f.group(2)
            part_id = target.split('.material_slots', 1)[0].strip()
            psec = params_by_var.get(var_name)
            if psec and part_id in parts_by_id:
                ov = mat_overrides_by_part.setdefault(part_id, {
                    'partId': part_id,
                    'materialId': parts_by_id[part_id].get('materialId', ''),
                    'staticEdits': {},
                    'liveControls': [],
                })
                ov['liveControls'].append({
                    'id': _strip_prefix(sec.name, 'Rule'),
                    'property': prop,
                    'kind': 'float',
                    'label': str(psec.kv.get('label') or prop).strip(),
                    'min': _float(psec.kv.get('min'), 0.0),
                    'max': _float(psec.kv.get('max'), 2.0),
                    'default': _float(psec.kv.get('default'), 1.0),
                })
                imported_sections.add(sec.name)
                imported_sections.add(psec.name)

    has_any = any([
        interacts_by_id,
        look_ats,
        springs,
        face_rules,
        dissolve['enabled'],
        weather['enabled'],
        cloth_by_id,
        colliders,
        audios_by_id,
        mat_overrides_by_part,
    ])
    if not has_any:
        return None

    return {
        'version': 1,
        'materialOverrides': list(mat_overrides_by_part.values()),
        'glowFlows': [],
        'interacts': list(interacts_by_id.values()),
        'lookAts': look_ats,
        'springs': springs,
        'faceRules': face_rules,
        'dissolve': dissolve,
        'weather': weather,
        'physicsProfiles': list(cloth_by_id.values()),
        'colliders': colliders,
        'audioLinks': list(audios_by_id.values()),
        'switchEdits': [],
        'replacedOriginalSections': sorted(imported_sections),
    }
