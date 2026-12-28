"""Per-lane (``.x/.y/.z/.w``) taint propagation and semantic extraction over IR.

Every register lane is tracked independently so that lighting or albedo in
``r0.xyz`` never pollutes alpha/mask values in ``r0.w``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
import re

from studio.pipeline.efmi.shader_ir.ir import (
    AlphaOrigin,
    CoordSpace,
    DiscardFact,
    INI_PARAMS_SLOT,
    IRInstr,
    IRProgram,
    LANE_INDEX,
    LANES,
    Operand,
    OutputChannelFact,
    PRIVATE_SLOT_MIN,
    ShaderAnalysis,
    ShaderStage,
    TextureSampleFact,
    VertexOutputFact,
)

_TIME_IDENT_RE = re.compile(r'time|frame|elapsed', re.I)
_DEPTH_NAME_RE = re.compile(r'depth|zbuf|scene_?z|depthmap', re.I)
_VIEW_NAME_RE = re.compile(r'view|camera|eye_?pos|cam_?pos|worldspacecamera|inv_?view', re.I)
_LIGHT_NAME_RE = re.compile(r'light|sun|dir_?light|shadow|radiance|irradiance|lambert|sh_', re.I)
_BONE_NAME_RE = re.compile(r'bone|skin|joint|matrix_?palette|blendweight|blendindices', re.I)
_MODE_NAME_RE = re.compile(r'mode|toggle|flag|enable|variant|switch|preset|option|mask_?mode', re.I)
_SCREEN_NAME_RE = re.compile(r'clip_?pos|screen_?pos|ndc|sv_?pos|frag_?coord|inv_?screen|screen_?size', re.I)
_TEX_TAG_RE = re.compile(r'^tex(?:_(uv|screen|lut|mixed|unknown))?:t(\d+)(?::([xyzw]))?$')
_INI_TAG_RE = re.compile(r'^ini:(\d+)(?:\.([xyzw]))?$')
_CB_TAG_RE = re.compile(r'^cb:(\d+)(?:\[\d+\])?(?:\.([xyzw]))?$')

_SAMPLE_OPS = frozenset({
    'sample', 'sample_l', 'sample_d', 'sample_b', 'sample_c', 'sample_c_lz',
    'gather4', 'gather4_c', 'gather4_po', 'gather4_po_c',
})
_LOAD_OPS = frozenset({'ld', 'ld_ms', 'ld_aoffimmi', 'ld_raw', 'ld_structured', 'ld_uav_typed'})
_CMP_OPS = {
    'lt': '<', 'ilt': '<', 'ult': '<',
    'le': '<=', 'ile': '<=', 'ule': '<=',
    'gt': '>', 'igt': '>', 'ugt': '>',
    'ge': '>=', 'ige': '>=', 'uge': '>=',
    'eq': '==', 'ieq': '==',
    'ne': '!=', 'ine': '!=',
}
_INVERT_CMP = {
    '<': '>=', '<=': '>', '>': '<=', '>=': '<', '==': '!=', '!=': '==',
}
_FLIP_CMP = {
    '<': '>', '<=': '>=', '>': '<', '>=': '<=', '==': '==', '!=': '!=',
}


@dataclass(frozen=True)
class CompareInfo:
    """Comparison metadata attached to a boolean/mask lane."""

    comparator: str
    lhs_tags: frozenset[str]
    rhs_tags: frozenset[str]
    lhs_const: float | None
    rhs_const: float | None
    is_mode_check: bool = False
    mode_var: str | None = None
    # When built via `and`/`or`, retains constituent comparisons.
    children: tuple[CompareInfo, ...] = ()

    @property
    def threshold(self) -> float | None:
        if self.rhs_const is not None and self.lhs_const is None:
            return self.rhs_const
        if self.lhs_const is not None and self.rhs_const is None:
            return self.lhs_const
        return None

    @property
    def effective_comparator(self) -> str:
        if self.rhs_const is not None and self.lhs_const is None:
            return self.comparator
        if self.lhs_const is not None and self.rhs_const is None:
            return _FLIP_CMP.get(self.comparator, self.comparator)
        return self.comparator

    @property
    def value_tags(self) -> frozenset[str]:
        if self.rhs_const is not None and self.lhs_const is None:
            return self.lhs_tags
        if self.lhs_const is not None and self.rhs_const is None:
            return self.rhs_tags
        return self.lhs_tags | self.rhs_tags


@dataclass(frozen=True)
class BinaryClampInfo:
    """Records a threshold clamp like ``if (a >= 0.995) a = 1.0`` or ``movc``."""

    threshold: float
    comparator: str
    clamped_to: float
    sources: frozenset[str]


@dataclass(frozen=True)
class LaneState:
    tags: frozenset[str] = frozenset()
    const_val: float | None = None
    cmp_info: CompareInfo | None = None
    clamps: tuple[BinaryClampInfo, ...] = ()
    # Difference expression ``src - const`` for ``clip(a - threshold)``
    sub_const: tuple[frozenset[str], float] | None = None
    # Track sample index that directly feeds this lane for channels_used reporting.
    sample_refs: frozenset[tuple[int, str]] = frozenset()


_EMPTY_LANE = LaneState()


def _union_lanes(a: LaneState, b: LaneState) -> LaneState:
    const_val = a.const_val if a.const_val == b.const_val else None
    cmp_info = a.cmp_info or b.cmp_info
    clamps = a.clamps
    if b.clamps:
        seen = set(clamps)
        clamps = clamps + tuple(c for c in b.clamps if c not in seen)
    return LaneState(
        tags=a.tags | b.tags,
        const_val=const_val,
        cmp_info=cmp_info,
        clamps=clamps,
        sub_const=a.sub_const or b.sub_const,
        sample_refs=a.sample_refs | b.sample_refs,
    )


def _expand_swizzle(swizzle: str, width: int = 4) -> tuple[str, ...]:
    if not swizzle:
        return LANES[:width]
    if len(swizzle) == 1:
        return (swizzle[0],) * width
    out = list(swizzle[:width])
    while len(out) < width:
        out.append(out[-1])
    return tuple(out)


def _expand_mask(mask: str) -> tuple[str, ...]:
    if not mask:
        return LANES
    out: list[str] = []
    for ch in mask.lower():
        lane = {'r': 'x', 'g': 'y', 'b': 'z', 'a': 'w'}.get(ch, ch)
        if lane in LANE_INDEX and lane not in out:
            out.append(lane)
    return tuple(out) if out else LANES


def _semantic_to_tags(sem: str, lane: str) -> frozenset[str]:
    upper = sem.upper()
    tags: set[str] = {f'input:{sem}'}
    if upper.startswith('TEXCOORD'):
        tags.add('uv')
        tags.add(f'uv:{sem}')
    elif upper.startswith('SV_POSITION') or upper == 'SV_POSITION0':
        tags.add('screen')
        tags.add('screen:SV_Position')
        if lane == 'z':
            tags.add('depth')
    elif upper.startswith('POSITION'):
        tags.add('position')
    elif upper.startswith('SV_VERTEXID'):
        tags.add('vertex_id')
    elif upper.startswith('COLOR'):
        tags.add('vertex_color')
    elif upper.startswith('NORMAL') or upper.startswith('TANGENT') or upper.startswith('BINORMAL'):
        tags.add('normal')
    elif upper.startswith('BLENDWEIGHT') or upper.startswith('BLENDINDICES'):
        tags.add('bone')
    elif upper.startswith('SV_DISPATCHTHREADID') or upper.startswith('SV_GROUPTHREADID'):
        tags.add('thread_id')
    if _TIME_IDENT_RE.search(sem):
        tags.add('time')
    return frozenset(tags)


@lru_cache(maxsize=8192)
def _name_tags(name: str) -> frozenset[str]:
    tags: set[str] = set()
    if not name:
        return frozenset()
    if _TIME_IDENT_RE.search(name):
        tags.add('time')
    if _DEPTH_NAME_RE.search(name):
        tags.add('depth')
    if _VIEW_NAME_RE.search(name):
        tags.add('view')
    if _LIGHT_NAME_RE.search(name):
        tags.add('light')
    if _BONE_NAME_RE.search(name):
        tags.add('bone')
    if _SCREEN_NAME_RE.search(name):
        tags.add('screen')
    return frozenset(tags)


def _classify_coord_space(tags: frozenset[str]) -> CoordSpace:
    has_uv = (
        'uv' in tags
        or any(t.startswith('uv:') or t.startswith('input:TEXCOORD') for t in tags)
    )
    has_screen = (
        'screen' in tags
        or 'clip_pos_div' in tags
        or any(t.startswith('screen:') or t.startswith('input:SV_Position') for t in tags)
    )
    if has_uv and has_screen:
        return CoordSpace.MIXED
    if has_screen:
        return CoordSpace.SCREEN
    if has_uv:
        return CoordSpace.UV
    has_lut_signal = (
        'light' in tags
        or 'view' in tags
        or 'normal' in tags
        or 'dot' in tags
        or 'const' in tags
        or any(_TEX_TAG_RE.match(t) for t in tags)
    )
    if has_lut_signal:
        return CoordSpace.LUT
    return CoordSpace.UNKNOWN


def _clean_source_labels(tags: frozenset[str]) -> tuple[str, ...]:
    """Turn internal taint tags into concise, stable sorted source labels."""
    labels: set[str] = set()
    for t in tags:
        if t in ('const', 'cmp', 'dot', 'clip_pos_div', 'uv', 'screen'):
            continue
        if t.startswith('tex_'):
            # Normalize tex_uv:t1:w -> t1.w
            m = _TEX_TAG_RE.match(t)
            if m:
                slot, ch = m.group(2), m.group(3)
                labels.add(f't{slot}.{ch}' if ch else f't{slot}')
            continue
        m = _TEX_TAG_RE.match(t)
        if m:
            slot, ch = m.group(2), m.group(3)
            labels.add(f't{slot}.{ch}' if ch else f't{slot}')
            continue
        if t.startswith('uv:') or t.startswith('screen:') or t.startswith('input:'):
            labels.add(t.split(':', 1)[1])
            continue
        if t.startswith('resinfo:'):
            labels.add(t)
            continue
        labels.add(t)
    if not labels and 'const' in tags:
        labels.add('const')
    return tuple(sorted(labels))


def _coord_source_labels(tags: frozenset[str]) -> tuple[str, ...]:
    labels: set[str] = set()
    for t in tags:
        if t in ('const', 'cmp', 'dot'):
            continue
        if t.startswith('uv:'):
            labels.add(t.split(':', 1)[1])
        elif t.startswith('screen:'):
            labels.add(t.split(':', 1)[1])
        elif t.startswith('input:'):
            labels.add(t.split(':', 1)[1])
        elif t == 'clip_pos_div':
            labels.add('clipPos.xy/clipPos.w')
        elif t in ('view', 'light', 'normal', 'depth', 'time', 'vertex_color', 'position', 'vertex_id'):
            labels.add(t)
        elif t.startswith('resinfo:'):
            labels.add(t)
        else:
            m = _TEX_TAG_RE.match(t)
            if m:
                labels.add(f't{m.group(2)}.{m.group(3)}' if m.group(3) else f't{m.group(2)}')
            elif t.startswith('ini:') or t.startswith('cb:'):
                labels.add(t)
    if not labels and 'const' in tags:
        labels.add('const')
    return tuple(sorted(labels))


def _extract_mode_gate(cmp_info: CompareInfo | None, cond_tags: frozenset[str]) -> tuple[str | None, CompareInfo | None]:
    """Identify a mode gate variable and the primary threshold comparison."""
    if cmp_info is None:
        return None, None
    mode_var: str | None = None
    threshold_cmp: CompareInfo | None = None

    stack = [cmp_info]
    while stack:
        cur = stack.pop()
        if cur.children:
            stack.extend(cur.children)
            continue
        if cur.is_mode_check:
            if mode_var is None:
                mode_var = cur.mode_var
        elif cur.threshold is not None and cur.comparator in ('<', '<=', '>', '>='):
            if threshold_cmp is None:
                threshold_cmp = cur
        elif cur.comparator in ('==', '!='):
            # Fallback: eq/ne against IniParams or a mode-like variable is a mode gate.
            cand = _detect_mode_var_from_tags(cur.value_tags)
            if cand and mode_var is None:
                mode_var = cand
            elif threshold_cmp is None and cur.threshold is not None:
                threshold_cmp = cur
    if mode_var is None:
        # Check whether any IniParams / mode-named var sits in condition tags alongside threshold
        if threshold_cmp is not None:
            for t in cond_tags:
                if t.startswith('mode_var:'):
                    mode_var = t.split(':', 1)[1]
                    break
    return mode_var, threshold_cmp or cmp_info


def _detect_mode_var_from_tags(tags: frozenset[str]) -> str | None:
    for t in sorted(tags):
        if t.startswith('mode_var:'):
            return t.split(':', 1)[1]
    for t in sorted(tags):
        m = _INI_TAG_RE.match(t)
        if m:
            row, lane = m.group(1), m.group(2)
            return f'IniParams[{row}].{lane}' if lane else f'IniParams[{row}]'
    for t in sorted(tags):
        if _MODE_NAME_RE.search(t):
            return t
    return None


@dataclass
class _BranchFrame:
    pre_regs: dict[tuple[str, str], LaneState]
    cond_cmp: CompareInfo | None
    cond_tags: frozenset[str]
    in_else: bool = False
    then_regs: dict[tuple[str, str], LaneState] | None = None
    negated_cmp: CompareInfo | None = None
    dirty: set[tuple[str, str]] = field(default_factory=set)


@dataclass
class _SampleRecord:
    slot: int
    resource_name: str
    op: str
    coord_space: CoordSpace
    coord_sources: tuple[str, ...]
    used_lanes: set[str] = field(default_factory=set)
    # Also remember written destination register to track fallback if never read.
    dst_lanes: str = ''


def _negate_compare(ci: CompareInfo | None) -> CompareInfo | None:
    if ci is None:
        return None
    if ci.children:
        return CompareInfo(
            comparator=ci.comparator,
            lhs_tags=ci.lhs_tags,
            rhs_tags=ci.rhs_tags,
            lhs_const=ci.lhs_const,
            rhs_const=ci.rhs_const,
            is_mode_check=ci.is_mode_check,
            mode_var=ci.mode_var,
            children=tuple(_negate_compare(c) for c in ci.children if c is not None),
        )
    return CompareInfo(
        comparator=_INVERT_CMP.get(ci.comparator, ci.comparator),
        lhs_tags=ci.lhs_tags,
        rhs_tags=ci.rhs_tags,
        lhs_const=ci.lhs_const,
        rhs_const=ci.rhs_const,
        is_mode_check=ci.is_mode_check,
        mode_var=ci.mode_var,
    )


def _infer_stage(prog: IRProgram) -> tuple[ShaderStage, tuple[str, ...]]:
    if prog.stages:
        st_tuple = tuple(dict.fromkeys(prog.stages))
        if len(st_tuple) > 1:
            return ShaderStage.MULTI, st_tuple
        mapping = {'vs': ShaderStage.VS, 'ps': ShaderStage.PS, 'cs': ShaderStage.CS}
        return mapping.get(st_tuple[0], ShaderStage.UNKNOWN), st_tuple
    return prog.stage, ()


class _DataflowState:
    def __init__(self, prog: IRProgram) -> None:
        self.prog = prog
        self.regs: dict[tuple[str, str], LaneState] = {}
        self.samples: list[_SampleRecord] = []
        self.discards: list[DiscardFact] = []
        self.if_stack: list[_BranchFrame] = []
        self.written_outputs: set[int] = set()
        self.sv_pos_tags: set[str] = set()
        self.sv_pos_written: bool = False
        self.uses_resinfo: bool = prog.uses_resinfo
        self.uav_writes: bool = prog.uav_writes
        self.uav_texture_writes: bool = prog.uav_texture_writes
        self.uav_buffer_writes: bool = prog.uav_buffer_writes
        self.uav_dims: dict[int, str] = {r.slot: r.dim for r in prog.uavs}
        self.ini_reads: set[int] = set(prog.ini_params_reads)
        self.time_rows: set[int] = set(prog.text_time_indices)
        self.slot_names: dict[int, str] = dict(prog.slot_names)
        for r in prog.resources:
            self.slot_names.setdefault(r.slot, r.name)
        for r in prog.uavs:
            self.slot_names.setdefault(r.slot, r.name)
        self.cb_names: dict[int, str] = {r.slot: r.name for r in prog.cbuffers}
        self._init_inputs()

    def _init_inputs(self) -> None:
        # Seed DXBC input signatures (v0, v1, ...).
        for sig in self.prog.inputs:
            reg = f'v{sig.register}'
            for lane in _expand_mask(sig.mask):
                tags = _semantic_to_tags(sig.full_semantic, lane)
                self.regs[(reg, lane)] = LaneState(tags=tags)
        # Seed explicit HLSL / regex register semantics.
        for reg, sem in self.prog.reg_input_semantics.items():
            for lane in LANES:
                tags = _semantic_to_tags(sem, lane)
                existing = self.regs.get((reg, lane), _EMPTY_LANE)
                self.regs[(reg, lane)] = LaneState(tags=existing.tags | tags)
        # Seed known variable tags from frontend.
        for vname, tags in self.prog.var_tags.items():
            for lane in LANES:
                existing = self.regs.get((vname, lane), _EMPTY_LANE)
                self.regs[(vname, lane)] = LaneState(tags=existing.tags | tags)

    def _mark_sample_read(self, ls: LaneState) -> None:
        for idx, ch in ls.sample_refs:
            if 0 <= idx < len(self.samples):
                self.samples[idx].used_lanes.add(ch)

    def _read_lane(self, op: Operand, lane: str) -> LaneState:
        li = LANE_INDEX.get(lane, 0)
        if op.kind == 'imm':
            if not op.imm:
                return LaneState(tags=frozenset({'const'}), const_val=0.0)
            val = op.imm[li] if li < len(op.imm) else op.imm[-1]
            if op.neg:
                val = -val
            if op.abs_:
                val = abs(val)
            return LaneState(tags=frozenset({'const'}), const_val=float(val))
        if op.kind == 'ini':
            tags = set(op.extra_tags)
            if op.index is not None:
                self.ini_reads.add(op.index)
                tags.add(f'ini:{op.index}.{lane}')
                if op.index in self.time_rows:
                    tags.add('time')
            else:
                tags.add('ini:dyn')
            if op.index_operand is not None:
                dyn = self._read_operand_union(op.index_operand)
                tags |= dyn.tags
            return LaneState(tags=frozenset(tags))
        if op.kind == 'cb':
            tags = set(op.extra_tags)
            cb_slot = op.slot if op.slot is not None else self._parse_slot(op.name, 'cb')
            cb_name = self.cb_names.get(cb_slot, op.name) if cb_slot is not None else op.name
            tags |= _name_tags(cb_name) | _name_tags(op.name)
            if cb_slot is not None:
                tag = f'cb:{cb_slot}[{op.index}].{lane}' if op.index is not None else f'cb:{cb_slot}.{lane}'
                tags.add(tag)
            else:
                tags.add(f'cb:{op.name}')
            if op.index_operand is not None:
                tags |= self._read_operand_union(op.index_operand).tags
            return LaneState(tags=frozenset(tags))
        if op.kind == 'sym':
            tags = set(op.extra_tags) | _name_tags(op.name)
            if op.name.startswith('input:'):
                tags |= _semantic_to_tags(op.name.split(':', 1)[1], lane)
            else:
                tags.add(op.name)
            return LaneState(tags=frozenset(tags))
        if op.kind == 'reg':
            if op.name == 'null':
                return _EMPTY_LANE
            ls = self.regs.get((op.name, lane))
            if ls is None:
                # Infer implicit tags from register name for un-declared inputs or regex patches.
                if op.name == 'vThreadID' or op.name.startswith('vThread'):
                    ls = LaneState(tags=frozenset({'thread_id'}))
                elif op.name.startswith('v'):
                    sem = self.prog.reg_input_semantics.get(op.name)
                    if sem:
                        ls = LaneState(tags=_semantic_to_tags(sem, lane))
                    else:
                        ls = LaneState(tags=frozenset({f'input:{op.name}'}))
                elif op.name.startswith('cb'):
                    ls = self._read_lane(
                        Operand(kind='cb', name=op.name, slot=self._parse_slot(op.name, 'cb'), index=op.index),
                        lane,
                    )
                else:
                    nt = _name_tags(op.name)
                    ls = LaneState(tags=nt) if nt else _EMPTY_LANE
            else:
                self._mark_sample_read(ls)
            if op.extra_tags:
                ls = LaneState(
                    tags=ls.tags | frozenset(op.extra_tags),
                    const_val=ls.const_val,
                    cmp_info=ls.cmp_info,
                    clamps=ls.clamps,
                    sub_const=ls.sub_const,
                    sample_refs=ls.sample_refs,
                )
            if op.neg and ls.const_val is not None:
                ls = LaneState(
                    tags=ls.tags,
                    const_val=-ls.const_val,
                    cmp_info=ls.cmp_info,
                    clamps=ls.clamps,
                    sub_const=ls.sub_const,
                    sample_refs=ls.sample_refs,
                )
            return ls
        return _EMPTY_LANE

    def _read_operand_swizzled(self, op: Operand, out_lanes: tuple[str, ...]) -> list[LaneState]:
        swz = _expand_swizzle(op.swizzle, max(4, len(out_lanes)))
        res: list[LaneState] = []
        for i, _dst_lane in enumerate(out_lanes):
            src_lane = swz[i] if i < len(swz) else swz[-1]
            res.append(self._read_lane(op, src_lane))
        return res

    def _read_operand_union(self, op: Operand, lanes: tuple[str, ...] | None = None) -> LaneState:
        if op.kind == 'imm':
            use_lanes = lanes or _expand_swizzle(op.swizzle, len(op.imm) if op.imm else 1)
            acc = _EMPTY_LANE
            for ln in use_lanes:
                acc = _union_lanes(acc, self._read_lane(op, ln))
            return acc
        if lanes is None:
            swz = op.swizzle or op.mask or 'xyzw'
            use_lanes = tuple(dict.fromkeys(ch for ch in swz if ch in LANE_INDEX)) or LANES
        else:
            use_lanes = lanes
        acc = _EMPTY_LANE
        for ln in use_lanes:
            acc = _union_lanes(acc, self._read_lane(op, ln))
        return acc

    def _write_lane(self, op: Operand, lane: str, state: LaneState) -> None:
        if op.kind != 'reg' or op.name == 'null':
            return
        # If the register name itself is time-named and reads an IniParams row, mark it.
        extra = self.prog.var_tags.get(op.name, frozenset()) | _name_tags(op.name)
        if extra:
            if 'time' in extra:
                for t in state.tags:
                    m = _INI_TAG_RE.match(t)
                    if m:
                        self.time_rows.add(int(m.group(1)))
            state = LaneState(
                tags=state.tags | extra,
                const_val=state.const_val,
                cmp_info=state.cmp_info,
                clamps=state.clamps,
                sub_const=state.sub_const,
                sample_refs=state.sample_refs,
            )
        # Handle HLSL conditional binary clamp: inside `if (a >= 0.995) a = 1.0;`
        if state.const_val in (0.0, 1.0) and self.if_stack:
            frame = self.if_stack[-1]
            active_cmp = frame.negated_cmp if frame.in_else else frame.cond_cmp
            if active_cmp and active_cmp.threshold is not None and active_cmp.effective_comparator in ('>=', '>', '<=', '<'):
                cur = self.regs.get((op.name, lane), _EMPTY_LANE)
                if cur.tags and (cur.tags & active_cmp.value_tags):
                    clamp = BinaryClampInfo(
                        threshold=active_cmp.threshold,
                        comparator=active_cmp.effective_comparator,
                        clamped_to=state.const_val,
                        sources=active_cmp.value_tags,
                    )
                    clamps = cur.clamps + (clamp,) if clamp not in cur.clamps else cur.clamps
                    state = LaneState(
                        tags=cur.tags | state.tags,
                        const_val=None,
                        cmp_info=cur.cmp_info,
                        clamps=clamps,
                        sub_const=cur.sub_const,
                        sample_refs=cur.sample_refs,
                    )
        # Indexable temps (x0[i], x1[i]) represent arrays in DXBC loops:
        # union into existing lane state so earlier array entries (e.g. SurfaceColor[0..6])
        # are not overwritten by the final entry.
        if re.match(r'^x\d+$', op.name):
            prev = self.regs.get((op.name, lane))
            if prev is not None:
                state = _union_lanes(prev, state)
        if self.if_stack:
            self.if_stack[-1].dirty.add((op.name, lane))
        self.regs[(op.name, lane)] = state
        # Track output registers (oN or semantic SV_TargetN / SV_Position)
        if op.name.startswith('o_rt') and op.name[4:].isdigit():
            # Out-parameter order need not match the SV_TargetN index.
            semantic = self.prog.reg_output_semantics.get(op.name, '')
            suffix = semantic[len('SV_Target'):]
            self.written_outputs.add(int(suffix) if suffix.isdigit() else 0)
        elif op.name.startswith('o') and op.name[1:].isdigit():
            idx = int(op.name[1:])
            sem = self.prog.reg_output_semantics.get(op.name)
            if sem and sem.upper().startswith('SV_POSITION'):
                self.sv_pos_written = True
                self.sv_pos_tags |= state.tags
            elif sem and sem.upper().startswith('SV_TARGET'):
                suffix = sem[len('SV_Target'):]
                self.written_outputs.add(int(suffix) if suffix.isdigit() else idx)
            elif any(s.full_semantic.upper().startswith('SV_POSITION') and s.register == idx for s in self.prog.outputs):
                self.sv_pos_written = True
                self.sv_pos_tags |= state.tags
            elif any(s.full_semantic.upper().startswith('SV_TARGET') and s.register == idx for s in self.prog.outputs):
                self.written_outputs.add(idx)
            elif self.prog.stage == ShaderStage.VS and not sem:
                self.sv_pos_written = True
                self.sv_pos_tags |= state.tags
            elif self.prog.stage in (ShaderStage.PS, ShaderStage.MULTI, ShaderStage.UNKNOWN) and not sem:
                self.written_outputs.add(idx)
        elif op.name.startswith('SV_Target'):
            suffix = op.name[len('SV_Target'):]
            self.written_outputs.add(int(suffix) if suffix.isdigit() else 0)
        elif op.name.upper() == 'SV_POSITION' or op.name == 'o_svpos':
            self.sv_pos_written = True
            self.sv_pos_tags |= state.tags

    @staticmethod
    def _parse_slot(name: str, prefix: str) -> int | None:
        m = re.match(rf'^{prefix}(\d+)$', name, re.I)
        return int(m.group(1)) if m else None

    def run(self) -> None:
        for instr in self.prog.instructions:
            self._step(instr)

    def _step(self, ins: IRInstr) -> None:
        op = ins.op.lower()
        dst = ins.dst
        dst_lanes = _expand_mask(dst.mask) if dst is not None else ()

        # Control flow
        if op == 'if':
            cond_ls = self._read_operand_union(ins.srcs[0]) if ins.srcs else _EMPTY_LANE
            cmp_info = cond_ls.cmp_info
            if ins.cond_nz is False and cmp_info is not None:
                cmp_info = _negate_compare(cmp_info)
            self.if_stack.append(_BranchFrame(
                pre_regs=dict(self.regs),
                cond_cmp=cmp_info,
                cond_tags=cond_ls.tags,
                negated_cmp=_negate_compare(cmp_info),
            ))
            return
        if op == 'else':
            if self.if_stack:
                frame = self.if_stack[-1]
                frame.then_regs = self.regs
                frame.in_else = True
                self.regs = dict(frame.pre_regs)
            return
        if op == 'endif':
            if self.if_stack:
                frame = self.if_stack.pop()
                other = frame.then_regs if frame.then_regs is not None else frame.pre_regs
                # Both arms start from the same snapshot. Only writes can differ.
                for key in frame.dirty:
                    left = other.get(key)
                    right = self.regs.get(key)
                    if left is not None:
                        self.regs[key] = left if right is None or left == right else _union_lanes(left, right)
                if self.if_stack:
                    self.if_stack[-1].dirty.update(frame.dirty)
            return

        # Discard / clip
        if op in ('discard', 'clip'):
            self._handle_discard(ins)
            return

        # UAV writes
        if op in ('store_uav_typed', 'store_raw', 'store_structured', 'uav_write'):
            self.uav_writes = True
            if op in ('store_raw', 'store_structured'):
                self.uav_buffer_writes = True
            elif op == 'store_uav_typed':
                slot = ins.resource_slot
                dim = (self.uav_dims.get(slot, '') if slot is not None else '').lower()
                if 'texture' in dim:
                    self.uav_texture_writes = True
                elif 'buffer' in dim:
                    self.uav_buffer_writes = True
                else:
                    self.uav_texture_writes = True
            return

        # Texture metadata (resinfo / GetDimensions)
        if op == 'resinfo':
            self.uses_resinfo = True
            slot = ins.resource_slot
            tag = f'resinfo:t{slot}' if slot is not None else 'resinfo'
            if dst is not None:
                for lane in dst_lanes:
                    self._write_lane(dst, lane, LaneState(tags=frozenset({tag})))
            if ins.secondary_dst is not None:
                for lane in _expand_mask(ins.secondary_dst.mask):
                    self._write_lane(ins.secondary_dst, lane, LaneState(tags=frozenset({tag})))
            return

        # Texture sampling and load
        if op in _SAMPLE_OPS or op in _LOAD_OPS:
            self._handle_tex_op(ins)
            return

        # Comparisons
        if op in _CMP_OPS and dst is not None and len(ins.srcs) >= 2:
            cmp_sym = ins.comparator or _CMP_OPS[op]
            lhs_list = self._read_operand_swizzled(ins.srcs[0], dst_lanes)
            rhs_list = self._read_operand_swizzled(ins.srcs[1], dst_lanes)
            for lane, lhs, rhs in zip(dst_lanes, lhs_list, rhs_list):
                all_tags = lhs.tags | rhs.tags
                is_mode = False
                mode_var = None
                has_tex = any(_TEX_TAG_RE.match(t) for t in all_tags)
                if cmp_sym in ('==', '!='):
                    mode_var = _detect_mode_var_from_tags(all_tags)
                    if mode_var is not None:
                        is_mode = True
                elif not has_tex:
                    mode_var = _detect_mode_var_from_tags(all_tags)
                    if mode_var is not None:
                        is_mode = True
                ci = CompareInfo(
                    comparator=cmp_sym,
                    lhs_tags=lhs.tags,
                    rhs_tags=rhs.tags,
                    lhs_const=lhs.const_val,
                    rhs_const=rhs.const_val,
                    is_mode_check=is_mode,
                    mode_var=mode_var,
                )
                tags = set(all_tags) | {'cmp'}
                if mode_var:
                    tags.add(f'mode_var:{mode_var}')
                self._write_lane(dst, lane, LaneState(tags=frozenset(tags), cmp_info=ci))
            return

        # Boolean combinators (and / or) — preserve constituent comparisons for mode-gated discards
        if op in ('and', 'or') and dst is not None and len(ins.srcs) >= 2:
            lhs_list = self._read_operand_swizzled(ins.srcs[0], dst_lanes)
            rhs_list = self._read_operand_swizzled(ins.srcs[1], dst_lanes)
            for lane, lhs, rhs in zip(dst_lanes, lhs_list, rhs_list):
                tags = lhs.tags | rhs.tags
                children: list[CompareInfo] = []
                if lhs.cmp_info:
                    children.extend(lhs.cmp_info.children or (lhs.cmp_info,))
                if rhs.cmp_info:
                    children.extend(rhs.cmp_info.children or (rhs.cmp_info,))
                ci = CompareInfo(
                    comparator=op,
                    lhs_tags=lhs.tags,
                    rhs_tags=rhs.tags,
                    lhs_const=None,
                    rhs_const=None,
                    children=tuple(children),
                ) if children else None
                self._write_lane(dst, lane, LaneState(tags=tags, cmp_info=ci))
            return

        # Conditional move / ternary: movc dst, cond, true_val, false_val
        if op == 'movc' and dst is not None and len(ins.srcs) >= 3:
            cond_list = self._read_operand_swizzled(ins.srcs[0], dst_lanes)
            a_list = self._read_operand_swizzled(ins.srcs[1], dst_lanes)
            b_list = self._read_operand_swizzled(ins.srcs[2], dst_lanes)
            for lane, cond_ls, a_ls, b_ls in zip(dst_lanes, cond_list, a_list, b_list):
                clamps = a_ls.clamps + b_ls.clamps
                # Detect DXBC binary clamp:
                #   ge r0.x, r1.w, l(0.995)
                #   movc r1.w, r0.x, l(1.0), r1.w
                if (
                    cond_ls.cmp_info
                    and cond_ls.cmp_info.threshold is not None
                    and cond_ls.cmp_info.effective_comparator in ('>=', '>', '<=', '<')
                ):
                    ci = cond_ls.cmp_info
                    clamped_val = None
                    other_ls = None
                    if a_ls.const_val in (0.0, 1.0) and (b_ls.tags & ci.value_tags):
                        clamped_val, other_ls = a_ls.const_val, b_ls
                    elif b_ls.const_val in (0.0, 1.0) and (a_ls.tags & ci.value_tags):
                        clamped_val, other_ls = b_ls.const_val, a_ls
                    if clamped_val is not None and other_ls is not None:
                        bc = BinaryClampInfo(
                            threshold=ci.threshold,
                            comparator=ci.effective_comparator,
                            clamped_to=clamped_val,
                            sources=other_ls.tags,
                        )
                        if bc not in clamps:
                            clamps = clamps + (bc,)
                        self._write_lane(dst, lane, LaneState(
                            tags=other_ls.tags,
                            const_val=None,
                            clamps=clamps,
                            sample_refs=other_ls.sample_refs,
                        ))
                        continue
                # Normal movc: merge both value branches (do NOT pollute alpha with unrelated cond tags)
                merged_tags = a_ls.tags | b_ls.tags
                if not merged_tags:
                    merged_tags = cond_ls.tags
                # Propagate depth/time gating if cond depends on depth/scene comparison
                if 'depth' in cond_ls.tags:
                    merged_tags = merged_tags | frozenset({'depth'})
                if 'time' in cond_ls.tags:
                    merged_tags = merged_tags | frozenset({'time'})
                self._write_lane(dst, lane, LaneState(
                    tags=merged_tags,
                    const_val=a_ls.const_val if a_ls.const_val == b_ls.const_val else None,
                    clamps=clamps,
                    sample_refs=a_ls.sample_refs | b_ls.sample_refs,
                ))
            return

        # Sorting swapc: swapc dst1, dst2, cond, src1, src2
        if op == 'swapc' and dst is not None and ins.secondary_dst is not None and len(ins.srcs) >= 3:
            a_list = self._read_operand_swizzled(ins.srcs[1], dst_lanes)
            b_list = self._read_operand_swizzled(ins.srcs[2], dst_lanes)
            for lane, a_ls, b_ls in zip(dst_lanes, a_list, b_list):
                merged = _union_lanes(a_ls, b_ls)
                self._write_lane(dst, lane, merged)
                self._write_lane(ins.secondary_dst, lane, merged)
            return

        # Dot products: combine active components into all dst lanes, tag 'dot'
        if op in ('dp2', 'dp3', 'dp4') and dst is not None and len(ins.srcs) >= 2:
            n = int(op[-1])
            dot_lanes = LANES[:n]
            a_ls = self._read_operand_union(ins.srcs[0], _expand_swizzle(ins.srcs[0].swizzle, n)[:n])
            b_ls = self._read_operand_union(ins.srcs[1], _expand_swizzle(ins.srcs[1].swizzle, n)[:n])
            _ = dot_lanes
            tags = a_ls.tags | b_ls.tags | frozenset({'dot'})
            out_ls = LaneState(tags=tags, sample_refs=a_ls.sample_refs | b_ls.sample_refs)
            for lane in dst_lanes:
                self._write_lane(dst, lane, out_ls)
            return

        # Pure copy / move / conversion
        if op in ('mov', 'ftoi', 'ftou', 'itof', 'utof', 'round_ni', 'round_pi', 'round_z',
                  'round_ne', 'frc', 'deriv_rtx', 'deriv_rty', 'deriv_rtx_coarse', 'deriv_rtx_fine',
                  'deriv_rty_coarse', 'deriv_rty_fine', 'sqrt', 'rsq', 'rcp', 'exp', 'log', 'log2',
                  'sin', 'cos', 'abs', 'neg', 'sat', 'saturate', 'not', 'b2f', 'f2b') and dst is not None and ins.srcs:
            vals = self._read_operand_swizzled(ins.srcs[0], dst_lanes)
            for lane, ls in zip(dst_lanes, vals):
                cv = ls.const_val
                if op in ('neg',):
                    cv = -cv if cv is not None else None
                elif op in ('abs',):
                    cv = abs(cv) if cv is not None else None
                elif op in ('sat', 'saturate') and cv is not None:
                    cv = max(0.0, min(1.0, cv))
                elif op in ('ftoi', 'ftou', 'itof', 'utof') and cv is not None:
                    cv = float(int(cv)) if op in ('ftoi', 'ftou') else float(cv)
                elif op not in ('mov', 'sat', 'saturate'):
                    cv = None
                self._write_lane(dst, lane, LaneState(
                    tags=ls.tags,
                    const_val=cv,
                    cmp_info=ls.cmp_info if op == 'mov' else None,
                    clamps=ls.clamps,
                    sub_const=ls.sub_const if op == 'mov' else None,
                    sample_refs=ls.sample_refs,
                ))
            return

        # Division — detect clipPos.xy / clipPos.w -> screen
        if op == 'div' and dst is not None and len(ins.srcs) >= 2:
            a_list = self._read_operand_swizzled(ins.srcs[0], dst_lanes)
            b_list = self._read_operand_swizzled(ins.srcs[1], dst_lanes)
            is_proj_div = (
                ins.srcs[0].kind == 'reg'
                and ins.srcs[1].kind == 'reg'
                and ins.srcs[0].name == ins.srcs[1].name
                and set(ins.srcs[1].swizzle) == {'w'}
                and ins.srcs[0].name != 'null'
            )
            for lane, a_ls, b_ls in zip(dst_lanes, a_list, b_list):
                tags = a_ls.tags | b_ls.tags
                is_tex_unpremult = any(_TEX_TAG_RE.match(t) for t in a_ls.tags)
                if (
                    is_proj_div
                    and not is_tex_unpremult
                    and lane in ('x', 'y')
                    and any(t.startswith('input:TEXCOORD') or t == 'position' or 'screen' in t for t in a_ls.tags)
                ):
                    tags = {t for t in tags if t != 'uv' and not t.startswith('uv:') and not t.startswith('input:TEXCOORD')}
                    tags |= {'screen', 'clip_pos_div'}
                cv = None
                if a_ls.const_val is not None and b_ls.const_val not in (None, 0.0):
                    cv = a_ls.const_val / b_ls.const_val
                self._write_lane(dst, lane, LaneState(
                    tags=tags,
                    const_val=cv,
                    clamps=a_ls.clamps + b_ls.clamps,
                    sample_refs=a_ls.sample_refs | b_ls.sample_refs,
                ))
            return

        # Add / sub / mul / min / max / mad / lerp — lane-wise
        if dst is not None and ins.srcs:
            src_lists = [self._read_operand_swizzled(s, dst_lanes) for s in ins.srcs]
            for i, lane in enumerate(dst_lanes):
                items = [sl[i] for sl in src_lists]
                tags: set[str] = set()
                clamps: list[BinaryClampInfo] = []
                srefs: set[tuple[int, str]] = set()
                for it in items:
                    tags |= it.tags
                    for c in it.clamps:
                        if c not in clamps:
                            clamps.append(c)
                    srefs |= it.sample_refs
                cv: float | None = None
                sub_const: tuple[frozenset[str], float] | None = None
                if op == 'add' and len(items) == 2:
                    a, b = items
                    if a.const_val is not None and b.const_val is not None:
                        cv = a.const_val + b.const_val
                    elif b.const_val is not None and b.const_val < 0 and a.tags:
                        # DXBC encodes `a - 0.995` as `add tmp, a, l(-0.995)`
                        sub_const = (a.tags, -b.const_val)
                    elif a.const_val is not None and a.const_val < 0 and b.tags:
                        sub_const = (b.tags, -a.const_val)
                elif op == 'sub' and len(items) == 2:
                    a, b = items
                    if a.const_val is not None and b.const_val is not None:
                        cv = a.const_val - b.const_val
                    elif b.const_val is not None and a.tags:
                        sub_const = (a.tags, b.const_val)
                elif op == 'mul' and len(items) == 2:
                    a, b = items
                    if a.const_val is not None and b.const_val is not None:
                        cv = a.const_val * b.const_val
                elif op == 'mad' and len(items) == 3:
                    a, b, c = items
                    if a.const_val is not None and b.const_val is not None and c.const_val is not None:
                        cv = a.const_val * b.const_val + c.const_val
                elif op == 'min' and len(items) == 2:
                    a, b = items
                    if a.const_val is not None and b.const_val is not None:
                        cv = min(a.const_val, b.const_val)
                elif op == 'max' and len(items) == 2:
                    a, b = items
                    if a.const_val is not None and b.const_val is not None:
                        cv = max(a.const_val, b.const_val)
                # Strip redundant 'const' if a real non-const source is present
                if len(tags) > 1 and 'const' in tags:
                    tags.discard('const')
                self._write_lane(dst, lane, LaneState(
                    tags=frozenset(tags),
                    const_val=cv,
                    clamps=tuple(clamps),
                    sub_const=sub_const,
                    sample_refs=frozenset(srefs),
                ))

    def _handle_tex_op(self, ins: IRInstr) -> None:
        slot = ins.resource_slot
        res_name = ins.resource_name or (self.slot_names.get(slot, f't{slot}') if slot is not None else '')

        # Special-case IniParams (t120) Load -> parameter read, NOT a texture sample.
        if slot == INI_PARAMS_SLOT:
            row: int | None = None
            if ins.srcs:
                coord_op = ins.srcs[0]
                x_ls = self._read_lane(coord_op, _expand_swizzle(coord_op.swizzle, 1)[0])
                if x_ls.const_val is not None:
                    row = int(round(x_ls.const_val))
                    self.ini_reads.add(row)
            if ins.dst is not None:
                for lane in _expand_mask(ins.dst.mask):
                    tags = {f'ini:{row}.{lane}'} if row is not None else {'ini:dyn'}
                    if row is not None and row in self.time_rows:
                        tags.add('time')
                    self._write_lane(ins.dst, lane, LaneState(tags=frozenset(tags)))
            return

        # Extract coordinate tags from first src operand (.xy for 2D ld/sample).
        coord_tags: set[str] = set()
        if ins.srcs:
            coord_op = ins.srcs[0]
            swz = coord_op.swizzle or 'xyzw'
            coord_lanes = tuple(dict.fromkeys(ch for ch in swz[:2] if ch in LANE_INDEX))
            if not coord_lanes:
                coord_lanes = ('x', 'y')
            coord_ls = self._read_operand_union(coord_op, coord_lanes)
            coord_tags |= coord_ls.tags

        cspace = _classify_coord_space(frozenset(coord_tags))
        csources = _coord_source_labels(frozenset(coord_tags))
        slot_num = slot if slot is not None else -1
        dst_lanes = _expand_mask(ins.dst.mask) if ins.dst is not None else LANES
        rec_idx = len(self.samples)
        self.samples.append(_SampleRecord(
            slot=slot_num,
            resource_name=res_name or (f't{slot_num}' if slot_num >= 0 else 'unknown'),
            op=ins.op.lower(),
            coord_space=cspace,
            coord_sources=csources,
            dst_lanes=''.join(dst_lanes),
        ))

        if ins.dst is not None:
            is_depth_tex = bool(_DEPTH_NAME_RE.search(res_name))
            swz_out = _expand_swizzle(ins.dst.swizzle or 'xyzw', 4)
            _ = swz_out
            for lane in dst_lanes:
                tags: set[str] = set()
                if slot_num >= 0:
                    tags.add(f'tex_{cspace.value}:t{slot_num}:{lane}')
                if is_depth_tex:
                    tags.add('depth')
                if cspace == CoordSpace.SCREEN:
                    tags.add('screen')
                if cspace in (CoordSpace.LUT, CoordSpace.MIXED):
                    tags |= coord_tags & {'light', 'view', 'depth', 'time'}
                self._write_lane(ins.dst, lane, LaneState(
                    tags=frozenset(tags),
                    sample_refs=frozenset({(rec_idx, lane)}),
                ))

    def _handle_discard(self, ins: IRInstr) -> None:
        cmp_info: CompareInfo | None = None
        cond_tags: set[str] = set()
        comparator = ''
        threshold: float | None = None
        mode_gate_var: str | None = None

        if ins.op.lower() == 'clip' and ins.srcs:
            ls = self._read_operand_union(ins.srcs[0])
            cond_tags |= ls.tags
            if ls.sub_const is not None:
                val_tags, thresh = ls.sub_const
                cond_tags |= val_tags
                threshold = thresh
                comparator = '<'
            else:
                comparator = '<'
                threshold = 0.0
        elif ins.srcs:
            ls = self._read_operand_union(ins.srcs[0])
            cond_tags |= ls.tags
            cmp_info = ls.cmp_info
            if ins.cond_nz is False and cmp_info is not None:
                cmp_info = _negate_compare(cmp_info)
        elif self.if_stack:
            # Bare `discard` inside `if_nz / if_z` block: gather ALL enclosing branch conditions!
            children: list[CompareInfo] = []
            for frame in self.if_stack:
                cond_tags |= frame.cond_tags
                c = frame.negated_cmp if frame.in_else else frame.cond_cmp
                if c is not None:
                    children.extend(c.children or (c,))
            if len(children) == 1:
                cmp_info = children[0]
            elif len(children) > 1:
                cmp_info = CompareInfo(
                    comparator='and',
                    lhs_tags=frozenset(),
                    rhs_tags=frozenset(),
                    lhs_const=None,
                    rhs_const=None,
                    children=tuple(children),
                )

        if cmp_info is not None:
            mode_gate_var, thresh_cmp = _extract_mode_gate(cmp_info, frozenset(cond_tags))
            if thresh_cmp is not None:
                comparator = thresh_cmp.effective_comparator
                threshold = thresh_cmp.threshold
                cond_tags |= thresh_cmp.value_tags
        if mode_gate_var is None and self.if_stack:
            # Also check enclosing if_stack when discard_nz has an operand nested in an if(mode==0)
            for frame in reversed(self.if_stack):
                c = frame.negated_cmp if frame.in_else else frame.cond_cmp
                mv, _ = _extract_mode_gate(c, frame.cond_tags)
                if mv:
                    mode_gate_var = mv
                    cond_tags |= frame.cond_tags
                    break

        self.discards.append(DiscardFact(
            present=True,
            threshold=threshold,
            condition_sources=_clean_source_labels(frozenset(cond_tags)),
            mode_gate_var=mode_gate_var,
            comparator=comparator,
        ))

    def _build_outputs(self, stage: ShaderStage) -> tuple[OutputChannelFact, ...]:
        if stage == ShaderStage.VS:
            return ()
        target_ids: set[int] = set(self.written_outputs)
        for sig in self.prog.outputs:
            if sig.full_semantic.upper().startswith('SV_TARGET'):
                target_ids.add(sig.index)
        results: list[OutputChannelFact] = []
        for target in sorted(target_ids):
            reg_name = self._find_output_reg(target)
            x_ls = self.regs.get((reg_name, 'x'), _EMPTY_LANE)
            y_ls = self.regs.get((reg_name, 'y'), _EMPTY_LANE)
            z_ls = self.regs.get((reg_name, 'z'), _EMPTY_LANE)
            w_ls = self.regs.get((reg_name, 'w'), _EMPTY_LANE)
            # Also check explicit SV_TargetN virtual register
            if target == 0 and x_ls == _EMPTY_LANE and y_ls == _EMPTY_LANE and z_ls == _EMPTY_LANE and w_ls == _EMPTY_LANE:
                x_ls = self.regs.get(('SV_Target0', 'x'), _EMPTY_LANE)
                y_ls = self.regs.get(('SV_Target0', 'y'), _EMPTY_LANE)
                z_ls = self.regs.get(('SV_Target0', 'z'), _EMPTY_LANE)
                w_ls = self.regs.get(('SV_Target0', 'w'), _EMPTY_LANE)
            self._mark_sample_read(x_ls)
            self._mark_sample_read(y_ls)
            self._mark_sample_read(z_ls)
            self._mark_sample_read(w_ls)

            rgb_tags = x_ls.tags | y_ls.tags | z_ls.tags
            alpha_tags = w_ls.tags
            all_tags = rgb_tags | alpha_tags

            alpha_origins, alpha_slots = _classify_alpha_origins(alpha_tags, w_ls.const_val)
            clamps = w_ls.clamps
            is_binary_clamped = bool(clamps)
            clamp_threshold = clamps[0].threshold if clamps else None

            results.append(OutputChannelFact(
                target=target,
                alpha_origins=alpha_origins,
                alpha_slots=alpha_slots,
                rgb_sources=_clean_source_labels(rgb_tags),
                alpha_sources=_clean_source_labels(alpha_tags),
                is_binary_clamped=is_binary_clamped,
                clamp_threshold=clamp_threshold,
                depends_on_view='view' in all_tags,
                depends_on_light='light' in all_tags,
                depends_on_depth='depth' in all_tags,
                depends_on_time='time' in all_tags or bool(self.time_rows),
                depends_on_screen=(
                    'screen' in all_tags
                    or 'clip_pos_div' in all_tags
                    or any(t.startswith('screen:') or t.startswith('input:SV_Position') or t.startswith('tex_screen:') for t in all_tags)
                ),
            ))
        return tuple(results)

    def _find_output_reg(self, target: int) -> str:
        for reg, sem in self.prog.reg_output_semantics.items():
            if sem.upper() == f'SV_TARGET{target}' or (target == 0 and sem.upper() == 'SV_TARGET'):
                return reg
        for sig in self.prog.outputs:
            if sig.full_semantic.upper() == f'SV_TARGET{target}':
                return f'o{sig.register}'
        return f'o{target}'

    def _build_vertex(self, stage: ShaderStage) -> VertexOutputFact | None:
        if stage not in (ShaderStage.VS, ShaderStage.MULTI) and not self.prog.writes_sv_position and not self.sv_pos_written:
            return None
        has_pos_in = self.prog.has_position_input or any(
            s.full_semantic.upper().startswith('POSITION') for s in self.prog.inputs
        )
        has_vid = self.prog.has_vertex_id_input or any(
            s.full_semantic.upper().startswith('SV_VERTEXID') for s in self.prog.inputs
        )
        if has_pos_in or self.prog.has_vertex_stream_input:
            pos_src = 'model'
        elif has_vid:
            pos_src = 'full_screen'
        elif self.sv_pos_written or self.prog.writes_sv_position:
            pos_src = 'full_screen'
        else:
            pos_src = 'none'

        sv_tags = frozenset(self.sv_pos_tags)
        deps = _clean_source_labels(sv_tags)
        has_bone_input = any(
            s.full_semantic.upper().startswith(('BLENDWEIGHT', 'BLENDINDICES'))
            for s in self.prog.inputs
        ) or any(
            sem.upper().startswith(('BLENDWEIGHT', 'BLENDINDICES'))
            for sem in self.prog.reg_input_semantics.values()
        )
        dep_bones = 'bone' in sv_tags or has_bone_input or any(_BONE_NAME_RE.search(d) for d in deps)
        dep_time = 'time' in sv_tags or bool(self.time_rows)
        is_static_disp = (
            pos_src == 'model'
            and not dep_bones
            and not dep_time
        )
        return VertexOutputFact(
            writes_sv_position=bool(self.sv_pos_written or self.prog.writes_sv_position),
            position_source=pos_src,
            displacement_deps=deps,
            depends_on_bones=dep_bones,
            depends_on_time=dep_time,
            is_static_displacement=is_static_disp,
        )

    def build_analysis(self) -> ShaderAnalysis:
        stage, stages = _infer_stage(self.prog)
        tex_slots: set[int] = set()
        priv_slots: set[int] = set()
        # Also check DXBC binary resource declarations: keep private slot consistency
        for r in self.prog.resources:
            if r.is_uav:
                continue
            if r.slot >= PRIVATE_SLOT_MIN:
                priv_slots.add(r.slot)
            else:
                tex_slots.add(r.slot)
        for s in self.samples:
            if s.slot >= 0 and s.slot != INI_PARAMS_SLOT:
                if s.slot >= PRIVATE_SLOT_MIN:
                    priv_slots.add(s.slot)
                else:
                    tex_slots.add(s.slot)
        uav_regs = tuple(sorted({f'u{r.slot}' for r in self.prog.uavs}))

        samples_out: list[TextureSampleFact] = []
        for rec in self.samples:
            ch = ''.join(ln for ln in LANES if ln in rec.used_lanes)
            if not ch:
                ch = rec.dst_lanes or ''
            samples_out.append(TextureSampleFact(
                slot=rec.slot,
                resource_name=rec.resource_name,
                op=rec.op,
                coord_space=rec.coord_space,
                coord_sources=rec.coord_sources,
                channels_used=ch,
            ))

        # Prefer the most informative discard fact (mode gate, ordered threshold test, cutout direction).
        discard_fact: DiscardFact | None = None
        if self.discards:
            discard_fact = sorted(
                self.discards,
                key=lambda d: (
                    d.mode_gate_var is not None,
                    d.threshold is not None and d.comparator in ('<', '<=', '>', '>='),
                    d.threshold is not None,
                    d.comparator in ('<', '<='),
                    len(d.condition_sources),
                ),
                reverse=True,
            )[0]

        outputs = self._build_outputs(stage)
        vertex = self._build_vertex(stage)
        render_targets = max(self.prog.render_targets, len(outputs))
        return ShaderAnalysis(
            filename=self.prog.filename,
            stage=stage,
            stages=stages,
            texture_slots=tuple(sorted(tex_slots)),
            private_slots=tuple(sorted(priv_slots)),
            uav_registers=uav_regs,
            uav_writes=self.uav_writes,
            ini_params_reads=tuple(sorted(self.ini_reads)),
            text_time_indices=tuple(sorted(self.time_rows)),
            time_names=tuple(sorted(self.prog.time_names)),
            samples=tuple(samples_out),
            discard=discard_fact,
            outputs=outputs,
            vertex=vertex,
            render_targets=render_targets,
            uses_resinfo=self.uses_resinfo,
            uav_texture_writes=self.uav_texture_writes,
            uav_buffer_writes=self.uav_buffer_writes,
            confidence=self.prog.confidence,
            notes=tuple(self.prog.notes),
            transfer=self.prog.transfer,
        )


def _classify_alpha_origins(tags: frozenset[str], const_val: float | None) -> tuple[tuple[AlphaOrigin, ...], tuple[int, ...]]:
    origins: list[AlphaOrigin] = []
    slots: set[int] = set()
    has_uv_tex = False
    has_screen_tex = False
    has_other_tex = False

    for t in tags:
        m = _TEX_TAG_RE.match(t)
        if m:
            space = m.group(1) or 'unknown'
            slot = int(m.group(2))
            if slot != INI_PARAMS_SLOT:
                slots.add(slot)
                if space == 'uv':
                    has_uv_tex = True
                elif space == 'screen':
                    has_screen_tex = True
                elif space in ('lut', 'mixed'):
                    has_other_tex = True
                else:
                    has_uv_tex = True  # conservative fallback for untagged tex

    if has_uv_tex:
        origins.append(AlphaOrigin.TEXTURE_UV)
    if has_screen_tex:
        origins.append(AlphaOrigin.TEXTURE_SCREEN)
    if has_other_tex:
        origins.append(AlphaOrigin.MIXED)
    if 'vertex_color' in tags:
        origins.append(AlphaOrigin.VERTEX_COLOR)
    if 'depth' in tags:
        origins.append(AlphaOrigin.COMPUTED_VIEW_DEPTH)
    if 'time' in tags:
        origins.append(AlphaOrigin.COMPUTED_TIME)

    if not origins:
        if 'const' in tags or const_val is not None:
            origins.append(AlphaOrigin.CONSTANT)
        else:
            origins.append(AlphaOrigin.NONE)

    return tuple(origins), tuple(sorted(slots))


def analyze_program(prog: IRProgram) -> ShaderAnalysis:
    """Run per-lane dataflow analysis on a unified :class:`IRProgram`."""
    state = _DataflowState(prog)
    state.run()
    return state.build_analysis()
