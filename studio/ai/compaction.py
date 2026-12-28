"""Deterministic message-history compaction and token budgeting for Pydantic AI.

Implemented as a ``pydantic_ai.capabilities.ProcessHistory`` processor so every
multi-turn tool loop stays bounded within the active model's context window
without incurring extra LLM summarization calls or breaking strict tool-call
pairing (``tool_call_id``) / thinking-part signatures across DeepSeek, OpenAI,
Anthropic, and Google Gemini.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
import json
import re
from typing import Any

from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)

__all__ = [
    'build_history_compactor',
    'compact_tool_return',
    'estimate_history_tokens',
    'estimate_message_tokens',
    'estimate_tokens',
]

_INI_SKELETON_RE = re.compile(
    r'^\s*(?:\[|hash\s*=|match_index_count\s*=|handling\s*=|'
    r'if\b|elif\b|else\b|endif\b|run\s*=|drawindexed|ib\s*=|this\s*=|ps-t\d+\s*=)',
    re.I,
)


def estimate_tokens(text: Any) -> int:
    """Fast UTF-8/CJK-aware token estimate without external tokenizer dependencies."""
    if text is None:
        return 0
    if not isinstance(text, str):
        try:
            text = json.dumps(text, ensure_ascii=False, separators=(',', ':'))
        except TypeError:
            text = str(text)
    if not text:
        return 0
    cjk = sum(1 for ch in text if '\u4e00' <= ch <= '\u9fff' or '\u3000' <= ch <= '\u30ff')
    other = len(text) - cjk
    return max(1, int(cjk * 0.75 + other / 3.8))


def estimate_message_tokens(message: ModelMessage) -> int:
    """Estimate token count for a single ``ModelRequest`` or ``ModelResponse``."""
    total = 8
    for part in getattr(message, 'parts', ()) or ():
        if isinstance(part, ToolReturnPart):
            total += 12 + estimate_tokens(part.content)
        elif isinstance(part, (UserPromptPart, TextPart, ThinkingPart)):
            total += 6 + estimate_tokens(getattr(part, 'content', ''))
        elif isinstance(part, ToolCallPart):
            total += 12 + estimate_tokens(part.tool_name) + estimate_tokens(part.args)
        else:
            total += 12 + estimate_tokens(getattr(part, 'content', ''))
    return total


def estimate_history_tokens(messages: list[ModelMessage]) -> int:
    """Estimate total tokens across the full message history."""
    return sum(estimate_message_tokens(m) for m in messages)


def _compact_ini_section_body(body: str, max_chars: int) -> str:
    lines = body.splitlines()
    if len(body) <= max_chars:
        return body
    kept: list[str] = []
    used = 0
    for line in lines:
        if _INI_SKELETON_RE.match(line):
            if used + len(line) + 1 > max_chars:
                break
            kept.append(line)
            used += len(line) + 1
    if not kept:
        return body[:max_chars] + f'\n; ...(compacted {len(body)} chars)'
    omitted = max(0, len(lines) - len(kept))
    if omitted:
        kept.append(f'; ...(compacted: {omitted} non-structural lines omitted from {len(lines)} total)')
    return '\n'.join(kept)


def compact_tool_return(
    part: ToolReturnPart,
    *,
    aggressive: bool = False,
) -> ToolReturnPart:
    """Return a compacted copy of ``part`` preserving ``tool_call_id`` and metadata."""
    content = part.content
    tool_name = str(part.tool_name or '')
    est_before = estimate_tokens(content)

    # Keep small tool outputs untouched.
    min_tokens_to_fold = 180 if aggressive else 450
    if est_before < min_tokens_to_fold:
        return part

    compacted: Any = content

    if tool_name == 'read_mod_ini_sections' and isinstance(content, Mapping):
        sections = content.get('sections')
        if isinstance(sections, Mapping):
            per_sec_cap = 260 if aggressive else 650
            folded_secs = {
                str(k): _compact_ini_section_body(str(v), per_sec_cap)
                for k, v in sections.items()
            }
            compacted = {
                'compacted': True,
                'sections': folded_secs,
                'missing': list(content.get('missing') or ()),
                'note': 'Earlier INI read folded to structural skeleton; re-read specific section if exact line needed.',
            }

    elif tool_name == 'list_mod_ini_sections' and isinstance(content, list):
        by_prefix: dict[str, list[str]] = {}
        for row in content:
            name = str(row.get('name') or '') if isinstance(row, Mapping) else str(row)
            prefix = name.split('_', 1)[0] if '_' in name else name[:16]
            by_prefix.setdefault(prefix, []).append(name)
        summary_groups = {
            k: {'count': len(v), 'sample': v[:6]}
            for k, v in sorted(by_prefix.items())
        }
        compacted = {
            'compacted': True,
            'total_sections': len(content),
            'groups': summary_groups,
        }

    elif tool_name == 'inspect_official_assets' and isinstance(content, Mapping):
        meshes = content.get('lod0_meshes') or []
        textures = content.get('textures') or []
        compacted = {
            'compacted': True,
            'available': bool(content.get('available', True)),
            'lod0_meshes': [
                {
                    'name': m.get('name'),
                    'index_count': m.get('index_count'),
                    'palette_count': m.get('palette_count'),
                    'claimed_by': m.get('claimed_by', []),
                }
                for m in meshes
                if isinstance(m, Mapping)
            ],
            'reduced_lod_meshes': content.get('reduced_lod_meshes', []),
            'texture_count': len(textures),
        }

    elif tool_name == 'get_conversion_context' and isinstance(content, Mapping):
        if aggressive:
            gaps = content.get('actionable_gaps') if isinstance(content.get('actionable_gaps'), Mapping) else {}
            compacted = {
                'compacted': True,
                'mod_name': content.get('mod_name', ''),
                'official_package': content.get('official_package', ''),
                'existing_profile': content.get('existing_profile', {}),
                'component_summary': [
                    {
                        'component_id': c.get('component_id'),
                        'hash': c.get('hash'),
                        'match_index_count': c.get('match_index_count'),
                        'draw_count': c.get('draw_count'),
                    }
                    for c in (content.get('components') or ())
                    if isinstance(c, Mapping)
                ],
                'actionable_gaps': {
                    'has_gaps': gaps.get('has_gaps'),
                    'summary_counts': gaps.get('summary_counts', {}),
                    'buffer_layouts': gaps.get('buffer_layouts', []),
                    'reconstruction_failures': gaps.get('reconstruction_failures', []),
                    'mor_stripe_candidates': gaps.get('mor_stripe_candidates', {}),
                    'pixel_constants': gaps.get('pixel_constants', []),
                    'texture_parity': gaps.get('texture_parity', {}),
                    'cross_ib_materials': gaps.get('cross_ib_materials', []),
                    'filtered_lod_components': gaps.get('filtered_lod_components', []),
                    'index_count_collisions': gaps.get('index_count_collisions', []),
                    'unmapped_components': gaps.get('unmapped_components', []),
                    'split_mesh_overlaps': gaps.get('split_mesh_overlaps', []),
                    'skin_sanitized': gaps.get('skin_sanitized', []),
                    'skipped_unmodified_targets': gaps.get('skipped_unmodified_targets', []),
                    'branch_and_draw_anomalies': gaps.get('branch_and_draw_anomalies', {}),
                },
            }
        else:
            # Light fold: keep everything except verbose texture catalogs already inspectable via tool.
            cloned = dict(content)
            cloned.pop('resource_names', None)
            if isinstance(cloned.get('actionable_gaps'), Mapping):
                gaps_copy = dict(cloned['actionable_gaps'])
                if isinstance(gaps_copy.get('official_catalog'), Mapping):
                    cat_copy = dict(gaps_copy['official_catalog'])
                    tex_list = cat_copy.get('textures') or []
                    if len(tex_list) > 20:
                        cat_copy['textures'] = tex_list[:20]
                        cat_copy['textures_truncated_total'] = len(tex_list)
                    gaps_copy['official_catalog'] = cat_copy
                cloned['actionable_gaps'] = gaps_copy
            compacted = cloned

    elif tool_name == 'inspect_conversion_report' and isinstance(content, Mapping):
        items_list = content.get('items')
        if isinstance(items_list, list):
            cap = 4 if aggressive else 10
            compacted = {
                'compacted': True,
                'section': content.get('section'),
                'filter': content.get('filter', ''),
                'total_matched': content.get('total_matched', len(items_list)),
                'items_sample': items_list[:cap],
                'note': 'Earlier conversion report slice folded; re-call inspect_conversion_report with narrower filter if needed.',
            }

    elif tool_name == 'validate_proposal' and isinstance(content, Mapping):
        compacted = {
            'valid': content.get('valid'),
            'errors': list(content.get('errors') or ())[:10],
            'warnings': list(content.get('warnings') or ())[:10],
            'semantic_warnings': list(content.get('semantic_warnings') or ())[:8],
            'before_after': content.get('before_after'),
        }

    elif tool_name == 'simulate_slot_map' and isinstance(content, Mapping):
        compacted = {
            'compacted': True,
            'ok': content.get('ok'),
            'total_slots': content.get('total_slots'),
            'mapped_count': len(content.get('mapped_components') or ()),
            'index_count_collisions': content.get('index_count_collisions', []),
            'filtered_lod_components': content.get('filtered_lod_components', []),
            'unmapped_components': list(content.get('unmapped_components') or ())[:8],
            'split_mesh_overlaps': list(content.get('split_mesh_overlaps') or ())[:8],
            'switches_unmapped': list(content.get('switches_unmapped') or ())[:12],
            'warnings': list(content.get('warnings') or ())[:8],
        }

    elif tool_name == 'run_trial_conversion' and isinstance(content, Mapping):
        rep_sum = content.get('report_summary') if isinstance(content.get('report_summary'), Mapping) else {}
        ini_aud = content.get('exported_mod_ini_audit') if isinstance(content.get('exported_mod_ini_audit'), Mapping) else {}
        ana = content.get('analyze_report') if isinstance(content.get('analyze_report'), Mapping) else {}
        non_ok_checks = {
            k: v
            for k, v in (ana.get('checks') or {}).items()
            if isinstance(v, Mapping) and v.get('status') != 'ok'
        }
        compacted = {
            'compacted': True,
            'ok': content.get('ok'),
            'error': content.get('error', ''),
            'duration_sec': content.get('duration_sec'),
            'switches_unmapped': list(rep_sum.get('switches_unmapped') or ())[:12],
            'empty_default_targets': list(ini_aud.get('empty_default_targets') or ())[:12],
            'analyze_verdict': ana.get('verdict'),
            'uv_channels': (ana.get('checks') or {}).get('uv_channels', {}),
            'analyze_non_ok_checks': non_ok_checks,
            'material_warnings_count': len(rep_sum.get('material_warnings') or ()),
            'filtered_lod_components': rep_sum.get('filtered_lod_components', []),
            'cross_ib_materials': rep_sum.get('cross_ib_materials', []),
            'material_edits': rep_sum.get('material_edits', []),
            'material_audit': rep_sum.get('material_audit', {}),
            'texture_parity': rep_sum.get('texture_parity', {}),
        }

    elif aggressive:
        raw_str = (
            content
            if isinstance(content, str)
            else json.dumps(content, ensure_ascii=False, separators=(',', ':'))
        )
        if len(raw_str) > 800:
            compacted = raw_str[:760] + f'\n...(compacted from {len(raw_str)} chars)'

    est_after = estimate_tokens(compacted)
    if est_after >= est_before:
        return part
    return replace(part, content=compacted)


def build_history_compactor(
    *,
    context_window: int,
    history_budget_tokens: int,
    keep_recent_messages: int = 4,
    on_compact: Callable[[dict[str, Any]], None] | None = None,
) -> Callable[[list[ModelMessage]], list[ModelMessage]]:
    """Build a ``ProcessHistory`` processor that bounds conversation history size.

    Strategy (two-stage, 100% deterministic, zero extra LLM calls):
    1. **Light hygiene**: once history exceeds ``keep_recent_messages`` messages,
       fold oversized older ``ToolReturnPart`` payloads (leaving the most recent
       ``keep_recent_messages`` messages verbatim) and supersede duplicate calls
       to ``get_conversion_context`` / ``list_mod_ini_sections`` /
       ``inspect_official_assets``.
    2. **Budget-triggered compaction**: when estimated history tokens exceed
       ``history_budget_tokens``, aggressively fold all older ``ToolReturnPart``
       payloads outside the latest 2 messages. If still above 85% of
       ``context_window``, truncate oldest tool returns to short stubs so the
       provider never rejects the request for context overflow.

    Never strips ``ThinkingPart`` or removes ``ModelRequest``/``ModelResponse``
    pairs, preserving strict tool-call ID and reasoning-signature invariants.
    """
    hard_cap_tokens = max(4096, int(context_window * 0.85))
    single_shot_tools = frozenset({
        'get_conversion_context',
        'list_mod_ini_sections',
        'inspect_official_assets',
    })

    def _process(messages: list[ModelMessage]) -> list[ModelMessage]:
        if len(messages) <= 2:
            return messages

        before_tokens = estimate_history_tokens(messages)
        over_budget = before_tokens > history_budget_tokens
        if not over_budget and len(messages) <= keep_recent_messages:
            return messages

        # Track the last occurrence of idempotent single-shot tools so earlier
        # duplicate returns can be collapsed immediately.
        last_single_shot_idx: dict[str, int] = {}
        for m_idx, msg in enumerate(messages):
            if not isinstance(msg, ModelRequest):
                continue
            for part in msg.parts:
                if isinstance(part, ToolReturnPart) and part.tool_name in single_shot_tools:
                    last_single_shot_idx[part.tool_name] = m_idx

        cutoff = len(messages) - (2 if over_budget else keep_recent_messages)
        compacted_parts = 0
        out: list[ModelMessage] = []

        for m_idx, msg in enumerate(messages):
            if not isinstance(msg, ModelRequest) or m_idx >= cutoff:
                out.append(msg)
                continue

            new_parts = []
            changed = False
            for part in msg.parts:
                if not isinstance(part, ToolReturnPart):
                    new_parts.append(part)
                    continue
                if (
                    part.tool_name in single_shot_tools
                    and last_single_shot_idx.get(part.tool_name, m_idx) > m_idx
                ):
                    stub = {
                        'compacted': True,
                        'superseded': True,
                        'note': f'Superseded by a newer {part.tool_name} call later in the conversation.',
                    }
                    if estimate_tokens(stub) < estimate_tokens(part.content):
                        new_parts.append(replace(part, content=stub))
                        compacted_parts += 1
                        changed = True
                        continue
                folded = compact_tool_return(part, aggressive=over_budget)
                if folded is not part:
                    compacted_parts += 1
                    changed = True
                new_parts.append(folded)

            if changed:
                out.append(replace(msg, parts=new_parts))
            else:
                out.append(msg)

        after_tokens = estimate_history_tokens(out)

        # Emergency hard-cap pass if history is still above 85% of context window.
        if after_tokens > hard_cap_tokens and len(out) > 2:
            emergency_out: list[ModelMessage] = []
            for m_idx, msg in enumerate(out):
                if (
                    after_tokens <= hard_cap_tokens
                    or not isinstance(msg, ModelRequest)
                    or m_idx >= len(out) - 2
                ):
                    emergency_out.append(msg)
                    continue
                new_parts = []
                changed = False
                for part in msg.parts:
                    if isinstance(part, ToolReturnPart):
                        part_toks = estimate_tokens(part.content)
                        if part_toks > 120:
                            stub = {
                                'compacted': True,
                                'hard_trimmed': True,
                                'tool': part.tool_name,
                                'note': f'Trimmed from ~{part_toks} tokens to stay within {context_window}-token window.',
                            }
                            new_parts.append(replace(part, content=stub))
                            after_tokens -= max(0, part_toks - estimate_tokens(stub))
                            compacted_parts += 1
                            changed = True
                            continue
                    new_parts.append(part)
                emergency_out.append(replace(msg, parts=new_parts) if changed else msg)
            out = emergency_out
            after_tokens = estimate_history_tokens(out)

        if compacted_parts > 0 and after_tokens < before_tokens and on_compact is not None:
            on_compact({
                'beforeTokens': before_tokens,
                'afterTokens': after_tokens,
                'savedTokens': before_tokens - after_tokens,
                'compactedParts': compacted_parts,
                'aggressive': over_budget,
            })

        return out

    return _process
