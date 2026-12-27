"""Standalone CLI for external AI agents & scripts to diagnose EFMI mods,
validate/save Supplement v2 patches (``efmi2eff.json``), or invoke a local
external AI CLI (Claude Code / Codex / Gemini / OpenCode / Custom).

Examples:
    python -m studio.cli.diagnose list-clis
    python -m studio.cli.diagnose context /path/to/mod --eff /path/to/official.eff
    python -m studio.cli.diagnose validate /path/to/mod patch.json
    python -m studio.cli.diagnose save /path/to/mod patch.json --notes "Fix toggles"
    python -m studio.cli.diagnose run /path/to/mod --cli codex --note "Missing switches"
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

from studio.ai.context import (
    build_ai_context,
    inspect_conversion_report,
    list_ini_sections,
    read_ini_sections,
    resolve_official_package_for_mod,
)
from studio.ai.external_cli import detect_external_clis, diagnose_mod_external_cli
from studio.ai.trial_convert import run_trial_conversion, simulate_slot_map
from studio.core.characters import load_mod_profile, save_mod_profile
from studio.paths import data_root, migrate_work_layout
from studio.pipeline.supplement import (
    SUPPLEMENT_SCHEMA_VERSION,
    extract_supplement,
    validate_supplement,
)


def _read_json_arg(source: str) -> dict[str, Any]:
    raw = sys.stdin.read() if source == '-' else Path(source).read_text(encoding='utf-8-sig')
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError('Expected a JSON object')
    return data


def _dump_json(payload: Any) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + '\n')


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='python -m studio.cli.diagnose',
        description='EFMI -> EFF diagnosis, Supplement v2 validation, and external AI CLI bridge.',
    )
    sub = parser.add_subparsers(dest='cmd', required=True)

    sub.add_parser('list-clis', help='Detect installed external AI CLIs on this machine.')

    p_ctx = sub.add_parser('context', help='Output deterministic 5-ledger conversion gaps and mod context.')
    p_ctx.add_argument('mod_dir', type=Path)
    p_ctx.add_argument('--character', default=None)
    p_ctx.add_argument('--eff', default=None, help='Path to official .eff source package')
    p_ctx.add_argument('--report', default=None, help='Path to conversion-report.json')
    p_ctx.add_argument('--slot-map', default=None, help='Path to bone_slot_map.json')

    p_lini = sub.add_parser('list-ini', help='List INI sections inside an EFMI mod directory.')
    p_lini.add_argument('mod_dir', type=Path)
    p_lini.add_argument('--filter', default='', help='Case-insensitive substring filter')

    p_rini = sub.add_parser('read-ini', help='Read raw source lines for named INI sections.')
    p_rini.add_argument('mod_dir', type=Path)
    p_rini.add_argument('sections', nargs='+')

    p_rep = sub.add_parser('inspect-report', help='Inspect slices of a conversion-report.json.')
    p_rep.add_argument('report_path', type=Path)
    p_rep.add_argument('--section', default='summary', choices=['summary', 'materials', 'bindings', 'transfers', 'derived'])
    p_rep.add_argument('--filter', default='')
    p_rep.add_argument('--max-items', type=int, default=30)

    p_val = sub.add_parser('validate', help='Deterministically validate a Supplement v2 JSON file (or "-" for stdin).')
    p_val.add_argument('mod_dir', type=Path)
    p_val.add_argument('supplement_json', help='Path to JSON file or "-" to read from stdin')
    p_val.add_argument('--character', default=None)
    p_val.add_argument('--eff', default=None)

    p_sim = sub.add_parser('simulate-slot-map', help='Run pure-Python build_bone_slot_map preview with a candidate supplement.')
    p_sim.add_argument('mod_dir', type=Path)
    p_sim.add_argument('supplement_json', help='Path to JSON file or "-" to read from stdin')
    p_sim.add_argument('--character', default=None)
    p_sim.add_argument('--eff', default=None)

    p_trial = sub.add_parser('trial-convert', help='Run an isolated LOD0 sandbox conversion + analyze.py audit for a candidate supplement.')
    p_trial.add_argument('mod_dir', type=Path)
    p_trial.add_argument('supplement_json', help='Path to JSON file or "-" to read from stdin')
    p_trial.add_argument('--character', default=None)
    p_trial.add_argument('--eff', default=None)
    p_trial.add_argument('--timeout', type=int, default=150)

    p_save = sub.add_parser('save', help='Validate and save a Supplement v2 JSON into efmi2eff.json.')
    p_save.add_argument('mod_dir', type=Path)
    p_save.add_argument('supplement_json', help='Path to JSON file or "-" to read from stdin')
    p_save.add_argument('--notes', default='')
    p_save.add_argument('--character', default=None)
    p_save.add_argument('--eff', default=None)
    p_save.add_argument('--in-mod-dir', action='store_true', help='Write directly to <mod_dir>/efmi2eff.json instead of data_root/work/config/mod-profiles/')
    p_save.add_argument('--no-validate', action='store_true')

    p_run = sub.add_parser('run', help='Run an external local AI CLI to diagnose a mod and validate its proposal.')
    p_run.add_argument('mod_dir', type=Path)
    p_run.add_argument('--cli', required=True, choices=['claude', 'codex', 'gemini', 'opencode', 'custom'])
    p_run.add_argument('--model', default='')
    p_run.add_argument('--command', default='', help='Custom CLI command template (when --cli custom)')
    p_run.add_argument('--timeout', type=int, default=300)
    p_run.add_argument('--character', default=None)
    p_run.add_argument('--eff', default=None)
    p_run.add_argument('--report', default=None)
    p_run.add_argument('--note', default='')
    p_run.add_argument('--lang', default='zh')
    p_run.add_argument('--save', action='store_true', help='Save validated supplement into efmi2eff.json automatically')
    p_run.add_argument('--out', default='', help='Optional path to write the full diagnosis JSON result')

    args = parser.parse_args(argv)
    migrate_work_layout(data_root())

    if args.cmd == 'list-clis':
        _dump_json({'clis': detect_external_clis()})
        return 0

    if args.cmd == 'context':
        _dump_json(
            build_ai_context(
                args.mod_dir,
                character=args.character,
                official_package=args.eff,
                report_path=args.report,
                slot_map_path=args.slot_map,
            )
        )
        return 0

    if args.cmd == 'list-ini':
        _dump_json(list_ini_sections(args.mod_dir, args.filter))
        return 0

    if args.cmd == 'read-ini':
        _dump_json(read_ini_sections(args.mod_dir, args.sections))
        return 0

    if args.cmd == 'inspect-report':
        _dump_json(
            inspect_conversion_report(
                args.report_path,
                section=args.section,
                filter_text=args.filter,
                max_items=args.max_items,
            )
        )
        return 0

    if args.cmd == 'validate':
        payload = _read_json_arg(args.supplement_json)
        if 'supplement' not in payload:
            payload = {'supplement': payload}
        official = resolve_official_package_for_mod(
            args.mod_dir,
            character=args.character,
            official_package=args.eff,
        )
        res = validate_supplement(args.mod_dir, payload, official_package=official)
        _dump_json(res)
        return 0 if res.get('valid') else 2

    if args.cmd == 'simulate-slot-map':
        payload = _read_json_arg(args.supplement_json)
        res = simulate_slot_map(
            args.mod_dir,
            payload,
            character=args.character,
            official_package=args.eff,
        )
        _dump_json(res)
        return 0 if res.get('ok') else 2

    if args.cmd == 'trial-convert':
        payload = _read_json_arg(args.supplement_json)
        res = run_trial_conversion(
            args.mod_dir,
            payload,
            character=args.character,
            official_package=args.eff,
            timeout_sec=args.timeout,
        )
        _dump_json(res)
        return 0 if res.get('ok') else 2

    if args.cmd == 'save':
        raw_payload = _read_json_arg(args.supplement_json)
        sup_inner = extract_supplement(raw_payload) if 'supplement' in raw_payload else raw_payload
        official = resolve_official_package_for_mod(
            args.mod_dir,
            character=args.character,
            official_package=args.eff,
        )
        val = validate_supplement(args.mod_dir, {'supplement': sup_inner}, official_package=official)
        if not args.no_validate and not val.get('valid'):
            _dump_json({'ok': False, 'saved': False, 'validation': val})
            return 2
        existing, _ = load_mod_profile(None, args.mod_dir)
        profile = dict(existing or {})
        profile['schema_version'] = SUPPLEMENT_SCHEMA_VERSION
        profile['supplement'] = sup_inner
        if args.notes.strip():
            profile['notes'] = args.notes.strip()
        if args.in_mod_dir:
            saved_path = args.mod_dir / 'efmi2eff.json'
            tmp_path = saved_path.with_name(saved_path.name + '.tmp')
            tmp_path.write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding='utf-8')
            tmp_path.replace(saved_path)
        else:
            saved_path = save_mod_profile(None, args.mod_dir, profile)
        _dump_json({'ok': True, 'saved': True, 'path': str(saved_path), 'validation': val})
        return 0

    if args.cmd == 'run':
        result = diagnose_mod_external_cli(
            args.mod_dir,
            args.cli,
            model=args.model,
            custom_command=args.command,
            timeout_sec=args.timeout,
            character=args.character,
            official_package=args.eff,
            report_path=args.report,
            user_note=args.note,
            language=args.lang,
            on_event=lambda ev: sys.stderr.write(f"[AI:{ev.get('kind', 'step')}] {ev.get('message', '')}\n"),
        )
        if args.save and result.get('validation', {}).get('valid') and result.get('supplement'):
            existing, _ = load_mod_profile(None, args.mod_dir)
            profile = dict(existing or {})
            profile['schema_version'] = SUPPLEMENT_SCHEMA_VERSION
            profile['supplement'] = result['supplement']
            if result.get('summary'):
                profile['notes'] = result['summary']
            saved_path = save_mod_profile(None, args.mod_dir, profile)
            result['savedPath'] = str(saved_path)
        if args.out:
            out_path = Path(args.out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        _dump_json(result)
        return 0 if result.get('validation', {}).get('valid') else 2

    return 1


if __name__ == '__main__':
    raise SystemExit(main())
