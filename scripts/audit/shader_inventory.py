"""Unified shader capability inventory for unpacked EFMI mod directories.

Runs :func:`studio.pipeline.efmi.effect_planner.analyze_mod_effects` over a mod
directory (or over every immediate sub-directory of a corpus root) and reports
capability counts, fidelity tier counts (``exact`` / ``bake`` / ``approximate`` /
``unsupported``), multi-layer composite groups, ``[ShaderRegex*]`` patches, and
diagnostics.

Usage:
    python scripts/audit/shader_inventory.py reference/upstream/EFMITTL
    python scripts/audit/shader_inventory.py /tmp/corpus_scan --out inventory.json
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.pipeline.efmi.effect_planner import (  # noqa: E402
    CAPABILITY_KINDS,
    analyze_mod_effects,
    mod_effect_plan_to_json,
)
from studio.pipeline.efmi.material_decisions import EffectTier  # noqa: E402


def _iter_mod_roots(root: Path) -> list[Path]:
    """Treat ``root`` as a single mod if it directly contains INIs/shaders, else scan sub-dirs."""
    has_direct_ini = any(root.glob('*.ini'))
    has_direct_shader = any(root.glob('*.hlsl')) or any(root.glob('*.asm'))
    if has_direct_ini or has_direct_shader:
        return [root]
    subdirs = sorted(p for p in root.iterdir() if p.is_dir())
    # If immediate sub-dirs are mostly content folders of one mod (e.g. EFMITTL/EFMITTL),
    # scan sub-dirs as individual mods when they contain INIs or shaders.
    if subdirs:
        return subdirs
    return [root]


def inventory(root: Path) -> dict[str, Any]:
    """Analyze each mod directory under ``root`` via ``effect_planner``."""
    mods: list[dict[str, Any]] = []
    cap_counts: Counter[str] = Counter()
    tier_counts: Counter[str] = Counter()
    files_reading_time: list[str] = []
    mods_with_shaders: dict[str, dict[str, Any]] = {}

    all_shaders: list[dict[str, Any]] = []
    all_multi_layers: list[dict[str, Any]] = []
    all_regexes: list[dict[str, Any]] = []
    all_diagnostics: list[dict[str, Any]] = []

    for mod_root in _iter_mod_roots(root):
        plan = analyze_mod_effects(mod_root)
        payload = mod_effect_plan_to_json(plan)
        summary = payload['summary']
        has_content = (
            summary['shader_count'] > 0
            or summary['multi_layer_count'] > 0
            or summary['regex_count'] > 0
        )
        if not has_content:
            continue

        mods.append({'mod': mod_root.name, **payload})
        for cap_name, count in summary['capability_counts'].items():
            cap_counts[cap_name] += count
        for tier_name, count in summary['tier_counts'].items():
            tier_counts[tier_name] += count

        mod_tiers = {k: v for k, v in summary['tier_counts'].items() if v}
        mod_caps = {k: v for k, v in summary['capability_counts'].items() if v}
        mods_with_shaders[mod_root.name] = {
            'shaders': summary['shader_count'],
            'multi_layers': summary['multi_layer_count'],
            'regexes': summary['regex_count'],
            'tiers': mod_tiers,
            'capabilities': mod_caps,
        }

        time_rows_in_mod = set(payload['pass_graph']['file_time_rows'])
        for sh in payload['shaders']:
            all_shaders.append({'mod': mod_root.name, **sh})
            analysis = sh['analysis']
            matched_time_rows = sorted(
                (time_rows_in_mod & set(analysis['ini_params_reads']))
                | set(analysis['text_time_indices'])
            )
            if matched_time_rows:
                files_reading_time.append(
                    f'{mod_root.name}/{sh["filename"]} [{sh["overall_tier"]}] rows={matched_time_rows}'
                )

        for ml in payload['multi_layer_plans']:
            all_multi_layers.append({'mod': mod_root.name, **ml})
        for rx in payload['regex_plans']:
            all_regexes.append({'mod': mod_root.name, **rx})
        for diag in payload['diagnostics']:
            all_diagnostics.append({'mod': mod_root.name, **diag})

    return {
        'root': str(root),
        'mod_count': len(mods),
        'shader_count': len(all_shaders),
        'referenced_count': sum(1 for sh in all_shaders if sh['referenced']),
        'unreferenced_count': sum(1 for sh in all_shaders if not sh['referenced']),
        'multi_layer_count': len(all_multi_layers),
        'regex_count': len(all_regexes),
        'diagnostic_count': len(all_diagnostics),
        'tier_counts': {t.value: tier_counts.get(t.value, 0) for t in EffectTier},
        'capability_counts': {name: cap_counts.get(name, 0) for name in CAPABILITY_KINDS},
        'files_reading_time': sorted(files_reading_time),
        'mods_with_shaders': mods_with_shaders,
        'shaders': all_shaders,
        'multi_layer_plans': all_multi_layers,
        'regex_plans': all_regexes,
        'diagnostics': all_diagnostics,
    }


def _print_summary(result: dict[str, Any]) -> None:
    print(f'root: {result["root"]}')
    print(
        f'mods: {result["mod_count"]}, shaders: {result["shader_count"]} '
        f'(referenced: {result["referenced_count"]}, unreferenced: {result["unreferenced_count"]}), '
        f'multi-layer groups: {result["multi_layer_count"]}, '
        f'shader regexes: {result["regex_count"]}, '
        f'diagnostics: {result["diagnostic_count"]}'
    )
    print('tier counts:')
    for tier, count in result['tier_counts'].items():
        print(f'  {tier:16} {count}')
    print('capability counts:')
    for name, count in result['capability_counts'].items():
        if count:
            print(f'  {name:28} {count}')
    if result['files_reading_time']:
        print(f'files reading a time row: {len(result["files_reading_time"])}')
        for line in result['files_reading_time']:
            print(f'  {line}')
    print('per mod:')
    for mod, info in result['mods_with_shaders'].items():
        tiers_str = ', '.join(f'{k}={v}' for k, v in info['tiers'].items())
        caps_str = ', '.join(f'{k}={v}' for k, v in info['capabilities'].items())
        print(
            f'  {mod}: shaders={info["shaders"]}, multi_layers={info["multi_layers"]}, '
            f'regexes={info["regexes"]} | tiers[{tiers_str}] | caps[{caps_str}]'
        )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description='Unified EFMI shader capability inventory.')
    ap.add_argument('root', help='Unpacked mod directory or corpus root of mod sub-directories')
    ap.add_argument('--out', help='Write the full inventory JSON here instead of stdout')
    args = ap.parse_args(argv)

    root = Path(args.root)
    if not root.is_dir():
        print(f'ERROR: directory not found: {root}', file=sys.stderr)
        return 2
    result = inventory(root)
    _print_summary(result)
    if args.out:
        Path(args.out).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
