"""Capture local parse_mod summaries before/after parser refactors.

The output is a development artifact. Write it under data/work/scratch/ or another ignored
location; do not commit summaries derived from local game/mod assets.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import studio.pipeline.efmi.parser as emr  # noqa: E402


def mod_dirs(input_root: Path) -> list[Path]:
    return sorted(
        path for path in input_root.iterdir()
        if path.is_dir() and list(path.glob('*.ini'))
    )


def capture_one(mod_dir: Path) -> dict:
    try:
        parsed = emr.parse_mod(mod_dir)
        summary = emr.parsed_mod_summary(parsed)
        summary['root'] = '<mod>'
        summary['ini'] = Path(summary['ini']).name
        return {'ok': True, 'summary': summary}
    except Exception as exc:  # baseline should capture current failures too
        return {
            'ok': False,
            'error': f'{type(exc).__name__}: {exc}',
            'traceback': traceback.format_exc(limit=8),
        }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('input_root', type=Path, help='Directory containing EFMI/XXMI mod folders')
    parser.add_argument('output', type=Path, help='JSON output path, normally under data/work/scratch/')
    parser.add_argument('--only', help='Only capture mods whose folder name contains this substring')
    args = parser.parse_args(argv)

    result = {}
    for directory in mod_dirs(args.input_root):
        if args.only and args.only.lower() not in directory.name.lower():
            continue
        result[directory.name] = capture_one(directory)

    payload = json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True)
    digest = hashlib.sha256(payload.encode('utf-8')).hexdigest()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(payload + '\n', encoding='utf-8')
    print(f'captured={len(result)} sha256={digest} output={args.output}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
