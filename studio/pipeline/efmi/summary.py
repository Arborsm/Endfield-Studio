"""Serializable parse summaries used by audits and refactor baselines."""
from __future__ import annotations

import json
from pathlib import Path

from studio.pipeline.efmi.model import ParsedMod


def parsed_mod_summary(parsed: ParsedMod) -> dict:
    """Return a JSON-serializable summary dictionary for ``parsed``."""
    return {
        'root': str(parsed.root),
        'ini': str(parsed.ini_path),
        'defaults': parsed.defaults,
        'persist_variables': sorted(parsed.persist_variables),
        'switch_aliases': parsed.switch_aliases,
        'key_swaps': parsed.key_swaps,
        'float_key_swaps': {
            k: list(v) for k, v in sorted(parsed.float_key_swaps.items())
        },
        'conditional_texture_overrides': [
            {
                **item,
                'conditions': list(item.get('conditions', ())),
            }
            for item in parsed.conditional_texture_overrides
        ],
        'components': {
            str(cid): {
                'hash': comp.hash,
                'match_index_count': comp.match_index_count,
                'ib_skip_only': comp.ib_skip_only,
                'taken_over': comp.taken_over,
                'resources': comp.resources,
                'texture_refs': comp.texture_refs,
                'draws': [
                    {
                        'mesh_name': d.mesh_name,
                        'count': d.count,
                        'first': d.first,
                        'triangles': d.triangle_count,
                        'conditions': d.conditions,
                        'commented_vertex_count': d.commented_vertex_count,
                        'ttl': d.ttl,
                        'ttl_alpha': d.ttl_alpha,
                        'ttl_alpha_expr': d.ttl_alpha_expr,
                        'color_bindings': dict(d.color_bindings),
                        'cutout_refs': [
                            [list(conds), res] for conds, res in d.cutout_refs
                        ],
                    }
                    for d in comp.draws
                ],
            }
            for cid, comp in sorted(parsed.components.items())
        },
    }


def write_summary(parsed: ParsedMod, output: Path) -> None:
    """Write ``parsed_mod_summary(parsed)`` as UTF-8 JSON to ``output``."""
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(parsed_mod_summary(parsed), indent=2, ensure_ascii=False),
        encoding='utf-8',
    )
