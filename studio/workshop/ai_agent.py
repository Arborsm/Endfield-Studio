"""AI-Native Workshop Agent & unified LLM/VLM/MCP tool layer.

Exposes deterministic Workshop + Auto-Rig + Visual Inspection + Local AI Rigging tools to:
1. Built-in LLM/VLM providers (via ``pydantic_ai`` + ``studio/ai/providers.py``, with full
   multimodal ``BinaryContent`` image delivery when the active model supports vision);
2. Deterministic offline Smart Planner fallback (works out-of-the-box with zero API key);
3. External MCP / CLI agents.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import json
from pathlib import Path
import time
from typing import Any, Callable

try:
    from pydantic_ai import Agent, BinaryContent, RunContext, ToolReturn, UsageLimits
except Exception:  # pragma: no cover - optional runtime guard
    Agent = Any  # type: ignore[assignment,misc]
    BinaryContent = Any  # type: ignore[assignment,misc]
    RunContext = Any  # type: ignore[assignment,misc]
    ToolReturn = Any  # type: ignore[assignment,misc]
    UsageLimits = Any  # type: ignore[assignment,misc]

from studio.deps.ai_rigging import get_ai_rigging_status
from studio.paths import data_root as resolve_data_root
from studio.workshop.autorig.detect import (
    _render_component_contact_sheet_bytes,
    detect_cloth_candidates,
    inspect_all_garment_parts,
)
from studio.workshop.autorig.mesh_ops import load_part_mesh, weld_vertices
from studio.workshop.autorig.solver import solve_autorig
from studio.workshop.package_io import inspect_workshop_package
from studio.workshop.presets import detect_character_bones, list_workshop_presets


@dataclass
class WorkshopAiSessionState:
    """Mutable tool-execution accumulator for one AI Workshop agent turn."""

    package_dir: Path
    data_root: Path
    current_spec: dict[str, Any]
    selected_part: str = ''
    settings: dict[str, Any] = field(default_factory=dict)
    vision_enabled: bool = False
    on_progress: Callable[[dict[str, Any]], None] | None = None
    tool_trace: list[dict[str, Any]] = field(default_factory=list)
    latest_overview: dict[str, Any] | None = None
    latest_detect: dict[str, Any] | None = None
    latest_solution: dict[str, Any] | None = None
    latest_apply: dict[str, Any] | None = None
    spec_patch: dict[str, Any] = field(default_factory=dict)

    def emit_progress(self, stage: str, percent: int, message: str, *, step: dict[str, Any] | None = None) -> None:
        if self.on_progress is None:
            return
        payload: dict[str, Any] = {
            'stage': stage,
            'percent': max(0, min(100, int(percent))),
            'message': message,
        }
        if step is not None:
            payload['step'] = step
        try:
            self.on_progress(payload)
        except Exception:
            pass

    def record_tool(self, name: str, args: dict[str, Any], summary: str, elapsed_ms: float, *, ok: bool = True) -> None:
        entry = {
            'tool': name,
            'args': args,
            'summary': summary,
            'elapsedMs': round(elapsed_ms, 1),
            'ok': ok,
        }
        self.tool_trace.append(entry)
        pct_map = {
            'deps_ai_rigging_status': 12,
            'autorig_inspect_package': 22,
            'autorig_detect': 36,
            'autorig_solve': 88,
            'workshop_apply_preset': 85,
            'workshop_patch_spec': 85,
            'llm_fallback': 40,
        }
        self.emit_progress(name, pct_map.get(name, 70), summary, step=entry)


def _merge_spec_patch(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """Merge a partial WorkshopSpec patch into ``base`` cleanly."""
    out = dict(base)
    for k, v in (patch or {}).items():
        if isinstance(v, list) and isinstance(out.get(k), list):
            by_id: dict[str, Any] = {}
            order: list[str] = []
            for item in out[k]:
                key = str(item.get('id') or item.get('partId') or len(order)) if isinstance(item, dict) else str(item)
                by_id[key] = item
                if key not in order:
                    order.append(key)
            for item in v:
                key = str(item.get('id') or item.get('partId') or len(order)) if isinstance(item, dict) else str(item)
                by_id[key] = item
                if key not in order:
                    order.append(key)
            out[k] = [by_id[key] for key in order]
        else:
            out[k] = v
    return out


# ---------------------------------------------------------------------------
# Unified deterministic tool functions (shared by LLM/VLM agent, local planner, and MCP)
# ---------------------------------------------------------------------------

def tool_autorig_inspect_package(
    state: WorkshopAiSessionState,
    *,
    render_overview: bool = False,
) -> tuple[dict[str, Any], bytes | None]:
    t0 = time.perf_counter()
    state.emit_progress('autorig_inspect_package', 14, '正在扫描全部 LOD0 部件与初始权重...')
    res = inspect_all_garment_parts(
        state.package_dir,
        render_overview=render_overview,
    )
    png_bytes: bytes | None = res.pop('overviewPngBytes', None)
    state.latest_overview = res
    parts = res.get('parts') or []
    cloth_roles = [p for p in parts if p.get('likelyRole') in ('long_skirt', 'short_skirt', 'sleeve', 'coat', 'cloth_other')]
    summary = (
        f"扫描全部 {len(parts)} 个 LOD0 部件，发现 {len(cloth_roles)} 个布料候选"
        + (f"（含 3 视图总览图）" if png_bytes else '')
    )
    state.record_tool(
        'autorig_inspect_package',
        {'renderOverview': bool(png_bytes)},
        summary,
        (time.perf_counter() - t0) * 1000.0,
    )
    return res, png_bytes


def tool_autorig_detect(
    state: WorkshopAiSessionState,
    *,
    part_id: str = '',
    garment_type: str = 'skirt',
    render_contact_sheet: bool = False,
) -> tuple[dict[str, Any], bytes | None]:
    t0 = time.perf_counter()
    state.emit_progress('autorig_detect', 28, f'正在分析部件连通片与腰线范围（{garment_type}）...')
    res = detect_cloth_candidates(
        state.package_dir,
        part_id=part_id or state.selected_part,
        garment_type=garment_type,
        render_contact_sheet=render_contact_sheet,
    )
    state.latest_detect = res
    png_bytes: bytes | None = None
    if render_contact_sheet:
        # Render raw PNG bytes cleanly for multimodal VLM delivery
        try:
            info = inspect_workshop_package(state.package_dir)
            part_entry = next((p for p in (info.get('parts') or []) if p.get('id') == res['partId']), None)
            if part_entry is not None:
                loaded = load_part_mesh(state.package_dir, part_entry)
                welded = weld_vertices(loaded.vertices, loaded.triangles, loaded.normals)
                png_bytes = _render_component_contact_sheet_bytes(
                    welded,
                    set(res.get('recommendedComponentIds') or []),
                    int(res.get('upAxis', 2)),
                )
        except Exception:
            png_bytes = None

    compact_comps = [
        {
            'id': c['id'],
            'verts': c['weldedVertices'],
            'score': c['score'],
            'legWeight': c['legWeightShare'],
            'clothWeight': c.get('existingClothWeightShare', 0.0),
            'inner': c['isInnerLining'],
            'mode': c['suggestedConnectionMode'],
            'height': [c['heightMin'], c['heightMax']],
        }
        for c in (res.get('components') or [])[:12]
    ]
    summary = (
        f"识别部件 {res['partId']}（{res['vertexCount']} 顶点，类型={garment_type}，状态={res.get('rigStatus', 'unknown')}），"
        f"推荐连通片 {res['recommendedComponentIds'][:8]}（共{len(res['recommendedComponentIds'])}片），"
        f"模式={res['suggestedConnectionMode']}"
        + (f"，长裙建议{res.get('recommendedSegments')}段+小腿胶囊" if res.get('isLongSkirt') else '')
    )
    state.record_tool(
        'autorig_detect',
        {'partId': res['partId'], 'garmentType': garment_type},
        summary,
        (time.perf_counter() - t0) * 1000.0,
    )
    rec_ids = list(res.get('recommendedComponentIds') or [])
    many_comps = len(rec_ids) > 16
    payload = {
        'partId': res['partId'],
        'garmentType': garment_type,
        'vertexCount': res['vertexCount'],
        'upAxis': res['upAxis'],
        'isLongSkirt': bool(res.get('isLongSkirt')),
        'recommendedIncludeCalves': bool(res.get('recommendedIncludeCalves')),
        'recommendedSegments': int(res.get('recommendedSegments') or 3),
        'recommendedChainCount': int(res.get('recommendedChainCount') or 12),
        'recommendedPhysicsStyle': str(res.get('recommendedPhysicsStyle') or 'standard_skirt'),
        'partLegWeightShare': res.get('partLegWeightShare', 0.0),
        'partArmWeightShare': res.get('partArmWeightShare', 0.0),
        'partClothWeightShare': res.get('partClothWeightShare', 0.0),
        'dropBelowArm': res.get('dropBelowArm', 0.0),
        'rigStatus': res.get('rigStatus', 'unknown'),
        'needsAutoRig': bool(res.get('needsAutoRig', True)),
        'nativeClothWarning': str(res.get('nativeClothWarning') or ''),
        'recommendedComponentCount': len(rec_ids),
        'recommendedComponentIds': rec_ids[:16],
        'componentSelectionNote': (
            f'该部件包含 {len(rec_ids)} 个推荐布料连通片（多褶皱/蕾丝切片），调用 autorig_solve 时请将 component_ids 留空（null）以自动选中全部推荐连通片，切勿只传前 12 个 ID！'
            if many_comps
            else '可直接传入 recommendedComponentIds 或留空使用全部推荐片。'
        ),
        'suggestedConnectionMode': res['suggestedConnectionMode'],
        'suggestedWaistHeight': res['suggestedWaistHeight'],
        'suggestedFreeHeight': res['suggestedFreeHeight'],
        'components': compact_comps,
        'partCandidates': (res.get('partCandidates') or [])[:8],
    }
    return payload, png_bytes


def tool_autorig_solve(
    state: WorkshopAiSessionState,
    *,
    part_id: str = '',
    component_ids: list[int] | None = None,
    garment_type: str = 'skirt',
    engine: str = 'auto',
    ai_model_id: str = 'unirig-skin-v1',
    chain_count: int = 12,
    segments: int = 3,
    connection_mode: str = 'auto',
    waist_height: float | None = None,
    free_height: float | None = None,
    smoothness: float = 0.65,
    physics_style: str = 'standard_skirt',
    collider_margin: float = 0.010,
    include_calves: bool | None = None,
) -> tuple[dict[str, Any], bytes | None]:
    t0 = time.perf_counter()
    state.emit_progress('autorig_solve', 40, '正在生成骨链并计算蒙皮权重...')

    def _fwd_solve_progress(ev: dict[str, Any]) -> None:
        if not isinstance(ev, dict):
            return
        sub_pct = int(ev.get('percent') or 0)
        mapped = 40 + int(round(max(0, min(100, sub_pct)) * 0.46))
        msg = str(ev.get('message') or '正在计算骨链与权重...')
        state.emit_progress('autorig_solve', mapped, msg)

    res = solve_autorig(
        state.package_dir,
        part_id=part_id or (state.latest_detect['partId'] if state.latest_detect else state.selected_part),
        component_ids=component_ids,
        garment_type=garment_type,
        engine=engine,
        ai_model_id=ai_model_id,
        allow_geo_fallback=True,
        chain_count=chain_count,
        segments=segments,
        connection_mode=connection_mode,
        waist_height=waist_height,
        free_height=free_height,
        smoothness=smoothness,
        physics_style=physics_style,
        collider_margin=collider_margin,
        include_calves=include_calves,
        data_root=state.data_root,
        on_progress=_fwd_solve_progress,
    )
    state.latest_solution = res
    ev = res['evaluation']
    sim = ev['runningSimulation']
    png_bytes: bytes | None = None
    prev_path = str(res.get('previewPngPath') or '')
    if prev_path and Path(prev_path).is_file():
        try:
            png_bytes = Path(prev_path).read_bytes()
        except OSError:
            png_bytes = None

    summary = (
        f"引擎={res['engineUsed']} · 类型={garment_type} · "
        f"{len(res['rig']['bones'])} 根骨链（{res['rig']['chainCount']}x{res['rig']['segmentsPerChain']}, "
        f"{res['rig']['connectionMode']}）+ {len(res['colliders'])} 碰撞胶囊 · "
        f"评级={ev['grade'].upper()} (残留腿骨 {ev['residualLegWeightMean'] * 100:.1f}%, "
        f"P95={ev['weightSmoothnessP95Delta']:.2f}, 摆动穿透 {sim['maxPenetrationMm']:.1f}mm)"
    )
    state.record_tool(
        'autorig_solve',
        {
            'partId': res['partId'],
            'garmentType': garment_type,
            'componentIds': res['componentIds'][:12],
            'engine': engine,
            'chainCount': res['rig']['chainCount'],
            'segments': res['rig']['segmentsPerChain'],
            'connectionMode': res['rig']['connectionMode'],
            'smoothness': smoothness,
            'physicsStyle': res['physicsParams'].get('id', physics_style),
            'colliderMargin': collider_margin,
            'includeCalves': res.get('includeCalves', False),
        },
        summary,
        (time.perf_counter() - t0) * 1000.0,
    )
    payload = {
        'solveId': res['solveId'],
        'partId': res['partId'],
        'garmentType': garment_type,
        'engineUsed': res['engineUsed'],
        'engineNote': res['engineNote'],
        'parentBonePath': res['rig']['parentBonePath'],
        'connectionMode': res['rig']['connectionMode'],
        'chainCount': res['rig']['chainCount'],
        'segmentsPerChain': res['rig']['segmentsPerChain'],
        'boneCount': len(res['rig']['bones']),
        'colliderIds': [c['id'] for c in res['colliders']],
        'colliderCount': len(res['colliders']),
        'includeCalves': bool(res.get('includeCalves', False)),
        'waistHeight': res['rig']['waistHeight'],
        'freeHeight': res['rig']['freeHeight'],
        'syncedLayers': [
            {'partId': ly['partId'], 'role': ly['role'], 'affectedVertices': ly['affectedVertices']}
            for ly in (res.get('layers') or [])
            if ly.get('affectedVertices') or ly.get('role') in ('body', 'outer', 'lining', 'trim')
        ][:10],
        'evaluation': ev,
    }
    return payload, png_bytes


def tool_deps_ai_rigging_status(state: WorkshopAiSessionState) -> dict[str, Any]:
    t0 = time.perf_counter()
    st = get_ai_rigging_status(state.data_root, probe_hardware=True)
    installed_models = [m['id'] for m in st['models'] if m['installed']]
    summary = (
        f"硬件={st['hardware']['recommendedBackend']} · "
        f"运行时={'已就绪' if st['runtime']['installed'] else '未安装'} · "
        f"已安装模型={installed_models or ['无（默认使用内置几何引擎）']}"
    )
    state.record_tool('deps_ai_rigging_status', {}, summary, (time.perf_counter() - t0) * 1000.0)
    return {
        'runtimeInstalled': st['runtime']['installed'],
        'recommendedBackend': st['hardware']['recommendedBackend'],
        'hardwareSummary': st['hardware']['summary'],
        'installedModels': installed_models,
        'availableModels': [m['id'] for m in st['models']],
    }


def tool_workshop_apply_preset(state: WorkshopAiSessionState, preset_id: str) -> dict[str, Any]:
    t0 = time.perf_counter()
    info = inspect_workshop_package(state.package_dir)
    presets = list_workshop_presets(info.get('bones') or [], selected_part=state.selected_part)
    found = next((p for p in presets if p['id'] == preset_id), None)
    if found is None:
        state.record_tool('workshop_apply_preset', {'presetId': preset_id}, f'未找到预设 {preset_id}', 0.0, ok=False)
        return {'ok': False, 'error': f'Unknown preset: {preset_id}', 'available': [p['id'] for p in presets]}
    patch = found.get('patch') or {}
    state.spec_patch = _merge_spec_patch(state.spec_patch, patch)
    state.record_tool(
        'workshop_apply_preset',
        {'presetId': preset_id},
        f"已应用工坊预设 {preset_id}",
        (time.perf_counter() - t0) * 1000.0,
    )
    return {'ok': True, 'presetId': preset_id, 'patchKeys': list(patch.keys())}


def tool_workshop_patch_spec(state: WorkshopAiSessionState, patch: dict[str, Any]) -> dict[str, Any]:
    t0 = time.perf_counter()
    if not isinstance(patch, dict):
        return {'ok': False, 'error': 'patch must be an object'}
    allowed = {
        'materials', 'materialOverrides', 'glowFlows', 'interacts', 'physicsProfiles', 'colliders',
        'lookAts', 'dissolve', 'dissolves', 'weather', 'audio', 'switches', 'springs', 'faceRules', 'logicMode',
    }
    clean_patch = {k: v for k, v in patch.items() if k in allowed}
    state.spec_patch = _merge_spec_patch(state.spec_patch, clean_patch)
    state.record_tool(
        'workshop_patch_spec',
        {'keys': list(clean_patch.keys())},
        f"已更新工坊配置：{', '.join(clean_patch.keys()) or '无变化'}",
        (time.perf_counter() - t0) * 1000.0,
    )
    return {'ok': True, 'appliedKeys': list(clean_patch.keys())}


def tool_autorig_apply_now(state: WorkshopAiSessionState) -> dict[str, Any]:
    t0 = time.perf_counter()
    if not state.latest_solution or not state.latest_solution.get('solutionPath'):
        return {'ok': False, 'error': '尚未求解自动骨骼与权重方案，请先调用 autorig_solve'}
    summary = '方案已生成，请在工坊执行动作验收；通过后才可写回。'
    state.record_tool('autorig_apply', {'solveId': state.latest_solution['solveId']}, summary, (time.perf_counter() - t0) * 1000.0)
    return {'ok': False, 'error': summary}


# ---------------------------------------------------------------------------
# Offline deterministic Smart Planner (always available, zero API key required)
# ---------------------------------------------------------------------------

def _run_local_smart_planner(state: WorkshopAiSessionState, prompt: str, *, auto_apply: bool = False) -> str:
    low = prompt.lower()
    want_sleeve = any(k in low for k in ('袖摆', '宽袖', '振袖', '广袖', '袖子', '水袖', 'sleeve', 'cuff', 'furisode'))
    want_long_skirt = any(k in low for k in ('长裙', '礼服', '落地', '旗袍', '长摆', 'long skirt', 'long_skirt', 'gown', 'formal dress'))
    want_coat = any(k in low for k in ('大衣', '外套', '披风', 'coat', 'cape', 'cloak'))
    want_ribbon = any(k in low for k in ('飘带', '丝带', '领带', 'ribbon', 'scarf', 'tie'))
    want_hair = any(k in low for k in ('头发', '长发', '马尾', 'hair', 'ponytail', 'twintail'))
    want_status_check = any(k in low for k in ('状态', 'status', '检查模型', '查看模型', '检查本地模型'))
    want_inspect = any(k in low for k in ('扫描', '有哪些部件', '看看部件', '查看部件', '检查部件', 'inspect', 'list parts'))
    want_recheck_clip = any(k in low for k in ('加厚防穿模', '增大胶囊', '减少穿模', '穿模重算', 'collider margin'))
    want_soften_weights = any(k in low for k in ('柔化权重', '平滑权重', '消除折痕', '拉扯尖刺', 'smooth weights'))
    want_skirt = any(k in low for k in ('裙', '绑腿', '布料', '物理', '穿模', '加骨', '刷权重', '自动权重', 'skirt', 'dress', 'cloth', 'rig', 'auto-weight'))
    want_sheer_cloth = any(k in low for k in ('轻盈纱裙', '轻纱百褶', '百褶', '柔', '软', 'sheer_pleated', 'pleated', 'soft'))
    want_gown = any(k in low for k in ('礼服', '厚', '挺', '硬', 'gown', 'structured', 'heavy'))
    want_ai_model = any(k in low for k in ('unirig', '本地模型', 'ai权重', 'ai 权重', '大模型'))
    want_glow_rainbow = any(k in low for k in ('霓虹', '彩虹流光', 'neon', 'rainbow'))
    want_glow_sweep = any(k in low for k in ('扫光', '方向流光', '定向流光', 'sweep'))
    want_glow_ring = any(k in low for k in ('环形流光', '单向流光', 'ring glow'))
    want_glow_breath = any(k in low for k in ('呼吸自发光', '呼吸灯', '常亮发光', 'breath glow', 'steady glow'))
    want_glow_fresnel = any(k in low for k in ('轮廓光', '边缘辉光', '边缘光', '菲涅尔', 'fresnel', 'rim'))
    want_glow = want_glow_rainbow or want_glow_sweep or want_glow_ring or any(k in low for k in ('流光', 'glow'))
    want_sheer_mat = any(k in low for k in ('半透', '透明薄布', '轻纱薄布', 'dither', 'transparent'))
    want_glossy = any(k in low for k in ('油亮', '丝袜', '漆皮', '高光', 'glossy', 'latex'))
    want_metallic = any(k in low for k in ('金属质感', '金属光泽', '装甲金属', 'metallic', 'armor'))
    want_matte = any(k in low for k in ('哑光', '丝绒', '去油光', '去油', 'matte', 'velvet'))
    want_head_pat = any(k in low for k in ('摸头', '微笑互动', 'head pat', 'head_pat'))
    want_chest_drag = any(k in low for k in ('胸部', '胸拖拽', '胸弹性', 'chest drag', 'chest_drag'))
    want_look_at = any(k in low for k in ('视线跟随', '看向鼠标', '眼球跟随', 'lookat', 'look at', 'look_at'))
    want_dissolve = any(k in low for k in ('消融', '赛博消融', 'dissolve'))
    want_rain = any(k in low for k in ('雨天', '湿身', '水痕', 'rain', 'wetness'))
    want_interact = any(k in low for k in ('互动', '拖拽', '拉扯', 'interact', 'drag')) and not (want_head_pat or want_chest_drag)

    is_cloth_intent = (
        want_sleeve or want_long_skirt or want_skirt or want_coat or want_ribbon
        or want_hair or want_recheck_clip or want_soften_weights
    )
    replies: list[str] = []

    if want_status_check and not is_cloth_intent:
        ai_st = tool_deps_ai_rigging_status(state)
        replies.append(
            f'本地 AI 权重模型状态：运行时{"已就绪" if ai_st["runtimeInstalled"] else "未安装"}，'
            f'已安装模型：{", ".join(ai_st["installedModels"]) if ai_st["installedModels"] else "无（默认使用内置几何扩散引擎）"}。'
        )

    if want_inspect and not is_cloth_intent:
        ov, _ = tool_autorig_inspect_package(state, render_overview=False)
        parts = ov.get('parts') or []
        lines = [f'共扫描到 **{len(parts)}** 个 LOD0 部件：']
        for p in parts[:10]:
            lines.append(
                f"- `{p.get('partId')}`（{p.get('vertexCount', 0)} 顶点 · 推测：`{p.get('likelyRole', 'unknown')}` · 状态：`{p.get('rigStatus', 'unknown')}`）"
            )
        replies.append('\n'.join(lines))

    if is_cloth_intent:
        if want_sleeve:
            garment = 'sleeve'
        elif want_hair:
            garment = 'hair'
        elif want_ribbon:
            garment = 'ribbon'
        elif want_coat:
            garment = 'coat'
        elif want_long_skirt:
            garment = 'long_skirt'
        else:
            garment = 'skirt'

        ai_st = tool_deps_ai_rigging_status(state)
        want_cpu_geo = any(k in low for k in ('仅几何', '用几何', '纯cpu', 'cpu几何', 'geometry'))
        installed_unirig = [m for m in ai_st['installedModels'] if m == 'unirig-skin-v1']
        if not want_cpu_geo and ai_st['runtimeInstalled'] and installed_unirig:
            use_engine = 'ai_skinning'
            ai_model = 'unirig-skin-v1'
        else:
            use_engine = 'geometry'
            ai_model = 'unirig-skin-v1'

        det, _ = tool_autorig_detect(state, garment_type=garment, render_contact_sheet=False)
        chains = int(det.get('recommendedChainCount') or (8 if garment == 'sleeve' else 12))
        segs = int(det.get('recommendedSegments') or (4 if garment in ('long_skirt', 'coat') else 3))
        if want_sleeve:
            style = 'wide_sleeve'
        elif want_sheer_cloth:
            style = 'sheer_pleated'
        elif want_gown:
            style = 'long_gown' if (garment == 'long_skirt' or det.get('isLongSkirt')) else 'structured_gown'
        else:
            style = str(det.get('recommendedPhysicsStyle') or 'standard_skirt')
        smooth = 0.84 if want_soften_weights else 0.65
        margin = 0.016 if want_recheck_clip else (0.008 if garment == 'sleeve' else 0.010)
        if want_recheck_clip:
            chains = min(16, max(chains + 2, 14))

        # Use ALL recommended components (component_ids=None) rather than det['recommendedComponentIds']
        # which is truncated to 16 entries for compact LLM tool outputs.
        sol, _ = tool_autorig_solve(
            state,
            part_id=det['partId'],
            component_ids=None,
            garment_type=garment,
            engine=use_engine,
            ai_model_id=ai_model,
            chain_count=chains,
            segments=segs,
            connection_mode='auto',
            smoothness=smooth,
            physics_style=style,
            collider_margin=margin,
            include_calves=bool(det.get('recommendedIncludeCalves')),
        )

        ev = sol['evaluation']
        tuned_notes: list[str] = []
        if ev['grade'] != 'pass':
            next_smooth = smooth
            next_margin = margin
            next_chains = chains
            if ev['weightSmoothnessP95Delta'] > 0.28:
                next_smooth = min(0.88, smooth + 0.16)
                tuned_notes.append(f'提高权重平滑度至 {next_smooth:.2f}')
            if ev['runningSimulation']['maxPenetrationMm'] > 12.0:
                next_margin = min(0.018, margin + 0.005)
                next_chains = min(14, chains + 2)
                tuned_notes.append(f'增大胶囊余量至 {next_margin * 1000:.0f}mm 并增至 {next_chains} 条骨链')
            if tuned_notes:
                sol, _ = tool_autorig_solve(
                    state,
                    part_id=det['partId'],
                    component_ids=None,
                    garment_type=garment,
                    engine=use_engine,
                    ai_model_id=ai_model,
                    chain_count=next_chains,
                    segments=segs,
                    connection_mode='auto',
                    smoothness=next_smooth,
                    physics_style=style,
                    collider_margin=next_margin,
                    include_calves=bool(det.get('recommendedIncludeCalves')),
                )
                ev = sol['evaluation']

        sim = ev['runningSimulation']
        comp_total = int(det.get('recommendedComponentCount') or len(det.get('recommendedComponentIds') or []))
        line = (
            f"已完成 **{det['partId']}** 的自动布料加骨与权重求解（类型：`{garment}`，引擎：`{sol['engineUsed']}`）：\n"
            f"- 选区连通片：共 `{comp_total}` 片，连接模式：`{sol['connectionMode']}`\n"
            f"- 新增骨骼：**{sol['boneCount']}** 根（{sol['chainCount']}×{sol['segmentsPerChain']}）+ "
            f"防穿模胶囊：**{sol['colliderCount']}** 枚（`{', '.join(sol['colliderIds'])}`）\n"
            f"- 体检评分：**{ev['grade'].upper()}**（自由区残留腿骨 `{ev['residualLegWeightMean'] * 100:.1f}%`、"
            f"相邻边权重跳变 P95 `{ev['weightSmoothnessP95Delta']:.2f}`、摆动模拟最大穿透 `{sim['maxPenetrationMm']:.1f} mm`）"
        )
        if tuned_notes:
            line += f"\n- 自动闭环调优：{'，'.join(tuned_notes)}"
        if use_engine == 'geometry' and not want_cpu_geo and not (ai_st['runtimeInstalled'] and installed_unirig):
            hw_info = ai_st.get('hardware') or {}
            if hw_info.get('hasNvidia') or hw_info.get('directmlCandidate'):
                line += (
                    f"\n- 提示：检测到本机有可用 GPU（{hw_info.get('summary') or hw_info.get('recommendedBackend')}），"
                    '但本地 UniRig AI 推理运行时/权重尚未下载，本次已自动使用 CPU 几何引擎；'
                    '建议前往「依赖与模型 → 本地 AI 自动骨骼与权重模型」一键安装并下载 `UniRig Skinning (v1)`，之后会自动优先使用 GPU 神经网络蒙皮。'
                )
            elif want_ai_model:
                line += '\n- 提示：本地 UniRig AI 权重模型尚未安装，本次已自动使用内置几何扩散引擎求解；可在「依赖与模型」页下载本地模型后切换。'
        if auto_apply:
            ap = tool_autorig_apply_now(state)
            line += '\n- ' + ap['error']
        else:
            line += '\n- 3D 视口已同步显示新增骨链、防穿模胶囊与权重热力图；确认满意后点击「应用到 Mod」即可先过实测动作验收再自动备份写回。'
        replies.append(line)

    if want_glow:
        if want_glow_ring:
            preset_id = 'ring_unidirectional_glow'
            label = '环形单向流光'
        elif want_glow_sweep:
            preset_id = 'directional_sweep_glow'
            label = '定向扫光特效'
        else:
            preset_id = 'neon_rainbow_glow'
            label = '霓虹彩虹流光'
        tool_workshop_apply_preset(state, preset_id)
        replies.append(f'已为当前选中部件套用 **{label}**（`{preset_id}`），3D 视口已开启实时流光预览。')

    if want_glow_breath:
        tool_workshop_apply_preset(state, 'steady_breath_glow')
        replies.append('已为当前选中部件套用 **呼吸自发光**（`steady_breath_glow`），可在材质面板或游戏内 `Ins` 面板调节亮度。')

    if want_glow_fresnel:
        tool_workshop_apply_preset(state, 'fresnel_rim_glow')
        replies.append('已为当前选中部件套用 **边缘轮廓辉光**（`fresnel_rim_glow`），3D 视口已生效。')

    if want_sheer_mat:
        tool_workshop_apply_preset(state, 'sheer_transparent')
        replies.append('已为当前选中部件套用 **半透轻纱薄布**（`sheer_transparent`），并附带游戏内不透明度调节滑块。')

    if want_glossy:
        tool_workshop_apply_preset(state, 'glossy_latex_stocking')
        replies.append('已为当前选中部件套用 **油亮丝袜 / 漆皮高光**（`glossy_latex_stocking`），已提升光滑度与高光反射。')

    if want_metallic:
        tool_workshop_apply_preset(state, 'metallic_armor')
        replies.append('已为当前选中部件套用 **金属质感增强**（`metallic_armor`），3D 视口已同步金属反射效果。')

    if want_matte:
        tool_workshop_apply_preset(state, 'matte_velvet')
        replies.append('已为当前选中部件套用 **哑光丝绒柔化**（`matte_velvet`），已去除多余油光。')

    if want_head_pat:
        tool_workshop_apply_preset(state, 'head_pat_suite')
        replies.append('已自动匹配头部骨骼并套用 **摸头微笑互动**（`head_pat_suite`），切到「物理拨动」手掌工具即可试拖。')

    if want_chest_drag:
        tool_workshop_apply_preset(state, 'chest_drag_physics')
        replies.append('已自动匹配胸部骨骼并套用 **胸部弹性拖拽 + 附加物理**（`chest_drag_physics`），切到「物理拨动」工具即可试拖。')

    if want_look_at:
        tool_workshop_apply_preset(state, 'look_at_cursor')
        replies.append('已自动匹配头部骨骼并套用 **视线跟随鼠标**（`look_at_cursor`），在 3D 视口移动鼠标即可看到实时跟随效果。')

    if want_dissolve:
        tool_workshop_apply_preset(state, 'cyber_dissolve')
        replies.append('已开启 **赛博消融切换**（`cyber_dissolve`），可在「消融」面板调整边缘颜色与扫过方向。')

    if want_rain:
        tool_workshop_apply_preset(state, 'rain_water_streaks')
        replies.append('已开启 **雨天湿身水痕**（`rain_water_streaks`），可在「消融 / 天气」面板微调湿润度。')

    if want_interact:
        tool_workshop_apply_preset(state, 'head_pat_suite')
        replies.append('已自动匹配角色骨骼并添加 **3D 鼠标拖拽互动**（`head_pat_suite`），切到左侧手掌工具即可试拖，也可在「交互」页调整热区。')

    if not replies:
        snippet = prompt.strip()[:32]
        return (
            f'当前是「极速本地」指令模式（不走大模型对话），未能识别「{snippet}」对应的操作。\n'
            '可输入明确指令（如：短裙去绑腿、长裙礼服加骨、宽袖摆物理、大衣披风、加霓虹流光、加拖拽互动、扫描部件），'
            '或切到右上角「云端 AI」进行自由多轮对话。'
        )

    return '\n\n'.join(replies)


# ---------------------------------------------------------------------------
# LLM / VLM Tool-Calling Agent (reuses studio/ai/providers.py when configured)
# ---------------------------------------------------------------------------

def _resolve_active_llm_config(data_root: Path, settings: dict[str, Any] | None = None) -> Any | None:
    """Resolve the user's configured Workshop/Diagnosis/Default LLM provider if available."""
    try:
        from studio.ai.catalog import load_user_ai_config
        from studio.ai.providers import config_from_settings

        user_cfg = load_user_ai_config(data_root)
        roles = user_cfg.get('roles') or {}
        chosen_role = 'default'
        for candidate in ('workshop', 'diagnose', 'default', 'fast'):
            rc = roles.get(candidate)
            if isinstance(rc, dict) and rc.get('provider'):
                chosen_role = candidate
                break
        cfg = config_from_settings(settings or {}, role=chosen_role, data_root=data_root)
        if not cfg.model:
            return None
        if cfg.requires_api_key and not cfg.api_key:
            return None
        return cfg
    except Exception:
        return None


def _wrap_visual_return(payload: dict[str, Any], png_bytes: bytes | None, vision_enabled: bool) -> Any:
    if vision_enabled and png_bytes:
        return ToolReturn(
            return_value=payload,
            content=[BinaryContent(data=png_bytes, media_type='image/png')],
        )
    return payload


def _run_llm_agent(
    state: WorkshopAiSessionState,
    prompt: str,
    cfg: Any,
    *,
    auto_apply: bool = False,
    history: list[dict[str, str]] | None = None,
) -> tuple[str, str]:
    from studio.ai.catalog import resolve_model_supports_vision
    from studio.ai.providers import build_model_settings, build_pydantic_model

    supports_vision = resolve_model_supports_vision(
        cfg.provider,
        cfg.model,
        cfg.protocol,
        data_root=state.data_root,
    )
    state.vision_enabled = supports_vision
    model = build_pydantic_model(cfg, data_root=state.data_root)

    vision_note = (
        '【你已启用多模态视觉能力】工具会返回角色 3 视图（Front/Side/Back）总览图、部件连通片色标图和骨骼权重热力预览图，'
        '请结合图像与数值精准判断部件位置、裙长、袖摆形态与骨骼贴合度！\n'
        if supports_vision
        else ''
    )

    ai_rig_st = get_ai_rigging_status(state.data_root, probe_hardware=True)
    ai_rt_ready = bool((ai_rig_st.get('runtime') or {}).get('installed'))
    ai_installed_ids = [m['id'] for m in (ai_rig_st.get('models') or []) if m.get('installed')]
    ai_unirig_ready = ai_rt_ready and ('unirig-skin-v1' in ai_installed_ids)
    hw_probe = ai_rig_st.get('hardware') or {}
    if ai_unirig_ready:
        rig_engine_note = (
            f'【本机已安装本地 GPU 神经网络引擎】运行时已就绪（{(ai_rig_st.get("runtime") or {}).get("backend")}），'
            f'已装模型：{", ".join(ai_installed_ids)}。调用 `autorig_solve` 时保持默认 `engine="auto"`（或显式 `engine="ai_skinning"`）以优先使用本地 UniRig GPU 神经网络刷权重，不要无故降级为纯 CPU `geometry`！\n'
        )
    elif hw_probe.get('hasNvidia') or hw_probe.get('directmlCandidate'):
        rig_engine_note = (
            f'【本机具备 GPU 但未下载本地 AI 模型】硬件：{hw_probe.get("summary") or hw_probe.get("recommendedBackend")}，'
            '当前调用 `autorig_solve(engine="auto")` 会先使用内置几何引擎；请在最终回复末尾简短提醒用户可前往「依赖与模型 → 本地 AI 自动骨骼与权重模型」一键下载 UniRig 神经网络权重以开启 GPU 自动蒙皮。\n'
        )
    else:
        rig_engine_note = ''

    instructions = (
        '你是 Endfield Studio 的 AI 原生工坊专家（3D 角色布料骨骼与蒙皮权重工程师），负责协助用户分析角色 Mod，并按需生成裙摆、'
        '长裙/礼服、宽袖摆（振袖/广袖）、大衣/披风、飘带的程序化骨骼链、平滑蒙皮权重、防穿模胶囊以及流光/互动配置。\n'
        + vision_note
        + rig_engine_note
        + '【先判断用户意图，切忌盲目执行重计算】\n'
        '- 如果用户只是打招呼、测试连通性（如“1”、“你好”、“在吗”）或询问用法/概念，请直接用 1~2 句自然中文简短回复，**不要调用任何生骨或求解工具**。\n'
        '- 如果用户只是想了解当前模型结构或排查问题（如“看看有哪些部件”、“哪里绑腿了”），只调用 `autorig_inspect_package()` 或 `autorig_detect()` 汇报结果，不要擅自执行 `autorig_solve`。\n'
        '- 仅当用户明确要求修改、修复、加骨、刷权重、加物理、加流光/互动或调优参数时，才按下方 4 步工作流执行：\n'
        '1. **先全局看模型**：调用一次 `autorig_inspect_package()` 查看全部 LOD0 部件（高度区间、legWeight/armWeight/clothWeight、dropBelowArm、主导骨骼、likelyRole、rigStatus、needsAutoRig 及 3 视图总览图 [P0..P7]）。\n'
        '   - 严禁把丝袜/腿部皮肤（stocking/siwa/tui/body/socks）、短裤内衣（pants/kuzi/underwear）、鞋子、窄饰品（如高度跨度 <0.14m 的腿链 LegChain）、紧身袖套（`likelyRole == "fitted_sleeve"`）或头发错当成裙子/宽袖摆！\n'
        '   - **保护官方带 K 帧的布料骨**：官方展示/总览动画（`@overview`）对原版 `skirt`/`sleeve`/`ribbon` 骨骼自带手 K 帧！优先选择 `rigStatus == "limb_bound"`（高腿/臂权重、缺官方布料骨，最需要修复）或 `"hybrid"` 部件；若候选部件为 `rigStatus == "native_cloth_rigged"` 且 `needsAutoRig == false`，**除非用户明确要求“强制覆盖/重写官方布料物理”**，否则不要盲目覆盖，应直接告知用户该部件已由官方布料骨与原版 K 帧驱动、建议保留原权重！\n'
        '   - 若用户要求处理「长裙/礼服」，优先选 `likelyRole == "long_skirt"` 且 `needsAutoRig == true` 或下摆低过膝盖（heightMin < knee - 0.03）的主裙部件。\n'
        '   - 若用户要求处理「袖摆/宽袖/振袖/广袖」，仅选择 `likelyRole == "sleeve"`（肘下垂坠 `dropBelowArm >= 0.14m`）的真正下垂宽袖；若只有 `fitted_sleeve`（紧身袖套/长手套），应明确告知用户无需挂垂坠宽袖物理！\n'
        '2. **再细查连通片**：对选定的 `part_id` 调用一次 `autorig_detect(part_id=..., garment_type=...)`。\n'
        '   - `garment_type` 取值：`skirt`（短裙/百褶裙）、`long_skirt`（及膝/过膝/落地长裙）、`sleeve`（宽袖摆）、`coat`（大衣/披风）、`ribbon`（飘带）、`hair`（头发）。\n'
        '   - **重要**：当 `recommendedComponentCount > 16`（多褶皱/蕾丝/多层切片网格）时，调用 `autorig_solve` 必须将 `component_ids` 设为 `null`（留空），让求解器自动包含全部推荐连通片，切勿只截取前 12 个 ID 导致漏掉大部分裙面！\n'
        '3. **按品类精准求解**：调用 `autorig_solve(...)` 并核查返回的 `evaluation` 指标与 3 视图热力/骨骼/胶囊预览图：\n'
        '   - 权重引擎：默认传 `engine="auto"`（系统自动检测本机配置，已安装 UniRig 时优先走 GPU 神经网络蒙皮，否则回退内置几何扩散）；仅在用户明确指定只要纯 CPU 几何时才传 `engine="geometry"`。\n'
        '   - 短裙 (`skirt`)：`chain_count=12`, `segments=3`, `smoothness=0.65`, `collider_margin=0.010`, `physics_style="standard_skirt"`（轻纱百褶用 `"sheer_pleated"`）。\n'
        '   - 长裙/礼服 (`long_skirt`)：`chain_count=12`, `segments=recommendedSegments (4..6)`, `include_calves=True`（必加小腿胶囊防止后踢穿小腿！）, `smoothness=0.68`, `collider_margin=0.010`, `physics_style="long_gown"` 或 `"structured_gown"`。\n'
        '   - 宽袖摆 (`sleeve`)：`chain_count=8`（左右各4链）, `segments=3..4`, `smoothness=0.65`, `collider_margin=0.008`, `physics_style="wide_sleeve"`（自动挂载到左右上臂/前臂并生成躯干+手臂胶囊）。\n'
        '4. **有界闭环（最多调优 1-2 次）**：仅当 `evaluation.grade != "pass"`（如 `maxPenetrationMm > 12` 或 `weightSmoothnessP95Delta > 0.28` 或热力图明显异常）时，调整参数重新调用 `autorig_solve` **最多 1-2 次**；绝不要用完全相同的参数重复调用同一工具。完成后立刻输出简洁中文总结（所选部件及理由、品类、骨链数×段数、父骨骼、碰撞体清单、视觉核查要点、体检指标）。'
    )

    agent: Agent[WorkshopAiSessionState, str] = Agent(
        model,
        deps_type=WorkshopAiSessionState,
        instructions=instructions,
        retries=2,
    )

    @agent.tool
    def autorig_inspect_package(ctx: RunContext[WorkshopAiSessionState]) -> Any:
        """扫描 Mod 全部 LOD0 部件（高度、腿/手/布料权重、主导骨骼、候选角色）并返回 3 视图总览图。"""
        payload, png = tool_autorig_inspect_package(
            ctx.deps,
            render_overview=ctx.deps.vision_enabled,
        )
        return _wrap_visual_return(payload, png, ctx.deps.vision_enabled)

    @agent.tool
    def autorig_detect(
        ctx: RunContext[WorkshopAiSessionState],
        part_id: str = '',
        garment_type: str = 'skirt',
    ) -> Any:
        """探测指定部件的拓扑连通片、腰线/垂坠高度、推荐段数/骨链数/小腿胶囊，并返回 3 视图连通片色标图。"""
        payload, png = tool_autorig_detect(
            ctx.deps,
            part_id=part_id,
            garment_type=garment_type,
            render_contact_sheet=ctx.deps.vision_enabled,
        )
        return _wrap_visual_return(payload, png, ctx.deps.vision_enabled)

    @agent.tool
    def autorig_solve(
        ctx: RunContext[WorkshopAiSessionState],
        part_id: str = '',
        component_ids: list[int] | None = None,
        garment_type: str = 'skirt',
        engine: str = 'auto',
        ai_model_id: str = 'unirig-skin-v1',
        chain_count: int = 12,
        segments: int = 3,
        connection_mode: str = 'auto',
        waist_height: float | None = None,
        free_height: float | None = None,
        smoothness: float = 0.65,
        physics_style: str = 'standard_skirt',
        collider_margin: float = 0.010,
        include_calves: bool | None = None,
    ) -> Any:
        """执行自动生骨、刷权重、拟合腿/小腿/躯干/手臂防穿模胶囊碰撞体与运动体检，并返回 3 视图热力/骨骼预览图。"""
        payload, png = tool_autorig_solve(
            ctx.deps,
            part_id=part_id,
            component_ids=component_ids,
            garment_type=garment_type,
            engine=engine,
            ai_model_id=ai_model_id,
            chain_count=chain_count,
            segments=segments,
            connection_mode=connection_mode,
            waist_height=waist_height,
            free_height=free_height,
            smoothness=smoothness,
            physics_style=physics_style,
            collider_margin=collider_margin,
            include_calves=include_calves,
        )
        return _wrap_visual_return(payload, png, ctx.deps.vision_enabled)

    @agent.tool
    def deps_ai_rigging_status(ctx: RunContext[WorkshopAiSessionState]) -> dict[str, Any]:
        """检查本机 GPU/显存与本地 UniRig AI 权重模型安装状态。"""
        return tool_deps_ai_rigging_status(ctx.deps)

    @agent.tool
    def workshop_apply_preset(ctx: RunContext[WorkshopAiSessionState], preset_id: str) -> dict[str, Any]:
        """应用内置工坊预设：neon_rainbow_glow / directional_sweep_glow / ring_unidirectional_glow / steady_breath_glow / fresnel_rim_glow / sheer_transparent / glossy_latex_stocking / metallic_armor / matte_velvet / head_pat_suite / chest_drag_physics / look_at_cursor / cyber_dissolve / rain_water_streaks / leg_colliders。"""
        return tool_workshop_apply_preset(ctx.deps, preset_id)

    @agent.tool
    def workshop_patch_spec(ctx: RunContext[WorkshopAiSessionState], patch_json: str) -> dict[str, Any]:
        """传入 JSON 对象以更新工坊配置（materials/glowFlows/interacts/physicsProfiles/colliders）。"""
        return tool_workshop_patch_spec(ctx.deps, json.loads(patch_json))

    if auto_apply:
        @agent.tool
        def autorig_apply(ctx: RunContext[WorkshopAiSessionState]) -> dict[str, Any]:
            """在完成 autorig_solve 体检达标后，提示执行动作验收并写回 EFF Format 3 Mod。"""
            return tool_autorig_apply_now(ctx.deps)

    effective_prompt = prompt
    if history:
        turns = [
            f"{'用户' if str(m.get('role')) == 'user' else '助手'}：{str(m.get('text') or '').strip()[:400]}"
            for m in history[-8:]
            if isinstance(m, dict) and str(m.get('text') or '').strip()
        ]
        if turns:
            effective_prompt = (
                '【最近对话上下文】\n'
                + '\n'.join(turns)
                + f'\n\n【本轮用户输入】\n{prompt}'
            )

    async def _go() -> str:
        res = await asyncio.wait_for(
            agent.run(
                effective_prompt,
                deps=state,
                model_settings=build_model_settings(cfg, data_root=state.data_root),
                usage_limits=UsageLimits(request_limit=10, tool_calls_limit=14),
            ),
            timeout=150.0,
        )
        return str(res.output)

    state.emit_progress('llm_start', 8, f'正在调用 {getattr(cfg, "model", "LLM")} 规划制作步骤...')
    reply = asyncio.run(_go())
    state.emit_progress('done', 98, '已完成 AI 分析与方案生成')
    vis_tag = '+vision' if supports_vision else ''
    label = f'llm:{getattr(cfg, "provider", "custom")}/{getattr(cfg, "model", "")}{vis_tag}'
    return reply, label


def run_workshop_ai_turn(
    pkg_dir: str | Path,
    prompt: str,
    *,
    current_spec: dict[str, Any] | None = None,
    selected_part: str = '',
    auto_apply: bool = False,
    prefer_llm: bool = True,
    history: list[dict[str, str]] | None = None,
    data_root: Path | None = None,
    settings: dict[str, Any] | None = None,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Run one AI-Native Workshop turn, using configured LLM/VLM tool-calling or deterministic local planner."""
    eff_root = Path(data_root).resolve() if data_root is not None else resolve_data_root()
    state = WorkshopAiSessionState(
        package_dir=Path(pkg_dir).resolve(),
        data_root=eff_root,
        current_spec=dict(current_spec or {}),
        selected_part=str(selected_part or '').strip(),
        settings=dict(settings or {}),
        on_progress=on_progress,
    )
    clean_prompt = str(prompt or '').strip()
    if not clean_prompt:
        return {
            'reply': '请输入你想做的修改或问题，或点击上方快捷任务开始。',
            'modeUsed': 'local_planner',
            'visionEnabled': False,
            'toolTrace': [],
            'autorigDetect': None,
            'autorigSolution': None,
            'autorigApply': None,
            'specPatch': None,
        }

    state.emit_progress('init', 4, '正在启动 AI 工坊任务...')
    mode_used = 'local_planner'
    reply = ''

    if prefer_llm:
        cfg = _resolve_active_llm_config(eff_root, settings)
        if cfg is not None:
            try:
                reply, mode_used = _run_llm_agent(
                    state,
                    clean_prompt,
                    cfg,
                    auto_apply=auto_apply,
                    history=history,
                )
            except Exception as exc:
                state.record_tool('llm_fallback', {}, f'LLM 调用失败，已降级本地规划器: {exc}', 0.0, ok=False)
                # If the LLM already produced a valid solution before hitting a limit, preserve it
                if state.latest_solution is None:
                    reply = _run_local_smart_planner(state, clean_prompt, auto_apply=auto_apply)
                else:
                    sol = state.latest_solution
                    ev = sol['evaluation']
                    reply = (
                        f"已通过 AI 求解 **{sol['partId']}**（{len(sol['rig']['bones'])} 根骨骼 + "
                        f"{len(sol['colliders'])} 枚胶囊，体检={ev['grade'].upper()}），"
                        f"但最终总结阶段触发限制（{exc}）。结果已同步至 3D 视口。"
                    )
                mode_used = 'local_planner (fallback)'

    if not reply:
        state.emit_progress('local_planner', 8, '正在使用本地智能规划器执行...')
        reply = _run_local_smart_planner(state, clean_prompt, auto_apply=auto_apply)
        mode_used = 'local_planner'

    state.emit_progress('done', 100, '制作方案已就绪')

    return {
        'reply': reply,
        'modeUsed': mode_used,
        'visionEnabled': state.vision_enabled,
        'toolTrace': state.tool_trace,
        'autorigDetect': state.latest_detect,
        'autorigSolution': state.latest_solution,
        'autorigApply': state.latest_apply,
        'specPatch': state.spec_patch if state.spec_patch else None,
    }
