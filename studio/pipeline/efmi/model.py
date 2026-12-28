"""Data model for parsed EFMI/XXMI mod packages."""
from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field
from pathlib import Path
import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from studio.pipeline.efmi.dense_morphs import DenseMorphPass
    from studio.pipeline.efmi.indexed_shapes import IndexedShape

_FIRST_EQ_RE = re.compile(r'(\$[\\\w]+)\s*==\s*(-?\d+)')


class ConditionExpr(str):
    """String condition key with dict-like ``.get()`` compatibility.

    Behaves identically to ``str`` for equality, hashing, regex matching, and
    ``json.dumps`` serialization while keeping legacy callers that iterate
    ``for cb in draw.color_bindings: cb.get('variable')`` working cleanly.
    """

    def get(self, key: str, default: Any = None) -> Any:
        """Return legacy ``variable`` or ``value`` metadata from the expression."""
        match = _FIRST_EQ_RE.search(self)
        if not match:
            return default
        if key == 'variable':
            return match.group(1)
        if key == 'value':
            return int(match.group(2))
        return default


@dataclass
class IniSection:
    """Parsed INI section preserving both key-value pairs and raw script lines."""

    name: str
    kv: dict[str, str] = field(default_factory=dict)
    lines: list[str] = field(default_factory=list)
    namespace: str = ''
    source_ini: Path | None = None
    #: 1-based line of the section header in ``source_ini``; ``None`` for a
    #: section built in memory rather than read from a file.
    source_line: int | None = None


@dataclass(frozen=True)
class BufferLayout:
    """A proven byte window; retain its edges to reject stale decisions."""

    offset: int
    length: int
    stride: int
    edges: str


@dataclass
class ResourceDef:
    """Parsed ``[Resource*]`` buffer or texture declaration."""

    name: str
    filename: str | None = None
    stride: int | None = None
    format: str | None = None
    type: str | None = None
    layout: BufferLayout | None = None

    @property
    def normalized_filename(self) -> str | None:
        """Return forward-slash normalized relative resource path, if any."""
        return self.filename.replace('\\', '/') if self.filename else None


@dataclass
class FilterDef:
    """Parsed ``[Filter*]`` texture filter declaration (EFMI ALPHA-14 dHash/hash)."""

    name: str
    match_dhash: str | None = None
    match_hash: str | None = None
    match_format: str | None = None
    extra_kv: dict[str, str] = field(default_factory=dict)


@dataclass
class DrawRange:
    """Single indexed draw call and its active resource, texture, and switch state."""

    component_id: int
    count: int
    first: int
    conditions: list[str]
    mesh_name: str
    commented_vertex_count: int | None
    ttl: bool = False
    ttl_alpha: float | None = None
    ttl_alpha_expr: str | None = None
    ttl_mask_channel: int | None = None
    # What made a ``ttl`` draw one: ``library`` (a ``CommandList\EFMITTL\Draw``
    # call), ``borrowed`` (a high-slot mask, ``ps-t112``/``ps-t118``, that the
    # parser lent its TTL-opacity path to) or ``unknown`` (the legacy commented
    # ``;EFMI TTL:`` form).  Only a draw a parser marked ``library`` is the
    # ``efmittl_translucency`` adapter's to decide; the default is ``unknown``
    # because a draw built anywhere else must not be decided on a guess.
    ttl_source: str = 'unknown'
    color_bindings: dict[str, dict[str, str]] = field(default_factory=dict)
    cutout_refs: list[tuple[tuple[str, ...], str]] = field(default_factory=list)
    resources: dict[str, str] = field(default_factory=dict)
    texture_refs: dict[str, str] = field(default_factory=dict)
    runtime_texture_slots: dict[str, str] = field(default_factory=dict)
    material_variant: bool = False
    geometry_conditions: list[str] | None = None
    inverse_atlas_uv: tuple[float, float, float, float] | None = None
    # Where the draw's command list hands a texture to an effect library
    # (``Resource\RabbitFx\<Name> = ref X``), as ``(file, section, line,
    # kind, resource)`` with ``line`` the 1-based file line.  Decided and
    # consumed by the material-decision channel (``efmi/material_decisions.py``).
    handoffs: tuple[tuple[str, str, int, str, str], ...] = ()
    # A CrossIB draw may be grouped with the owner of its blend palette.
    # The renderer that actually issued it still owns its material passes.
    material_component_id: int | None = None
    # Diagnostic evidence only; never interpret an untyped register as a material property.
    pixel_constants: dict[str, str] = field(default_factory=dict)

    @property
    def triangle_count(self) -> int:
        """Return the number of triangles covered by ``count`` indices."""
        return self.count // 3


@dataclass
class ComponentDef:
    """Parsed EFMI/XXMI target component and its reconstructed or skipped draws."""

    component_id: int
    # Explicit `$\EFMIv1\component_id` (MergedSkeleton slot index) when the
    # entry point declares one; ``None`` for standalone non-merged overrides.
    merged_skeleton_id: int | None = None
    hash: str | None = None
    match_index_count: int | None = None
    match_first_index: int | None = None
    match_first_vertex: int | None = None
    bone_index_offset: int = 0
    resources: dict[str, str] = field(default_factory=dict)
    texture_refs: dict[str, str] = field(default_factory=dict)
    draws: list[DrawRange] = field(default_factory=list)
    # CPU-posed components cannot have their vertex buffers modded (EFMIv1
    # framework limitation); their draw command list uses `draw = from_caller`
    # so the vanilla mesh is redrawn as-is with only texture overrides. Such
    # components must NOT be treated as hidden replacements.
    cpu_posed: bool = False
    # Active condition stack of every pass-through (placeholder) draw, e.g.
    # ``[('$mask == 1',)]``. An empty tuple means unconditional redraw.
    pass_through_conditions: list[tuple[str, ...]] = field(default_factory=list)
    # Textures in force when a pass-through draw redraws the vanilla geometry
    # live in ``texture_refs`` (default-visible ones) and here, as the
    # component-level counterpart of ``DrawRange.color_bindings``:
    # ``{switch condition: {texture kind: resource}}``.
    color_bindings: dict[str, dict[str, str]] = field(default_factory=dict)
    texture_only_passthrough: bool = False
    ib_skip_only: bool = False
    # The entry point's run chain opens with ``handling = skip`` (directly or
    # through a shared initialiser such as ``CommandList_Component_DrawInstances``),
    # so the original draw never executes: whatever this component shows is the
    # author's own draw list (or nothing).  Unlike ``ib_skip_only`` this also
    # covers taken-over components that *do* carry custom draws.
    taken_over: bool = False
    vanilla_fallback_conditions: list[str] = field(default_factory=list)
    # Non-runtime user switch guard(s) wrapping a conditional entry-point skip
    # (e.g. ``if $mod_enabled && DRAW_TYPE == 4 && $draw_short_hair == 1`` ->
    # ``run = CommandList_Component_DrawInstances``). Propagated onto the
    # component's draws once ``collect_component_draws`` completes.
    entry_conditions: list[str] = field(default_factory=list)
    degenerate_draw_count: int = 0


@dataclass
class NativeIbOverride:
    """Conditional or unconditional ``this = <ResourceIB>`` override on a native mesh."""

    section: str
    hash: str
    match_first_index: int
    match_index_count: int
    conditions: tuple[str, ...]
    ib_resource: str
    ib_filename: str
    ib_format: str = 'R32_UINT'


@dataclass
class ParsedMod:
    """Complete semantic representation of a parsed EFMI/XXMI mod root."""

    root: Path
    ini_path: Path
    pre_kv: dict[str, str]
    sections: list[IniSection]
    resources: dict[str, ResourceDef]
    components: dict[int, ComponentDef]
    defaults: dict[str, int | float]
    key_swaps: dict[str, dict[str, Any]]
    filters: dict[str, FilterDef] = field(default_factory=dict)
    has_merged_skeleton: bool = False
    # Which parser produced ``components``: ``main`` (EFMI entrypoint
    # components) or ``raw_crossib`` (no entrypoint; raw
    # ``[TextureOverride_*]`` sections).  Audit metadata, not exported.
    parse_path: str = 'main'
    toggle_aliases: dict[str, list[Any]] = field(default_factory=dict)
    # Primary + secondary INI sections (shape key shaders/pools live in sibling
    # files like KatModular/ShapekeyCtrl.ini); `sections` keeps primary-only.
    all_sections: list[IniSection] = field(default_factory=list)
    # Full controller section list (`backup_constants + external_ns + all_sections`)
    # used for toggle/alias expansion across sibling/ancestor namespaces.
    controller_sections: list[IniSection] = field(default_factory=list)
    # Parsed backup/original copies of the primary INI (`mod.ini.bak`,
    # `mod.backup.ini`, `mod.ini.persistbak`, ...). They are metadata only and
    # never participate in draw/resource collection; consumers can inspect the
    # pre-rewrite branch structure when the active INI was machine-transformed.
    backup_ini_sections: list[IniSection] = field(default_factory=list)
    # Ephemeral runtime/framework pass variables (`$mod_enabled`, `$lod_level`,
    # `$object_detected`, `$slot_active`, `$mesh_lod`, per-frame flags...).
    dynamic_variables: set[str] = field(default_factory=set)
    persist_variables: set[str] = field(default_factory=set)
    # Variables driven by wall-clock time or time-gated frame counters.  The
    # exporter folds comparisons against them to their steady state; DrawPlan
    # must use the same set or it will hide geometry the export keeps.
    time_variables: set[str] = field(default_factory=set)
    float_key_swaps: dict[str, tuple[float, ...]] = field(default_factory=dict)
    conditional_texture_overrides: list[dict[str, Any]] = field(
        default_factory=list
    )
    native_ib_overrides: list[NativeIbOverride] = field(default_factory=list)
    shape_controls: dict[str, Any] = field(default_factory=dict)
    dense_morphs: list[DenseMorphPass] = field(default_factory=list)
    indexed_shapes: list[IndexedShape] = field(default_factory=list)
    # What ``command_parser.drop_shader_variant_draws`` removed, for the
    # conversion report.  ``collapsed``: one row per draw merged into another
    # of the same range (``component``, ``first``, ``count``, ``kept``,
    # ``dropped``, ``ttl_source``, ``conditions``).  ``dropped``: one row per
    # draw dropped outright (``component``, ``first``, ``count``, ``dropped``,
    # ``conditions``).  Both in removal order.  Report metadata only: neither
    # enters the draw plan or a snapshot.
    shader_variants: dict[str, list[dict[str, Any]]] = field(
        default_factory=lambda: {'collapsed': [], 'dropped': []}
    )

    # Case-folded source spellings -> one stable exported control name.
    switch_aliases: dict[str, str] = field(default_factory=dict)

    buffer_layouts: list[dict[str, Any]] = field(default_factory=list)

    def section(self, name: str) -> IniSection | None:
        """Look up a primary INI section by exact or case-insensitive name."""
        for section in self.sections:
            if section.name == name:
                return section
        low = name.casefold()
        for section in self.sections:
            if section.name.casefold() == low:
                return section
        return None


# Shared contract aliases.
ModDraw = DrawRange
ModComponent = ComponentDef
ModModel = ParsedMod
