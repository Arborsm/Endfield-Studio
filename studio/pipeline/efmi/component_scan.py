"""Initial TextureOverride component discovery."""
from __future__ import annotations

from collections.abc import Iterable
import re

from studio.pipeline.efmi.model import ComponentDef, IniSection
from studio.pipeline.efmi.visibility import is_runtime_scope_variable

# Shader draw commands: the only INI keys that issue geometry.  A section
# holding one draws in its own right; anything else only forwards through
# ``run =``.
DRAW_COMMANDS = frozenset({
    'draw',
    'drawauto',
    'drawindexed',
    'drawinstanced',
    'drawindexedinstanced',
    'drawindirect',
})
_DRAW_COMMAND_LINE_RE = re.compile(r'^\s*(\w+)\s*=', re.IGNORECASE)


def is_draw_command_line(raw: str) -> bool:
    """Return True when ``raw`` assigns to a draw command key (comments ignored)."""
    match = _DRAW_COMMAND_LINE_RE.match(raw.partition(';')[0])
    return match is not None and match.group(1).lower() in DRAW_COMMANDS


# Draw commands whose operands defer the geometry to the intercepted call
# instead of stating it: the caller's own draw is replayed.
PASS_THROUGH_DRAW_RE = re.compile(
    r'^(?:%s)\s*=\s*(?:from_caller|auto|INDEX_COUNT\b)'
    % '|'.join(sorted(DRAW_COMMANDS, key=len, reverse=True)),
    re.IGNORECASE,
)


class _SectionMap(dict[str, IniSection]):
    """Dict mapping INI section names with a lazy casefolded lookup index."""

    __slots__ = ('_cf', '_tail')

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._cf: dict[str, IniSection] | None = None
        self._tail: list[tuple[str, IniSection]] | None = None

    def _ensure_cf(self) -> dict[str, IniSection]:
        cf = self._cf
        if cf is None:
            cf = {}
            for k, v in self.items():
                cf.setdefault(k.casefold(), v)
            self._cf = cf
        return cf

    def _ensure_tail(self) -> list[tuple[str, IniSection]]:
        tail = self._tail
        if tail is None:
            tail = [(k.lower(), v) for k, v in self.items() if '\\' not in k]
            self._tail = tail
        return tail

    def _invalidate(self) -> None:
        self._cf = None
        self._tail = None

    def __setitem__(self, key: str, value: IniSection) -> None:
        super().__setitem__(key, value)
        self._invalidate()

    def __delitem__(self, key: str) -> None:
        super().__delitem__(key)
        self._invalidate()

    def pop(self, *args):
        res = super().pop(*args)
        self._invalidate()
        return res

    def popitem(self):
        res = super().popitem()
        self._invalidate()
        return res

    def clear(self) -> None:
        super().clear()
        self._invalidate()

    def update(self, *args, **kwargs) -> None:
        super().update(*args, **kwargs)
        self._invalidate()

    def setdefault(self, key: str, default=None):
        existed = key in self
        res = super().setdefault(key, default)
        if not existed:
            self._invalidate()
        return res

    def copy(self) -> _SectionMap:
        copied = _SectionMap(self)
        if self._cf is not None:
            copied._cf = dict(self._cf)
        if self._tail is not None:
            copied._tail = list(self._tail)
        return copied


_QUALIFIED_SECTION_RE = re.compile(r'(CommandList|CustomShader)([^\\]+)', re.I)


def build_section_map(sections: list[IniSection]) -> dict[str, IniSection]:
    """Index INI sections by name and namespace-qualified CommandList/CustomShader path."""
    result = _SectionMap()
    cf: dict[str, IniSection] = {}
    tail: list[tuple[str, IniSection]] = []
    for section in sections:
        name = section.name
        dict.__setitem__(result, name, section)
        cf.setdefault(name.casefold(), section)
        if '\\' not in name:
            tail.append((name.lower(), section))
        match = _QUALIFIED_SECTION_RE.fullmatch(name)
        if section.namespace and match:
            qualified = '\\'.join((match[1], section.namespace, match[2])).casefold()
            dict.__setitem__(result, qualified, section)
            cf.setdefault(qualified, section)
    result._cf = cf
    result._tail = tail
    return result


def resolve_section_name(
    section_map: dict[str, IniSection], name: str
) -> IniSection | None:
    """Resolve a ``run =`` / ``ref`` target, including namespaced forms."""
    sec = section_map.get(name)
    if sec is not None:
        return sec
    name_cf = name.casefold()
    if isinstance(section_map, _SectionMap):
        ci = section_map._ensure_cf().get(name_cf)
    else:
        ci = next(
            (v for k, v in section_map.items() if k.casefold() == name_cf),
            None,
        )
    if ci is not None:
        return ci
    if '\\' not in name:
        return None
    qualified = section_map.get(name_cf)
    if qualified is not None:
        return qualified
    parts = [p for p in name.split('\\') if p]
    if len(parts) >= 2:
        tail = parts[-1]
        for candidate in ((parts[0] + tail), tail, ''.join(parts)):
            sec = section_map.get(candidate)
            if sec is not None:
                return sec
        tail_low = tail.lower()
        if isinstance(section_map, _SectionMap):
            matches = [s for key_low, s in section_map._ensure_tail() if key_low.endswith(tail_low)]
        else:
            matches = [
                s
                for key, s in section_map.items()
                if '\\' not in key and key.lower().endswith(tail_low)
            ]
        if len(matches) == 1:
            return matches[0]
    return None



def _callback_is_texture_only(section, section_map) -> bool:
    """Inspect ``Callback_Component_DrawCustom`` target for vanilla-geometry semantics.

    Object-system mods (Tangtang-style) route every component through a shared
    initialiser (``run = CommandList001``) so the override's own ``run`` lines
    never reflect geometry intent. The real per-component draw behaviour lives
    in the callback command list: when it only re-runs texture overrides or
    emits ``drawindexed = INDEX_COUNT, FIRST_INDEX`` pass-through, the component
    renders with vanilla geometry at runtime and the official mesh must stay
    visible (texture overrides aside).
    """
    target = None
    for raw in section.lines:
        m = re.match(
            r'commandlist\\efmiv1\\callback_component_drawcustom\s*=\s*ref\s+(\w+)',
            raw.strip().casefold(),
        )
        if m:
            target = m.group(1)
            break
    if target is None:
        return False
    cb_sec = resolve_section_name(section_map, target)
    if cb_sec is None:
        return False
    saw_draw = False
    saw_active = False
    for raw in cb_sec.lines:
        line = raw.partition(';')[0].strip().casefold()
        if not line:
            continue
        saw_active = True
        if re.match(r'^(?:handling|ib|vb\d+)\s*=', line):
            return False
        dm = re.match(r'^drawindexed\w*\s*=\s*(\S+)', line)
        if dm:
            first_tok = dm.group(1).rstrip(',')
            if first_tok not in ('index_count', 'auto'):
                return False
            saw_draw = True
            continue
        rm = re.match(r'^(?:pre\s+|post\s+)?run\s*=\s*(\S+)', line)
        if rm:
            target_run = rm.group(1)
            if (
                target_run == r'commandlist\efmiv1\overridetextures'
                or target_run.startswith('commandlist' + chr(92) + 'rabbitfx' + chr(92))
                or target_run.startswith('commandlistbackuptextures')
                or target_run.startswith('commandlistrestoretextures')
                or target_run.startswith('commandlistsettextures')
            ):
                continue
            # Any other nested run is opaque — treat as potential geometry.
            return False
    efmi_v1_component = re.fullmatch(
        r'commandlist_draw_component\d+(?:_lod\d+)?', target.casefold()
    ) is not None
    if efmi_v1_component and not saw_draw:
        # EFMIv1 per-component callbacks that neither bind geometry nor emit a
        # pass-through draw rely on the entry point's own run chain.  When that
        # chain skips the original (``handling = skip`` in the shared
        # initialiser), the component renders nothing and the official mesh
        # must be hidden rather than kept as texture-only passthrough.
        return not _entry_suppresses_original(section, section_map)
    if saw_active:
        # The object-system API redraws the original through its own instance
        # draw; texture-only or pass-through callbacks keep vanilla geometry.
        return True
    # An entirely empty callback draws nothing on its own.  Vanilla geometry
    # only survives when the original draw still executes — i.e. no
    # ``handling = skip`` anywhere in the entry point's run chain (e.g. the
    # shared ``CommandList_Component_DrawInstances`` initialiser).  With the
    # original suppressed the component renders nothing and must be hidden.
    return not _entry_suppresses_original(section, section_map)


_VAR_TOKEN_RE = re.compile(r'\$[\\\w]+')
_ENTRY_RUNTIME_GUARD_RE = re.compile(
    r'^\$(?:lod_level|mesh_lod|pass|slot_pass|slot_active|cutout_scope_active|'
    r'efmi_guard_\w+_pass|velo_\w+_pass|mod_enabled|object_detected|active\d*|'
    r'gui_\w+|menu\w*|ssmtdrag_\w+|outfit_draw|hair_draw|face_skin_draw|'
    r'window_\w+|hover\w*|hold\w*|drag|slot\w*|dt|ts|cpx|cpy|ww|wh|mx|my|'
    r'ui_scale|ui_px|inputmode|nav\w*|'
    r'\\efmiv\d+\\\w+|\\efmittl\\\w+|ttl_\w+)$',
    re.IGNORECASE,
)


def _split_top_level_and(expr: str) -> list[str]:
    """Split ``expr`` on top-level ``&&`` outside parentheses."""
    parts: list[str] = []
    depth = 0
    start = 0
    i = 0
    text = str(expr or '').strip()
    while i < len(text):
        ch = text[i]
        if ch == '(':
            depth += 1
        elif ch == ')':
            depth = max(0, depth - 1)
        elif depth == 0 and text.startswith('&&', i):
            part = text[start:i].strip()
            if part:
                parts.append(part)
            i += 2
            start = i
            continue
        i += 1
    tail = text[start:].strip()
    if tail:
        parts.append(tail)
    return parts


def _strip_outer_parens(expr: str) -> str:
    text = str(expr or '').strip()
    while len(text) >= 2 and text[0] == '(' and text[-1] == ')':
        depth = 0
        wraps = True
        for idx, ch in enumerate(text):
            if ch == '(':
                depth += 1
            elif ch == ')':
                depth -= 1
                if depth == 0 and idx < len(text) - 1:
                    wraps = False
                    break
        if wraps and depth == 0:
            text = text[1:-1].strip()
        else:
            break
    return text


def _is_entry_runtime_var(
    var: str,
    *,
    runtime_vars_cf: set[str] | None = None,
    switch_vars_cf: set[str] | None = None,
) -> bool:
    v = str(var or '').strip()
    if not v:
        return True
    vcf = v.casefold()
    leaf_cf = ('$' + v.rsplit('\\', 1)[-1]).casefold() if '\\' in v else vcf
    if switch_vars_cf and (vcf in switch_vars_cf or leaf_cf in switch_vars_cf):
        return False
    if is_runtime_scope_variable(v) or _ENTRY_RUNTIME_GUARD_RE.fullmatch(v):
        return True
    if runtime_vars_cf and (vcf in runtime_vars_cf or leaf_cf in runtime_vars_cf):
        return True
    return False


def _extract_user_guard(
    conds: Iterable[str],
    *,
    runtime_vars_cf: set[str] | None = None,
    switch_vars_cf: set[str] | None = None,
) -> tuple[str, ...]:
    """Filter an active condition stack down to non-runtime user guard conjuncts."""
    kept: list[str] = []
    seen: set[str] = set()
    for raw_cond in conds:
        for raw_term in _split_top_level_and(_strip_outer_parens(raw_cond)):
            term = _strip_outer_parens(raw_term)
            if not term:
                continue
            vars_in_term = _VAR_TOKEN_RE.findall(term)
            if not vars_in_term:
                continue
            if any(
                not _is_entry_runtime_var(
                    v,
                    runtime_vars_cf=runtime_vars_cf,
                    switch_vars_cf=switch_vars_cf,
                )
                for v in vars_in_term
            ):
                key = term.casefold()
                if key not in seen:
                    seen.add(key)
                    kept.append(term)
    return tuple(kept)


def _entry_skip_guards(
    section: IniSection,
    section_map: dict[str, IniSection],
    *,
    runtime_vars_cf: set[str] | None = None,
    switch_vars_cf: set[str] | None = None,
) -> list[tuple[str, ...]]:
    """Return the user-guard condition tuples at every ``handling = skip`` site.

    Follows ``if`` / ``elif`` / ``else if`` / ``else`` / ``endif`` blocks both in
    the entry point and across up to 4 levels of ``run =`` helpers (such as the
    shared ``CommandList_Component_DrawInstances`` initialiser). An empty tuple
    ``()`` indicates an unconditional skip (modulo runtime/render-pass guards).
    """
    skip_re = re.compile(r'^handling\s*=\s*skip\b', re.IGNORECASE)
    run_re = re.compile(r'^(?:pre\s+|post\s+)?run\s*=\s*(\S+)', re.IGNORECASE)
    skip_guards: list[tuple[str, ...]] = []

    def _walk(
        sec: IniSection,
        inherited_conds: list[str],
        depth: int,
        call_stack: set[int],
    ) -> None:
        if depth > 4 or id(sec) in call_stack:
            return
        call_stack.add(id(sec))
        # Each frame is ``(previous_arm_exprs, current_arm_expr_or_None)``.
        frames: list[tuple[list[str], str | None]] = []

        def _active() -> list[str]:
            out = list(inherited_conds)
            for prev_arms, cur in frames:
                for p in prev_arms:
                    out.append(f'!({p})')
                if cur is not None:
                    out.append(cur)
            return out

        try:
            for raw in sec.lines:
                line = raw.partition(';')[0].strip()
                if not line:
                    continue
                low = line.lower()
                if low.startswith('if '):
                    frames.append(([], line[3:].strip()))
                    continue
                if low.startswith('elif '):
                    if frames:
                        prev, cur = frames[-1]
                        if cur is not None:
                            prev.append(cur)
                        frames[-1] = (prev, line[5:].strip())
                    continue
                if low.startswith('else if '):
                    if frames:
                        prev, cur = frames[-1]
                        if cur is not None:
                            prev.append(cur)
                        frames[-1] = (prev, line[8:].strip())
                    continue
                if low == 'else':
                    if frames:
                        prev, cur = frames[-1]
                        if cur is not None:
                            prev.append(cur)
                        frames[-1] = (prev, None)
                    continue
                if low == 'endif':
                    if frames:
                        frames.pop()
                    continue

                if skip_re.match(line):
                    guard = _extract_user_guard(
                        _active(),
                        runtime_vars_cf=runtime_vars_cf,
                        switch_vars_cf=switch_vars_cf,
                    )
                    if guard not in skip_guards:
                        skip_guards.append(guard)
                    continue

                rm = run_re.match(line)
                if rm:
                    resolved = resolve_section_name(section_map, rm.group(1))
                    if resolved is not None:
                        _walk(resolved, _active(), depth + 1, call_stack)
        finally:
            call_stack.discard(id(sec))

    _walk(section, [], 0, set())
    return skip_guards


def _combine_skip_guards(guards: list[tuple[str, ...]]) -> str:
    """Combine non-empty guard tuples into a single boolean skip expression."""
    arms: list[str] = []
    for tup in guards:
        if not tup:
            continue
        arm = tup[0] if len(tup) == 1 else ' && '.join(f'({c})' for c in tup)
        if arm not in arms:
            arms.append(arm)
    if not arms:
        return ''
    if len(arms) == 1:
        return arms[0]
    return ' || '.join(f'({a})' for a in arms)


def _entry_suppresses_original(section, section_map) -> bool:
    """Return True when ``handling = skip`` suppresses the original draw.

    The skip may live in the entry-point section itself or inside any
    ``run =`` helper it invokes (object-system initialisers like
    ``CommandList_Component_DrawInstances`` open with ``handling = skip``).
    """
    return bool(_entry_skip_guards(section, section_map))




def _direct_rabbitfx_texture_only(section, section_map) -> bool:
    """True when an entrypoint's direct command list only applies RabbitFX textures.

    Body_writing-style mods bind ``run = CommandList_Draw_ComponentN`` directly
    (no object-system callback).  Those lists contain RabbitFX texture setters
    but no geometry, so the official component must stay visible.  Requiring the
    RabbitFX setter avoids reclassifying Kay-style EFMIv1 skeleton-only draws.
    """
    for raw in section.lines:
        match = re.match(
            r'^(?:pre\s+|post\s+)?run\s*=\s*(\S+)', raw.strip(), re.I
        )
        if not match:
            continue
        target = resolve_section_name(section_map, match.group(1))
        if target is None:
            return False
        saw_texture = False
        for line_raw in target.lines:
            line = line_raw.partition(';')[0].strip().casefold()
            if not line:
                continue
            if re.match(r'^(?:handling|ib|vb\d+)\s*=', line):
                return False
            if re.match(r'^drawindexed\w*\s*=', line):
                return False
            run_match = re.match(r'^(?:pre\s+|post\s+)?run\s*=\s*(\S+)', line)
            if run_match:
                run_target = run_match.group(1)
                if run_target.startswith('commandlist' + chr(92) + 'rabbitfx' + chr(92)):
                    saw_texture = True
        if saw_texture:
            return True
    return False


def _is_lower_detail_entry(section: IniSection, component: ComponentDef) -> bool:
    """Return whether ``section`` matches fewer indices than ``component`` already does.

    Both index counts must be known; an entry without one never displaces or
    is displaced by another.
    """
    if component.match_index_count is None:
        return False
    try:
        incoming = int(section.kv['match_index_count'])
    except (KeyError, ValueError):
        return False
    return incoming < component.match_index_count


def discover_component_entrypoints(
    sections: list[IniSection],
    *,
    runtime_variables: Iterable[str] | None = None,
    switch_variables: Iterable[str] | None = None,
) -> tuple[dict[int, ComponentDef], dict[str, list[int]]]:
    """Discover EFMI component entrypoints and map draw command lists to component IDs."""
    components: dict[int, ComponentDef] = {}
    draw_section_to_cids: dict[str, list[int]] = {}
    taken_over_cids: set[int] = set()
    conditional_skip_guards: dict[int, list[tuple[str, ...]]] = {}

    runtime_vars_cf: set[str] = set()
    for v in runtime_variables or ():
        s = str(v).strip()
        if s:
            runtime_vars_cf.add(s.casefold())
            if '\\' in s:
                runtime_vars_cf.add(('$' + s.rsplit('\\', 1)[-1]).casefold())
    switch_vars_cf: set[str] = set()
    for v in switch_variables or ():
        s = str(v).strip()
        if s:
            switch_vars_cf.add(s.casefold())
            if '\\' in s:
                switch_vars_cf.add(('$' + s.rsplit('\\', 1)[-1]).casefold())
    comp_id_assign_re = re.compile(
        r'^\$\\EFMIv1\\component_id\s*=\s*(\d+)', re.IGNORECASE
    )
    draw_comp_id_re = re.compile(
        r'^\$draw_component_id\s*=\s*(\d+)', re.IGNORECASE
    )
    callback_draw_re = re.compile(
        r'^CommandList\\EFMIv1\\Callback_Component_DrawCustom\s*=\s*(?:(?:ref|res|reference)\s+)?(\S+)',
        re.IGNORECASE,
    )
    post_run_re = re.compile(r'^post\s+run\s*=\s*(\S+)', re.IGNORECASE)
    cmdlist_ref_re = re.compile(
        r'^(CommandList\w*)\s*=\s*(?:ref|res|reference)\s+(\S+)', re.IGNORECASE
    )
    run_line_re = re.compile(r'^run\s*=\s*(\S+)', re.IGNORECASE)
    run_draw_re = re.compile(
        r'^run\s*=\s*(CommandList_Draw_\S+)', re.IGNORECASE
    )
    comp_entry_re = re.compile(
        r'TextureOverride_(?:EntryPoint_)?Component(\d+)(?:_LOD(\d+))?',
        re.IGNORECASE,
    )
    lod_entry_re = re.compile(
        r'TextureOverride_EntryPoint_LOD(\d+)\.([0-9A-Fa-f]{8})_(\d+)(?:_\d+)?',
        re.IGNORECASE,
    )
    entry_name_re = re.compile(
        r'TextureOverrideEntry\d+(?:_\d+)?', re.IGNORECASE
    )
    numbered_name_re = re.compile(r'TextureOverride\d+', re.IGNORECASE)
    named_comp_override_re = re.compile(
        r'TextureOverride_Component[A-Za-z]\w*', re.IGNORECASE
    )
    section_map = build_section_map(sections)
    cid_tier: dict[int, int] = {}

    def cid_from_assigns(section: IniSection) -> int | None:
        for raw in section.lines:
            cm = comp_id_assign_re.match(raw.strip())
            if cm:
                return int(cm.group(1))
        for raw in section.lines:
            cm = draw_comp_id_re.match(raw.strip())
            if cm:
                return int(cm.group(1))
        return None

    def has_draw_lines(sec: IniSection) -> bool:
        # Any draw command makes a section a draw entry point in its own right
        # (``draw = from_caller`` redraws the caller's geometry just like an
        # explicit ``drawindexed`` does); only sections that purely delegate
        # through ``run =`` are forwarders.
        return any(is_draw_command_line(raw) for raw in sec.lines)

    def _is_lod_alias_target(target_name: str, tier: int) -> bool:
        if tier <= 0:
            return False
        owners = draw_section_to_cids.get(target_name)
        if not owners:
            return False
        return any(cid_tier.get(owner, 0) < tier for owner in owners)

    def register_draw_sections(
        section: IniSection,
        cid: int,
        var_refs: dict[str, str] | None = None,
        depth: int = 0,
        *,
        tier: int = 0,
    ) -> bool:
        """Map draw sections referenced by this entry point to ``cid``.

        Returns True when every draw target was skipped because it aliases an
        already-registered higher-detail (lower-tier) component.
        """
        saw_target = False
        skipped_alias = False
        registered = False
        for raw in section.lines:
            cbm = callback_draw_re.match(raw.strip())
            target_name = cbm.group(1) if cbm else None
            if target_name is None:
                rm = run_draw_re.match(raw.strip())
                if rm:
                    target_name = rm.group(1)
            if target_name is None:
                continue
            saw_target = True
            if var_refs:
                target_name = var_refs.get(target_name, target_name)
            if _is_lod_alias_target(target_name, tier):
                skipped_alias = True
                continue
            target_sec = resolve_section_name(section_map, target_name)
            binds_geometry = target_sec is not None and any(
                re.match(r'^\s*(?:ib|vb\d+)\s*=', line, re.I)
                for line in target_sec.lines
            )
            if (
                target_sec is not None
                and depth < 3
                and not has_draw_lines(target_sec)
                and not binds_geometry
            ):
                run_targets = [
                    run_line_re.match(r.strip()) for r in target_sec.lines
                ]
                run_targets = [m.group(1) for m in run_targets if m]
                resolved_any = False
                for resolved in run_targets:
                    resolved = (var_refs or {}).get(resolved, resolved)
                    resolved_sec = resolve_section_name(section_map, resolved)
                    if (
                        resolved_sec is not None
                        and resolved_sec is not target_sec
                    ):
                        register_draw_sections_inlined(
                            resolved_sec, resolved_sec.name, cid, depth + 1
                        )
                        resolved_any = True
                if resolved_any:
                    registered = True
                    continue
            lst = draw_section_to_cids.setdefault(target_name, [])
            if cid not in lst:
                lst.append(cid)
            registered = True
        return saw_target and skipped_alias and not registered

    def register_draw_sections_inlined(
        sec: IniSection, name: str, cid: int, depth: int
    ) -> None:
        binds_geometry = any(
            re.match(r'^\s*(?:ib|vb\d+)\s*=', line, re.I)
            for line in sec.lines
        )
        if has_draw_lines(sec) or binds_geometry:
            lst = draw_section_to_cids.setdefault(name, [])
            if cid not in lst:
                lst.append(cid)
            return
        if depth >= 3:
            return
        for raw in sec.lines:
            rm = run_line_re.match(raw.strip())
            if not rm:
                continue
            target = resolve_section_name(section_map, rm.group(1))
            if target is not None and target is not sec:
                register_draw_sections_inlined(
                    target, target.name, cid, depth + 1
                )

    deferred_named_overrides: list[IniSection] = []

    # Pre-scan tier-0 sections that explicitly assign `$\EFMIv1\component_id`
    # so a standalone non-merged-skeleton `[TextureOverride_ComponentN]` (with
    # no explicit component_id and a different IB hash, e.g. Zhuang Fangyi's
    # eye iris `Component6`) never collides with the merged-skeleton component
    # that explicitly owns `component_id = N` (e.g. `TextureOverride_Component7`
    # assigning `component_id = 6`).
    explicit_tier0_hash_by_cid: dict[int, set[str]] = {}
    for sec in sections:
        assigned_pre = cid_from_assigns(sec)
        if assigned_pre is None:
            continue
        m_pre = comp_entry_re.fullmatch(sec.name)
        if m_pre and m_pre.group(2) is not None:
            continue
        m_lod_pre = lod_entry_re.fullmatch(sec.name)
        if m_lod_pre and int(m_lod_pre.group(1)) > 0:
            continue
        sec_hash = str(sec.kv.get('hash', '')).strip().lower()
        explicit_tier0_hash_by_cid.setdefault(assigned_pre, set()).add(sec_hash)

    for section in sections:
        cid: int | None = None
        explicit_cid: int | None = None
        tier = 0
        m = comp_entry_re.fullmatch(section.name)
        if m:
            cid = int(m.group(1))
            if m.group(2) is not None:
                # Unsuffixed is tier 0 (highest detail); `_LOD0` is tier 1,
                # `_LOD1` is tier 2, etc., so reduced LODs never clobber LOD0.
                tier = int(m.group(2)) + 1
            assigned = cid_from_assigns(section)
            if assigned is not None:
                cid = assigned
                explicit_cid = assigned
            elif tier == 0 and cid in explicit_tier0_hash_by_cid:
                sec_hash = str(section.kv.get('hash', '')).strip().lower()
                claimed_hashes = explicit_tier0_hash_by_cid[cid]
                if sec_hash and sec_hash not in claimed_hashes:
                    if (
                        'match_index_count' in section.kv
                        and any(run_draw_re.match(r.strip()) for r in section.lines)
                    ):
                        deferred_named_overrides.append(section)
                    continue
        else:
            m_lod = lod_entry_re.fullmatch(section.name)
            if m_lod:
                tier = int(m_lod.group(1))
                cid = cid_from_assigns(section)
                explicit_cid = cid
            elif entry_name_re.fullmatch(section.name):
                m_entry = re.fullmatch(
                    r'TextureOverrideEntry(\d+)(?:_\d+)?', section.name, re.I
                )
                tier = int(m_entry.group(1)) if m_entry else 0
                cid = cid_from_assigns(section)
                explicit_cid = cid
            elif numbered_name_re.fullmatch(section.name):
                direct_cid = cid_from_assigns(section)
                if direct_cid is not None:
                    # Numbered overrides that carry their own
                    # `$\EFMIv1\component_id` assignment (commonly inside an
                    # `if ... DRAW_TYPE == 4` block) are entry points in their
                    # own right; fall through to the shared registration path
                    # so their `Callback_Component_DrawCustom` targets are
                    # mapped exactly like named entry-point sections.
                    cid = direct_cid
                    explicit_cid = direct_cid
                else:
                    for raw in section.lines:
                        pm = post_run_re.match(raw.strip())
                        if not pm:
                            continue
                        post_sec = section_map.get(pm.group(1))
                        if post_sec is None:
                            continue
                        post_cid = cid_from_assigns(post_sec)
                        if post_cid is None:
                            continue
                        var_refs = {}
                        for praw in post_sec.lines:
                            vm = cmdlist_ref_re.match(praw.strip())
                            if vm:
                                var_refs[vm.group(1)] = vm.group(2)
                        comp = components.setdefault(
                            post_cid, ComponentDef(post_cid)
                        )
                        incoming_mc = None
                        if 'match_index_count' in section.kv:
                            try:
                                incoming_mc = int(section.kv['match_index_count'])
                            except ValueError:
                                incoming_mc = None
                        if (
                            comp.match_index_count is not None
                            and incoming_mc is not None
                            and incoming_mc < comp.match_index_count
                        ):
                            cid = None
                            continue
                        comp.hash = section.kv.get('hash') or comp.hash
                        for attr, key in [
                            ('match_index_count', 'match_index_count'),
                            ('match_first_index', 'match_first_index'),
                            ('match_first_vertex', 'match_first_vertex'),
                        ]:
                            if key in section.kv:
                                try:
                                    setattr(comp, attr, int(section.kv[key]))
                                except ValueError:
                                    pass
                        register_draw_sections(post_sec, post_cid, var_refs)
                        cid = None
                    continue
            elif named_comp_override_re.fullmatch(section.name):
                if (
                    'hash' in section.kv
                    and 'match_index_count' in section.kv
                    and any(run_draw_re.match(r.strip()) for r in section.lines)
                ):
                    deferred_named_overrides.append(section)
                continue
        if cid is None:
            continue
        previous_tier = cid_tier.get(cid)
        if previous_tier is not None and tier > previous_tier:
            continue
        if previous_tier == tier and _is_lower_detail_entry(section, components[cid]):
            # Two entry points of one tier for one component: a compiled INI
            # (`[TextureOverride001]`/`[TextureOverride002]`, each assigning
            # `$\EFMIv1\component_id = 0` and its own LOD level through an
            # opaque variable) declares the LOD0 and LOD1 hashes of the same
            # component.  The one with fewer indices is the reduced LOD; the
            # component keeps the LOD0 hash it was authored against, the same
            # rule the `post run` path above applies.
            continue
        cid_tier[cid] = tier
        comp = components.setdefault(cid, ComponentDef(cid))
        if previous_tier is not None and tier < previous_tier:
            taken_over_cids.discard(cid)
            conditional_skip_guards.pop(cid, None)
            comp.vanilla_fallback_conditions = []
            comp.entry_conditions = []
        if explicit_cid is not None:
            comp.merged_skeleton_id = explicit_cid
        skip_guards = _entry_skip_guards(
            section,
            section_map,
            runtime_vars_cf=runtime_vars_cf,
            switch_vars_cf=switch_vars_cf,
        )
        if () in skip_guards:
            taken_over_cids.add(cid)
        elif skip_guards:
            bucket = conditional_skip_guards.setdefault(cid, [])
            for g in skip_guards:
                if g not in bucket:
                    bucket.append(g)
        commands = [
            line.partition(';')[0].strip().casefold() for line in section.lines
        ]
        runs = [
            line.split('=', 1)[1].strip()
            for line in commands
            if re.match(r'^(?:(?:pre|post)\s+)?run\s*=', line)
        ]
        texture_only = all(
            run == r'commandlist\efmiv1\overridetextures'
            or run.startswith('commandlist\\rabbitfx\\')
            for run in runs
        )
        intercepts_geometry = any(
            re.match(
                r'^(?:(?:pre|post)\s+)?(?:handling|draw\w*|ib|vb\d+)\s*=', line
            )
            for line in commands
        ) or any(re.fullmatch(r'this\s*=\s*null', line) for line in commands)
        passthrough = texture_only and not intercepts_geometry
        if not passthrough and _callback_is_texture_only(section, section_map):
            # Object-system entry points share a common initialiser run, so the
            # override's own lines are never decisive — the empty/texture-only
            # callback proves the component keeps vanilla geometry at runtime.
            passthrough = True
        if not passthrough and _direct_rabbitfx_texture_only(section, section_map):
            passthrough = True
        if previous_tier is not None and tier < previous_tier:
            # The new entry may identify its IB by hash alone. Never pair it
            # with a reduced LOD's count or submesh range from an earlier INI.
            comp.hash = None
            comp.match_index_count = None
            comp.match_first_index = None
            comp.match_first_vertex = None
        if previous_tier is None or tier < previous_tier:
            comp.texture_only_passthrough = passthrough
        else:
            comp.texture_only_passthrough &= passthrough
        comp.hash = section.kv.get('hash') or comp.hash
        for attr, key in [
            ('match_index_count', 'match_index_count'),
            ('match_first_index', 'match_first_index'),
            ('match_first_vertex', 'match_first_vertex'),
        ]:
            if key in section.kv:
                try:
                    setattr(comp, attr, int(section.kv[key]))
                except ValueError:
                    pass
        is_alias_only = register_draw_sections(section, cid, tier=tier)
        if is_alias_only:
            comp.texture_only_passthrough = True

    for cid in taken_over_cids:
        components[cid].taken_over = True
        components[cid].vanilla_fallback_conditions = []
        components[cid].entry_conditions = []

    for cid, guards in conditional_skip_guards.items():
        if cid in taken_over_cids or cid not in components:
            continue
        skip_expr = _combine_skip_guards(guards)
        if skip_expr:
            components[cid].vanilla_fallback_conditions = [f'!({skip_expr})']
            components[cid].entry_conditions = [skip_expr]

    if components and deferred_named_overrides:
        seen_mc = {
            c.match_index_count
            for c in components.values()
            if c.match_index_count is not None
        }
        for section in deferred_named_overrides:
            try:
                mc = int(section.kv['match_index_count'])
            except (KeyError, ValueError):
                continue
            if mc in seen_mc:
                continue
            seen_mc.add(mc)
            next_cid = max(components) + 1
            comp = ComponentDef(
                next_cid,
                hash=section.kv.get('hash'),
                match_index_count=mc,
                match_first_index=(
                    int(section.kv['match_first_index'])
                    if section.kv.get('match_first_index', '').isdigit()
                    else 0
                ),
            )
            components[next_cid] = comp
            cid_tier[next_cid] = 0
            def_guards = _entry_skip_guards(
                section,
                section_map,
                runtime_vars_cf=runtime_vars_cf,
                switch_vars_cf=switch_vars_cf,
            )
            if () in def_guards:
                comp.taken_over = True
            elif def_guards:
                skip_expr = _combine_skip_guards(def_guards)
                if skip_expr:
                    comp.vanilla_fallback_conditions = [f'!({skip_expr})']
                    comp.entry_conditions = [skip_expr]
            register_draw_sections(section, next_cid, tier=0)

    return components, draw_section_to_cids
