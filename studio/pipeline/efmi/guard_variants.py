"""Report draws that differ from each other only by a runtime guard.

A switch variant of one draw (``$SocksColor == 0`` against
``$SocksColor == 1``) is an EFF state like any other.  A *guard variant* is
something else: the same component, the same ``(first, count)``, the same
payload, and conditions that differ in a runtime guard no user switch
controls (``$instance_owner``, ``od === ResourceOpaqueDepth``,
``$draw_count``, ``$v008``, ``ps->cb_size``, ``$pass_id``...).  The author
wrote those branches for different render passes, instances or shader
layouts, and EFF has no way to express that choice: merging the draws picks
one branch on the author's behalf.

This module only *reports* such groups.  It never merges, drops or rewrites
a draw, and it does not change how any draw's visibility is evaluated: every
member of a group is exported as it would be without the report.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import fields
import re
from typing import Any

from studio.pipeline.efmi.model import DrawRange

#: Fields of ``DrawRange`` two guard variants are allowed to differ in.
#: ``conditions`` is what makes them variants; ``mesh_name`` is the branch's
#: own label (``CustomShaderLit`` against ``CommandListDraw``).
VARIANT_FREE_FIELDS = frozenset({'mesh_name', 'conditions'})

#: ``guard_kind`` values, in report order.
GUARD_KINDS = (
    'instance_owner',
    'depth_identity',
    'call_parameter',
    'shader_layout',
    'vertex_shader_layout',
    'pass',
    'other',
)

#: Relation values a group can report.
RELATIONS = ('mutually_exclusive_branches', 'different_pass', 'unknown')

# A guard is a runtime comparison no user switch controls.  A group may
# carry several kinds.
_GUARD_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ('instance_owner', re.compile(r'\$instance_owner\b', re.IGNORECASE)),
    ('depth_identity', re.compile(r'\bod\s*===', re.IGNORECASE)),
    ('call_parameter', re.compile(r'\$draw_count\b', re.IGNORECASE)),
    ('shader_layout', re.compile(r'\$v008\b|\bps\s*->\s*cb_size', re.IGNORECASE)),
    ('vertex_shader_layout', re.compile(r'\bvs\s*->\s*cb_size', re.IGNORECASE)),
    ('pass', re.compile(r'\$pass_id\b', re.IGNORECASE)),
)
#: A resource compared by ``===``.  ``od ===`` is the depth buffer (a known
#: kind); any other such comparison is a resource-identity guard.
_RESOURCE_IDENTITY_RE = re.compile(r'===', re.IGNORECASE)
_PASS_ID_COMPARISON_RE = re.compile(r'\$pass_id\s*[!=<>]', re.IGNORECASE)
_NEGATED_RE = re.compile(r'^!\((.*)\)$', re.DOTALL)


def _payload(draw: DrawRange) -> tuple:
    """Return the comparable payload of ``draw``: every field but the free ones."""
    return tuple(
        (f.name, repr(getattr(draw, f.name)))
        for f in fields(draw)
        if f.name not in VARIANT_FREE_FIELDS
    )


def _differing_conditions(conditions: list[tuple[str, ...]]) -> list[str]:
    """Return the condition texts that not every member of a group carries.

    These are what separates the members: a text every member holds is a
    state they share, not a choice between them.
    """
    common = set(conditions[0])
    for member in conditions[1:]:
        common &= set(member)
    return [text for member in conditions for text in member if text not in common]


def guard_kinds(differing: Iterable[str]) -> list[str]:
    """Return the guard kinds named by the condition texts that split a group.

    ``differing`` holds the texts that not every member carries (see
    ``_differing_conditions``): a branch may carry no guard of its own and
    still be one arm of a choice another arm's guard makes, so the kinds are
    read off every member's side of the split.  The list is empty when no
    known guard splits the group.
    """
    text = ' && '.join(str(condition) for condition in differing)
    kinds = [name for name, pattern in _GUARD_PATTERNS if pattern.search(text)]
    if 'depth_identity' not in kinds and _RESOURCE_IDENTITY_RE.search(text):
        kinds.append('other')
    return kinds


def _negation_of(text: str, other: str) -> bool:
    """Return whether ``text`` is the literal negation of ``other``."""
    match = _NEGATED_RE.match(text)
    return bool(match) and match.group(1).strip() == other.strip()


def _relation(conditions: list[tuple[str, ...]]) -> str:
    """Return how the members' conditions relate, from the text alone.

    ``different_pass``: every member is gated by a ``$pass_id`` comparison.
    ``mutually_exclusive_branches``: some member holds a condition that
    another member holds negated, so no invocation satisfies both.  Anything
    else is ``unknown``.  None of this claims the members are never drawn
    within one frame: a pair exclusive for one invocation may still both
    draw when a later pass takes the other branch.
    """
    if all(
        any(_PASS_ID_COMPARISON_RE.search(text) for text in member)
        for member in conditions
    ):
        return 'different_pass'
    texts = [text.strip() for member in conditions for text in member]
    for index, left in enumerate(texts):
        for right in texts[index + 1:]:
            if _negation_of(left, right) or _negation_of(right, left):
                return 'mutually_exclusive_branches'
    return 'unknown'


def solved_visibility(plan: Any, components: Mapping[int, Any]) -> dict[tuple[int, int], bool]:
    """Return ``{(component id, draw index): shown in at least one plan state}``.

    ``plan`` is the ``DrawPlan`` built from the same ``components``.  A draw
    the plan shows in no state is solved hidden.
    """
    shown = {
        (cid, draw.source_index)
        for cid, component in plan.components.items()
        for draws in component.states.values()
        for draw in draws
        if draw.source_index is not None
    }
    return {
        (cid, index): (cid, index) in shown
        for cid, component in components.items()
        for index in range(len(component.draws))
    }


def find_guard_variants(
    components: Mapping[int, Any],
    solved_visible: Mapping[Any, bool | None] | None = None,
) -> list[dict[str, Any]]:
    """Return one row per group of same-range guard variants in ``components``.

    ``components`` is ``ParsedMod.components`` (``{component id:
    ComponentDef}``).  ``solved_visible`` optionally maps a draw's
    ``(component id, draw index)`` key to whether the solver shows it; a
    draw the map does not cover reports ``None``.  Each member reports its
    ``index`` in ``ComponentDef.draws`` so a caller can tie it back to the
    draw it describes.

    Two draws are variants of each other when they belong to one component,
    share ``(first, count)`` and compare equal in every ``DrawRange`` field
    but ``mesh_name`` and ``conditions``.  A group is reported when its
    members' conditions are not all identical and what separates them names
    a runtime guard.  A group split only by user switches is an ordinary
    switch variant and is not reported.  Rows are sorted by component, then
    range.
    """
    solved_visible = solved_visible or {}
    groups: list[dict[str, Any]] = []
    for cid in sorted(components):
        component = components[cid]
        buckets: dict[tuple[int, int, tuple], list[int]] = {}
        for index, draw in enumerate(component.draws):
            key = (int(draw.first), int(draw.count), _payload(draw))
            buckets.setdefault(key, []).append(index)
        for (first, count, _), indexes in sorted(buckets.items(), key=lambda item: item[0][:2]):
            if len(indexes) < 2:
                continue
            conditions = [
                tuple(str(condition) for condition in component.draws[index].conditions)
                for index in indexes
            ]
            differing = _differing_conditions(conditions)
            kinds = guard_kinds(differing)
            if not kinds:
                continue
            groups.append({
                'component': cid,
                'first': first,
                'count': count,
                'members': [
                    {
                        'index': index,
                        'draw': str(component.draws[index].mesh_name),
                        'conditions': list(condition),
                        'solved_visible': solved_visible.get((cid, index)),
                    }
                    for index, condition in zip(indexes, conditions)
                ],
                'guard_kind': kinds,
                'relation': _relation(conditions),
                'action': 'kept_all',
                'note': (
                    'the guard separates render passes, instances or shader layouts '
                    'the ini does not decide, so which member draws is runtime state '
                    'and no member is merged away'
                ),
            })
    return groups


def export_report_section(
    parsed: Any,
    solved_visible: Mapping[Any, bool | None] | None = None,
) -> dict[str, Any]:
    """Return the ``guard_variants`` and ``shader_variants`` report section.

    ``parsed`` is the ``ParsedMod`` the export was built from and
    ``solved_visible`` the map ``solved_visibility`` derives from its plan;
    ``None`` reports every member as unsolved.  The section only describes
    the draws: nothing in ``parsed`` is changed.
    """
    return {
        'guard_variants': find_guard_variants(parsed.components, solved_visible),
        'shader_variants': parsed.shader_variants,
    }
