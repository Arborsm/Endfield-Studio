"""Smart bone auto-detection and built-in one-click Workshop recipes (presets)."""
from __future__ import annotations

import re
from typing import Any, Sequence


def _leaf(bone_path: str) -> str:
    return bone_path.replace('\\', '/').rsplit('/', 1)[-1]


def _pick_bone(bones: Sequence[str], patterns: Sequence[str]) -> str | None:
    for pat in patterns:
        rx = re.compile(pat, re.IGNORECASE)
        for b in bones:
            if rx.search(_leaf(b)):
                return b
    return None


def _pick_pair(
    bones: Sequence[str],
    left_pats: Sequence[str],
    right_pats: Sequence[str],
) -> tuple[str | None, str | None]:
    return _pick_bone(bones, left_pats), _pick_bone(bones, right_pats)


def detect_character_bones(bones: Sequence[str]) -> dict[str, Any]:
    """Identify standard character landmarks from exported EFF skeleton paths."""
    head = _pick_bone(bones, [r'^bip001[_\s]*head$', r'^head$', r'head(?:_0?1)?(?:_jnt)?$'])
    neck = _pick_bone(bones, [r'^bip001[_\s]*neck', r'^neck$', r'neck(?:_0?1)?(?:_jnt)?$'])
    spine2 = _pick_bone(bones, [r'^bip001[_\s]*spine2$', r'spine_?0?2', r'upper_?chest', r'chest'])
    spine1 = _pick_bone(bones, [r'^bip001[_\s]*spine1$', r'spine_?0?1', r'^bip001[_\s]*spine$'])
    pelvis = _pick_bone(bones, [r'^bip001[_\s]*pelvis$', r'pelvis', r'^hips$'])
    chest_l, chest_r = _pick_pair(
        bones,
        [
            r'(?:xiong|breast|boob|bust|mune).*_l(?:_|$|\d)',
            r'(?:^|_)l_(?:xiong|breast|boob|bust|mune)',
            r'left.*(?:breast|chest|boob)',
            r'breast.*_l',
        ],
        [
            r'(?:xiong|breast|boob|bust|mune).*_r(?:_|$|\d)',
            r'(?:^|_)r_(?:xiong|breast|boob|bust|mune)',
            r'right.*(?:breast|chest|boob)',
            r'breast.*_r',
        ],
    )
    clavicle_l, clavicle_r = _pick_pair(
        bones,
        [r'^bip001[_\s]*l[_\s]*clavicle$', r'l_clavicle', r'clavicle_l', r'left.*clavicle'],
        [r'^bip001[_\s]*r[_\s]*clavicle$', r'r_clavicle', r'clavicle_r', r'right.*clavicle'],
    )
    upper_arm_l, upper_arm_r = _pick_pair(
        bones,
        [r'^bip001[_\s]*l[_\s]*upperarm$', r'l_upperarm', r'upperarm_l', r'l_uparm', r'left.*upper.*arm'],
        [r'^bip001[_\s]*r[_\s]*upperarm$', r'r_upperarm', r'upperarm_r', r'r_uparm', r'right.*upper.*arm'],
    )
    forearm_l, forearm_r = _pick_pair(
        bones,
        [r'^bip001[_\s]*l[_\s]*forearm$', r'l_forearm', r'forearm_l', r'left.*forearm'],
        [r'^bip001[_\s]*r[_\s]*forearm$', r'r_forearm', r'forearm_r', r'right.*forearm'],
    )
    thigh_l, thigh_r = _pick_pair(
        bones,
        [r'^bip001[_\s]*l[_\s]*thigh$', r'l_thigh', r'thigh_l', r'left.*thigh'],
        [r'^bip001[_\s]*r[_\s]*thigh$', r'r_thigh', r'thigh_r', r'right.*thigh'],
    )
    calf_l, calf_r = _pick_pair(
        bones,
        [r'^bip001[_\s]*l[_\s]*calf$', r'l_calf', r'calf_l', r'left.*calf'],
        [r'^bip001[_\s]*r[_\s]*calf$', r'r_calf', r'calf_r', r'right.*calf'],
    )
    foot_l, foot_r = _pick_pair(
        bones,
        [r'^bip001[_\s]*l[_\s]*foot$', r'l_foot', r'foot_l', r'left.*foot'],
        [r'^bip001[_\s]*r[_\s]*foot$', r'r_foot', r'foot_r', r'right.*foot'],
    )
    hand_l, hand_r = _pick_pair(
        bones,
        [r'^bip001[_\s]*l[_\s]*hand$', r'l_hand', r'hand_l'],
        [r'^bip001[_\s]*r[_\s]*hand$', r'r_hand', r'hand_r'],
    )
    hair_bones = [b for b in bones if re.search(r'hair|pony|braid|twintail', _leaf(b), re.IGNORECASE)][:12]
    skirt_bones = [b for b in bones if re.search(r'skirt|dress|coat|cape|ribbon', _leaf(b), re.IGNORECASE)][:12]
    sleeve_bones = [b for b in bones if re.search(r'sleeve|xiuzi|cuff', _leaf(b), re.IGNORECASE)][:12]
    return {
        'head': head,
        'neck': neck,
        'spine2': spine2,
        'spine1': spine1,
        'pelvis': pelvis,
        'chestL': chest_l,
        'chestR': chest_r,
        'clavicleL': clavicle_l,
        'clavicleR': clavicle_r,
        'upperArmL': upper_arm_l,
        'upperArmR': upper_arm_r,
        'forearmL': forearm_l,
        'forearmR': forearm_r,
        'thighL': thigh_l,
        'thighR': thigh_r,
        'calfL': calf_l,
        'calfR': calf_r,
        'footL': foot_l,
        'footR': foot_r,
        'handL': hand_l,
        'handR': hand_r,
        'hair': hair_bones,
        'skirt': skirt_bones,
        'sleeve': sleeve_bones,
    }


def list_workshop_presets(bones: Sequence[str] | None = None, selected_part: str = '') -> list[dict[str, Any]]:
    """Return built-in one-click Workshop recipes pre-populated for the active character."""
    lm = detect_character_bones(bones or [])
    has_head = bool(lm['head'])
    has_chest = bool(lm['chestL'] and lm['chestR'])
    has_legs = bool(lm['thighL'] and lm['calfL'] and lm['thighR'] and lm['calfR'])

    spine_fallback = _leaf(lm['spine2']) if lm['spine2'] else 'Bip001_Spine2'
    head = _leaf(lm['head']) if lm['head'] else 'Bip001_Head'
    neck = _leaf(lm['neck']) if lm['neck'] else 'Bip001_Neck'
    chest_l = _leaf(lm['chestL']) if lm['chestL'] else spine_fallback
    chest_r = _leaf(lm['chestR']) if lm['chestR'] else spine_fallback
    thigh_l = _leaf(lm['thighL']) if lm['thighL'] else 'Bip001_L_Thigh'
    calf_l = _leaf(lm['calfL']) if lm['calfL'] else 'Bip001_L_Calf'
    thigh_r = _leaf(lm['thighR']) if lm['thighR'] else 'Bip001_R_Thigh'
    calf_r = _leaf(lm['calfR']) if lm['calfR'] else 'Bip001_R_Calf'

    return [
        {
            'id': 'neon_rainbow_glow',
            'category': 'glow',
            'logicCompatible': False,
            'titleKey': 'workshop.preset.neonRainbow.title',
            'descKey': 'workshop.preset.neonRainbow.desc',
            'tags': ['EFF v3', '0 MB VRAM'],
            'patch': {
                'glowFlows': [{
                    'id': 'NeonRainbow',
                    'label': '霓虹彩虹流光',
                    'mode': 'v3_track',
                    'partId': selected_part,
                    'duration': 4.0,
                    'steps': 32,
                    'sampleRate': 60,
                    'resolution': 1024,
                    'direction': 'horizontal',
                    'brightnessMin': 1.2,
                    'brightnessMax': 2.6,
                    'toggleKey': 'CTRL+SHIFT+9',
                    'stops': [
                        {'pos': 0.0, 'color': '#ff2a85'},
                        {'pos': 0.33, 'color': '#00e5ff'},
                        {'pos': 0.66, 'color': '#a855f7'},
                    ],
                }],
            },
        },
        {
            'id': 'directional_sweep_glow',
            'category': 'glow',
            'logicCompatible': False,
            'titleKey': 'workshop.preset.directionalSweep.title',
            'descKey': 'workshop.preset.directionalSweep.desc',
            'tags': ['Scheme A', 'Flipbook'],
            'patch': {
                'glowFlows': [{
                    'id': 'SweepFlow',
                    'label': '纹身方向流光',
                    'mode': 'flipbook_a',
                    'partId': selected_part,
                    'duration': 3.0,
                    'steps': 24,
                    'sampleRate': 60,
                    'resolution': 1024,
                    'direction': 'horizontal',
                    'brightnessMin': 0.8,
                    'brightnessMax': 2.2,
                    'toggleKey': 'CTRL+SHIFT+8',
                    'stops': [
                        {'pos': 0.0, 'color': '#1d4ed8'},
                        {'pos': 0.5, 'color': '#38bdf8'},
                        {'pos': 0.85, 'color': '#e0f2fe'},
                    ],
                }],
            },
        },
        {
            'id': 'ring_unidirectional_glow',
            'category': 'glow',
            'logicCompatible': False,
            'titleKey': 'workshop.preset.ringGlow.title',
            'descKey': 'workshop.preset.ringGlow.desc',
            'tags': ['Scheme B', 'UV Ring'],
            'patch': {
                'glowFlows': [{
                    'id': 'RingFlow',
                    'label': '环形单向流光',
                    'mode': 'geometry_b',
                    'partId': selected_part,
                    'duration': 2.0,
                    'steps': 32,
                    'sampleRate': 120,
                    'resolution': 1024,
                    'direction': 'ring',
                    'brightnessMin': 0.2,
                    'brightnessMax': 2.5,
                    'toggleKey': 'CTRL+SHIFT+6',
                    'stops': [
                        {'pos': 0.0, 'color': '#0a29d9'},
                        {'pos': 0.7, 'color': '#38bdf8'},
                        {'pos': 0.95, 'color': '#e0f7ff'},
                    ],
                }],
            },
        },
        {
            'id': 'head_pat_suite',
            'category': 'interact',
            'logicCompatible': True,
            'matchedBones': [head] if has_head else [],
            'warning': '' if has_head else f'Fallback bone: {head}',
            'titleKey': 'workshop.preset.headPat.title',
            'descKey': 'workshop.preset.headPat.desc',
            'tags': ['Interact', 'Spring', 'Face'],
            'patch': {
                'interacts': [{
                    'id': 'HeadPat',
                    'label': '摸头交互',
                    'scope': 'mod',
                    'shape': 'sphere',
                    'bone': head,
                    'offset': [0.03, 0.0, 0.0],
                    'radius': 0.13,
                    'button': 'left',
                    'capture': 'drag',
                    'dragSpace': 'actor',
                    'maxDistance': 0.18,
                    'springStiffness': 140,
                    'springDamping': 16,
                    'strokeDecay': 0.8,
                    'pullEnabled': True,
                    'pullTargetBone': head,
                    'pullChainRoot': neck,
                    'pullMode': 'rotate',
                    'pullMaxAngle': 18,
                    'pullMaxTranslate': 0.05,
                    'pullWeight': 0.85,
                }],
                'springs': [{
                    'id': 'HeadPatSmile',
                    'variable': '$ws_pat_smile',
                    'label': '摸头开心度',
                    'input': 'smoothstep(0.04, 0.45, interact.HeadPat.stroke)',
                    'stiffness': 80,
                    'damping': 14,
                    'initial': 0.0,
                    'min': 0.0,
                    'max': 1.0,
                }],
                'faceRules': [{
                    'id': 'HeadPatExpression',
                    'channel': 'eye_happy_m_ctrl',
                    'expression': '',
                    'mode': 'override',
                    'weightExpr': '$ws_pat_smile',
                    'when': '$ws_pat_smile > 0.02',
                }],
            },
        },
        {
            'id': 'chest_drag_physics',
            'category': 'interact',
            'logicCompatible': True,
            'matchedBones': [chest_l, chest_r] if has_chest else [],
            'warning': '' if has_chest else f'No dedicated breast bones found; using {spine_fallback} (edit bone in 3D Interact)',
            'titleKey': 'workshop.preset.chestDrag.title',
            'descKey': 'workshop.preset.chestDrag.desc',
            'tags': ['3D Pull', 'ClothProfile'],
            'patch': {
                'interacts': [
                    {
                        'id': 'ChestL',
                        'label': '左胸拖拽',
                        'scope': 'mod',
                        'shape': 'sphere',
                        'bone': chest_l,
                        'offset': [0.065, 0.0, 0.0] if has_chest else [0.04, 0.08, 0.07],
                        'radius': 0.068,
                        'button': 'left',
                        'capture': 'drag',
                        'dragSpace': 'actor',
                        'maxDistance': 0.12,
                        'springStiffness': 150,
                        'springDamping': 14,
                        'strokeDecay': 1.0,
                        'pullEnabled': True,
                        'pullTargetBone': chest_l,
                        'pullMode': 'both',
                        'pullMaxAngle': 24,
                        'pullMaxTranslate': 0.06,
                        'pullWeight': 1.0,
                    },
                    {
                        'id': 'ChestR',
                        'label': '右胸拖拽',
                        'scope': 'mod',
                        'shape': 'sphere',
                        'bone': chest_r,
                        'offset': [0.065, 0.0, 0.0] if has_chest else [0.04, 0.08, -0.07],
                        'radius': 0.068,
                        'button': 'left',
                        'capture': 'drag',
                        'dragSpace': 'actor',
                        'maxDistance': 0.12,
                        'springStiffness': 150,
                        'springDamping': 14,
                        'strokeDecay': 1.0,
                        'pullEnabled': True,
                        'pullTargetBone': chest_r,
                        'pullMode': 'both',
                        'pullMaxAngle': 24,
                        'pullMaxTranslate': 0.06,
                        'pullWeight': 1.0,
                    },
                ],
                'physicsProfiles': [{
                    'id': 'SecondaryChest',
                    'label': '胸部附加物理',
                    'scope': 'mod',
                    'matchBones': [f'**/{chest_l}', f'**/{chest_r}'],
                    'gravity': 0.2,
                    'damping': 0.18,
                    'worldInertia': 0.35,
                    'previewWorldInertia': 0.45,
                    'localInertia': 0.65,
                    'angleRestoration': 0.6,
                    'angleLimit': 32,
                    'maxDistance': 0.035,
                    'chain': True,
                    'chainDepth': 2,
                }],
            },
        },
        {
            'id': 'look_at_cursor',
            'category': 'interact',
            'logicCompatible': True,
            'matchedBones': [head] if has_head else [],
            'warning': '' if has_head else f'Fallback bone: {head}',
            'titleKey': 'workshop.preset.lookAt.title',
            'descKey': 'workshop.preset.lookAt.desc',
            'tags': ['LookAt', 'Live Preview'],
            'patch': {
                'lookAts': [{
                    'id': 'HeadLookMouse',
                    'label': '视线跟随鼠标',
                    'scope': 'mod',
                    'targetBone': head,
                    'source': 'mouse',
                    'smoothing': 0.18,
                    'distance': 1.8,
                    'maxAngle': 25,
                    'weight': 0.7,
                }],
            },
        },
        {
            'id': 'cyber_dissolve',
            'category': 'surface',
            'logicCompatible': True,
            'titleKey': 'workshop.preset.cyberDissolve.title',
            'descKey': 'workshop.preset.cyberDissolve.desc',
            'tags': ['Transition', 'F10'],
            'patch': {
                'dissolve': {
                    'enabled': True,
                    'scope': 'mod',
                    'seconds': 0.88,
                    'edgeWidth': 0.08,
                    'edgeColor': '#008cff',
                    'edgeIntensity': 3.5,
                    'sweepAxis': [0.0, -1.0, 0.0],
                    'keyboardOnly': False,
                },
            },
        },
        {
            'id': 'rain_water_streaks',
            'category': 'surface',
            'logicCompatible': True,
            'titleKey': 'workshop.preset.rainStreaks.title',
            'descKey': 'workshop.preset.rainStreaks.desc',
            'tags': ['Weather', 'Wetness'],
            'patch': {
                'weather': {
                    'enabled': True,
                    'scope': 'mod',
                    'wetness': 0.8,
                    'rain': 0.9,
                    'snow': 0.0,
                    'bodyWaterStreaks': True,
                    'streakLevel': 1,
                },
            },
        },
        {
            'id': 'sheer_transparent',
            'category': 'material',
            'logicCompatible': False,
            'titleKey': 'workshop.preset.sheerTransparent.title',
            'descKey': 'workshop.preset.sheerTransparent.desc',
            'tags': ['Dither', 'Opacity', 'Ins Slider'],
            'patch': {
                'materialOverrides': [{
                    'partId': selected_part,
                    'materialId': '',
                    'staticEdits': {
                        'float._EnableDither': '1',
                        'float._DitherTransparentAlpha': '0.48',
                    },
                    'liveControls': [{
                        'id': 'SheerAlpha',
                        'property': '_DitherTransparentAlpha',
                        'kind': 'float',
                        'label': '部件不透明度',
                        'min': 0.05,
                        'max': 1.0,
                        'default': 0.48,
                    }],
                }],
            },
        },
        {
            'id': 'steady_breath_glow',
            'category': 'material',
            'logicCompatible': False,
            'titleKey': 'workshop.preset.steadyGlow.title',
            'descKey': 'workshop.preset.steadyGlow.desc',
            'tags': ['Emission', 'Breath', 'Ins Slider'],
            'patch': {
                'materialOverrides': [{
                    'partId': selected_part,
                    'materialId': '',
                    'staticEdits': {
                        'keyword._EMISSION': 'true',
                        'float._UseEmission': '1',
                        'color._EmissionColor': '0.220, 0.741, 0.973, 1',
                        'float._EmissionBrightness': '2.200',
                        'float._EmissionAlphaBrightBreath': '1',
                        'float._EmissionAlphaBrightBreathSpeed': '1.500',
                        'float._EmissionAlphaBrightBreathScaleMin': '0.450',
                        'float._EmissionAlphaBrightBreathScaleMax': '1.250',
                    },
                    'liveControls': [{
                        'id': 'SteadyGlowBright',
                        'property': '_EmissionBrightness',
                        'kind': 'float',
                        'label': '自发光亮度',
                        'min': 0.0,
                        'max': 6.0,
                        'default': 2.2,
                    }],
                }],
            },
        },
        {
            'id': 'fresnel_rim_glow',
            'category': 'material',
            'logicCompatible': False,
            'titleKey': 'workshop.preset.fresnelRim.title',
            'descKey': 'workshop.preset.fresnelRim.desc',
            'tags': ['Fresnel', 'Rim Glow'],
            'patch': {
                'materialOverrides': [{
                    'partId': selected_part,
                    'materialId': '',
                    'staticEdits': {
                        'keyword._STYLIZED_FRESNEL': 'true',
                        'float._EnableStylizedFresnel': '1',
                        'color._StylizedFresnelColor': '0.376, 0.647, 0.980, 1',
                        'float._StylizedFresnelAmount': '4.000',
                        'float._StylizedFresnelPow': '2.200',
                    },
                    'liveControls': [],
                }],
            },
        },
        {
            'id': 'glossy_latex_stocking',
            'category': 'material',
            'logicCompatible': False,
            'titleKey': 'workshop.preset.glossyLatex.title',
            'descKey': 'workshop.preset.glossyLatex.desc',
            'tags': ['Gloss', 'Silk / Latex', 'Ins Slider'],
            'patch': {
                'materialOverrides': [{
                    'partId': selected_part,
                    'materialId': '',
                    'staticEdits': {
                        'float._Smoothness': '0.880',
                        'float._Metallic': '0.140',
                    },
                    'liveControls': [{
                        'id': 'GlossySmoothness',
                        'property': '_Smoothness',
                        'kind': 'float',
                        'label': '油亮光滑度',
                        'min': 0.1,
                        'max': 0.98,
                        'default': 0.88,
                    }],
                }],
            },
        },
        {
            'id': 'metallic_armor',
            'category': 'material',
            'logicCompatible': False,
            'titleKey': 'workshop.preset.metallicArmor.title',
            'descKey': 'workshop.preset.metallicArmor.desc',
            'tags': ['Metallic', 'Armor', 'Ins Slider'],
            'patch': {
                'materialOverrides': [{
                    'partId': selected_part,
                    'materialId': '',
                    'staticEdits': {
                        'float._Metallic': '0.820',
                        'float._Smoothness': '0.780',
                    },
                    'liveControls': [{
                        'id': 'ArmorMetallic',
                        'property': '_Metallic',
                        'kind': 'float',
                        'label': '金属质感',
                        'min': 0.0,
                        'max': 1.0,
                        'default': 0.82,
                    }],
                }],
            },
        },
        {
            'id': 'matte_velvet',
            'category': 'material',
            'logicCompatible': False,
            'titleKey': 'workshop.preset.matteVelvet.title',
            'descKey': 'workshop.preset.matteVelvet.desc',
            'tags': ['Matte', 'Velvet'],
            'patch': {
                'materialOverrides': [{
                    'partId': selected_part,
                    'materialId': '',
                    'staticEdits': {
                        'float._Smoothness': '0.180',
                        'float._Metallic': '0.000',
                    },
                    'liveControls': [],
                }],
            },
        },
        {
            'id': 'leg_colliders',
            'category': 'physics',
            'logicCompatible': True,
            'matchedBones': [thigh_l, calf_l, thigh_r, calf_r] if has_legs else [],
            'warning': '' if has_legs else 'Fallback Bip001 thigh/calf bones',
            'titleKey': 'workshop.preset.legColliders.title',
            'descKey': 'workshop.preset.legColliders.desc',
            'tags': ['Collider', 'Anti-Clip'],
            'patch': {
                'colliders': [
                    {
                        'id': 'ThighL',
                        'group': 'legs',
                        'shape': 'capsule',
                        'boneA': thigh_l,
                        'boneB': calf_l,
                        'radiusA': 0.105,
                        'radiusB': 0.08,
                        'extendA': -0.04,
                        'extendB': 0.0,
                    },
                    {
                        'id': 'ThighR',
                        'group': 'legs',
                        'shape': 'capsule',
                        'boneA': thigh_r,
                        'boneB': calf_r,
                        'radiusA': 0.105,
                        'radiusB': 0.08,
                        'extendA': -0.04,
                        'extendB': 0.0,
                    },
                ],
            },
        },
    ]
