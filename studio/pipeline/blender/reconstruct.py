"""Blender-side reconstruction runner for EFMI mods.

Run with:
blender -b --factory-startup -noaudio --python studio/pipeline/blender/reconstruct.py -- <mod_root> <output_blend> <preview_dir> <manifest_json> [diffuse_manifest]
"""
from __future__ import annotations

from collections.abc import Mapping
import json
import math
from dataclasses import replace
from itertools import product
from pathlib import Path
import re
import sys
import time
from typing import Any

try:
    import bpy
except ImportError:  # pragma: no cover - imported outside Blender
    bpy = None  # type: ignore[assignment]
import numpy as np

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.pipeline.blender.export.conditions import combine_conditions  # noqa: E402
from studio.pipeline.blender.export.shape_bindings import (  # noqa: E402
    extract_shape_control_specs,
)
from studio.pipeline.efmi.bone_offsets import resolve_draw_bone_offset  # noqa: E402
from studio.pipeline.efmi.buffers import decode_indices  # noqa: E402
from studio.pipeline.efmi.buffers import decode_normals_10_10_10_2  # noqa: E402
from studio.pipeline.efmi.buffers import decode_packed_tangents  # noqa: E402
from studio.pipeline.efmi.buffers import frames_missing  # noqa: E402
from studio.pipeline.efmi.buffers import decode_positions  # noqa: E402
from studio.pipeline.efmi.buffers import draw_buffer_cache_key, endpoint_mesh_matches  # noqa: E402
from studio.pipeline.efmi.buffers import decode_texcoords  # noqa: E402
from studio.pipeline.efmi.buffers import read_structured  # noqa: E402
from studio.pipeline.efmi.buffers import resource_path  # noqa: E402
from studio.pipeline.efmi.deformers import extract_linear_delta  # noqa: E402
from studio.pipeline.efmi.deformers import scan_linear_shape_keys  # noqa: E402
from studio.pipeline.efmi.dense_morphs import MorphFrame, dense_draw_shapes  # noqa: E402
from studio.pipeline.efmi.morph_endpoints import discover_morph_endpoints, driver_key  # noqa: E402
from studio.pipeline.efmi.parser import compact_range  # noqa: E402
from studio.pipeline.efmi.parser import default_condition_visible  # noqa: E402
from studio.pipeline.efmi.parser import load_mesh_buffers  # noqa: E402
from studio.pipeline.efmi.parser import parse_mod  # noqa: E402
from studio.pipeline.efmi.draw_plan import expand_toggle_aliases  # noqa: E402
from studio.pipeline.efmi.time_variables import parsed_time_variables  # noqa: E402
from studio.pipeline.efmi.user_state import read_persisted_user_state  # noqa: E402

_THIS_RES_RE = re.compile(
    r'^this\s*=\s*(?:(?:ref|res|reference)\s+)?([^\s;]+)$',
    re.IGNORECASE,
)
_PERSIST_DECL_RE = re.compile(
    r'^(?:global\s+)?persist\s+(\$[A-Za-z0-9_\\]+)',
    re.IGNORECASE,
)


def parse_args(argv: list[str] | None = None) -> list[Path | None]:
    """Parse CLI arguments after ``--``."""
    if argv is None:
        args = sys.argv[sys.argv.index('--') + 1 :] if '--' in sys.argv else []
    else:
        args = list(argv)
    positional: list[str] = []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == '--adapters':
            i += 2
            continue
        if arg.startswith('--'):
            i += 1
            continue
        positional.append(arg)
        i += 1
    if len(positional) < 4:
        raise SystemExit(
            'usage: studio/pipeline/blender/reconstruct.py -- '
            '<mod_root> <output_blend> <preview_dir> <manifest_json> '
            '[<diffuse_manifest>] [--adapters JSON]'
        )
    return [Path(x) for x in positional[:4]] + [
        Path(positional[4]) if len(positional) > 4 else None
    ]


def parse_adapter_switches(argv: list[str] | None = None) -> dict[str, bool] | None:
    """Return the ``--adapters JSON`` switches after ``--``, or ``None``."""
    if argv is None:
        args = sys.argv[sys.argv.index('--') + 1 :] if '--' in sys.argv else []
    else:
        args = list(argv)
    for i, arg in enumerate(args):
        raw: str | None = None
        if arg == '--adapters' and i + 1 < len(args):
            raw = args[i + 1]
        elif arg.startswith('--adapters='):
            raw = arg.split('=', 1)[1]
        if raw is not None:
            try:
                return {str(k): bool(v) for k, v in json.loads(raw).items()}
            except (TypeError, ValueError):
                return None
    return None


def parse_fail_on_broken_draws(argv: list[str] | None = None) -> bool:
    """Return True when ``--fail-on-broken-draws`` (or ``--no-skip-broken-draws``) is set."""
    if argv is None:
        args = sys.argv[sys.argv.index('--') + 1 :] if '--' in sys.argv else []
    else:
        args = list(argv)
    return any(
        arg in ('--fail-on-broken-draws', '--no-skip-broken-draws')
        for arg in args
    )


def material_decisions_for(
    mod_root: Path,
    parsed: Any,
    adapter_switches: Mapping[str, bool] | None = None,
    profile: Mapping[str, Any] | None = None,
) -> dict[tuple[int, int], Any]:
    """Return the adapters' material decisions for ``parsed``, keyed by draw.

    ``None`` switches mean every adapter runs; a switched-off adapter decides
    nothing, so its draws keep the fallback path.
    """
    from studio.pipeline.adapters import AdapterContext, decide_materials

    return decide_materials(
        AdapterContext(
            mod_root=mod_root,
            package=None,
            official_package=None,
            parsed=parsed,
            profile=profile,
        ),
        adapter_switches,
    )


def write_material_decision(obj: Any, decision: Any) -> None:
    """Attach ``decision`` to ``obj`` beside ``efmi_texture_overrides_json``."""
    from studio.pipeline.efmi.material_decisions import (
        DECISION_PROP,
        serialize_material_decision,
    )

    obj[DECISION_PROP] = serialize_material_decision(decision)


def reset_scene() -> Any:
    """Reset Blender to an empty metric scene."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = 'METRIC'
    scene.unit_settings.scale_length = 1.0
    return scene


def new_collection(name: str, parent: Any = None) -> Any:
    """Create and link a Blender collection."""
    col = bpy.data.collections.new(name)
    (parent or bpy.context.scene.collection).children.link(col)
    return col


def safe_name(name: str, limit: int = 58) -> str:
    """Sanitize a string for Blender object/datablock names."""
    bad = '<>:"/\\|?*'
    for ch in bad:
        name = name.replace(ch, '_')
    return name[:limit]


def load_image(path: Path) -> Any:
    """Load and pack an image into Blender if present."""
    if not path.is_file():
        return None
    try:
        img = bpy.data.images.load(str(path), check_existing=True)
        try:
            img.pack()
        except RuntimeError:
            pass
        return img
    except Exception as exc:
        print(f'IMAGE_FAIL {path.name}: {exc}')
        return None


def material_for(resource_name: str | None, texture_path: Path | None) -> Any:
    """Create or reuse a preview material for reconstructed viewport inspection."""
    mat_name = safe_name(
        resource_name.replace('Resource-', 'M_')
        if resource_name
        else 'M_untextured'
    )
    mat = bpy.data.materials.get(mat_name)
    if mat:
        return mat
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    mat.diffuse_color = (0.55, 0.55, 0.60, 1.0)
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    bsdf = nodes.get('Principled BSDF')
    if bsdf:
        bsdf.inputs['Roughness'].default_value = 0.68
        if 'Specular' in bsdf.inputs:
            bsdf.inputs['Specular'].default_value = 0.25
    if texture_path and texture_path.is_file():
        img = load_image(texture_path)
        if img:
            tex = nodes.new('ShaderNodeTexImage')
            tex.name = 'EFMI Diffuse Preview'
            tex.image = img
            if bsdf:
                links.new(tex.outputs['Color'], bsdf.inputs['Base Color'])
    return mat


def genuine_component_texture_refs(comp: Any, parsed: Any) -> dict[str, str]:
    """Return component-wide fallback textures, excluding mid-CommandList bleed.

    When all draws on ``comp`` have empty ``draw.texture_refs``, ``comp.texture_refs``
    represents genuine component-wide bindings (e.g. non-merged RabbitFX INIs).
    When individual draws carry scoped ``draw.texture_refs``, only resources
    originating from ``[TextureOverride*]`` ``this = ...`` hash overrides qualify
    as component-wide fallbacks for draws whose ``draw.texture_refs`` was empty.
    """
    comp_tex = dict(getattr(comp, 'texture_refs', {}) or {})
    if not comp_tex:
        return {}
    draws = list(getattr(comp, 'draws', ()) or ())
    any_draw_has_tex = any(bool(getattr(d, 'texture_refs', None)) for d in draws)
    if not any_draw_has_tex:
        return comp_tex

    hash_override_resources: set[str] = set()
    sections = list(
        getattr(parsed, 'all_sections', None)
        or getattr(parsed, 'sections', ())
        or ()
    )
    for sec in sections:
        if not sec.name.casefold().startswith('textureoverride'):
            continue
        for raw in sec.lines or ():
            ln = raw.partition(';')[0].strip()
            m = _THIS_RES_RE.match(ln)
            if m:
                hash_override_resources.add(m.group(1).casefold())

    draw_bound_resources = {
        str(res).casefold()
        for d in draws
        for res in (getattr(d, 'texture_refs', {}) or {}).values()
    }
    filtered: dict[str, str] = {}
    for kind, res_name in comp_tex.items():
        rcf = str(res_name).casefold()
        if rcf in hash_override_resources or rcf not in draw_bound_resources:
            filtered[kind] = res_name
    return filtered


def resolve_draw_texture_overrides(
    draw: Any,
    comp_fallbacks: dict[str, str],
    parsed: Any,
    extra_draw_refs: Mapping[str, str] | None = None,
) -> dict[str, dict[str, str]]:
    """Merge ``draw.texture_refs`` over verified ``comp_fallbacks``."""
    # One rule for what is a vanilla dump or a staging name, shared with
    # ``postprocess``: a draw's or a component's binding to one of them never
    # reaches a material slot, so the clean binding overrides it.
    from studio.pipeline.efmi.postprocess import is_polluted_binding as _polluted

    draw_refs = {
        k: v
        for k, v in (getattr(draw, 'texture_refs', {}) or {}).items()
        if not _polluted(v, parsed.resources)
    }
    src_tex = dict(comp_fallbacks)
    src_tex.update(draw_refs)
    if extra_draw_refs:
        for k, v in extra_draw_refs.items():
            if not _polluted(v, parsed.resources):
                src_tex.setdefault(k, v)
    texture_meta: dict[str, dict[str, str]] = {}
    for kind, resource_name in src_tex.items():
        if _polluted(resource_name, parsed.resources):
            continue
        resource = parsed.resources.get(resource_name)
        if resource and resource.normalized_filename:
            texture_meta[kind] = {
                'resource': resource_name,
                'path': resource.normalized_filename,
            }
    return texture_meta


def _resource_copy_assignments(parsed: Any) -> dict[str, str]:
    cached = getattr(parsed, '_resource_copy_assignments', None)
    if cached is not None:
        return cached
    resources = getattr(parsed, 'resources', None) or {}
    res_by_cf = {str(k).casefold(): v for k, v in resources.items()}
    copies: dict[str, str] = {}
    sections = list(
        getattr(parsed, 'all_sections', None)
        or getattr(parsed, 'sections', ())
        or ()
    )
    copy_re = re.compile(
        r'^([^\s=;]+)\s*=\s*(?:(?:copy|ref|reference)\s+)?([^\s,;]+)$',
        re.IGNORECASE,
    )
    for sec in sections:
        for raw in getattr(sec, 'lines', ()) or ():
            line = str(raw).partition(';')[0].strip()
            match = copy_re.match(line)
            if not match:
                continue
            lhs = match.group(1)
            rhs = match.group(2)
            lcf = lhs.casefold()
            rcf = rhs.casefold()
            if rcf in ('null', lcf) or '->' in rhs:
                continue
            if rcf not in res_by_cf:
                continue
            existing = copies.get(lcf)
            if existing is None:
                copies[lcf] = rhs
            else:
                cur_res = res_by_cf.get(existing.casefold())
                new_res = res_by_cf.get(rcf)
                if (
                    (cur_res is None or not getattr(cur_res, 'normalized_filename', None))
                    and new_res is not None
                    and getattr(new_res, 'normalized_filename', None)
                ):
                    copies[lcf] = rhs
    try:
        parsed._resource_copy_assignments = copies
    except (AttributeError, TypeError):
        pass
    return copies


def _file_backed_copy_source(parsed: Any, resource_name: str) -> str:
    initial = str(resource_name or '')
    resource = getattr(parsed, 'resources', {}).get(initial)
    if resource is None or resource.normalized_filename:
        return initial
    copies = _resource_copy_assignments(parsed)
    current = initial
    seen = {current.casefold()}
    while True:
        source = copies.get(current.casefold())
        if not source or source.casefold() in seen:
            return current
        seen.add(source.casefold())
        source_resource = getattr(parsed, 'resources', {}).get(source)
        if source_resource is not None and source_resource.normalized_filename:
            return source
        current = source


def is_native_redraw_passthrough(draw: Any) -> bool:
    """Whether a numeric draw merely replays the intercepted native draw.

    These commands bind only a saved/native index buffer before issuing the
    original numeric draw.  Their vertex streams remain the game's live native
    VB bindings, not files shipped by the mod, so interpreting them with the
    component's replacement streams corrupts topology.
    """
    resources = getattr(draw, 'resources', None) or {}
    return bool(resources.get('ib')) and not any(
        resources.get(key) for key in ('vb0', 'vb1', 'vb2')
    )


def effective_draw_resources(
    mod_root: Path,
    parsed: Any,
    comp: Any,
    draw: Any,
) -> dict[str, str]:
    """Resolve ``(ib, vb0, vb1, vb2)`` for ``draw``, handling static/multi-LOD binds."""
    res_names = dict(getattr(comp, 'resources', {}) or {})
    res_names.update(getattr(draw, 'resources', {}) or {})
    if res_names.get('vb2') and res_names.get('vb2') == res_names.get('vb0'):
        res_names.pop('vb2', None)

    ib_name = res_names.get('ib', '')
    ib_def = parsed.resources.get(ib_name) if ib_name else None
    need_count = int(getattr(draw, 'first', 0)) + int(getattr(draw, 'count', 0))
    if ib_def and ib_def.normalized_filename and need_count > 0:
        ib_path = (mod_root / ib_def.normalized_filename).resolve()
        elem_bytes = 2 if '16' in str(ib_def.format or '') else 4
        if ib_path.is_file() and (ib_path.stat().st_size // elem_bytes) < need_count:
            sections = list(
                getattr(parsed, 'all_sections', None)
                or getattr(parsed, 'sections', ())
                or ()
            )
            cur_group: dict[str, str] = {}
            groups: list[dict[str, str]] = []
            for sec in sections:
                if f'component{comp.component_id}' not in sec.name.lower():
                    continue
                for raw in sec.lines or ():
                    ln = raw.partition(';')[0].strip()
                    low = ln.lower()
                    if low.startswith(('if ', 'elif ', 'else', 'endif')):
                        if cur_group.get('ib'):
                            groups.append(dict(cur_group))
                        cur_group = {}
                        continue
                    m_slot = re.match(
                        r'^(ib|vb0|vb1|vb2)\s*=\s*(?:ref\s+)?(\S+)$',
                        ln,
                        re.IGNORECASE,
                    )
                    if m_slot:
                        cur_group[m_slot.group(1).lower()] = m_slot.group(2)
                if cur_group.get('ib'):
                    groups.append(dict(cur_group))
                cur_group = {}
            for grp in groups:
                cand_ib = parsed.resources.get(grp.get('ib', ''))
                if not cand_ib or not cand_ib.normalized_filename:
                    continue
                cand_p = (mod_root / cand_ib.normalized_filename).resolve()
                c_bytes = 2 if '16' in str(cand_ib.format or '') else 4
                if cand_p.is_file() and (cand_p.stat().st_size // c_bytes) >= need_count:
                    res_names.update(grp)
                    if res_names.get('vb2') and res_names.get('vb2') == res_names.get('vb0'):
                        res_names.pop('vb2', None)
                    break
    for key in ('ib', 'vb0', 'vb1', 'vb2', 'vb3'):
        if res_names.get(key):
            res_names[key] = _file_backed_copy_source(parsed, res_names[key])
    vb0_def = parsed.resources.get(res_names.get('vb0', ''))
    vb3_def = parsed.resources.get(res_names.get('vb3', ''))
    if (
        (vb0_def is None or not vb0_def.normalized_filename)
        and vb3_def is not None
        and vb3_def.normalized_filename
    ):
        res_names['vb0'] = res_names['vb3']
    return res_names


def load_draw_buffers_safe(
    mod_root: Path,
    parsed: Any,
    resource_names: Mapping[str, str],
) -> dict[str, Any]:
    """Load draw buffers, decoding 0-bone static meshes when ``vb2`` is absent."""
    if resource_names.get('vb2'):
        return load_mesh_buffers(mod_root, parsed, dict(resource_names))

    def _res(key: str) -> Any:
        rname = resource_names.get(key)
        rd = parsed.resources.get(rname) if rname else None
        if rd is None or not rd.normalized_filename:
            raise KeyError(rname or key)
        return rd

    ib_def = _res('ib')
    vb0_def = _res('vb0')
    vb1_def = _res('vb1')
    frame_words = None
    ib = decode_indices(resource_path(mod_root, ib_def), ib_def)
    position_path = resource_path(mod_root, vb0_def)
    if vb0_def.stride == 40:
        rows = (
            read_structured(position_path, 40, vb0_def.layout)
            .copy()
            .view('<f4')
            .reshape(-1, 10)
        )
        pos = rows[:, :3].copy()
        normals = rows[:, 3:6].copy()
        tangents: np.ndarray | None = rows[:, 6:].copy()
    elif (
        vb0_def.stride == 24
        and (vb0_def.format or '').upper().removeprefix('DXGI_FORMAT_')
        == 'R32G32B32_FLOAT'
    ):
        rows = (
            read_structured(position_path, 24, vb0_def.layout)
            .copy()
            .view('<f4')
            .reshape(-1, 6)
        )
        pos, normals = rows[:, :3].copy(), rows[:, 3:].copy()
        tangents = None
    else:
        pos, encoded = decode_positions(position_path, vb0_def.stride or 16, vb0_def.layout)
        normals = decode_normals_10_10_10_2(encoded)
        tangents = decode_packed_tangents(encoded, normals)
        frame_words = encoded
    uv, extra_uvs = decode_texcoords(
        resource_path(mod_root, vb1_def), vb1_def.stride or 8, vb1_def.layout
    )
    if len(pos) != len(uv):
        raise ValueError(
            f'static vertex stream length mismatch: pos={len(pos)} uv={len(uv)}'
        )
    weights = np.zeros((len(pos), 4), dtype=np.float32)
    blend_indices = np.zeros((len(pos), 4), dtype=np.uint16)
    return {
        'ib': ib,
        'positions': pos,
        'position_path': str(position_path.resolve()),
        'normals': normals,
        **({'tangents': tangents} if tangents is not None else {}),
        **({'frame_words': frame_words} if frame_words is not None else {}),
        'uv': uv,
        'extra_uvs': extra_uvs,
        'weights': weights,
        'blend_indices': blend_indices,
        'blend_mode': 'static',
    }


def coalesce_emissive_overlay_draws(
    comp: Any,
    parsed: Any,
) -> tuple[list[tuple[int, Any]], dict[int, dict[str, str]]]:
    """Fold additive ``CustomShader_*Emissive*`` overlay passes onto base draws.

    When an EFMI mod draws an opaque base pass ``(first, count)`` followed by a
    ``CustomShader_*Emissive*`` / ``*Glow*`` additive overlay pass over the exact
    same ``(first, count)`` index range, exporting both as separate EFF ``Part``s
    would z-fight and overwrite the base PBR diffuse.  This helper folds the
    overlay's ``Emissive``/``GlowMap`` resource onto the matching base draw and
    drops the duplicate geometry pass.
    """
    draws = list(getattr(comp, 'draws', ()) or ())
    if len(draws) < 2:
        return list(enumerate(draws)), {}

    defaults = dict(getattr(parsed, 'defaults', {}) or {})
    dynamic = set(getattr(parsed, 'dynamic_variables', set()) or ())
    extra_refs_by_idx: dict[int, dict[str, str]] = {}
    dropped_indices: set[int] = set()

    def _is_emissive_overlay(d: Any) -> bool:
        mname = str(getattr(d, 'mesh_name', '') or '').lower()
        if 'customshader' not in mname:
            return False
        return 'emissive' in mname or 'glow' in mname

    # Scan INI sections once for `ps-t* = ref Resource*Emissive*` inside
    # `CustomShader_*` sections in case `d.texture_refs` didn't classify `ps-t62`.
    section_emissive_res: dict[str, str] = {}
    for sec in (
        getattr(parsed, 'all_sections', None)
        or getattr(parsed, 'sections', ())
        or ()
    ):
        if 'customshader' not in sec.name.lower():
            continue
        for raw in sec.lines or ():
            ln = raw.partition(';')[0].strip()
            m_tex = re.match(
                r'^ps-t\d+\s*=\s*(?:ref\s+)?([A-Za-z0-9_\\]+)$',
                ln,
                re.IGNORECASE,
            )
            if m_tex:
                rname = m_tex.group(1)
                if 'emissive' in rname.lower() or 'glow' in rname.lower():
                    section_emissive_res[sec.name.casefold()] = rname

    base_indices = [
        idx for idx, d in enumerate(draws) if not _is_emissive_overlay(d)
    ]
    if not base_indices:
        return list(enumerate(draws)), {}

    for idx, d in enumerate(draws):
        if not _is_emissive_overlay(d):
            continue
        matching_bases = [
            b_idx
            for b_idx in base_indices
            if int(draws[b_idx].first) == int(d.first)
            and int(draws[b_idx].count) == int(d.count)
        ]
        if not matching_bases:
            continue
        dropped_indices.add(idx)
        # Only transfer the overlay's emissive map if this overlay branch is
        # reachable at default state (e.g. skip dead `$is_maxpot == 1` branch).
        if not default_condition_visible(d.conditions, defaults, dynamic):
            continue
        em_res = (getattr(d, 'texture_refs', {}) or {}).get(
            'Emissive'
        ) or (getattr(d, 'texture_refs', {}) or {}).get('GlowMap')
        if not em_res:
            em_res = section_emissive_res.get(
                str(getattr(d, 'mesh_name', '')).casefold()
            )
        if em_res:
            for b_idx in matching_bases:
                extra_refs_by_idx.setdefault(b_idx, {}).setdefault(
                    'Emissive', em_res
                )

    kept = [
        (idx, d) for idx, d in enumerate(draws) if idx not in dropped_indices
    ]
    return kept, extra_refs_by_idx


def extract_persist_variables(parsed: Any) -> list[str]:
    """Return sorted ``$var`` names declared ``persist`` in ``[Constants]``."""
    explicit = set(getattr(parsed, 'persist_variables', set()) or ())
    sections = list(
        getattr(parsed, 'all_sections', None)
        or getattr(parsed, 'sections', ())
        or ()
    )
    for sec in sections:
        if sec.name.casefold() != 'constants':
            continue
        for raw in sec.lines or ():
            ln = raw.partition(';')[0].strip()
            m = _PERSIST_DECL_RE.match(ln)
            if m:
                explicit.add(m.group(1))
    return sorted(explicit)


def extract_float_key_swaps(parsed: Any) -> dict[str, list[float]]:
    """Return float cycle domains (e.g. ``$stocking_opacity = [1.0, 0.85, ...]``)."""
    out: dict[str, list[float]] = {}
    raw_map = getattr(parsed, 'float_key_swaps', None) or {}
    for k, vals in raw_map.items():
        flist = [float(v) for v in vals]
        if any(not float(v).is_integer() for v in flist):
            out[str(k)] = flist

    sections = list(
        getattr(parsed, 'controller_sections', None)
        or getattr(parsed, 'all_sections', None)
        or getattr(parsed, 'sections', ())
        or ()
    )
    for sec in sections:
        if not sec.name.casefold().startswith('key'):
            continue
        cond = str(sec.kv.get('condition') or sec.kv.get('Condition') or '').strip()
        for raw in sec.lines or ():
            ln = raw.partition(';')[0].strip()
            if not ln.startswith('$') or '=' not in ln:
                continue
            lhs, rhs = (p.strip() for p in ln.split('=', 1))
            parts = [p.strip() for p in rhs.split(',') if p.strip()]
            if len(parts) < 2:
                continue
            try:
                fvals = [float(p) for p in parts]
            except ValueError:
                continue
            if any(not fv.is_integer() for fv in fvals):
                out.setdefault(lhs, list(dict.fromkeys(fvals)))
                # Ensure `key_swaps` knows the key if not disabled by `condition = 0`.
                if lhs not in parsed.key_swaps:
                    key_str = '' if cond.casefold() in ('0', '0.0', 'false') else str(
                        sec.kv.get('key') or sec.kv.get('Key') or ''
                    )
                    parsed.key_swaps[lhs] = {
                        'section': sec.name,
                        'key': key_str,
                        'type': 'cycle',
                        'values': list(range(len(out[lhs]))),
                    }
    return out


def set_custom_props(
    obj: Any,
    draw: Any,
    comp: Any,
    blend_mode: str,
    unique_vertices: int,
) -> None:
    """Attach EFMI draw/component custom properties onto ``obj``."""
    obj['efmi_component'] = comp.component_id
    obj['efmi_pixel_constants_json'] = json.dumps(getattr(draw, 'pixel_constants', {}))
    material_cid = getattr(draw, 'material_component_id', None)
    if material_cid is not None:
        obj['efmi_material_component'] = material_cid
    elif 'efmi_material_component' in obj:
        del obj['efmi_material_component']
    obj['efmi_hash'] = comp.hash or ''
    obj['efmi_mesh_name'] = draw.mesh_name
    obj['efmi_draw_first'] = draw.first
    obj['efmi_draw_count'] = draw.count
    obj['efmi_conditions'] = combine_conditions(draw.conditions)
    obj['efmi_ttl_draw'] = draw.ttl
    if draw.ttl_alpha is not None:
        obj['efmi_ttl_alpha'] = float(draw.ttl_alpha)
    ttl_alpha_expr = getattr(draw, 'ttl_alpha_expr', None)
    if ttl_alpha_expr:
        obj['efmi_ttl_alpha_expr'] = str(ttl_alpha_expr)
    if draw.ttl_mask_channel is not None:
        obj['efmi_ttl_mask_channel'] = draw.ttl_mask_channel
    obj['efmi_color_bindings_json'] = json.dumps(
        draw.color_bindings,
        ensure_ascii=False,
        separators=(',', ':'),
    )
    cutout_refs = getattr(draw, 'cutout_refs', None) or []
    if cutout_refs:
        serializable_cutouts = [
            [list(conds) if isinstance(conds, (list, tuple)) else [str(conds)], str(res)]
            for conds, res in cutout_refs
        ]
        obj['efmi_cutout_refs_json'] = json.dumps(
            serializable_cutouts,
            ensure_ascii=False,
            separators=(',', ':'),
        )
    if draw.runtime_texture_slots:
        obj['efmi_runtime_texture_slots_json'] = json.dumps(
            draw.runtime_texture_slots,
            ensure_ascii=False,
            sort_keys=True,
            separators=(',', ':'),
        )
    obj['efmi_commented_vertex_count'] = draw.commented_vertex_count or -1
    obj['efmi_unique_vertex_count'] = unique_vertices
    obj['efmi_blend_mode'] = blend_mode
    obj['reconstruction_status'] = (
        'geometry_uv_normals_static'
        if blend_mode == 'static'
        else 'geometry_uv_normals_numeric_vertex_groups'
    )


def add_vertex_groups(
    obj: Any,
    weights: np.ndarray,
    blend_indices: np.ndarray,
) -> None:
    """Create ``vg_<slot>`` vertex groups from decoded skinning buffers."""
    if (
        weights.size == 0
        or (weights.ndim == 2 and weights.shape[1] == 0)
        or blend_indices.size == 0
    ):
        obj['efmi_vertex_group_meaning'] = (
            'static unweighted mesh (bones_count == 0)'
        )
        obj['efmi_vertex_group_count'] = 0
        return

    w = np.asarray(weights)
    bi = np.asarray(blend_indices)
    n_verts = len(w)
    pos_mask = w > 0.0
    wq = np.zeros(w.shape, dtype=np.int64)
    if pos_mask.any():
        wq[pos_mask] = np.rint(w[pos_mask].astype(np.float64) * 65535.0).astype(np.int64)
    valid_mask = pos_mask & (wq > 0)
    v_idx, c_idx = np.nonzero(valid_mask)
    bones_arr = bi[v_idx, c_idx].astype(np.int64, copy=False)
    quants_arr = wq[v_idx, c_idx]

    unweighted_idx = np.flatnonzero(~valid_mask.any(axis=1))
    if unweighted_idx.size:
        existing_bones = set(np.unique(bones_arr).tolist()) if bones_arr.size else set()
        default_bone = min(existing_bones) if existing_bones else 0
        if bi.ndim == 2 and bi.shape[1] > 0:
            fb_arr = bi[unweighted_idx, 0].astype(np.int64, copy=False)
        else:
            fb_arr = np.zeros(unweighted_idx.size, dtype=np.int64)
        if existing_bones:
            repair_bones = np.array(
                [int(fb) if int(fb) in existing_bones else default_bone for fb in fb_arr.tolist()],
                dtype=np.int64,
            )
        else:
            repair_bones = fb_arr
        repair_quants = np.full(unweighted_idx.size, 65535, dtype=np.int64)
        v_idx = np.concatenate([v_idx, unweighted_idx])
        bones_arr = np.concatenate([bones_arr, repair_bones])
        quants_arr = np.concatenate([quants_arr, repair_quants])
        obj['unweighted_verts_repaired'] = int(unweighted_idx.size)

    groups: dict[int, Any] = {}
    if v_idx.size:
        order = np.lexsort((v_idx, quants_arr, bones_arr))
        b_sorted = bones_arr[order]
        q_sorted = quants_arr[order]
        v_sorted = v_idx[order]
        changes = np.empty(b_sorted.size, dtype=np.bool_)
        changes[0] = True
        if b_sorted.size > 1:
            changes[1:] = (b_sorted[1:] != b_sorted[:-1]) | (q_sorted[1:] != q_sorted[:-1])
        starts = np.flatnonzero(changes)
        ends = np.append(starts[1:], b_sorted.size)
        for s_pos, e_pos in zip(starts.tolist(), ends.tolist()):
            bone = int(b_sorted[s_pos])
            weight_u16 = int(q_sorted[s_pos])
            group = groups.get(bone)
            if group is None:
                group = obj.vertex_groups.new(name=f'vg_{bone:03d}')
                groups[bone] = group
            group.add(v_sorted[s_pos:e_pos].tolist(), weight_u16 / 65535.0, 'REPLACE')

    obj['efmi_vertex_group_meaning'] = (
        'numeric merged-skeleton bone slots; bone names are not present in the EFMI package'
    )
    obj['efmi_vertex_group_count'] = len(groups)


def apply_boss_palette(
    obj: Any,
    slot_map: dict[str, Any],
    component: dict[str, Any],
) -> None:
    """Remap SiBoss compute-baked bone weights and apply authored mesh scale."""
    from mathutils import Matrix
    from studio.pipeline.efmi.boss_palettes import bake_weights

    rows = {**slot_map['boss_shared_rows'], **component['boss_rows']}
    paths = {
        int(slot): info['path']
        for entry in slot_map['components'].values()
        for slot, info in entry['slots'].items()
    }
    canonical = {path: slot for slot, path in paths.items()}
    canonical.update({
        info['path']: int(slot) for slot, info in component['slots'].items()
    })
    remapped_rows = {
        key: [(canonical[paths[slot]], w) for slot, w in row]
        for key, row in rows.items()
    }
    groups = {
        group.index: int(group.name[3:]) for group in obj.vertex_groups
    }
    weights = np.zeros((len(obj.data.vertices), 4), dtype=np.float32)
    indices = np.zeros(weights.shape, dtype=np.int32)
    for vertex in obj.data.vertices:
        for j, item in enumerate(vertex.groups):
            weights[vertex.index, j] = item.weight
            indices[vertex.index, j] = groups[item.group]
    weights, indices = bake_weights(weights, indices, remapped_rows)
    obj.vertex_groups.clear()
    add_vertex_groups(obj, weights, indices)
    obj.data.transform(
        Matrix.Scale(slot_map['boss_mesh_scale'], 4), shape_keys=True
    )


def _has_native_delta(values: np.ndarray) -> bool:
    """EFF_Blender.export_blend_shapes retains vectors of squared length > 1e-10."""
    return bool(np.any(np.einsum('ij,ij->i', values, values, dtype=np.float64) > 1e-10))


def add_linear_shape_keys(
    obj: Any,
    positions: np.ndarray,
    src_ids: np.ndarray,
    shape_keys: list[Any] | None,
    shape_specs: dict[str, dict[str, Any]] | None = None,
) -> list[str]:
    """Attach linear/packed morph targets as relative Blender shape keys."""
    added: list[str] = []
    if not shape_keys or len(src_ids) == 0:
        return added
    frames: dict[str, list[dict[str, Any]]] = {}
    interpolated: set[str] = set()
    specs = shape_specs or {}
    need = int(src_ids.max())
    # Keep every knot, including a return to rest, for any locally active
    # channel. Omitting a zero frame would change the interpolation curve.
    active_curves = set()
    for _, variable, frame, *weights in shape_keys:
        if weights and variable not in active_curves and any(
            _has_native_delta(values[src_ids])
            for values in (frame.positions, frame.normals, frame.tangents)
        ):
            active_curves.add(variable)
    for part, variable, dense_delta, *weights in shape_keys:
        if weights and variable not in active_curves:
            continue
        frame = dense_delta if isinstance(dense_delta, MorphFrame) else None
        if frame is not None:
            dense_delta = frame.positions
            if need >= len(dense_delta):
                raise ValueError(f'{part}: source vertex outside dense morph buffer')
        if len(dense_delta) <= need:
            # EFMIv1 shape buffers only cover the vertices they actually move; a
            # draw can reference higher vertex ids from the same VB.  Pad with
            # zeros instead of dropping the whole morph (the body mesh used to
            # lose every shape this way).
            padded = np.zeros((need + 1, 3), dtype=np.float32)
            padded[: len(dense_delta)] = np.asarray(dense_delta, dtype=np.float32)
            dense_delta = padded
        local = np.asarray(dense_delta, dtype=np.float32)[src_ids]
        local[:, 0] *= -1.0
        attributes = {}
        if frame is not None:
            for kind, values in (('Normal', frame.normals), ('Tangent', frame.tangents)):
                vectors = values[src_ids]
                if not _has_native_delta(vectors):
                    continue
                vectors[:, 0] *= -1.0
                attr = obj.data.attributes.new(
                    name=f'EFF_Morph{kind}_{len(added):03d}', type='FLOAT_VECTOR', domain='POINT',
                )
                attr.data.foreach_set('vector', vectors.ravel())
                attributes[kind.lower() + '_attribute'] = attr.name
        if not weights and not attributes:
            if frame is not None:
                if not _has_native_delta(local):
                    continue
            elif not np.any(np.abs(local) > 1e-7):
                continue
        if obj.data.shape_keys is None:
            obj.shape_key_add(name='Basis', from_mix=False)
        short_var = str(variable).lstrip('$').rsplit('\\', 1)[-1]
        spec = specs.get(short_var) or {}
        s_min = float(spec.get('min_value', 0.0))
        s_max = float(spec.get('max_value', 1.0))
        key = obj.shape_key_add(name=str(part), from_mix=False)
        local += positions
        key.data.foreach_set('co', local.ravel())
        key.slider_min = min(0.0, s_min)
        key.slider_max = max(1.0, s_max)
        key.value = 0.0
        obj[f'efmi_shapekey_{key.name}_variable'] = short_var
        if weights:
            interpolated.add(short_var)
        if weights or attributes:
            frames.setdefault(short_var if weights else key.name, []).append({
                'key': key.name, 'weight': weights[0] if weights else 100.0, **attributes,
            })
        added.append(key.name)
        if frame is not None and not weights:
            obj['efmi_dense_morph'] = True
    if frames:
        obj.data['eiem_blend_shapes_json'] = json.dumps([
            {'name': name, 'frames': entries}
            for name, entries in frames.items()
        ])
    if interpolated:
        obj['efmi_interpolated_channels'] = json.dumps(sorted(interpolated))
        # Follow source vertices through triangle culling. Coincident seam
        # vertices can have different deltas even at the same rest position.
        ids = obj.data.attributes.new(name='efmi_morph_vertex', type='INT', domain='POINT')
        ids.data.foreach_set('value', np.asarray(src_ids, dtype=np.int32))
    return added


def _bind_endpoint_materials(draw, component, decision, aliases):
    """Follow original draw/adapter resources, including masks used by later bakes."""
    def alias(name):
        return aliases.get(name.casefold(), name)

    def textures(mapping):
        return {kind: alias(name) for kind, name in mapping.items()}

    bound = replace(
        draw, texture_refs=textures(draw.texture_refs),
        color_bindings={cond: textures(kinds) for cond, kinds in draw.color_bindings.items()},
        cutout_refs=[(conds, alias(name)) for conds, name in draw.cutout_refs],
        handoffs=tuple((*event[:4], alias(event[4])) for event in draw.handoffs),
        runtime_texture_slots=textures(draw.runtime_texture_slots),
    )
    owner = replace(component, texture_refs=textures(component.texture_refs))
    if decision is not None:
        opacity, emission, transparency = decision.opacity, decision.emission, decision.transparency
        decision = replace(
            decision, textures=textures(decision.textures),
            opacity=replace(opacity, mask=alias(opacity.mask)) if opacity else None,
            emission=replace(emission, glow_resource=alias(emission.glow_resource)) if emission else None,
            transparency=replace(transparency, mask_resource=alias(transparency.mask_resource)) if transparency else None,
            bake_recipes=tuple(replace(recipe, inputs=tuple(map(alias, recipe.inputs)))
                               for recipe in decision.bake_recipes),
        )
    return bound, owner, decision


class EndpointDraws:
    """Specialize bound resources before skeletal attach and all material bakes."""

    def __init__(self, parsed: Any, *, enabled: bool = True):
        self.endpoints = discover_morph_endpoints(parsed) if enabled else []
        self.final_keys: dict[Path, tuple[np.ndarray, np.ndarray]] = {}
        self.controls = {endpoint.driver: endpoint.channel for endpoint in self.endpoints}
        self.groups = {driver: [e for e in self.endpoints if e.driver == driver] for driver in self.controls}
        self.parsed = parsed
        self.defaults = dict(parsed.defaults) if self.controls else parsed.defaults
        self.variants: list[dict[str, Any]] = []
        for driver in self.controls:
            for name in list(self.defaults):
                if driver_key(name) == driver:
                    self.defaults[name] = int(self.defaults[name] >= 1)
            self.defaults.setdefault(driver, 0)

    def variants_for(self, draw, comp, names, decision, buffer_loader, *, fallbacks=None, overlay=None):
        """Yield mutually exclusive variants only where a draw actually changes.

        Original draw bindings override component defaults before specialization.
        The cartesian product is restricted to axes used by this draw, including
        texture handoffs and masks; untouched draws do not acquire extra Parts.
        """
        if self.groups:
            # Filter inherited bindings before switching their file names;
            # otherwise scoped draw texture names can leak to other draws.
            if fallbacks is not None and fallbacks != comp.texture_refs:
                comp = replace(comp, texture_refs=fallbacks)
            if overlay:
                draw = replace(draw, texture_refs={**overlay, **draw.texture_refs})
        states = [(draw, comp, names, decision, set(), (), {})]
        for group in self.groups.values():
            variants = []
            relevant = {name.casefold() for name in names.values()}
            relevant.update(name.casefold() for name in (*draw.texture_refs.values(), *comp.texture_refs.values(),
                                                         *draw.runtime_texture_slots.values()))
            relevant.update(name.casefold() for _, name in draw.cutout_refs)
            relevant.update(name.casefold() for kinds in draw.color_bindings.values() for name in kinds.values())
            relevant.update(item[4].casefold() for item in draw.handoffs)
            if decision:
                relevant.update(name.casefold() for name in decision.textures.values())
                if decision.opacity:
                    relevant.add(decision.opacity.mask.casefold())
                if decision.emission:
                    relevant.add(decision.emission.glow_resource.casefold())
                if decision.transparency:
                    relevant.add(decision.transparency.mask_resource.casefold())
                relevant.update(name.casefold() for recipe in decision.bake_recipes for name in recipe.inputs)
            if not any(relevant.intersection(endpoint.full) for endpoint in group):
                continue
            if len(group) > 1:
                merged = {}
                for endpoint in group:
                    key = tuple(sorted((name, endpoint.rest[name], endpoint.full[name])
                                       for name in relevant.intersection(endpoint.full)))
                    if key in merged:
                        previous = merged[key]
                        merged[key] = replace(previous, conditions=(
                            f'({previous.conditions[0]}) || ({endpoint.conditions[0]})',))
                    else:
                        merged[key] = endpoint
                group = list(merged.values())
                if len(group) == 1:
                    group = [replace(group[0], conditions=())]
            for state, endpoint in product(states, group):
                source, owner, bindings, material, excluded, guards, changed = state
                if endpoint.conditions:
                    source = replace(source, conditions=[*source.conditions, *endpoint.conditions])

                base_names = {slot: endpoint.rest.get(name.casefold(), name) for slot, name in bindings.items()}
                full_names = {slot: endpoint.full.get(name.casefold(), name) for slot, name in bindings.items()}
                base_source, base_owner, base_material = _bind_endpoint_materials(source, owner, material, endpoint.rest)
                geometry = False
                if full_names != bindings and draw_buffer_cache_key(base_names) != draw_buffer_cache_key(full_names):
                    # A branch can bind an alternative IB/VB2 that is not valid
                    # at the endpoint. Leave that branch's own guard to select
                    # the endpoint draw, not a heuristic range fallback.
                    expressions = ' && '.join(f'({c})' for c in source.conditions)
                    from studio.pipeline.efmi.command_parser import _eval_sc

                    values = {endpoint.driver: 1}
                    endpoint_possible = _eval_sc(expressions, values) is not False
                    if endpoint_possible:
                        base = buffer_loader(base_names)
                        full = buffer_loader(full_names)
                        final = endpoint.final_keys.get(Path(base['position_path']))
                        positions = words = None
                        if final is not None:
                            if final not in self.final_keys:
                                from studio.pipeline.efmi.buffer_layouts import related_layout

                                vb = self.parsed.resources.get(base_names.get('vb0'))
                                window = related_layout(final, vb.layout if vb else None)
                                self.final_keys[final] = decode_positions(final, 16, window)
                            positions, words = self.final_keys[final]
                        geometry = not endpoint_mesh_matches(
                            base, full, source.first, source.count,
                            final_positions=positions, final_words=words,
                        )
                        if geometry:
                            right = full['ib'][source.first:source.first + source.count]
                            streams = [full[k] for k in ('positions', 'uv', 'weights', 'blend_indices')]
                            streams.extend(full.get('extra_uvs', {}).values())
                            if len(right) != source.count or int(right.max()) >= min(map(len, streams)):
                                raise ValueError(f'{endpoint.driver}=1 has incompatible draw streams')
                    else:
                        # This arm is unsatisfiable at 1 under the original guard.
                        variants.append((base_source, base_owner, base_names, base_material, excluded, guards, changed))
                        continue
                full_source, full_owner, full_material = _bind_endpoint_materials(source, owner, material, endpoint.full)
                if not geometry and full_source == base_source and full_owner == base_owner and full_material == base_material:
                    variants.append((base_source, base_owner, base_names, base_material, excluded, guards, changed))
                    continue
                variants.extend((
                    (base_source, base_owner, base_names, base_material, excluded, (*guards, (endpoint.driver, 0)), changed),
                    (full_source, full_owner, full_names if geometry else base_names, full_material,
                     excluded | ({endpoint.channel} if geometry else set()), (*guards, (endpoint.driver, 1)),
                     {**changed, endpoint.driver: 'mesh' if geometry else 'material'}),
                ))
            states = variants
        for source, owner, bindings, material, excluded, guards, changed in states:
            if guards:
                source = replace(source, conditions=[*source.conditions, *(f'{var} == {val}' for var, val in guards)])
            yield source, owner, bindings, material, excluded, dict(guards), changed

    def record(self, obj: Any, guards: dict, changed: dict, draw_index: int, buffers: dict, bindings: dict) -> None:
        if not guards:
            return
        obj['efmi_morph_endpoint_json'] = json.dumps(guards)
        row = {'object': obj.name, 'component': int(obj['efmi_component']),
               'draw_index': draw_index, 'states': guards, 'changes': changed}
        self.variants.append(row)
        if changed:
            obj['efmi_morph_endpoint_changes_json'] = json.dumps(changed)
            row['position_source'] = buffers['position_path']
            if 'mesh' in changed.values():
                row['streams'] = {slot: self.parsed.resources[name].normalized_filename
                                  for slot, name in bindings.items() if name in self.parsed.resources}
                obj['efmi_morph_endpoint_streams_json'] = json.dumps(row['streams'])

    def finish(self, scene: Any, manifest: dict) -> None:
        if self.controls:
            scene['efmi_morph_endpoints_json'] = json.dumps(self.controls)
            manifest['morph_endpoints'] = self.variants


def endpoint_shape_keys(keys, excluded):
    if not keys or not excluded:
        return keys
    drivers = {driver_key(channel) for channel in excluded}
    return [key for key in keys if driver_key(key[1]) not in drivers]


def read_diffuse_variants(path: Path | str | None) -> dict[str, Any]:
    """Load optional pre-baked compute-shader diffuse variant manifest."""
    return json.loads(Path(path).read_text(encoding='utf-8')) if path else {}


def build_mesh_object(
    draw: Any,
    comp: Any,
    buffers: dict[str, Any],
    collection: Any,
    material: Any,
    defaults: dict[str, Any],
    parsed: Any = None,
    shape_keys: list[Any] | None = None,
    diffuse_variants: dict[str, Any] | None = None,
    shape_specs: dict[str, dict[str, Any]] | None = None,
    endpoint_mesh: bool = False,
) -> tuple[Any, int, int]:
    """Reconstruct one EFMI draw range into a Blender mesh object."""
    compact = compact_range(
        buffers['positions'],
        buffers['uv'],
        buffers['normals'],
        buffers['weights'],
        buffers['blend_indices'],
        buffers['ib'],
        draw.first,
        draw.count,
        buffers.get('extra_uvs'),
    )
    src_ids = compact['src_ids']
    faces_np = compact['faces']
    positions = compact['positions'].copy()
    uv = compact['uv']
    normals = compact['normals'].copy()
    positions[:, 0] *= -1.0
    normals[:, 0] *= -1.0
    faces_np = faces_np[:, ::-1]

    p0 = positions[faces_np[:, 0]]
    p1 = positions[faces_np[:, 1]]
    p2 = positions[faces_np[:, 2]]
    area2 = np.linalg.norm(np.cross(p1 - p0, p2 - p0), axis=1)
    non_dup = (
        (faces_np[:, 0] != faces_np[:, 1])
        & (faces_np[:, 1] != faces_np[:, 2])
        & (faces_np[:, 2] != faces_np[:, 0])
    )
    valid_tri = non_dup & np.isfinite(area2) & (area2 > 1e-12)
    dropped_tris = int(len(faces_np) - np.sum(valid_tri))
    dropped_orphan_vertices = 0
    if dropped_tris > 0 and np.any(valid_tri):
        faces_np = faces_np[valid_tri]
        used_vertices, inverse = np.unique(faces_np.reshape(-1), return_inverse=True)
        dropped_orphan_vertices = int(len(positions) - len(used_vertices))
        if dropped_orphan_vertices:
            faces_np = inverse.reshape((-1, 3)).astype(np.uint32)
            positions = positions[used_vertices]
            uv = uv[used_vertices]
            normals = normals[used_vertices]
            compact['weights'] = compact['weights'][used_vertices]
            compact['blend_indices'] = compact['blend_indices'][used_vertices]
            src_ids = src_ids[used_vertices]
            compact['src_ids'] = src_ids
            if compact.get('extra_uvs'):
                compact['extra_uvs'] = {
                    channel: values[used_vertices]
                    for channel, values in compact['extra_uvs'].items()
                }

    # A draw written without packed frames decodes every normal to (0, 0, 1).
    # Zeroing them hands each vertex to the geometric-normal repair below;
    # the official frame transfer at export still overrides matched vertices.
    frame_words = buffers.get('frame_words')
    missing_frames = frames_missing(
        None if frame_words is None else np.asarray(frame_words)[src_ids]
    )
    if missing_frames:
        normals[:] = 0.0

    condition_suffix = ''
    if draw.conditions:
        condition_suffix = '__' + '_'.join(
            x.replace('$', '').replace(' ', '').replace('==', '=')
            for x in draw.conditions
        )
    obj_name = safe_name(
        f'C{comp.component_id}_{draw.mesh_name}{condition_suffix}'
    )
    mesh = bpy.data.meshes.new(obj_name)
    obj = bpy.data.objects.new(obj_name, mesh)
    if dropped_tris > 0:
        obj['degenerate_3d_tris_dropped'] = dropped_tris
    if dropped_orphan_vertices:
        obj['degenerate_orphan_vertices_dropped'] = dropped_orphan_vertices
    if missing_frames:
        obj['missing_normal_frames'] = int(len(src_ids))
        print(
            f'MISSING_NORMAL_FRAMES {obj_name}: {len(src_ids)} vertices, '
            'geometric normals used'
        )

    verts = positions.astype(np.float64).tolist()
    faces = faces_np.astype(np.uint32).tolist()
    mesh.from_pydata(verts, [], faces)
    mesh.validate(verbose=False)
    mesh.update()

    face_flat = faces_np.reshape(-1)
    uv_layer = mesh.uv_layers.new(name='UV0')
    # `decode_texcoords` already preserves native Unity/D3D11 UV0 (matching
    # `EFF_Blender` `eiem_coordinate_space = 'unity-y-up-left-handed'`), so
    # write directly into `UV0` without flipping V.
    # UV0 stays one value per vertex, as the source buffer has it.  A
    # triangle EFF_Blender cannot derive a tangent from is repaired just
    # before export (``transfer.repair_degenerate_triangles``); rewriting
    # corners here split their vertices on export and replaced the real UVs
    # of thin strap/gradient triangles.
    tri_uv = uv[faces_np].astype(np.float32)
    tri_uv[~np.isfinite(tri_uv)] = 0.0
    if draw.inverse_atlas_uv is not None:
        affine = np.asarray(draw.inverse_atlas_uv, dtype=np.float32)
        tri_uv = tri_uv * affine[:2] + affine[2:]
    loop_uv = tri_uv.reshape(-1)
    uv_layer.data.foreach_set('uv', loop_uv)
    uv_layer.active = True
    uv_layer.active_render = True

    extra_uvs = compact.get('extra_uvs') or {}
    uv_slots = [{
        'channel': 0,
        'layer': 'UV0',
        'dimension': 2,
        'zw': '',
    }]
    uv_dimensions = [2, 0, 0, 0, 0, 0, 0, 0]
    for channel, values in sorted(extra_uvs.items()):
        if (
            not 0 < channel < len(uv_dimensions)
            or values is None
            or len(values) != len(positions)
            or values.shape[1] not in (2, 4)
        ):
            continue
        layer_name = f'UV{channel}'
        extra_layer = mesh.uv_layers.new(name=layer_name)
        extra_layer.data.foreach_set(
            'uv', values[:, :2][face_flat].reshape(-1).astype(np.float32)
        )
        zw_name = ''
        if values.shape[1] == 4:
            zw_name = f'{layer_name}_ZW'
            zw_attr = mesh.attributes.new(
                name=zw_name, type='FLOAT2', domain='POINT'
            )
            zw_attr.data.foreach_set(
                'vector', values[:, 2:4].reshape(-1).astype(np.float32)
            )
        uv_slots.append({
            'channel': channel,
            'layer': layer_name,
            'dimension': int(values.shape[1]),
            'zw': zw_name,
        })
        uv_dimensions[channel] = int(values.shape[1])
    mesh['author_uv_dimensions_json'] = json.dumps(
        uv_dimensions, separators=(',', ':')
    )
    mesh['eiem_uv_dimensions_json'] = json.dumps(
        uv_dimensions, separators=(',', ':')
    )
    mesh['author_uv_slots_json'] = json.dumps(uv_slots, separators=(',', ':'))

    try:
        mesh.polygons.foreach_set(
            'use_smooth', np.ones(len(mesh.polygons), dtype=np.int8)
        )
        n_arr = normals.astype(np.float32).copy()
        n_len = np.linalg.norm(n_arr, axis=1)
        bad_n = ~np.isfinite(n_len) | (n_len <= 1e-6)
        if np.any(bad_n):
            geom_n = np.empty((len(mesh.vertices), 3), dtype=np.float32)
            mesh.vertices.foreach_get('normal', geom_n.ravel())
            g_len = np.linalg.norm(geom_n, axis=1)
            for idx in np.flatnonzero(bad_n):
                if np.isfinite(g_len[idx]) and g_len[idx] > 1e-6:
                    n_arr[idx] = geom_n[idx] / g_len[idx]
                else:
                    n_arr[idx] = (0.0, 0.0, 1.0)
            obj['degenerate_normals_repaired'] = int(np.sum(bad_n))
        mesh.normals_split_custom_set_from_vertices(n_arr.tolist())
        mesh.update()
        cn = np.empty((len(mesh.loops), 3), dtype=np.float32)
        mesh.corner_normals.foreach_get('vector', cn.ravel())
        cn_len = np.linalg.norm(cn, axis=1)
        bad_c = ~np.isfinite(cn_len) | (cn_len <= 1e-6)
        if np.any(bad_c):
            for idx in np.flatnonzero(bad_c):
                poly_n = mesh.polygons[idx // 3].normal
                if math.isfinite(poly_n.length) and poly_n.length > 1e-6:
                    cn[idx] = (poly_n.x, poly_n.y, poly_n.z)
                else:
                    cn[idx] = (0.0, 0.0, 1.0)
            mesh.normals_split_custom_set(cn.tolist())
            mesh.update()
            obj['degenerate_corner_normals_repaired'] = int(np.sum(bad_c))
    except Exception as exc:
        obj['normal_import_warning'] = str(exc)

    if 'tangents' in buffers:
        from studio.pipeline.blender.export.transfer import (
            record_normal_baseline,
        )
        from studio.pipeline.efmi.buffers import sanitize_authored_tangents

        frames = buffers['tangents'][src_ids].copy()
        if np.any(frames[:, 3]):
            frames[:, 0] *= -1
            src_n = n_arr if 'n_arr' in locals() else normals
            clean_n, clean_frames = sanitize_authored_tangents(src_n, frames)
            if np.any(clean_frames[:, 3]):
                for name, kind, field, values in (
                    ('Tangent', 'FLOAT_VECTOR', 'vector', clean_frames[:, :3]),
                    ('TangentSign', 'FLOAT', 'value', clean_frames[:, 3]),
                    ('SourceNormal', 'FLOAT_VECTOR', 'vector', clean_n),
                ):
                    attr = mesh.attributes.new(
                        name=name, type=kind, domain='POINT'
                    )
                    attr.data.foreach_set(
                        field, np.ascontiguousarray(values).ravel()
                    )
                record_normal_baseline(mesh)

    if material:
        obj.data.materials.append(material)

    blend_mode = str(buffers.get('blend_mode', ''))
    weights = compact['weights']
    blend_indices = compact['blend_indices']
    if (
        blend_mode == 'static'
        or weights.size == 0
        or (weights.ndim == 2 and weights.shape[1] == 0)
    ):
        obj['efmi_vertex_group_meaning'] = (
            'static unweighted mesh (bones_count == 0)'
        )
        obj['efmi_vertex_group_count'] = 0
    else:
        effective_bone_offset = int(comp.bone_index_offset or 0)
        if parsed is not None and not getattr(
            parsed, 'has_merged_skeleton', True
        ):
            effective_bone_offset = resolve_draw_bone_offset(
                comp, draw, parsed.components
            )
        if effective_bone_offset:
            blend_indices = blend_indices.astype(np.uint32) + effective_bone_offset
        add_vertex_groups(obj, weights, blend_indices)

    if shape_keys:
        added = add_linear_shape_keys(
            obj, positions, src_ids, shape_keys, shape_specs=shape_specs
        )
        if added:
            obj['efmi_shape_keys'] = ','.join(added)
            obj['efmi_shape_source'] = buffers['position_path']
    if endpoint_mesh and mesh.attributes.get('efmi_morph_vertex') is None:
        attr = mesh.attributes.new(name='efmi_morph_vertex', type='INT', domain='POINT')
        attr.data.foreach_set('value', np.asarray(src_ids, dtype=np.int32))
    set_custom_props(obj, draw, comp, blend_mode, len(src_ids))
    if diffuse_variants:
        outputs = {
            resource.casefold()
            for resource in draw.runtime_texture_slots.values()
        }
        matched = outputs.intersection(diffuse_variants)
        if len(matched) == 1:
            obj['efmi_baked_diffuse_variants_json'] = json.dumps(
                diffuse_variants[next(iter(matched))]
            )
    collection.objects.link(obj)
    dynamic_variables = (
        set(getattr(parsed, 'dynamic_variables', set()) or ())
        if parsed is not None
        else set()
    )
    if not default_condition_visible(
        draw.conditions, defaults, dynamic_variables
    ):
        obj.hide_set(True)
        obj['hidden_by_default_key_state'] = True

    return obj, len(src_ids), len(faces_np)


def clone_mesh_object(
    template_obj: Any,
    draw: Any,
    comp: Any,
    buffers: dict[str, Any],
    collection: Any,
    defaults: dict[str, Any],
    parsed: Any = None,
    unique_vertices: int = 0,
    triangle_count: int = 0,
    diffuse_variants: dict[str, Any] | None = None,
) -> tuple[Any, int, int]:
    """Fast-path clone for repeated draws sharing identical buffer slice & bone palette."""
    condition_suffix = ''
    if draw.conditions:
        condition_suffix = '__' + '_'.join(
            x.replace('$', '').replace(' ', '').replace('==', '=')
            for x in draw.conditions
        )
    obj_name = safe_name(
        f'C{comp.component_id}_{draw.mesh_name}{condition_suffix}'
    )
    obj = template_obj.copy()
    obj.data = template_obj.data.copy()
    obj.name = obj_name
    obj.data.name = obj_name
    for stale_key in (
        'efmi_ttl_alpha',
        'efmi_ttl_alpha_expr',
        'efmi_ttl_mask_channel',
        'efmi_cutout_refs_json',
        'efmi_runtime_texture_slots_json',
        'efmi_baked_diffuse_variants_json',
        'efmi_texture_overrides_json',
        'efmi_material_decision_json',
        'efmi_morph_endpoint_json',
        'efmi_morph_endpoint_changes_json',
        'efmi_morph_endpoint_streams_json',
        'hidden_by_default_key_state',
    ):
        if stale_key in obj:
            del obj[stale_key]
    set_custom_props(
        obj, draw, comp, str(buffers.get('blend_mode', '')), unique_vertices
    )
    if diffuse_variants:
        outputs = {
            resource.casefold()
            for resource in draw.runtime_texture_slots.values()
        }
        matched = outputs.intersection(diffuse_variants)
        if len(matched) == 1:
            obj['efmi_baked_diffuse_variants_json'] = json.dumps(
                diffuse_variants[next(iter(matched))]
            )
    collection.objects.link(obj)
    dynamic_variables = (
        set(getattr(parsed, 'dynamic_variables', set()) or ())
        if parsed is not None
        else set()
    )
    if not default_condition_visible(
        draw.conditions, defaults, dynamic_variables
    ):
        obj.hide_set(True)
        obj['hidden_by_default_key_state'] = True
    else:
        obj.hide_set(False)
    return obj, unique_vertices, triangle_count


def load_draw_shape_keys(mod_root: Path, parsed: Any) -> dict[Path, list[Any]]:
    """Collect linear, dense, packed, and interpolated shape-key deltas per VB0 path."""
    by_buffer: dict[Path, list[Any]] = {}
    sections = getattr(parsed, 'all_sections', None) or parsed.sections
    linear_keys = scan_linear_shape_keys(sections, parsed.resources)
    for lk in linear_keys:
        if lk.component is None or not lk.blend_filename or not lk.base_filename:
            continue
        try:
            delta = extract_linear_delta(
                mod_root / lk.base_filename, mod_root / lk.blend_filename,
                layout=getattr(parsed.resources.get(lk.base_resource), 'layout', None),
            )
        except Exception as exc:
            print(f'WARNING shape key {lk.part} comp{lk.component}: {exc}')
            continue
        base = (mod_root / lk.base_filename).resolve()
        by_buffer.setdefault(base, []).append((lk.part, lk.variable, delta))

    from studio.pipeline.efmi.indexed_shapes import indexed_draw_shapes
    from studio.pipeline.efmi.packed_shapes import interpolated_draw_shapes
    from studio.pipeline.efmi.packed_shapes import packed_draw_shapes

    for base, shape in dense_draw_shapes(mod_root, parsed.dense_morphs, parsed.resources):
        by_buffer.setdefault(base, []).append(shape)
    for base, shape in packed_draw_shapes(mod_root, sections, parsed.resources):
        by_buffer.setdefault(base, []).append(shape)
    for base, shape in indexed_draw_shapes(parsed.indexed_shapes):
        by_buffer.setdefault(base, []).append(shape)
    for base, shape in interpolated_draw_shapes(
        mod_root, sections, parsed.resources
    ):
        by_buffer.setdefault(base, []).append(shape)

    from studio.pipeline.efmi.efmi_v1_shapes import efmi_v1_draw_shapes

    for base, shape in efmi_v1_draw_shapes(mod_root, parsed):
        by_buffer.setdefault(base, []).append(shape)
    return by_buffer

def unclaimed_shape_warnings(parsed: Any) -> list[str]:
    """Name every morph compute pass that no shape extractor converts.

    ``load_draw_shape_keys`` collects what the extractors recognise and says
    nothing about the sections they skip.  This is the counterpart that keeps
    a mod's unconverted shape channels from vanishing without a report line.
    """
    from studio.pipeline.efmi.shape_coverage import unclaimed_shape_passes

    sections = getattr(parsed, 'all_sections', None) or parsed.sections
    return [
        f'{pass_["where"]}: cs={pass_["shader"]} morphs vertex buffer '
        f'{pass_["writes"]} from {pass_["reads"]}; no shape extractor '
        f'converts this binding, its shape channels are not exported as shape keys'
        for pass_ in unclaimed_shape_passes(
            sections, parsed.resources, dense_morphs=parsed.dense_morphs, indexed_shapes=parsed.indexed_shapes,
        )
    ]


def write_scene_efmi_metadata(
    scene: Any,
    mod_root: Path,
    parsed: Any,
    manifest_resources: dict[str, Any],
    failed_cids: set[int],
    shape_specs: dict[str, dict[str, Any]],
    native_passthrough_cids: set[int] | None = None,
) -> None:
    """Persist scene-level EFMI semantic metadata for ``export/entry.py``."""
    float_swaps = extract_float_key_swaps(parsed)
    persist_vars = extract_persist_variables(parsed)
    cond_tex_overrides = [
        {
            'hash': str(item.get('hash', '')),
            'conditions': list(item.get('conditions') or ()),
            'resource': str(item.get('resource', '')),
            'path': str(item.get('path', '')),
        }
        for item in (getattr(parsed, 'conditional_texture_overrides', ()) or ())
        if isinstance(item, dict)
    ]
    scene['efmi_reconstruction_source'] = str(mod_root)
    scene['efmi_switch_aliases_json'] = json.dumps(
        getattr(parsed, 'switch_aliases', {}), ensure_ascii=False, separators=(',', ':')
    )
    scene['efmi_key_swaps_json'] = json.dumps(
        parsed.key_swaps, ensure_ascii=False, separators=(',', ':')
    )
    scene['efmi_float_key_swaps_json'] = json.dumps(
        float_swaps, ensure_ascii=False, separators=(',', ':')
    )
    scene['efmi_persist_variables_json'] = json.dumps(
        persist_vars, ensure_ascii=False, separators=(',', ':')
    )
    # ``$var = time`` written unconditionally at [Present] top level re-runs
    # every frame, so the variable tracks wall-clock time (as opposed to a
    # one-shot trigger timestamp captured inside a conditional branch).
    # Export folds steady-state comparisons against these variables.
    # Time-driven frame counters (``$TShot = $TShot + 1`` inside an
    # ``if time >= ...`` block, e.g. costume-change transition sequences)
    # saturate at +infinity in steady state, exactly like wall-clock time
    # aliases, so they fold through the same export path.  The parser owns
    # discovery of both forms; the exporter and DrawPlan must fold the same
    # variables.
    time_vars = parsed_time_variables(parsed)
    scene['efmi_time_variables_json'] = json.dumps(
        sorted(time_vars), ensure_ascii=False, separators=(',', ':')
    )
    scene['efmi_defaults_json'] = json.dumps(
        parsed.defaults, ensure_ascii=False, separators=(',', ':')
    )
    scene['efmi_dynamic_variables_json'] = json.dumps(
        sorted(getattr(parsed, 'dynamic_variables', set()) or ()),
        ensure_ascii=False,
        separators=(',', ':'),
    )
    scene['efmi_resources_json'] = json.dumps(
        manifest_resources, ensure_ascii=False, separators=(',', ':')
    )
    scene['efmi_failed_components_json'] = json.dumps(
        sorted(failed_cids), separators=(',', ':')
    )
    scene['efmi_native_passthrough_components_json'] = json.dumps(
        sorted(native_passthrough_cids or ()), separators=(',', ':')
    )
    scene['efmi_toggle_aliases_json'] = json.dumps(
        getattr(parsed, 'toggle_aliases', {}) or {},
        ensure_ascii=False,
        separators=(',', ':'),
    )
    # Source expressions of the ``[CommandListProcessToggles]`` aliases.  The
    # exporter re-reads each object's raw condition text, which still names a
    # compound alias (``$draw_x``) rather than the switches it was built from,
    # and substitutes these before solving it.
    scene['efmi_toggle_alias_sources_json'] = json.dumps(
        expand_toggle_aliases(parsed),
        ensure_ascii=False,
        separators=(',', ':'),
    )
    scene['efmi_conditional_texture_overrides_json'] = json.dumps(
        cond_tex_overrides, ensure_ascii=False, separators=(',', ':')
    )
    scene['efmi_shape_specs_json'] = json.dumps(
        shape_specs, ensure_ascii=False, separators=(',', ':')
    )
    scene['efmi_user_state_json'] = json.dumps(
        read_persisted_user_state(mod_root),
        ensure_ascii=False,
        separators=(',', ':'),
    )


def record_draw_failure(manifest, cid, draw_index, draw, exc, *, fail_on_broken_draws: bool = False):
    reason = str(exc).replace(str(manifest['source']), '').lstrip('/\\') or type(exc).__name__
    failures = manifest.setdefault('reconstruction_failures', [])
    for row in failures:
        if row['component'] == cid and row['reason'] == reason:
            row['draws'].append(draw_index)
            break
    else:
        failures.append({'component': cid, 'draws': [draw_index], 'reason': reason,
                         'exception': type(exc).__name__})
    warning = f'Component{cid} draw {draw_index} {draw.mesh_name}: {reason}'
    print('ERROR' if fail_on_broken_draws else 'WARNING', warning)
    manifest['warnings'].append(warning)


def save_reconstruction_report(manifest_path, manifest, parsed, *, fail_on_broken_draws: bool = False):
    failures = manifest.get('reconstruction_failures', [])
    if failures:
        layouts = getattr(parsed, 'buffer_layouts', [])
        manifest['actionable_gaps'] = {
            'has_gaps': True, 'reconstruction_failures': failures,
            'summary_counts': {'reconstruction_failures': len(failures),
                               'buffer_layouts': sum(row['state'] == 'candidate' for row in layouts)},
            'buffer_layouts': layouts,
        }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding='utf-8')
    if failures:
        count = sum(len(row['draws']) for row in failures)
        if fail_on_broken_draws:
            print('REPORTS', manifest_path, flush=True)
            raise RuntimeError(f"Mesh reconstruction failed for {count} draws; export aborted: {failures[0]['reason']}")
        print(
            f"WARNING Mesh reconstruction skipped {count} broken draws; continuing export: {failures[0]['reason']}",
            flush=True,
        )


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for standalone EFMI `.blend` reconstruction."""
    mod_root, output_blend, preview_dir, manifest_path, diffuse_manifest = (
        parse_args(argv)
    )
    adapter_switches = parse_adapter_switches(argv)
    fail_on_broken_draws = parse_fail_on_broken_draws(argv)
    assert mod_root is not None
    assert output_blend is not None
    assert preview_dir is not None
    assert manifest_path is not None
    start = time.time()
    scene = reset_scene()
    parsed = parse_mod(mod_root)
    shape_specs = extract_shape_control_specs(parsed)
    shapes_by_buffer = load_draw_shape_keys(mod_root, parsed)
    diffuse_variants = read_diffuse_variants(diffuse_manifest)
    decisions = material_decisions_for(mod_root, parsed, adapter_switches)
    endpoint_draws = EndpointDraws(parsed)

    root_col = new_collection('EFMI Reconstructed')
    manifest: dict[str, Any] = {
        'source': str(mod_root),
        'output_blend': str(output_blend),
        'key_swaps': parsed.key_swaps,
        'resources': {
            name: {
                'filename': res.filename,
                'normalized_filename': res.normalized_filename,
            }
            for name, res in parsed.resources.items()
        },
        'objects': [],
        'warnings': unclaimed_shape_warnings(parsed),
        'notes': [
            'Geometry, UV0, encoded normals and numeric merged-skeleton vertex groups were reconstructed.',
            'Bone names, original skeleton hierarchy, exact material parameters and EFMITTL translucency are resolved during official attach and export.',
            'Hidden objects are variants whose condition evaluates false at default persisted key state.',
        ],
    }

    failed_cids: set[int] = set()
    for cid, comp in sorted(parsed.components.items()):
        if not comp.draws:
            continue
        comp_col = new_collection(
            f'Component{cid}_{comp.hash or "unknown"}', root_col
        )
        buffer_cache: dict[Any, Any] = {}

        def buffers_for_names(resource_names: dict[str, str]) -> dict[str, Any]:
            key = draw_buffer_cache_key(resource_names)
            if key not in buffer_cache:
                buffer_cache[key] = load_draw_buffers_safe(mod_root, parsed, resource_names)
            return buffer_cache[key]

        comp_fallbacks = genuine_component_texture_refs(comp, parsed)
        diffuse_res = comp_fallbacks.get('Diffuse')
        diffuse_file = None
        if diffuse_res and diffuse_res in parsed.resources:
            filename = parsed.resources[diffuse_res].normalized_filename
            if filename:
                diffuse_file = preview_dir / (Path(filename).stem + '.png')
        material = material_for(diffuse_res, diffuse_file)

        kept_draws, extra_emissive_by_idx = coalesce_emissive_overlay_draws(
            comp, parsed
        )
        any_draw_has_tex = any(
            bool(d.texture_refs) or bool(extra_emissive_by_idx.get(idx))
            for idx, d in kept_draws
        )
        for draw_index, draw in kept_draws:
            try:
                names = effective_draw_resources(mod_root, parsed, comp, draw)
                for variant in endpoint_draws.variants_for(
                    draw, comp, names, decisions.get((cid, draw_index)), buffers_for_names,
                    fallbacks=comp_fallbacks, overlay=extra_emissive_by_idx.get(draw_index),
                ):
                    branch, owner, bindings, decision, exclude, guards, changes = variant
                    buffers = buffers_for_names(bindings)
                    keys = shapes_by_buffer.get(Path(buffers['position_path']))
                    obj, unique_vertices, triangle_count = build_mesh_object(
                        branch, owner, buffers, comp_col, material, endpoint_draws.defaults,
                        parsed=parsed, shape_keys=endpoint_shape_keys(keys, exclude), endpoint_mesh=bool(exclude),
                        diffuse_variants=diffuse_variants, shape_specs=shape_specs,
                    )
                    obj['efmi_draw_index'] = int(draw_index)
                    endpoint_draws.record(obj, guards, changes, draw_index, buffers, bindings)
                    texture_meta = resolve_draw_texture_overrides(
                        branch, owner.texture_refs if owner is not comp else comp_fallbacks,
                        parsed, extra_draw_refs=extra_emissive_by_idx.get(draw_index),
                    )
                    if texture_meta or any_draw_has_tex:
                        obj['efmi_texture_overrides_json'] = json.dumps(texture_meta, ensure_ascii=False, separators=(',', ':'))
                    if decision is not None:
                        write_material_decision(obj, decision)
                    entry: dict[str, Any] = {
                        'object': obj.name, 'component': cid, 'hash': comp.hash, 'mesh_name': draw.mesh_name,
                        'first': draw.first, 'count': draw.count, 'conditions': branch.conditions,
                        'triangles': triangle_count, 'unique_vertices': unique_vertices,
                        'commented_vertex_count': draw.commented_vertex_count,
                        'shape_keys': obj.get('efmi_shape_keys', '').split(',') if obj.get('efmi_shape_keys') else [],
                        'hidden_by_default_key_state': bool(obj.get('hidden_by_default_key_state', False)),
                    }
                    if draw.commented_vertex_count and draw.commented_vertex_count != unique_vertices and not changes:
                        entry['vertex_count_mismatch'] = True
                        manifest['warnings'].append(
                            f'{obj.name}: INI comment says {draw.commented_vertex_count} '
                            f'vertices, actual unique range vertices {unique_vertices}'
                        )
                    manifest['objects'].append(entry)
                    print(f'OBJECT {obj.name}: {triangle_count} tris, {unique_vertices} verts')
            except Exception as exc:
                failed_cids.add(cid)
                record_draw_failure(
                    manifest, cid, draw_index, draw, exc,
                    fail_on_broken_draws=fail_on_broken_draws,
                )

    endpoint_draws.finish(scene, manifest)
    write_scene_efmi_metadata(
        scene,
        mod_root,
        parsed,
        manifest['resources'],
        failed_cids,
        shape_specs,
    )
    scene['efmi_reconstruction_notes'] = manifest['notes'][0]
    scene['efmi_missing_for_full_restore'] = (
        'bone names/hierarchy, Unity asset identities, original material parameters'
    )

    manifest['elapsed_seconds'] = round(time.time() - start, 3)
    manifest['object_count'] = len(manifest['objects'])
    manifest['triangle_count'] = sum(x['triangles'] for x in manifest['objects'])
    manifest['vertex_count_sum_across_split_objects'] = sum(
        x['unique_vertices'] for x in manifest['objects']
    )
    save_reconstruction_report(
        manifest_path, manifest, parsed,
        fail_on_broken_draws=fail_on_broken_draws,
    )
    output_blend.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(
        filepath=str(output_blend), check_existing=False
    )

    print(f'SAVED {output_blend}')
    print(f'MANIFEST {manifest_path}')
    print(f'ELAPSED {manifest["elapsed_seconds"]}s')
    return 0


if __name__ == '__main__':
    main()
