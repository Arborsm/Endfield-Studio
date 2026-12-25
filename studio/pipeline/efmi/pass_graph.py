"""Cross-pass resource dependency graph for 3DMigoto/EFMI INI scripts.

Scans all non-disabled ``*.ini`` files under a mod root using
``studio.pipeline.efmi.ini_parser.parse_ini``, resolves ``ref`` / ``res`` /
``reference`` resource alias chains, tracks render-target / depth / UAV / SRV
bindings, ``copy`` statements, blend states, write masks, ``IniParams`` writes,
``run =`` call phase propagation, ``ShaderRegex`` entries, and N-to-1
multi-layer fan-in groups (including same-layer colour+alpha split passes
such as EFMITTL's ``mask[0] = 7`` + ``mask[0] = 8`` pairs).
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
import re

from studio.pipeline.efmi.ini_parser import parse_ini
from studio.pipeline.efmi.model import IniSection
from studio.pipeline.efmi.pass_eval import PassPartialEvaluator
from studio.pipeline.efmi.time_variables import scan_time_variables

__all__ = [
    'BlendSpec',
    'PassNode',
    'ResourceEdge',
    'MultiLayerGroup',
    'ShaderRegexEntry',
    'PassGraph',
    'parse_blend_spec',
    'build_pass_graph',
]

_UNITY_BLEND_INTS: dict[str, int] = {
    'ZERO': 0,
    'ONE': 1,
    'DEST_COLOR': 2,
    'SRC_COLOR': 3,
    'INV_DEST_COLOR': 4,
    'SRC_ALPHA': 5,
    'INV_SRC_COLOR': 6,
    'DEST_ALPHA': 7,
    'INV_DEST_ALPHA': 8,
    'SRC_ALPHA_SAT': 9,
    'INV_SRC_ALPHA': 10,
}

_SHADER_SUFFIXES = frozenset({'.hlsl', '.bin', '.asm', '.txt'})

_SECTION_KIND_PREFIXES: tuple[tuple[str, str], ...] = (
    ('shaderregex', 'ShaderRegex'),
    ('customshader', 'CustomShader'),
    ('commandlist', 'CommandList'),
    ('textureoverride', 'TextureOverride'),
    ('shaderoverride', 'ShaderOverride'),
    ('present', 'Present'),
    ('resource', 'Resource'),
    ('constants', 'Constants'),
    ('key', 'Key'),
)

_SHADER_REGEX_SUB_RE = re.compile(
    r'^(ShaderRegex[^.]+)\.(Pattern\.replace|Pattern|InsertDeclarations)$',
    re.IGNORECASE,
)
_ALIAS_RE = re.compile(
    r'^\s*(Resource[\\\w]*)\s*=\s*(?:ref|res|reference)\s+([^\s;]+)',
    re.IGNORECASE,
)
_COPY_RE = re.compile(
    r'^\s*([A-Za-z_][\\\w]*)\s*=\s*(copy_desc|copy)\s+([^\s;]+)',
    re.IGNORECASE,
)
_BLEND_RE = re.compile(r'^\s*blend(?:\[(\d+)\])?\s*=\s*(.+?)\s*$', re.IGNORECASE)
_MASK_RE = re.compile(r'^\s*mask(?:\[(\d+)\])?\s*=\s*(.+?)\s*$', re.IGNORECASE)
_STAGE_RE = re.compile(r'^\s*(ps|vs|cs|gs|hs|ds)\s*=\s*(.+?)\s*$', re.IGNORECASE)
_RT_WRITE_RE = re.compile(r'^\s*o([0-7])\s*=\s*(.+?)\s*$', re.IGNORECASE)
_DEPTH_WRITE_RE = re.compile(r'^\s*oD\s*=\s*(.+?)\s*$', re.IGNORECASE)
_UAV_WRITE_RE = re.compile(r'^\s*(?:(?:cs|ps)-)?u([0-7])\s*=\s*(.+?)\s*$', re.IGNORECASE)
_TRANSFER_BINDING_RE = re.compile(r'^(?:topology|depth_enable|(?:ps-|cs-)?u\d+|cs-t\d+)$', re.I)
_BUFFER_READ_RE = re.compile(r'^(vs-cb\d+|vb\d+|ib)\s*=\s*(.+?)\s*$', re.I)
_TEX_READ_RE = re.compile(r'^\s*(ps|vs|cs)-t(\d+)\s*=\s*(.+?)\s*$', re.IGNORECASE)
_INI_PARAM_RE = re.compile(r'^\s*([xyzw])(\d+)\s*=\s*(.+?)\s*$', re.IGNORECASE)
_RUN_RE = re.compile(r'^\s*(?:(?:pre|post)\s+)?run\s*=\s*(.+?)\s*$', re.IGNORECASE)
_DRAW_RE = re.compile(
    r'^\s*(drawindexedinstanced|drawindexed|drawinstanced|draw|dispatch)\s*=\s*(.+?)\s*$',
    re.IGNORECASE,
)
_IF_RE = re.compile(r'^\s*(?:if|elif)\s+(.+?)\s*$', re.IGNORECASE)
_TIME_TOKEN_RE = re.compile(r'\b(?:time|FRAME_NUMBER)\b', re.IGNORECASE)
_INT_RE = re.compile(r'^-?(?:0x[0-9a-fA-F]+|\d+)$')
_SLOT_TOKEN_RE = re.compile(
    r'^(?:o[0-7]|oD|(?:ps|vs|cs)-t\d+|vs-cb\d+|(?:(?:cs|ps)-)?u[0-7]|null)$',
    re.IGNORECASE,
)
_TARGET_MODIFIERS = frozenset({
    'ref',
    'res',
    'reference',
    'set_viewport',
    'no_view_cache',
    'unless_null',
    'copy_desc',
    'copy',
})
_QUALIFIED_REF_RE = re.compile(
    r'^(CommandList|CustomShader|Resource|ShaderOverride|TextureOverride)\\(.+)\\([^\\]+)$',
    re.IGNORECASE,
)
_VAR_TOKEN_RE = re.compile(r'\$[\\\w]+')


@dataclass(frozen=True)
class BlendSpec:
    """Parsed 3DMigoto ``blend`` / ``blend[N]`` state declaration."""

    enabled: bool
    op: str
    src: str
    dst: str
    raw: str

    @property
    def is_standard_add_op(self) -> bool:
        """True when the blend operation is standard ``ADD``."""
        return self.op == 'ADD'

    @property
    def is_additive(self) -> bool:
        """True for additive blending (``ADD <src> ONE``)."""
        return self.enabled and self.is_standard_add_op and self.dst == 'ONE'

    @property
    def is_straight_alpha(self) -> bool:
        """True for straight alpha blending (``ADD SRC_ALPHA INV_SRC_ALPHA``)."""
        return (
            self.enabled
            and self.is_standard_add_op
            and self.src == 'SRC_ALPHA'
            and self.dst == 'INV_SRC_ALPHA'
        )

    @property
    def is_premultiplied_alpha(self) -> bool:
        """True for premultiplied alpha blending (``ADD ONE INV_SRC_ALPHA``)."""
        return (
            self.enabled
            and self.is_standard_add_op
            and self.src == 'ONE'
            and self.dst == 'INV_SRC_ALPHA'
        )

    def to_unity_blend_ints(self) -> tuple[int, int] | None:
        """Return Unity ``BlendMode`` ``(src, dst)`` ints, or ``None`` if unmapped."""
        if not self.enabled:
            return None
        src_int = _UNITY_BLEND_INTS.get(self.src)
        dst_int = _UNITY_BLEND_INTS.get(self.dst)
        if src_int is None or dst_int is None:
            return None
        return (src_int, dst_int)

    @classmethod
    def parse(cls, raw: str) -> BlendSpec:
        """Parse a 3DMigoto blend RHS string into a ``BlendSpec``."""
        return parse_blend_spec(raw)


def parse_blend_spec(raw: str) -> BlendSpec:
    """Parse a 3DMigoto blend RHS value (e.g. ``ADD ONE INV_SRC_ALPHA``)."""
    cleaned = raw.partition(';')[0].strip()
    low = cleaned.lower()
    if not cleaned or low in ('disable', 'disabled', 'none', 'off', 'false', '0'):
        return BlendSpec(enabled=False, op='', src='', dst='', raw=cleaned)
    tokens = cleaned.upper().split()
    op = tokens[0] if len(tokens) >= 1 else ''
    src = tokens[1] if len(tokens) >= 2 else ''
    dst = tokens[2] if len(tokens) >= 3 else ''
    return BlendSpec(enabled=True, op=op, src=src, dst=dst, raw=cleaned)


@dataclass(frozen=True)
class PassNode:
    """One executable INI section (draw, custom shader, command list, or Present)."""

    id: str
    ini_file: str
    section: str
    kind: str
    phase: int
    shader_files: dict[str, str]
    blend: BlendSpec | None
    write_masks: dict[int, int]
    rt_writes: dict[int, tuple[str, ...]]
    depth_write: tuple[str, ...]
    uav_writes: dict[int, tuple[str, ...]]
    tex_reads: dict[int, tuple[str, ...]]
    copies: tuple[tuple[str, str], ...]
    ini_params_writes: dict[int, dict[str, str]]
    draw_calls: int
    draw_ranges: tuple[tuple[int, int], ...]
    guards: tuple[str, ...]
    main_color_reachable: bool = True
    # Single draw/dispatch state, before post-draw unbinds; retain stage and slot aliases.
    draw_bindings: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ResourceEdge:
    """Producer -> consumer resource edge between two passes."""

    resource: str
    producer_id: str
    consumer_id: str
    producer_slot: str
    consumer_slot: str
    blend: BlendSpec | None
    write_mask: int | None


@dataclass(frozen=True)
class MultiLayerGroup:
    """N-to-1 fan-in where producer RTs are composited by a downstream pass."""

    composite_pass_id: str
    composite_shader: str | None
    layer_pass_ids: tuple[str, ...]
    shared_resources: tuple[str, ...]
    depth_resources: tuple[str, ...]
    composite_blend: BlendSpec | None
    layer_count: int
    same_layer_alpha_merges: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class ShaderRegexEntry:
    """Raw ``[ShaderRegex*]`` definition and its pattern/replace/declaration lines."""

    ini_file: str
    section: str
    pattern_lines: tuple[str, ...]
    replace_lines: tuple[str, ...]
    decl_lines: tuple[str, ...]
    target_hashes: tuple[str, ...]


@dataclass(frozen=True)
class PassGraph:
    """Whole-mod cross-pass resource dependency graph."""

    root: str
    nodes: tuple[PassNode, ...]
    edges: tuple[ResourceEdge, ...]
    alias_map: dict[str, tuple[str, ...]]
    multi_layer_groups: tuple[MultiLayerGroup, ...]
    shader_regexes: tuple[ShaderRegexEntry, ...]
    file_time_rows: tuple[int, ...]
    shader_users: dict[str, tuple[str, ...]]


def _is_disabled_ini(root: Path, path: Path) -> bool:
    """Return True when ``path`` or any directory between ``root`` and it is disabled."""
    try:
        rel_parts = path.relative_to(root).parts
    except ValueError:
        rel_parts = path.parts
    for part in rel_parts:
        low = part.lower()
        if low.startswith('disabled'):
            return True
    return path.name.lower() == 'desktop.ini'


def _strip_comment(raw: str) -> str:
    return raw.partition(';')[0].strip()


def _parse_int(token: str) -> int | None:
    cleaned = token.strip()
    if not _INT_RE.match(cleaned):
        return None
    try:
        return int(cleaned, 0)
    except ValueError:
        return None


def _classify_section_kind(name: str) -> str:
    low = name.lower()
    for prefix, kind in _SECTION_KIND_PREFIXES:
        if low.startswith(prefix):
            return kind
    return 'Other'


def _extract_target_token(rhs: str) -> str | None:
    """Extract the target resource/slot identifier from a binding RHS."""
    cleaned = rhs.partition(';')[0].strip()
    if not cleaned:
        return None
    tokens = cleaned.split()
    chosen: str | None = None
    for tok in tokens:
        if tok.lower() in _TARGET_MODIFIERS:
            continue
        chosen = tok
        break
    if chosen is None or chosen.lower() in ('null', 'none', '0'):
        return None
    # Strip trailing qualifiers like `->Format` or dynamic indexing.
    if '->' in chosen or '$' in chosen:
        return None
    return chosen.strip('\\')


def _canonicalize_resource_name(
    raw_name: str,
    namespace: str,
    known_namespaced_resources: dict[tuple[str, str], str],
) -> str:
    """Normalize a resource reference, mapping ``Resource\\NS\\Foo`` -> ``ResourceFoo``."""
    cleaned = raw_name.strip('\\')
    if not cleaned:
        return cleaned
    match = _QUALIFIED_REF_RE.match(cleaned)
    if match:
        prefix, ns, rest = match.group(1), match.group(2).strip('\\'), match.group(3)
        local_name = f'{prefix}{rest}'
        hit = known_namespaced_resources.get((ns.casefold(), local_name.casefold()))
        if hit is not None:
            return hit
        return cleaned
    if namespace:
        hit = known_namespaced_resources.get((namespace.casefold(), cleaned.casefold()))
        if hit is not None:
            return hit
    return cleaned


def _resolve_alias_targets(
    name: str,
    direct_aliases: dict[str, set[str]],
    canonical_display: dict[str, str],
) -> tuple[str, ...]:
    """Expand ``name`` through ``ref``/``res``/``reference`` chains to leaf resources."""
    low = name.casefold()
    if low not in direct_aliases:
        return (canonical_display.get(low, name),)
    visited: set[str] = set()
    leaves: list[str] = []
    stack: list[str] = [low]
    while stack:
        cur = stack.pop()
        if cur in visited:
            continue
        visited.add(cur)
        targets = sorted(direct_aliases.get(cur, ()))
        if not targets:
            if cur != low:
                leaves.append(canonical_display.get(cur, cur))
            continue
        expanded_any = False
        for nxt in targets:
            if nxt in direct_aliases and nxt not in visited:
                stack.append(nxt)
                expanded_any = True
            elif nxt not in direct_aliases:
                leaves.append(canonical_display.get(nxt, nxt))
                expanded_any = True
        if not expanded_any and cur != low:
            leaves.append(canonical_display.get(cur, cur))
    deduped = sorted(dict.fromkeys(leaves))
    if not deduped:
        return (canonical_display.get(low, name),)
    return tuple(deduped)


def _resolve_shader_path(raw_value: str, ini_path: Path, root: Path) -> str | None:
    """Resolve a ``ps/vs/cs = <file>`` reference to a normalized posix path."""
    cleaned = raw_value.partition(';')[0].strip().strip('"').strip("'")
    if not cleaned:
        return None
    low = cleaned.lower()
    if low in ('null', 'none', 'ref', 'auto', 'from_caller'):
        return None
    if low.startswith('ref '):
        return None
    norm = cleaned.replace('\\', '/')
    suffix = Path(norm).suffix.lower()
    if suffix not in _SHADER_SUFFIXES:
        return None
    root_resolved = root.resolve()
    for base in (ini_path.parent, root):
        candidate = (base / norm).resolve()
        if candidate.is_file():
            try:
                return candidate.relative_to(root_resolved).as_posix()
            except ValueError:
                return candidate.as_posix()
    # Preserve relative normalized path even when shader file is absent on disk.
    try:
        candidate = (ini_path.parent / norm).resolve()
        return candidate.relative_to(root_resolved).as_posix()
    except ValueError:
        return norm


def _resolve_run_target(
    raw_target: str,
    caller_ini: str,
    caller_ns: str,
    by_ini_and_name: dict[tuple[str, str], str],
    by_ns_and_name: dict[tuple[str, str], str],
    by_name: dict[str, list[str]],
) -> str | None:
    """Resolve a ``run = <section>`` reference to a ``PassNode.id``."""
    target = raw_target.partition(';')[0].strip()
    if not target or target.lower().startswith('builtincommandlist'):
        return None
    # Same-INI exact match first.
    local = by_ini_and_name.get((caller_ini, target.casefold()))
    if local is not None:
        return local
    # Qualified cross-namespace reference, e.g. CommandList\EFMITTL\Draw.
    qmatch = _QUALIFIED_REF_RE.match(target.strip('\\'))
    if qmatch:
        prefix, ns, rest = qmatch.group(1), qmatch.group(2).strip('\\'), qmatch.group(3)
        sec_name = f'{prefix}{rest}'.casefold()
        hit = by_ns_and_name.get((ns.casefold(), sec_name))
        if hit is not None:
            return hit
    # Same-namespace fallback.
    if caller_ns:
        hit = by_ns_and_name.get((caller_ns.casefold(), target.casefold()))
        if hit is not None:
            return hit
    # Global unique name fallback.
    global_hits = by_name.get(target.casefold())
    if global_hits:
        return global_hits[0]
    return None


def _is_replace_blend(blend: BlendSpec | None) -> bool:
    if blend is None or not blend.enabled:
        return True
    return blend.is_standard_add_op and blend.src == 'ONE' and blend.dst == 'ZERO'


def _detect_multi_layer_groups(
    nodes: tuple[PassNode, ...],
    edges: tuple[ResourceEdge, ...],
) -> tuple[MultiLayerGroup, ...]:
    """Detect N-to-1 fan-in groups and same-layer colour+alpha split passes.

    RT reads by vertex/compute shaders (e.g. GPU picking) are data dependencies,
    not evidence of a colour composite.
    """
    node_by_id: dict[str, PassNode] = {n.id: n for n in nodes}
    node_order: dict[str, int] = {n.id: idx for idx, n in enumerate(nodes)}

    # Group incoming edges per consumer pass.
    incoming: dict[str, list[ResourceEdge]] = {}
    for edge in edges:
        incoming.setdefault(edge.consumer_id, []).append(edge)

    groups: list[MultiLayerGroup] = []
    for consumer_id in sorted(incoming, key=lambda nid: node_order.get(nid, 0)):
        cons_node = node_by_id[consumer_id]
        if (
            'ps' not in cons_node.shader_files or not cons_node.draw_calls or not cons_node.main_color_reachable
            or cons_node.uav_writes or not cons_node.write_masks.get(0, 15) & 7
        ):
            continue
        cons_edges = incoming[consumer_id]
        color_edges = [
            e for e in cons_edges
            if e.producer_slot.startswith('o')
            and e.producer_slot != 'oD'
            and e.consumer_slot.startswith('ps-t')
        ]
        if not color_edges:
            continue

        layer_ids = tuple(
            sorted(
                {e.producer_id for e in color_edges},
                key=lambda nid: node_order.get(nid, 0),
            )
        )
        shared_resources = tuple(sorted({e.resource for e in color_edges}))
        depth_edges = [
            e for e in cons_edges
            if e.producer_slot == 'oD'
            and e.consumer_slot.startswith('ps-t')
            and e.producer_id in layer_ids
        ]
        depth_resources = tuple(sorted({e.resource for e in depth_edges}))

        # Identify same-layer colour+alpha split passes:
        # e.g., Pass 1 writes o0 with RGB mask (7 or unmasked) + optional oD,
        # Pass 2 writes the same o0 resources with alpha-only mask[0] = 8.
        alpha_only_ids: list[str] = []
        color_writer_ids: list[str] = []
        for pid in layer_ids:
            pnode = node_by_id[pid]
            written_slots = [
                int(e.producer_slot[1:])
                for e in color_edges
                if e.producer_id == pid and e.producer_slot[1:].isdigit()
            ]
            if not written_slots:
                continue
            masks = [pnode.write_masks.get(slot) for slot in written_slots]
            if masks and all(m == 8 for m in masks):
                alpha_only_ids.append(pid)
            elif any(m is None or (m & 0x7) != 0 for m in masks):
                color_writer_ids.append(pid)

        # Map producer -> set of color resources written and depth resources written.
        prod_color_res: dict[str, set[str]] = {}
        for e in color_edges:
            prod_color_res.setdefault(e.producer_id, set()).add(e.resource)

        merges: list[tuple[str, str]] = []
        merged_alpha_ids: set[str] = set()
        for aid in alpha_only_ids:
            a_node = node_by_id[aid]
            a_res = prod_color_res.get(aid, set())
            a_depth = set(a_node.depth_write)
            candidates: list[tuple[int, int, int, str]] = []
            for cid in color_writer_ids:
                c_node = node_by_id[cid]
                c_res = prod_color_res.get(cid, set())
                if not a_res or not (a_res & c_res):
                    continue
                c_depth = set(c_node.depth_write)
                if a_depth and c_depth and not (a_depth & c_depth):
                    continue
                exact_res = 0 if a_res == c_res else 1
                replace_rank = 0 if _is_replace_blend(c_node.blend) else 1
                mask7_rank = 0 if c_node.write_masks.get(0) == 7 else 1
                candidates.append((exact_res, replace_rank, mask7_rank, cid))
            if candidates:
                candidates.sort(key=lambda item: (item[0], item[1], item[2], node_order.get(item[3], 0)))
                best_cid = candidates[0][3]
                merges.append((best_cid, aid))
                merged_alpha_ids.add(aid)

        layer_count = max(1, len(layer_ids) - len(merged_alpha_ids))
        groups.append(
            MultiLayerGroup(
                composite_pass_id=consumer_id,
                composite_shader=cons_node.shader_files['ps'],
                layer_pass_ids=layer_ids,
                shared_resources=shared_resources,
                depth_resources=depth_resources,
                composite_blend=cons_node.blend,
                layer_count=layer_count,
                same_layer_alpha_merges=tuple(merges),
            )
        )
    return tuple(groups)


def build_pass_graph(root: Path) -> PassGraph:
    """Build a cross-pass resource dependency graph for all active INIs under ``root``."""
    root_path = Path(root)
    if not root_path.exists():
        return PassGraph(
            root=str(root_path),
            nodes=(),
            edges=(),
            alias_map={},
            multi_layer_groups=(),
            shader_regexes=(),
            file_time_rows=(),
            shader_users={},
        )

    ini_files = sorted(
        (p for p in root_path.rglob('*.ini') if p.is_file() and not _is_disabled_ini(root_path, p)),
        key=lambda p: p.relative_to(root_path).as_posix().lower(),
    )

    parsed_inis: list[tuple[Path, str, list[IniSection]]] = []
    all_sections: list[IniSection] = []
    known_namespaced_resources: dict[tuple[str, str], str] = {}

    for ini_path in ini_files:
        rel_ini = ini_path.relative_to(root_path).as_posix()
        _pre_kv, sections = parse_ini(ini_path)
        parsed_inis.append((ini_path, rel_ini, sections))
        all_sections.extend(sections)
        for sec in sections:
            if sec.namespace and _classify_section_kind(sec.name) == 'Resource':
                known_namespaced_resources[(sec.namespace.casefold(), sec.name.casefold())] = sec.name

    # Collect time variables so `$var = time` -> `xN = $var` is detected too.
    time_vars = {v.casefold() for v in scan_time_variables(all_sections)}

    # Pass 1: collect resource aliases and ShaderRegex entries.
    direct_aliases: dict[str, set[str]] = {}
    canonical_display: dict[str, str] = {}
    shader_regex_buckets: dict[tuple[str, str], dict[str, list[str]]] = {}
    shader_regex_hashes: dict[tuple[str, str], list[str]] = {}
    file_time_rows_set: set[int] = set()

    def _register_name(name: str) -> str:
        low = name.casefold()
        canonical_display.setdefault(low, name)
        return canonical_display[low]

    for ini_path, rel_ini, sections in parsed_inis:
        for sec in sections:
            sub_match = _SHADER_REGEX_SUB_RE.match(sec.name)
            if sub_match:
                base_name = sub_match.group(1)
                sub_kind = sub_match.group(2).lower()
                bucket = shader_regex_buckets.setdefault(
                    (rel_ini, base_name),
                    {'pattern': [], 'replace': [], 'decl': []},
                )
                if sub_kind == 'pattern':
                    bucket['pattern'].extend(sec.lines)
                elif sub_kind == 'pattern.replace':
                    bucket['replace'].extend(sec.lines)
                elif sub_kind == 'insertdeclarations':
                    bucket['decl'].extend(sec.lines)
                continue

            if _classify_section_kind(sec.name) == 'ShaderRegex':
                bucket = shader_regex_buckets.setdefault(
                    (rel_ini, sec.name),
                    {'pattern': [], 'replace': [], 'decl': []},
                )
                hashes = shader_regex_hashes.setdefault((rel_ini, sec.name), [])
                for k in ('hash', 'match_hash'):
                    val = sec.kv.get(k)
                    if val and val not in hashes:
                        hashes.append(val)

            for raw in sec.lines:
                stripped = _strip_comment(raw)
                if not stripped:
                    continue
                alias_match = _ALIAS_RE.match(stripped)
                if alias_match:
                    lhs_raw, rhs_raw = alias_match.group(1), alias_match.group(2)
                    if rhs_raw.lower() in ('null', 'none', '0'):
                        continue
                    if _SLOT_TOKEN_RE.match(rhs_raw) or '->' in rhs_raw:
                        continue
                    lhs = _canonicalize_resource_name(lhs_raw, sec.namespace, known_namespaced_resources)
                    rhs = _canonicalize_resource_name(rhs_raw, sec.namespace, known_namespaced_resources)
                    if lhs.casefold() == rhs.casefold():
                        continue
                    _register_name(lhs)
                    _register_name(rhs)
                    direct_aliases.setdefault(lhs.casefold(), set()).add(rhs.casefold())

                ip_match = _INI_PARAM_RE.match(stripped)
                if ip_match:
                    row_idx = int(ip_match.group(2))
                    rhs = ip_match.group(3).strip()
                    if _TIME_TOKEN_RE.search(rhs):
                        file_time_rows_set.add(row_idx)
                    else:
                        for vtok in _VAR_TOKEN_RE.findall(rhs):
                            if vtok.casefold() in time_vars:
                                file_time_rows_set.add(row_idx)
                                break

    # Build fully resolved alias_map.
    alias_map: dict[str, tuple[str, ...]] = {}
    for low_key in sorted(direct_aliases):
        disp_key = canonical_display.get(low_key, low_key)
        resolved = _resolve_alias_targets(disp_key, direct_aliases, canonical_display)
        alias_map[disp_key] = resolved

    def _expand_resource(raw_target: str, namespace: str) -> tuple[str, ...]:
        canon = _canonicalize_resource_name(raw_target, namespace, known_namespaced_resources)
        disp = _register_name(canon)
        low = canon.casefold()
        if low in direct_aliases:
            return _resolve_alias_targets(disp, direct_aliases, canonical_display)
        return (disp,)

    # Pass 2: build raw pass records and section index for `run =` propagation.
    pass_kinds = frozenset({
        'Present',
        'CustomShader',
        'CommandList',
        'TextureOverride',
        'ShaderOverride',
        'ShaderRegex',
    })
    raw_nodes: list[dict[str, object]] = []
    # PassNode.tex_reads is a slot-only inventory; preserve stage on graph edges.
    read_bindings: dict[str, dict[tuple[str, str], None]] = {}
    run_edges: dict[str, list[tuple[str, str, str]]] = {}  # node_id -> [(raw_target, rel_ini, ns)]
    by_ini_and_name: dict[tuple[str, str], str] = {}
    by_ns_and_name: dict[tuple[str, str], str] = {}
    by_name: dict[str, list[str]] = {}

    for ini_path, rel_ini, sections in parsed_inis:
        for sec in sections:
            if _SHADER_REGEX_SUB_RE.match(sec.name):
                continue
            kind = _classify_section_kind(sec.name)
            if kind not in pass_kinds:
                continue
            node_id = f'{rel_ini}:{sec.name}'
            by_ini_and_name[(rel_ini, sec.name.casefold())] = node_id
            if sec.namespace:
                by_ns_and_name[(sec.namespace.casefold(), sec.name.casefold())] = node_id
            by_name.setdefault(sec.name.casefold(), []).append(node_id)

            shader_files: dict[str, str] = {}
            blend: BlendSpec | None = None
            blend_slot0_set = False
            write_masks: dict[int, int] = {}
            rt_writes: dict[int, list[str]] = {}
            depth_writes: list[str] = []
            uav_writes: dict[int, list[str]] = {}
            tex_reads: dict[int, list[str]] = {}
            copies: list[tuple[str, str]] = []
            ini_params_writes: dict[int, dict[str, str]] = {}
            draw_calls = 0
            draw_ranges: list[tuple[int, int]] = []
            guards: list[str] = []
            pass_eval: PassPartialEvaluator | None = None
            main_color_reachable = False
            calls: list[tuple[str, str, str]] = []
            draw_bindings: dict[str, str] = {}

            for raw in sec.lines:
                stripped = _strip_comment(raw)
                if not stripped:
                    continue

                if_match = _IF_RE.match(stripped)
                if if_match:
                    cond = if_match.group(1).strip()
                    if cond and cond not in guards:
                        guards.append(cond)
                    if 'ps' in sec.kv:
                        if pass_eval is None:
                            pass_eval = PassPartialEvaluator()
                        if stripped.lower().startswith('elif'):
                            pass_eval.next_elif(cond)
                        else:
                            pass_eval.push_if(cond)
                    continue
                if pass_eval is not None:
                    if stripped.lower() == 'else':
                        pass_eval.next_else()
                        continue
                    if stripped.lower() == 'endif':
                        pass_eval.pop_endif()
                        continue

                if not draw_calls and kind == 'CustomShader':
                    key, sep, value = stripped.partition('=')
                    key = key.strip().lower()
                    if sep and _TRANSFER_BINDING_RE.fullmatch(key):
                        target = _extract_target_token(value)
                        if target:
                            draw_bindings[key] = _canonicalize_resource_name(
                                target, sec.namespace, known_namespaced_resources,
                            ).casefold()
                        else:
                            draw_bindings.pop(key, None)

                run_match = _RUN_RE.match(stripped)
                if run_match:
                    calls.append((run_match.group(1).strip(), rel_ini, sec.namespace))
                    continue

                stage_match = _STAGE_RE.match(stripped)
                if stage_match:
                    stage_key = stage_match.group(1).lower()
                    resolved_shader = _resolve_shader_path(stage_match.group(2), ini_path, root_path)
                    if resolved_shader is not None:
                        shader_files[stage_key] = resolved_shader
                    continue

                blend_match = _BLEND_RE.match(stripped)
                if blend_match:
                    b_idx = int(blend_match.group(1)) if blend_match.group(1) is not None else None
                    spec = parse_blend_spec(blend_match.group(2))
                    if b_idx == 0:
                        blend = spec
                        blend_slot0_set = True
                    elif b_idx is None and not blend_slot0_set:
                        blend = spec
                    elif blend is None:
                        blend = spec
                    continue

                mask_match = _MASK_RE.match(stripped)
                if mask_match:
                    m_idx = int(mask_match.group(1)) if mask_match.group(1) is not None else 0
                    m_val = _parse_int(mask_match.group(2))
                    if m_val is not None:
                        write_masks[m_idx] = m_val
                    continue

                rt_match = _RT_WRITE_RE.match(stripped)
                if rt_match:
                    slot = int(rt_match.group(1))
                    target = _extract_target_token(rt_match.group(2))
                    if target is not None and not _SLOT_TOKEN_RE.match(target):
                        bucket = rt_writes.setdefault(slot, [])
                        for res in _expand_resource(target, sec.namespace):
                            if res not in bucket:
                                bucket.append(res)
                    continue

                depth_match = _DEPTH_WRITE_RE.match(stripped)
                if depth_match:
                    target = _extract_target_token(depth_match.group(1))
                    if target is not None and not _SLOT_TOKEN_RE.match(target):
                        for res in _expand_resource(target, sec.namespace):
                            if res not in depth_writes:
                                depth_writes.append(res)
                    continue

                uav_match = _UAV_WRITE_RE.match(stripped)
                if uav_match:
                    slot = int(uav_match.group(1))
                    target = _extract_target_token(uav_match.group(2))
                    if target is not None and not _SLOT_TOKEN_RE.match(target):
                        bucket = uav_writes.setdefault(slot, [])
                        for res in _expand_resource(target, sec.namespace):
                            if res not in bucket:
                                bucket.append(res)
                    continue

                tex_match = _TEX_READ_RE.match(stripped)
                if tex_match:
                    slot = int(tex_match.group(2))
                    target = _extract_target_token(tex_match.group(3))
                    if target is not None and not _SLOT_TOKEN_RE.match(target):
                        bucket = tex_reads.setdefault(slot, [])
                        binding = f'{tex_match.group(1).lower()}-t{slot}'
                        for res in _expand_resource(target, sec.namespace):
                            if res not in bucket:
                                bucket.append(res)
                            read_bindings.setdefault(node_id, {})[res, binding] = None
                    continue

                buffer_read = _BUFFER_READ_RE.match(stripped)
                if buffer_read:
                    target = _extract_target_token(buffer_read[2])
                    if target and not _SLOT_TOKEN_RE.match(target):
                        for res in _expand_resource(target, sec.namespace):
                            read_bindings.setdefault(node_id, {})[res, buffer_read[1].lower()] = None
                    continue

                copy_match = _COPY_RE.match(stripped)
                if copy_match:
                    dst_raw, op_kind, src_raw = copy_match.group(1), copy_match.group(2).lower(), copy_match.group(3)
                    if op_kind == 'copy':
                        dst_name = _canonicalize_resource_name(dst_raw, sec.namespace, known_namespaced_resources)
                        src_name = (
                            src_raw
                            if _SLOT_TOKEN_RE.match(src_raw)
                            else _canonicalize_resource_name(src_raw, sec.namespace, known_namespaced_resources)
                        )
                        copies.append((dst_name, src_name))
                    continue

                ip_match = _INI_PARAM_RE.match(stripped)
                if ip_match:
                    comp = ip_match.group(1).lower()
                    row = int(ip_match.group(2))
                    val = ip_match.group(3).strip()
                    ini_params_writes.setdefault(row, {})[comp] = val
                    continue

                draw_match = _DRAW_RE.match(stripped)
                if draw_match:
                    draw_calls += 1
                    if draw_match.group(1).lower() != 'dispatch' and (pass_eval is None or pass_eval.is_active):
                        main_color_reachable = True
                    args_str = draw_match.group(2).strip()
                    if args_str.lower() not in ('from_caller', 'auto'):
                        parts = [p.strip() for p in args_str.split(',')]
                        if len(parts) >= 2:
                            c_val = _parse_int(parts[0])
                            f_val = _parse_int(parts[1])
                            if c_val is not None and f_val is not None:
                                draw_ranges.append((c_val, f_val))
                    continue

            run_edges[node_id] = calls
            raw_nodes.append({
                'id': node_id,
                'ini_file': rel_ini,
                'section': sec.name,
                'kind': kind,
                'shader_files': shader_files,
                'blend': blend,
                'write_masks': write_masks,
                'rt_writes': {k: tuple(v) for k, v in sorted(rt_writes.items())},
                'depth_write': tuple(depth_writes),
                'uav_writes': {k: tuple(v) for k, v in sorted(uav_writes.items())},
                'tex_reads': {k: tuple(v) for k, v in sorted(tex_reads.items())},
                'copies': tuple(copies),
                'ini_params_writes': {k: dict(v) for k, v in sorted(ini_params_writes.items())},
                'draw_calls': draw_calls,
                'draw_ranges': tuple(draw_ranges),
                'guards': tuple(guards),
                'main_color_reachable': main_color_reachable or not draw_calls,
                'draw_bindings': draw_bindings if draw_calls == 1 else {},
            })

    # Propagate Present phase (2) through `run =` calls.
    present_reachable: set[str] = {
        str(rec['id']) for rec in raw_nodes if rec['kind'] == 'Present'
    }
    queue: deque[str] = deque(present_reachable)
    while queue:
        cur = queue.popleft()
        for raw_target, rel_ini, ns in run_edges.get(cur, ()):
            dest = _resolve_run_target(
                raw_target, rel_ini, ns, by_ini_and_name, by_ns_and_name, by_name
            )
            if dest is not None and dest not in present_reachable:
                present_reachable.add(dest)
                queue.append(dest)

    nodes: list[PassNode] = []
    shader_users_mut: dict[str, list[str]] = {}
    for rec in raw_nodes:
        node_id = str(rec['id'])
        kind = str(rec['kind'])
        if node_id in present_reachable:
            phase = 2
        elif kind == 'CustomShader':
            phase = 1
        else:
            phase = 0
        shader_files = dict(rec['shader_files'])  # type: ignore[arg-type]
        for shader_rel in shader_files.values():
            users = shader_users_mut.setdefault(shader_rel, [])
            if node_id not in users:
                users.append(node_id)
        nodes.append(
            PassNode(
                id=node_id,
                ini_file=str(rec['ini_file']),
                section=str(rec['section']),
                kind=kind,
                phase=phase,
                shader_files=shader_files,
                blend=rec['blend'],  # type: ignore[arg-type]
                write_masks=dict(rec['write_masks']),  # type: ignore[arg-type]
                rt_writes=dict(rec['rt_writes']),  # type: ignore[arg-type]
                depth_write=tuple(rec['depth_write']),  # type: ignore[arg-type]
                uav_writes=dict(rec['uav_writes']),  # type: ignore[arg-type]
                tex_reads=dict(rec['tex_reads']),  # type: ignore[arg-type]
                copies=tuple(rec['copies']),  # type: ignore[arg-type]
                ini_params_writes=dict(rec['ini_params_writes']),  # type: ignore[arg-type]
                draw_calls=int(rec['draw_calls']),  # type: ignore[arg-type]
                draw_ranges=tuple(rec['draw_ranges']),  # type: ignore[arg-type]
                guards=tuple(rec['guards']),  # type: ignore[arg-type]
                main_color_reachable=bool(rec['main_color_reachable']),
                draw_bindings=rec['draw_bindings'],  # type: ignore[arg-type]
            )
        )

    nodes_tuple = tuple(nodes)

    # Index resource producers and consumers to build ResourceEdges.
    # Keyed by casefolded resource name -> list of (node, slot_label, mask_slot).
    producers: dict[str, list[tuple[PassNode, str, int | None]]] = {}
    consumers: dict[str, list[tuple[PassNode, str]]] = {}

    for node in nodes_tuple:
        for slot, resources in node.rt_writes.items():
            for res in resources:
                producers.setdefault(res.casefold(), []).append((node, f'o{slot}', slot))
        for res in node.depth_write:
            producers.setdefault(res.casefold(), []).append((node, 'oD', None))
        for slot, resources in node.uav_writes.items():
            for res in resources:
                producers.setdefault(res.casefold(), []).append((node, f'u{slot}', None))
                # A local UAV -> SRV/CB copy publishes the dispatch result under
                # another name. A copy *into* a UAV is not a producer alias.
                for dst, src in node.copies:
                    if src.casefold() == res.casefold():
                        producers.setdefault(dst.casefold(), []).append((node, f'u{slot}', None))
        for res, binding in read_bindings.get(node.id, ()):
            consumers.setdefault(res.casefold(), []).append((node, binding))

    edges: list[ResourceEdge] = []
    seen_edges: set[tuple[str, str, str, str, str]] = set()
    for res_low in sorted(set(producers) & set(consumers)):
        disp_res = canonical_display.get(res_low, res_low)
        for prod_node, prod_slot, mask_slot in producers[res_low]:
            write_mask = prod_node.write_masks.get(mask_slot) if mask_slot is not None else None
            for cons_node, cons_slot in consumers[res_low]:
                if prod_node.id == cons_node.id:
                    continue
                edge_key = (disp_res, prod_node.id, cons_node.id, prod_slot, cons_slot)
                if edge_key in seen_edges:
                    continue
                seen_edges.add(edge_key)
                edges.append(
                    ResourceEdge(
                        resource=disp_res,
                        producer_id=prod_node.id,
                        consumer_id=cons_node.id,
                        producer_slot=prod_slot,
                        consumer_slot=cons_slot,
                        blend=prod_node.blend,
                        write_mask=write_mask,
                    )
                )

    edges_tuple = tuple(edges)
    multi_layer_groups = _detect_multi_layer_groups(nodes_tuple, edges_tuple)

    shader_regexes = tuple(
        ShaderRegexEntry(
            ini_file=rel_ini,
            section=sec_name,
            pattern_lines=tuple(bucket['pattern']),
            replace_lines=tuple(bucket['replace']),
            decl_lines=tuple(bucket['decl']),
            target_hashes=tuple(shader_regex_hashes.get((rel_ini, sec_name), ())),
        )
        for (rel_ini, sec_name), bucket in sorted(shader_regex_buckets.items())
    )

    shader_users = {k: tuple(v) for k, v in sorted(shader_users_mut.items())}

    return PassGraph(
        root=str(root_path),
        nodes=nodes_tuple,
        edges=edges_tuple,
        alias_map=alias_map,
        multi_layer_groups=multi_layer_groups,
        shader_regexes=shader_regexes,
        file_time_rows=tuple(sorted(file_time_rows_set)),
        shader_users=shader_users,
    )
