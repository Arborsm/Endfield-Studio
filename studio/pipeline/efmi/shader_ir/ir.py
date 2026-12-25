"""Unified shader IR types and public analysis dataclasses for Endfield Studio.

All public dataclasses are frozen and JSON-serializable via :func:`to_json_dict`
or ``dataclasses.asdict``.  The internal IR types (``Operand``, ``IRInstr``,
``IRProgram``, ...) are consumed by :mod:`studio.pipeline.efmi.shader_ir.dataflow`
and produced by the DXBC and HLSL frontends.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, is_dataclass
from enum import Enum
from typing import Any

# Texture slots t100 and up are EFMI private slots (mod constants and scratch
# textures); below that is the game's own binding set.
PRIVATE_SLOT_MIN = 100
# IniParams is the t120 float4 strip whose rows are fed by INI xN/yN/zN/wN keys.
INI_PARAMS_SLOT = 120
# IniParams[87] is the window-rect row every EFMI draw_2d panel shader reads.
PANEL_RECT_ROW = 87

LANES: tuple[str, ...] = ('x', 'y', 'z', 'w')
LANE_INDEX: dict[str, int] = {'x': 0, 'y': 1, 'z': 2, 'w': 3}
CHANNEL_TO_LANE: dict[str, str] = {
    'x': 'x', 'y': 'y', 'z': 'z', 'w': 'w',
    'r': 'x', 'g': 'y', 'b': 'z', 'a': 'w',
}


class CoordSpace(str, Enum):
    UV = 'uv'
    SCREEN = 'screen'
    LUT = 'lut'
    MIXED = 'mixed'
    UNKNOWN = 'unknown'


class AlphaOrigin(str, Enum):
    TEXTURE_UV = 'texture_uv'
    TEXTURE_SCREEN = 'texture_screen'
    CONSTANT = 'constant'
    VERTEX_COLOR = 'vertex_color'
    COMPUTED_VIEW_DEPTH = 'computed_view_depth'
    COMPUTED_TIME = 'computed_time'
    MIXED = 'mixed'
    NONE = 'none'


class ShaderStage(str, Enum):
    VS = 'vs'
    PS = 'ps'
    CS = 'cs'
    MULTI = 'multi'
    UNKNOWN = 'unknown'


# ---------------------------------------------------------------------------
# Public analysis output dataclasses (all frozen, JSON-serializable)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TextureSampleFact:
    slot: int
    resource_name: str
    op: str
    coord_space: CoordSpace
    coord_sources: tuple[str, ...]
    channels_used: str


@dataclass(frozen=True)
class DiscardFact:
    present: bool
    threshold: float | None
    condition_sources: tuple[str, ...]
    mode_gate_var: str | None
    comparator: str = ''


@dataclass(frozen=True)
class OutputChannelFact:
    target: int
    alpha_origins: tuple[AlphaOrigin, ...]
    alpha_slots: tuple[int, ...]
    rgb_sources: tuple[str, ...]
    alpha_sources: tuple[str, ...]
    is_binary_clamped: bool = False
    clamp_threshold: float | None = None
    depends_on_view: bool = False
    depends_on_light: bool = False
    depends_on_depth: bool = False
    depends_on_time: bool = False
    depends_on_screen: bool = False


@dataclass(frozen=True)
class VertexOutputFact:
    writes_sv_position: bool
    position_source: str
    displacement_deps: tuple[str, ...] = ()
    depends_on_bones: bool = False
    depends_on_time: bool = False
    is_static_displacement: bool = False


@dataclass(frozen=True)
class BufferTransfer:
    """A typed copy candidate; only the INI graph can establish a rig role."""

    role: str
    source: str = ''
    capture: str = ''
    output: str = ''
    varyings: tuple[str, ...] = ()
    row: int = 0
    stride: int = 0
    offset: str = ''


@dataclass(frozen=True)
class ShaderAnalysis:
    filename: str | None
    stage: ShaderStage
    stages: tuple[str, ...]
    texture_slots: tuple[int, ...]
    private_slots: tuple[int, ...]
    uav_registers: tuple[str, ...]
    uav_writes: bool
    ini_params_reads: tuple[int, ...]
    text_time_indices: tuple[int, ...]
    time_names: tuple[str, ...]
    samples: tuple[TextureSampleFact, ...]
    discard: DiscardFact | None
    outputs: tuple[OutputChannelFact, ...]
    vertex: VertexOutputFact | None
    render_targets: int
    uses_resinfo: bool = False
    uav_texture_writes: bool = False
    uav_buffer_writes: bool = False
    confidence: str = 'high'
    notes: tuple[str, ...] = ()
    transfer: BufferTransfer | None = None


@dataclass(frozen=True)
class RegexPatchAnalysis:
    section_name: str
    hook_stage: str
    added_slots: tuple[int, ...]
    added_cb_slots: tuple[int, ...]
    coord_spaces: tuple[CoordSpace, ...]
    depends_on_view: bool
    depends_on_light: bool
    depends_on_depth: bool
    depends_on_time: bool
    modifies_lighting_or_blend: bool
    is_static_bakeable: bool
    confidence: str
    evidence: tuple[str, ...]


def to_json_dict(obj: Any) -> Any:
    """Recursively convert public dataclasses and enums to plain JSON values."""
    if isinstance(obj, Enum):
        return obj.value
    if is_dataclass(obj) and not isinstance(obj, type):
        return {k: to_json_dict(v) for k, v in asdict(obj).items()}
    if isinstance(obj, dict):
        return {str(k): to_json_dict(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_json_dict(v) for v in obj]
    return obj


# ---------------------------------------------------------------------------
# Internal unified IR (frontends -> dataflow)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ResourceDecl:
    slot: int
    name: str
    kind: str  # 'texture' | 'buffer' | 'uav' | 'cbuffer' | 'sampler'
    dim: str = ''
    is_uav: bool = False
    array_size: int = 1


@dataclass(frozen=True)
class SigElement:
    semantic: str
    index: int
    register: int
    mask: str = 'xyzw'
    sys_value: int = 0
    direction: str = 'in'  # 'in' | 'out'

    @property
    def full_semantic(self) -> str:
        sem = self.semantic.upper()
        if sem in ('SV_POSITION', 'SV_VERTEXID', 'SV_ISFRONTFACE', 'SV_DEPTH'):
            return self.semantic
        return f'{self.semantic}{self.index}'


@dataclass(frozen=True)
class Operand:
    """A register, immediate vector, resource, cbuffer, or symbolic variable.

    ``kind`` is one of:
    - ``'reg'``: register name like ``r0``, ``v1``, ``o0``, ``x0``, ``t100``, ``u0``, ``null``
    - ``'cb'``: constant buffer slot ``name='cb0'``, ``index`` = row (or ``None`` if dynamic)
    - ``'ini'``: ``IniParams`` (t120) row read, ``index`` = row (or ``None`` if dynamic)
    - ``'imm'``: immediate float/int tuple in ``imm`` (1..4 values)
    - ``'res'``: texture/buffer resource reference ``slot`` + ``name``
    - ``'uav'``: UAV reference ``slot`` + ``name``
    - ``'sym'``: symbolic source (e.g. ``'input:TEXCOORD0'`` or ``'var:foo'``)
    """

    kind: str
    name: str = ''
    mask: str = 'xyzw'
    swizzle: str = 'xyzw'
    imm: tuple[float, ...] = ()
    index: int | None = None
    index_operand: Operand | None = None
    slot: int | None = None
    neg: bool = False
    abs_: bool = False
    is_int: bool = False
    extra_tags: tuple[str, ...] = ()


@dataclass(frozen=True)
class IRInstr:
    op: str
    dst: Operand | None = None
    srcs: tuple[Operand, ...] = ()
    resource_slot: int | None = None
    resource_name: str = ''
    saturate: bool = False
    cond_nz: bool | None = None
    comparator: str = ''
    raw: str = ''
    stage_hint: str = ''
    secondary_dst: Operand | None = None


@dataclass
class IRProgram:
    filename: str | None = None
    stage: ShaderStage = ShaderStage.UNKNOWN
    stages: tuple[str, ...] = ()
    resources: list[ResourceDecl] = field(default_factory=list)
    cbuffers: list[ResourceDecl] = field(default_factory=list)
    uavs: list[ResourceDecl] = field(default_factory=list)
    inputs: list[SigElement] = field(default_factory=list)
    outputs: list[SigElement] = field(default_factory=list)
    instructions: list[IRInstr] = field(default_factory=list)
    render_targets: int = 0
    ini_params_reads: set[int] = field(default_factory=set)
    text_time_indices: set[int] = field(default_factory=set)
    time_names: set[str] = field(default_factory=set)
    uses_resinfo: bool = False
    uav_writes: bool = False
    uav_texture_writes: bool = False
    uav_buffer_writes: bool = False
    confidence: str = 'high'
    notes: list[str] = field(default_factory=list)
    transfer: BufferTransfer | None = None
    # Optional semantic map for HLSL virtual registers or DXBC signature override.
    reg_input_semantics: dict[str, str] = field(default_factory=dict)
    reg_output_semantics: dict[str, str] = field(default_factory=dict)
    # Maps texture array indexable slots (e.g. SurfaceColor[0..7] -> 100..107).
    resource_arrays: dict[str, tuple[int, int]] = field(default_factory=dict)
    # Optional extra variable tags (e.g., 'time', 'mode', 'view', 'light', 'depth').
    var_tags: dict[str, frozenset[str]] = field(default_factory=dict)
    # Maps texture slot -> resource name.
    slot_names: dict[int, str] = field(default_factory=dict)
    # Per-stage instruction counts / metadata.
    has_position_input: bool = False
    has_vertex_id_input: bool = False
    has_vertex_stream_input: bool = False
    writes_sv_position: bool = False
    has_compute_semantic: bool = False
