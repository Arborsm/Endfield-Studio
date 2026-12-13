"""Static inventory of the HLSL shaders in an unpacked EFMI mod corpus.

Runs the static classifier over every mod directory under a root and prints
category counts, one row per shader, and the INI-side facts (blend, reference
count, time bindings). Text analysis only: nothing is compiled or run.

Usage:
    python scripts/audit/shader_inventory.py /tmp/corpus_scan
    python scripts/audit/shader_inventory.py /tmp/corpus_scan --out inventory.json
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.pipeline.efmi.shader_classify import CATEGORIES, classify_mod  # noqa: E402


def inventory(root: Path) -> dict:
    """Classify each immediate sub-directory of ``root`` as one mod."""
    mods = []
    for mod_root in sorted(p for p in root.iterdir() if p.is_dir()):
        report = classify_mod(mod_root)
        mods.append({'mod': mod_root.name, **report})
    files = [entry for mod in mods for entry in mod['files']]
    by_category: Counter[str] = Counter(entry['category'] for entry in files)
    by_mod_category = {
        mod['mod']: dict(sorted(Counter(f['category'] for f in mod['files']).items()))
        for mod in mods if mod['files']
    }
    return {
        'root': str(root),
        'mod_count': sum(1 for mod in mods if mod['files']),
        'file_count': len(files),
        'category_counts': {name: by_category.get(name, 0) for name in CATEGORIES},
        'unreferenced_count': sum(1 for entry in files if not entry['referenced']),
        'multi_pass_count': sum(1 for entry in files if entry['multi_pass']),
        'files_reading_time': sorted(
            f'{Path(entry["filename"]).name} [{entry["category"]}] rows={entry["time_indices"]}'
            for entry in files if entry['time_indices']
        ),
        'mods_with_shaders': by_mod_category,
        'files': files,
    }


def _print_summary(result: dict) -> None:
    print(f'root: {result["root"]}')
    print(f'mods with shaders: {result["mod_count"]}, shader files: {result["file_count"]}')
    print('category counts:')
    for name, count in result['category_counts'].items():
        print(f'  {name:26} {count}')
    print(f'files reading a time row: {len(result["files_reading_time"])}')
    for line in result['files_reading_time']:
        print(f'  {line}')
    print('per mod:')
    for mod, counts in result['mods_with_shaders'].items():
        print(f'  {mod}: ' + ', '.join(f'{k}={v}' for k, v in counts.items()))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description='Static HLSL shader inventory of an unpacked EFMI corpus.')
    ap.add_argument('root', help='Directory whose immediate sub-directories are unpacked mods')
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
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
