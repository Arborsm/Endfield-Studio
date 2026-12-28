"""EFMI compute-deformer parsing: pose palettes (t112), shape keys, and control specs."""
from __future__ import annotations

import re
import struct
from dataclasses import dataclass
from typing import Any

import numpy as np

from studio.pipeline.efmi.command_parser import BranchTracker
from studio.pipeline.efmi.expressions import eval_condition_default

POSE_STRIDE = 56
POSE_FLOATS = 14  # s(3) t(3) qr(4) qd(4)
SHAPE_CONFIG_BYTES = (2 + 33) * 16  # 560
SHAPE_KEY_LIMIT = 127
SHAPE_RANGE_TABLE_OFFSET = 3 * 16  # byte 48
SHAPE_BATCH_START_OFFSET = 2 * 16  # byte 32


def decode_pose_frames(data: bytes, bone_count: int) -> np.ndarray:
    """Decode a t112 pose buffer to ``(n_frames, bone_count, 14)`` float32."""
    if bone_count <= 0:
        raise ValueError(f'pose bone_count must be positive, got {bone_count}')
    frame_bytes = bone_count * POSE_STRIDE
    if len(data) < frame_bytes or len(data) % frame_bytes:
        raise ValueError(
            f'pose buffer {len(data)} bytes is not a whole number of {frame_bytes}-byte frames'
        )
    frames = len(data) // frame_bytes
    arr = np.frombuffer(data, dtype='<f4').reshape(
        frames, bone_count, POSE_FLOATS
    )
    return arr.copy()


def pose_frame_counts_equal(lengths: list[int], bone_counts: list[int]) -> bool:
    """Merged-palette constraint: every component pose must yield the same frame count."""
    counts = set()
    for length, bones in zip(lengths, bone_counts, strict=False):
        if bones <= 0 or length % (bones * POSE_STRIDE):
            return False
        counts.add(length // (bones * POSE_STRIDE))
    return len(counts) == 1


def parse_shape_key_config(data: bytes) -> tuple[int, np.ndarray]:
    """Parse a PoolShapeKeyBatchConfigs blob into ``(batch_start, table u32[128])``."""
    if len(data) != SHAPE_CONFIG_BYTES:
        raise ValueError(
            f'shape key config must be {SHAPE_CONFIG_BYTES} bytes, got {len(data)}'
        )
    batch_start = struct.unpack_from('<I', data, SHAPE_BATCH_START_OFFSET)[0]
    table = np.frombuffer(
        data, dtype='<u4', count=128, offset=SHAPE_RANGE_TABLE_OFFSET
    ).copy()
    return batch_start, table


@dataclass
class ShapeKeyDelta:
    """One extracted sparse shape key's vertex IDs and additive float32 deltas."""

    key_id: int
    vertex_ids: np.ndarray
    xyz: np.ndarray

    @property
    def count(self) -> int:
        return len(self.vertex_ids)


def extract_shape_key_delta(
    config_data: bytes, ids_data: bytes, deltas_data: bytes, key_id: int
) -> ShapeKeyDelta | None:
    """Extract one shape key's sparse deltas. Returns None for empty/invalid keys."""
    if key_id < 0 or key_id >= SHAPE_KEY_LIMIT:
        return None
    if len(ids_data) % 4 or len(deltas_data) != len(ids_data) // 4 * 6:
        return None
    try:
        batch_start, table = parse_shape_key_config(config_data)
    except ValueError:
        return None
    total_entries = len(ids_data) // 4
    start = batch_start + int(table[key_id])
    end = batch_start + int(table[key_id + 1])
    if start < 0 or end < start or end > total_entries:
        return None
    if end == start:
        return None
    ids = np.frombuffer(ids_data, dtype='<u4')[start:end].copy()
    raw = np.frombuffer(deltas_data, dtype='<f2').reshape(-1, 3)[start:end]
    xyz = raw.astype(np.float32).copy()
    return ShapeKeyDelta(key_id=key_id, vertex_ids=ids, xyz=xyz)


def apply_shape_key(
    positions: np.ndarray, delta: ShapeKeyDelta, weight: float = 1.0
) -> np.ndarray:
    """Apply a sparse delta to base positions (the pre-skinning morph step)."""
    out = positions.copy()
    valid = delta.vertex_ids < len(out)
    ids = delta.vertex_ids[valid]
    out[ids] += delta.xyz[valid] * np.float32(weight)
    return out


_SHAPE_VALUE_RE = re.compile(
    r'\(?\s*sin\(\s*\$([A-Za-z0-9_]+)\s*(?:([+-])\s*([0-9.]+)\s*)?\)\s*\+\s*1\s*\)?\s*/\s*2'
)
_POOL_RE = re.compile(r'^(Pool\w+)\[', re.IGNORECASE)


@dataclass
class ShapeKeyPass:
    """One INI-declared shape key pass: a key of one component driven by a variable."""

    component: str
    key_id: int
    variable: str
    offset: float = 0.0
    configs_resource: str = ''
    ids_resource: str = ''
    deltas_resource: str = ''
    positions_resource: str = ''


def scan_shape_key_passes(sections) -> list[ShapeKeyPass]:
    """Scan parsed INI sections for EFMI shape key declarations."""
    pools: dict[str, dict[str, str]] = {}
    for section in sections:
        component = ''
        pending: list[tuple[str, str]] = []
        for raw in section.lines:
            line = raw.split(';', 1)[0].strip()
            if '=' not in line:
                continue
            left, right = (part.strip() for part in line.split('=', 1))
            if left.lstrip('$').lower() == 'componentid':
                component = right
                continue
            pm = _POOL_RE.match(left)
            if pm:
                pending.append((pm.group(1).lower(), right))
        if component:
            pools.setdefault(component, {}).update(pending)

    passes: list[ShapeKeyPass] = []
    for section in sections:
        component = ''
        key_id = -1
        value_match = None
        for raw in section.lines:
            line = raw.split(';', 1)[0].strip()
            if '=' not in line:
                continue
            left, right = (part.strip() for part in line.split('=', 1))
            lkey = left.lstrip('$').lower()
            if lkey == 'componentid':
                component = right
                continue
            if lkey == 'shapekeyid':
                try:
                    key_id = int(right)
                except ValueError:
                    pass
                continue
            if lkey == 'shapekeyvalue':
                value_match = _SHAPE_VALUE_RE.search(right.replace(' ', ''))
                continue
        if value_match and component and key_id >= 0:
            sign = -1.0 if value_match.group(2) == '-' else 1.0
            offset = (
                sign * float(value_match.group(3))
                if value_match.group(3)
                else 0.0
            )
            comp_pools = pools.get(component, {})
            passes.append(
                ShapeKeyPass(
                    component=component,
                    key_id=key_id,
                    variable=value_match.group(1),
                    offset=offset,
                    configs_resource=comp_pools.get(
                        'poolshapekeybatchconfigs', ''
                    ),
                    ids_resource=comp_pools.get('poolshapekeyvertexids', ''),
                    deltas_resource=comp_pools.get(
                        'poolshapekeyvertexoffsets', ''
                    ),
                    positions_resource=comp_pools.get(
                        'poolvertexpositions', ''
                    ),
                )
            )
    return passes


LINEAR_SHADER_TOKENS = ('advshapekey', 'position_shape_linear', 'shapes.hlsl')
_BLEND_FILE_RE = re.compile(
    r'Component(\d+)_VB0(?:_([A-Za-z0-9]+))?\.buf$', re.IGNORECASE
)
_LIMIT_RE = re.compile(r'\*\s*\$?\\?\w*\\?shapekeylimit', re.IGNORECASE)


@dataclass
class LinearShapeKey:
    """One GIMI-style linear morph target bound to a component VB0."""

    component: int | None
    part: str
    variable: str
    exaggerated: bool
    weight_index: int
    blend_resource: str
    blend_filename: str
    base_resource: str
    base_filename: str
    multi_key: bool


def scan_linear_shape_keys(sections, resources: dict) -> list[LinearShapeKey]:
    """Scan parsed INI sections + resource defs for GIMI-style linear shape keys."""
    out: list[LinearShapeKey] = []
    for section in sections:
        name = (
            getattr(section, 'name', '') or getattr(section, 'header', '') or ''
        )
        if not name.lower().startswith('customshader'):
            continue
        lines = getattr(section, 'lines', []) or []
        cs = ''
        for raw in lines:
            line = raw.split(';', 1)[0].strip()
            if re.match(r'^cs\s*=', line, re.I):
                cs = line.split('=', 1)[1].strip().lower().replace('\\', '/')
                break
        if not any(tok in cs for tok in LINEAR_SHADER_TOKENS):
            continue
        multi = 'advshapekey' in cs

        if 'shapes.hlsl' in cs:
            # Simple GIMI shape shader: each ``x88 = $Var`` block copies a
            # different blend VB0 into cs-t51 and reuses the same weight slot.
            # The generic slot map keeps only the last block, so walk the
            # passes in order and emit one key per blend buffer.
            pass_var = ''
            pass_base = ''
            pass_blend = ''
            for raw in lines:
                line = raw.split(';', 1)[0].strip()
                if '=' not in line:
                    continue
                left, right = (part.strip() for part in line.split('=', 1))
                lkey = left.lower()
                wm = re.fullmatch(r'x(8[8-9]|9[0-4])', lkey)
                if wm:
                    pass_var = right.lstrip('$').split()[0]
                    pass_base = ''
                    pass_blend = ''
                    continue
                bm = re.fullmatch(r'cs-t(5[0-7])', lkey)
                if bm:
                    res = re.sub(
                        r'^(?:copy|ref|res|reference)\s+', '', right, flags=re.I
                    ).strip()
                    slot = int(bm.group(1))
                    if slot == 50:
                        pass_base = res
                    elif slot == 51:
                        pass_blend = res
                    continue
                if lkey == 'dispatch' or lkey.startswith('dispatch'):
                    if pass_var and pass_base and pass_blend:
                        rd = resources.get(pass_blend)
                        filename = (getattr(rd, 'filename', '') or '') if rd else ''
                        fm = _BLEND_FILE_RE.search(filename.replace('\\', '/'))
                        component = int(fm.group(1)) if fm else None
                        part = (fm.group(2) or 'base') if fm else pass_blend
                        base_rd = resources.get(pass_base)
                        out.append(
                            LinearShapeKey(
                                component=component,
                                part=part,
                                variable=pass_var,
                                exaggerated=False,
                                weight_index=88,
                                blend_resource=pass_blend,
                                blend_filename=filename,
                                base_resource=pass_base,
                                base_filename=(
                                    (getattr(base_rd, 'filename', '') or '')
                                    if base_rd
                                    else ''
                                ),
                                multi_key=False,
                            )
                        )
                    pass_var = ''
                    pass_base = ''
                    pass_blend = ''
            continue

        weights: dict[int, tuple[str, bool]] = {}
        binds: dict[int, str] = {}
        base_res = ''
        for raw in lines:
            line = raw.split(';', 1)[0].strip()
            if '=' not in line:
                continue
            left, right = (part.strip() for part in line.split('=', 1))
            lkey = left.lower()
            wm = re.fullmatch(r'x(8[8-9]|9[0-4])', lkey)
            if wm:
                varname = ''
                vm = re.search(r'\\([A-Za-z0-9_]+)\s*(?:\*|$)', right)
                if vm:
                    varname = vm.group(1)
                elif right.startswith('$'):
                    varname = right.lstrip('$').split()[0]
                if varname and 'shapekeylimit' not in varname.lower():
                    weights[int(wm.group(1))] = (
                        varname,
                        bool(_LIMIT_RE.search(right)),
                    )
                continue
            bm = re.fullmatch(r'cs-t(5[0-7])', lkey)
            if bm:
                res = re.sub(
                    r'^(?:copy|ref|res|reference)\s+', '', right, flags=re.I
                ).strip()
                if res.lower() == 'null':
                    continue
                slot = int(bm.group(1))
                if slot == 50:
                    base_res = base_res or res
                elif slot not in binds:
                    binds[slot] = res

        for slot, res_name in sorted(binds.items()):
            weight_index = 88 + (slot - 51)
            variable, exaggerated = weights.get(weight_index, ('', False))
            rd = resources.get(res_name)
            filename = (getattr(rd, 'filename', '') or '') if rd else ''
            fm = _BLEND_FILE_RE.search(filename.replace('\\', '/'))
            component = int(fm.group(1)) if fm else None
            part = (fm.group(2) or 'base') if fm else res_name
            base_rd = resources.get(base_res)
            out.append(
                LinearShapeKey(
                    component=component,
                    part=part,
                    variable=variable,
                    exaggerated=exaggerated,
                    weight_index=weight_index,
                    blend_resource=res_name,
                    blend_filename=filename,
                    base_resource=base_res,
                    base_filename=(
                        (getattr(base_rd, 'filename', '') or '')
                        if base_rd
                        else ''
                    ),
                    multi_key=multi,
                )
            )
    return out


def extract_linear_delta(
    base_vb0_path, blend_path, stride: int = 16, *, layout=None
) -> np.ndarray:
    """Dense per-vertex position delta: ``blend - base``, both stride-16 VB0 layouts."""
    from studio.pipeline.efmi.resources import buffer_payload

    from studio.pipeline.efmi.buffer_layouts import related_layout

    base = buffer_payload(base_vb0_path, layout)
    blend = buffer_payload(blend_path, related_layout(blend_path, layout))
    if len(base) != len(blend):
        raise ValueError(
            f'blend/base size mismatch: {len(blend)} vs {len(base)}'
        )
    if len(base) % stride:
        raise ValueError(
            f'vb0 size {len(base)} not divisible by stride {stride}'
        )
    base_pos = base.reshape(-1, stride)[:, :12].copy().view('<f4').reshape(-1, 3)
    blend_pos = (
        blend.reshape(-1, stride)[:, :12].copy().view('<f4').reshape(-1, 3)
    )
    return (blend_pos - base_pos).astype(np.float32)


@dataclass
class ShapeControlSpec:
    """Metadata for an EFMI shape-key weight control or switch-driven binding."""

    variable: str
    label: str = ''
    min_value: float = 0.0
    max_value: float = 1.0
    default_value: float = 0.0
    driver_var: str | None = None
    driver_values: dict[int, float] | None = None


_FLOAT_LIT = r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?'
_SLIDER_MUL_RE = re.compile(
    rf'^(\$[\\\w]+)\s*=\s*\$[\\\w]*selectedvalue\w*\s*\*\s*({_FLOAT_LIT})$',
    re.IGNORECASE,
)
_SLIDER_DIV_RE = re.compile(
    rf'^\$current_slider_value\s*=\s*(\$[\\\w]+)\s*/\s*({_FLOAT_LIT})$',
    re.IGNORECASE,
)
_CONST_FLOAT_ASSIGN_RE = re.compile(rf'^(\$[\\\w]+)\s*=\s*({_FLOAT_LIT})$')
_CLAMP_GUARD_RE = re.compile(rf'^(?:if|elif)\s+(\$[\\\w]+)\s*([<>])=?\s*({_FLOAT_LIT})$', re.I)
_INTERP_Z88_RE = re.compile(
    r'^z88\s*=\s*(\$[\\\w]+)\s*\*\s*(\d+)\s*-\s*(\d+)$', re.IGNORECASE
)
_LABEL_COMMENT_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_ -]{0,48}$')


def _lookup_default(
    var: str, defaults_cf: dict[str, int | float]
) -> float:
    low = var.casefold()
    if low in defaults_cf:
        val = float(defaults_cf[low])
        return 0.0 if val <= -999.0 else val
    if '\\' in low:
        leaf = '$' + low.rsplit('\\', 1)[-1]
        if leaf in defaults_cf:
            val = float(defaults_cf[leaf])
            return 0.0 if val <= -999.0 else val
    return 0.0


def scan_shape_controls(
    sections: list[Any],
    defaults: dict[str, int | float] | None = None,
    key_swaps: dict[str, dict[str, Any]] | None = None,
    *,
    dense_drivers: set[str] | frozenset[str] = frozenset(),
) -> dict[str, ShapeControlSpec]:
    """Scan INI sections for shape-key control ranges, labels, and switch drivers."""
    defaults_map = defaults or {}
    defaults_cf = {k.casefold(): v for k, v in defaults_map.items()}
    limit_default = 2.0
    for k, v in defaults_cf.items():
        if k.endswith('shapekeylimit') and float(v) > 0:
            limit_default = float(v)
            break

    specs: dict[str, ShapeControlSpec] = {}
    by_cf: dict[str, ShapeControlSpec] = {}

    def _ensure_spec(
        var: str, label: str = '', max_val: float = 1.0
    ) -> ShapeControlSpec:
        cf = var.casefold()
        spec = by_cf.get(cf)
        if spec is None:
            default_val = _lookup_default(var, defaults_cf)
            clean_label = label or var.lstrip('$').rsplit('\\', 1)[-1]
            spec = ShapeControlSpec(
                variable=var,
                label=clean_label,
                min_value=0.0,
                max_value=max(1.0, max_val),
                default_value=default_val,
            )
            specs[var] = spec
            by_cf[cf] = spec
        else:
            if label and (
                not spec.label
                or spec.label.casefold()
                == spec.variable.lstrip('$').rsplit('\\', 1)[-1].casefold()
            ):
                spec.label = label
            if max_val > spec.max_value:
                spec.max_value = max_val
        return spec

    for driver in sorted(dense_drivers):
        _ensure_spec(driver)

    # 1. Discover shape variables from packed, linear, and interpolated compute shaders.
    for section in sections:
        sec_name = getattr(section, 'name', '') or ''
        if not sec_name.lower().startswith('customshader'):
            continue
        lines = getattr(section, 'lines', []) or []
        pre_dispatch: list[str] = []
        has_packed = {'cs-t51': False, 'cs-t52': False, 'cs-t53': False, 'cs-u5': False}
        cs_val = ''
        for raw in lines:
            code = raw.partition(';')[0].strip()
            low = code.lower()
            if low.startswith('dispatch'):
                if 'shapes.hlsl' in cs_val:
                    # Simple shape shaders can contain several x88/blend passes
                    # in one section; keep scanning after each dispatch.
                    continue
                break
            pre_dispatch.append(raw)
            if '=' in code:
                lk, rk = (p.strip() for p in code.split('=', 1))
                lkl = lk.lower()
                if lkl in has_packed and rk.lower() != 'null':
                    has_packed[lkl] = True
                elif lkl == 'cs':
                    cs_val = rk.lower().replace('\\', '/')
            im = _INTERP_Z88_RE.match(code)
            if im:
                _ensure_spec(im.group(1))

        if all(has_packed.values()):
            for idx, raw in enumerate(pre_dispatch):
                code, sep, comment = raw.partition(';')
                code = code.strip()
                m = re.fullmatch(r'x\d+\s*=\s*(\$[\\\w]+)', code, re.I)
                if not m:
                    continue
                var = m.group(1)
                lbl = comment.strip() if sep else ''
                if not lbl and idx + 1 < len(pre_dispatch):
                    nxt = pre_dispatch[idx + 1].strip()
                    if nxt.startswith(';'):
                        cand = nxt.lstrip(';').strip()
                        if _LABEL_COMMENT_RE.fullmatch(cand):
                            lbl = cand
                _ensure_spec(var, label=lbl)
        elif any(tok in cs_val for tok in LINEAR_SHADER_TOKENS):
            for raw in pre_dispatch:
                code = raw.partition(';')[0].strip()
                if '=' not in code:
                    continue
                lk, rk = (p.strip() for p in code.split('=', 1))
                if not re.fullmatch(r'x(8[8-9]|9[0-4])', lk.lower()):
                    continue
                vm = re.search(r'(\$[\\\w]+)', rk)
                if not vm or 'shapekeylimit' in vm.group(1).lower():
                    continue
                exag = bool(_LIMIT_RE.search(rk))
                _ensure_spec(
                    vm.group(1),
                    max_val=(limit_default if exag else 1.0),
                )

    # 0. EFMIv1 GPU shape keys: `$shapekey_value = $Var` before Shapes are applied.
    for section in sections:
        pending: str = ''
        for raw in getattr(section, 'lines', ()) or ():
            code = raw.partition(';')[0].strip()
            if not code:
                continue
            assign = re.match(r'^\$shapekey_value\s*=\s*(\$[\\\w]+)\s*$', code, re.I)
            if assign:
                pending = assign.group(1)
                continue
            if pending and re.search(
                r'(?:^run\s*=.*setshapekey|^run\s*=\s*CustomShader\\EFMIv1\\ShapeKeySetter)',
                code,
                re.I,
            ):
                _ensure_spec(pending)
                pending = ''

    if not specs:
        return specs

    # 2. Inspect GUI slider setter sections for scale multipliers > 1.0
    #    (e.g. `$nipple_big_weight = $watchSelectedValue * 2`).
    slider_driven_cf: set[str] = set()
    for section in sections:
        sec_name = getattr(section, 'name', '') or ''
        if not sec_name.lower().startswith('commandlist'):
            continue
        clamp = None
        for raw in section.lines:
            code = raw.partition(';')[0].strip()
            if not code:
                continue
            # Pointer-driven sliders may never name a selected-value variable.
            # The upper/lower limit must also be written back to that same input.
            if clamp and (assignment := _CONST_FLOAT_ASSIGN_RE.fullmatch(code)):
                key = assignment[1].casefold()
                limit = float(clamp[3])
                if key == clamp[1].casefold() and key in by_cf and float(assignment[2]) == limit:
                    control = by_cf[key]
                    if clamp[2] == '>':
                        control.max_value = max(control.max_value, limit)
                    else:
                        control.min_value = min(control.min_value, limit)
                    slider_driven_cf.add(key)
            clamp = _CLAMP_GUARD_RE.fullmatch(code)
            mm = _SLIDER_MUL_RE.match(code)
            if mm and mm.group(1).casefold() in by_cf:
                scale = float(mm.group(2))
                if scale > 0:
                    spec = by_cf[mm.group(1).casefold()]
                    spec.max_value = max(spec.max_value, scale)
                slider_driven_cf.add(mm.group(1).casefold())
                continue
            dm = _SLIDER_DIV_RE.match(code)
            if dm and dm.group(1).casefold() in by_cf:
                scale = float(dm.group(2))
                if scale > 0:
                    spec = by_cf[dm.group(1).casefold()]
                    spec.max_value = max(spec.max_value, scale)
                slider_driven_cf.add(dm.group(1).casefold())
                continue
            if 'watchselectedvalue' in code.lower():
                lhs = code.split('=', 1)[0].strip().casefold()
                if lhs in by_cf:
                    slider_driven_cf.add(lhs)

    # 3. Detect deterministic switch-driven shape weights in `[Present]`
    #    (e.g. `if $jacket_mode == 0 -> $no_suit_weight = 0.0 else -> 1.0`).
    switch_domains: dict[str, tuple[str, list[int]]] = {}
    for k, meta in (key_swaps or {}).items():
        vals = [
            int(v)
            for v in (meta.get('values') or ())
            if isinstance(v, (int, float))
        ]
        if vals:
            switch_domains[k.casefold()] = (k, sorted(set(vals)))

    if switch_domains:
        present_writes: dict[str, list[tuple[list[str], float]]] = {}
        for section in sections:
            if (getattr(section, 'name', '') or '').casefold() != 'present':
                continue
            tracker = BranchTracker()
            for raw in section.lines:
                code = raw.partition(';')[0].strip()
                if not code:
                    continue
                low = code.lower()
                if low.startswith('if '):
                    tracker.push_if(code[3:].strip())
                    continue
                if low.startswith('elif '):
                    tracker.next_elif(code[5:].strip())
                    continue
                if low.startswith('else if '):
                    tracker.next_elif(code[8:].strip())
                    continue
                if low == 'else':
                    tracker.next_else()
                    continue
                if low == 'endif':
                    tracker.pop_endif()
                    continue
                cm = _CONST_FLOAT_ASSIGN_RE.match(code)
                if (
                    cm
                    and tracker.conditions
                    and cm.group(1).casefold() in by_cf
                    and cm.group(1).casefold() not in slider_driven_cf
                ):
                    present_writes.setdefault(
                        cm.group(1).casefold(), []
                    ).append((tracker.conditions, float(cm.group(2))))

        for shape_cf, branches_list in present_writes.items():
            if len(branches_list) < 2:
                continue
            used_switches: set[str] = set()
            valid = True
            for cond_stack, _val in branches_list:
                for c in cond_stack:
                    for v in re.findall(r'\$[\\\w]+', c):
                        vcf = v.casefold()
                        if vcf in switch_domains:
                            used_switches.add(vcf)
                        else:
                            valid = False
                            break
                    if not valid:
                        break
                if not valid:
                    break
            if not valid or len(used_switches) != 1:
                continue
            drv_cf = next(iter(used_switches))
            # A button that toggles its own value is not a derived weight.
            if drv_cf == shape_cf:
                continue
            drv_canon, domain_vals = switch_domains[drv_cf]
            table: dict[int, float] = {}
            complete = True
            for state_val in domain_vals:
                env = {drv_canon: state_val}
                matched_val: float | None = None
                for cond_stack, rhs_val in branches_list:
                    if all(
                        eval_condition_default(c, env) is True
                        for c in cond_stack
                    ):
                        matched_val = rhs_val
                if matched_val is None:
                    complete = False
                    break
                table[state_val] = matched_val
            if complete and len(set(table.values())) >= 2:
                spec = by_cf[shape_cf]
                spec.driver_var = drv_canon
                spec.driver_values = table
                drv_default = int(_lookup_default(drv_canon, defaults_cf))
                if drv_default in table:
                    spec.default_value = table[drv_default]
                spec.min_value = min(spec.min_value, min(table.values()))
                spec.max_value = max(spec.max_value, max(table.values()))

    for driver in dense_drivers:
        spec = by_cf[driver.casefold()]
        spec.min_value, spec.max_value = 0.0, 1.0
        spec.default_value = min(1.0, max(0.0, spec.default_value))
        if spec.driver_values:
            spec.driver_values = {k: min(1.0, max(0.0, v)) for k, v in spec.driver_values.items()}
    return specs
