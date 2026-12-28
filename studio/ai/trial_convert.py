"""Sandboxed slot-map simulation and trial EFF conversion for AI self-review.

Provides two deterministic verification tools shared by the in-app AI assistant,
standalone ``studio.cli.diagnose``, and ``studio.mcp``:

* :func:`simulate_slot_map`: pure-Python (< 1s) ``build_bone_slot_map`` preview
  with a candidate Supplement v2 applied.
* :func:`run_trial_conversion`: isolated temporary-directory LOD0 conversion
  followed by ``studio.cli.analyze.analyze_one`` offline auditing and exported
  ``mod.ini`` default-state inspection. Never touches user profiles,
  ``outputs/exports/``, or game mod folders.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
import contextlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any

from studio.ai.context import resolve_official_package_for_mod
from studio.ai.material_audit import verify_material_edits
from studio.pipeline.texture_parity import parity_summary
from studio.core.characters import load_mod_profile
from studio.core.procstream import clean_subprocess_env, kill_process_tree, parse_progress_line
from studio.pipeline.diagnostics import build_actionable_gaps
from studio.pipeline.supplement import (
    SUPPLEMENT_SCHEMA_VERSION,
    extract_supplement,
    validate_supplement,
)

__all__ = [
    'audit_exported_mod_ini_defaults',
    'compact_analyze_report',
    'run_trial_conversion',
    'simulate_slot_map',
]

_RESOURCE_ROOT = Path(__file__).resolve().parents[2]


def _normalize_candidate_profile(
    mod_path: Path,
    supplement_or_profile: Mapping[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return ``(full_profile, inner_supplement)`` preserving existing metadata."""
    existing, _ = load_mod_profile(None, mod_path)
    profile = dict(existing or {})
    raw = supplement_or_profile if isinstance(supplement_or_profile, Mapping) else {}
    sup = (
        extract_supplement(raw)
        if 'supplement' in raw
        or any(k in raw for k in ('parse_overrides', 'slot_map_overrides', 'export_overrides'))
        else extract_supplement({'supplement': raw})
    )
    profile['schema_version'] = SUPPLEMENT_SCHEMA_VERSION
    profile['supplement'] = sup
    return profile, sup


def simulate_slot_map(
    mod_root: Path | str,
    supplement_or_profile: Mapping[str, Any] | None,
    *,
    character: str | None = None,
    official_package: Path | str | None = None,
) -> dict[str, Any]:
    """Run ``build_bone_slot_map`` in pure Python with a candidate supplement."""
    mod_path = Path(mod_root).resolve()
    if not mod_path.is_dir():
        return {'ok': False, 'error': f'mod directory not found: {mod_path}'}

    pkg_dir = resolve_official_package_for_mod(
        mod_path,
        character=character,
        official_package=official_package,
    )
    if pkg_dir is None or not pkg_dir.is_dir():
        return {
            'ok': False,
            'error': 'official .eff source package not found; pass official_package or select character first.',
        }

    profile, sup = _normalize_candidate_profile(mod_path, supplement_or_profile)
    val = validate_supplement(mod_path, {'supplement': sup}, official_package=pkg_dir)
    if not val.get('valid'):
        return {
            'ok': False,
            'stage': 'validation',
            'validation': val,
        }

    from studio.pipeline.blender.bone_slots import build_bone_slot_map
    from studio.pipeline.efmi.parser import parse_mod

    t0 = time.monotonic()
    try:
        with contextlib.redirect_stdout(io.StringIO()), tempfile.TemporaryDirectory() as tmp:
            parsed = parse_mod(mod_path, apply_supplement=True, profile=profile)
            slot_map = build_bone_slot_map(
                mod_path,
                pkg_dir,
                Path(tmp) / 'slot-map.json',
                profile=profile,
            )
    except Exception as exc:  # noqa: BLE001
        return {
            'ok': False,
            'stage': 'slot_map',
            'error': str(exc),
        }

    gaps = build_actionable_gaps(
        mod_path,
        parsed=parsed,
        slot_map=slot_map,
        official_package=pkg_dir,
    )
    mapped_rows: list[dict[str, Any]] = []
    for cid_str, entry in sorted((slot_map.get('components') or {}).items(), key=lambda kv: int(kv[0])):
        row: dict[str, Any] = {
            'component_id': int(cid_str),
            'official_name': str(entry.get('official_name') or ''),
            'matched_lod': int(entry.get('matched_lod', 0)),
            'palette_count': int(entry.get('palette_count', 0)),
            'palette_matches_count': bool(entry.get('palette_matches_count', True)),
            'taken_over': bool(entry.get('taken_over', False)),
            'textures': sorted((entry.get('textures') or {}).keys()),
        }
        if entry.get('vanilla_fallback_conditions'):
            row['vanilla_fallback_conditions'] = list(entry['vanilla_fallback_conditions'])
        if entry.get('split_companion_meshes'):
            row['split_companion_meshes'] = list(entry['split_companion_meshes'])
        mapped_rows.append(row)

    return {
        'ok': True,
        'duration_sec': round(time.monotonic() - t0, 2),
        'official_package': str(pkg_dir),
        'total_slots': int(slot_map.get('total_slots', 0)),
        'mapped_components': mapped_rows,
        'index_count_collisions': gaps.get('index_count_collisions', []),
        'filtered_lod_components': slot_map.get('filtered_lod_components', []),
        'unmapped_components': gaps.get('unmapped_components') or [],
        'split_mesh_overlaps': gaps.get('split_mesh_overlaps') or [],
        'switches_unmapped': (gaps.get('branch_and_draw_anomalies') or {}).get('switches_unmapped') or [],
        'meta_control_switches': (gaps.get('branch_and_draw_anomalies') or {}).get('meta_control_switches') or {},
        'texture_sections_count': len(slot_map.get('texture_sections') or {}),
        'warnings': list(slot_map.get('warnings') or ())[:24],
        'slot_map_adapters': list(slot_map.get('slot_map_adapters') or ())[:16],
    }


def audit_exported_mod_ini_defaults(pkg_dir: Path | str) -> dict[str, Any]:
    """Inspect exported EFF ``mod.ini`` for default-state part visibility per ``[Replace*]``."""
    ini_path = Path(pkg_dir) / 'mod.ini'
    if not ini_path.is_file():
        return {'available': False, 'error': 'exported mod.ini not found'}

    text = ini_path.read_text(encoding='utf-8-sig', errors='replace')
    sections: list[tuple[str, list[str]]] = []
    cur_name: str | None = None
    cur_lines: list[str] = []
    for raw in text.splitlines():
        s = raw.strip()
        if s.startswith('[') and s.endswith(']') and len(s) > 2:
            if cur_name is not None:
                sections.append((cur_name, cur_lines))
            cur_name = s[1:-1].strip()
            cur_lines = []
        elif cur_name is not None:
            cur_lines.append(s)
    if cur_name is not None:
        sections.append((cur_name, cur_lines))

    # Collect declared default values for switch variables in [Constants] / [Switch*] / [Control*].
    var_defaults: dict[str, int] = {}
    default_assign_re = re.compile(
        r'^(?:global\s+)?(?:persist\s+)?(\$[A-Za-z0-9_]+)\s*=\s*(-?\d+)\b',
        re.I,
    )
    kv_re = re.compile(r'^([A-Za-z0-9_.\-]+)\s*=\s*(.+)$')
    for sec_name, lines in sections:
        low = sec_name.casefold()
        if low == 'constants':
            for line in lines:
                code = line.partition(';')[0].strip()
                m = default_assign_re.match(code)
                if m:
                    var_defaults[m.group(1).casefold()] = int(m.group(2))
        elif low.startswith(('switch', 'control', 'key')):
            kv: dict[str, str] = {}
            for line in lines:
                code = line.partition(';')[0].strip()
                m = kv_re.match(code)
                if m:
                    kv[m.group(1).casefold()] = m.group(2).strip()
            var_name = kv.get('variable') or kv.get('var') or ''
            def_raw = kv.get('default')
            if var_name and def_raw is not None:
                try:
                    var_defaults[var_name.casefold()] = int(float(def_raw))
                except ValueError:
                    pass

    def _eval_eff_cond(expr: str) -> bool:
        cleaned = str(expr or '').strip()
        if not cleaned:
            return True
        # Evaluate simple EFF conditions: `$var == N`, `$var != N`, `&&`, `||`.
        or_arms = [a.strip() for a in cleaned.split('||') if a.strip()]
        for arm in or_arms:
            and_terms = [t.strip().strip('()') for t in arm.split('&&') if t.strip()]
            ok = True
            for term in and_terms:
                m_eq = re.fullmatch(r'(\$[A-Za-z0-9_]+)\s*(==|!=)\s*(-?\d+)', term)
                if not m_eq:
                    continue
                cur = var_defaults.get(m_eq.group(1).casefold(), 0)
                rhs = int(m_eq.group(3))
                if m_eq.group(2) == '==' and cur != rhs:
                    ok = False
                    break
                if m_eq.group(2) == '!=' and cur == rhs:
                    ok = False
                    break
            if ok:
                return True
        return False

    # Inspect [Part*] active-by-default flags and [Replace*] rules.
    parts_default_visible: dict[str, bool] = {}
    part_targets: dict[str, str] = {}
    replaces: list[dict[str, Any]] = []
    for sec_name, lines in sections:
        low = sec_name.casefold()
        kv = {}
        for line in lines:
            code = line.partition(';')[0].strip()
            m = kv_re.match(code)
            if m:
                kv[m.group(1).casefold()] = m.group(2).strip()
        if low.startswith('part'):
            cond = kv.get('condition') or kv.get('if') or ''
            parts_default_visible[sec_name] = _eval_eff_cond(cond)
            if kv.get('target'):
                part_targets[sec_name] = kv['target']
        elif low.startswith('replace'):
            target = kv.get('target') or kv.get('renderer') or kv.get('mesh') or sec_name
            handling = kv.get('handling', '').casefold()
            part_refs = [
                p.strip()
                for p in re.split(r'[\s,]+', kv.get('parts') or kv.get('part') or '')
                if p.strip()
            ]
            # Also handle `if ...` / `part = ...` style blocks inside [Replace*].
            if not part_refs:
                cond_stack: list[bool] = []
                default_refs: list[str] = []
                all_refs: list[str] = []
                for line in lines:
                    code = line.partition(';')[0].strip()
                    clow = code.lower()
                    if clow.startswith('if '):
                        cond_stack.append(_eval_eff_cond(code[3:]))
                        continue
                    if clow.startswith('elif '):
                        if cond_stack:
                            cond_stack[-1] = _eval_eff_cond(code[5:])
                        continue
                    if clow == 'else':
                        if cond_stack:
                            cond_stack[-1] = not cond_stack[-1]
                        continue
                    if clow == 'endif':
                        if cond_stack:
                            cond_stack.pop()
                        continue
                    pm = re.match(r'^(?:part|mesh|run)\s*=\s*(\S+)', code, re.I)
                    if pm:
                        ref = pm.group(1)
                        all_refs.append(ref)
                        if all(cond_stack):
                            default_refs.append(ref)
                total_parts = len(all_refs)
                default_visible = len(default_refs)
            else:
                total_parts = len(part_refs)
                default_visible = sum(
                    1 for p in part_refs if parts_default_visible.get(p, True)
                )
            replaces.append({
                'section': sec_name,
                'target': target,
                'handling': handling or 'replace',
                'total_parts': total_parts,
                'default_visible_parts': default_visible,
            })

    empty_default_targets = [
        r['target']
        for r in replaces
        if r['handling'] != 'skip' and r['total_parts'] > 0 and r['default_visible_parts'] == 0
    ]
    return {
        'available': True,
        'replace_count': len(replaces),
        'empty_default_targets': empty_default_targets,
        'replaces': replaces[:40],
    }


def compact_analyze_report(report: Mapping[str, Any]) -> dict[str, Any]:
    """Compress a full ``analyze_one`` report into a token-efficient AI summary."""
    checks_out: dict[str, Any] = {}
    for name, val in (report.get('checks') or {}).items():
        if not isinstance(val, Mapping):
            continue
        status = str(val.get('status') or 'unknown')
        if name == 'texture_parity':
            checks_out[name] = parity_summary({name: val})
        elif name == 'uv_channels' and status == 'ok':
            checks_out[name] = {k: val[k] for k in ('status', 'uv0_checked', 'uv0_changed') if k in val}
        elif status == 'ok':
            checks_out[name] = {'status': 'ok'}
        else:
            slim: dict[str, Any] = {'status': status}
            for k, v in val.items():
                if k == 'status':
                    continue
                if isinstance(v, list):
                    slim[k] = v[:8]
                    if len(v) > 8:
                        slim[f'{k}_total'] = len(v)
                elif isinstance(v, dict) and len(v) > 8:
                    slim[k] = dict(list(v.items())[:8])
                    slim[f'{k}_total'] = len(v)
                else:
                    slim[k] = v
            checks_out[name] = slim
    return {
        'verdict': str(report.get('verdict') or 'unknown'),
        'seconds': report.get('seconds'),
        'export_summary': dict(report.get('export_summary') or {}),
        'errors': list(report.get('errors') or ())[:16],
        'checks': checks_out,
    }


def _resolve_convert_argv(
    *,
    mod_path: Path,
    profile_path: Path,
    out_dir: Path,
    work_dir: Path,
    reports_dir: Path,
    character: str | None = None,
    official_package: Path | None = None,
    settings: Mapping[str, Any] | None = None,
    resource_root: Path | None = None,
) -> list[str]:
    root = Path(resource_root) if resource_root else _RESOURCE_ROOT
    if getattr(sys, 'frozen', False):
        exe_dir = Path(sys.executable).resolve().parent
        prefix: list[str] | None = None
        for name in (
            'efmi2eff-cli.exe',
            'efmi-converter-cli.exe',
            'efmi2eff-cli',
            'efmi-converter-cli',
        ):
            cand = exe_dir / name
            if cand.is_file():
                prefix = [str(cand)]
                break
        if prefix is None:
            prefix = [sys.executable, str(root / 'studio' / 'cli' / 'convert.py')]
    else:
        prefix = [sys.executable, str(root / 'studio' / 'cli' / 'convert.py')]

    cmd = [
        *prefix,
        '--mod', str(mod_path),
        '--profile', str(profile_path),
        '--lods', '0',
        '--no-studio-panel',
        '--yes',
        '--non-interactive',
        '--out', str(out_dir),
        '--work', str(work_dir),
        '--reports', str(reports_dir),
    ]
    if character:
        cmd += ['--character', str(character)]
    offline = official_package is not None and (official_package / 'mod.ini').is_file()
    if official_package is not None and official_package.is_dir():
        cmd += ['--eff', str(official_package)]
    if offline:
        cmd.append('--offline-source')
    cfg = settings or {}
    for flag, key in (
        ('--blender', 'blender_path'),
        ('--game', 'game_dir'),
        ('--animestudio', 'animestudio_path'),
        ('--eff-addon', 'eff_addon_path'),
    ):
        if offline and flag in ('--game', '--animestudio'):
            continue
        val = str(cfg.get(key) or '').strip()
        if val:
            cmd += [flag, val]
    return cmd


def _find_exported_package(out_dir: Path) -> Path | None:
    if (out_dir / 'mod.ini').is_file():
        return out_dir
    for child in sorted(out_dir.iterdir()):
        if child.is_dir() and (child / 'mod.ini').is_file():
            return child
    for ini in sorted(out_dir.rglob('mod.ini')):
        return ini.parent
    return None


def _summarize_trial_report(report: Mapping[str, Any]) -> dict[str, Any]:
    switches = [
        {
            'variable': s.get('variable'),
            'key': s.get('key'),
            'default': s.get('default'),
            'values': s.get('values'),
            'label': s.get('label'),
        }
        for s in (report.get('switches') or ())
        if isinstance(s, Mapping)
    ]
    mat_warnings = [
        {
            'object': r.get('object'),
            'component': r.get('component'),
            'target': r.get('target'),
            'warnings': list(r.get('warnings') or ())[:4],
        }
        for r in (report.get('material_assignments') or ())
        if isinstance(r, Mapping) and r.get('warnings')
    ]
    return {
        'export': dict(report.get('export') or {}),
        'texture_parity': parity_summary(report),
        'switch_count': len(switches),
        'switches': switches[:40],
        'switches_unmapped': list(report.get('switches_unmapped') or ())[:32],
        'meta_control_switches': dict(report.get('meta_control_switches') or {}),
        'hidden_targets': list(report.get('hidden_targets') or ())[:32],
        'skipped_unmapped_components': list(report.get('skipped_unmapped_components') or ()),
        'skipped_unmodified_targets': [
            r.get('target') or r.get('object')
            for r in (report.get('skipped_unmodified_targets') or ())
            if isinstance(r, Mapping)
        ][:32],
        'derived_copies': list(report.get('derived_copies') or ())[:32],
        'skin_sanitized': list(report.get('skin_sanitized') or ())[:16],
        'material_warnings': mat_warnings[:24],
        'material_edits': [
            {key: row.get(key) for key in ('component', 'source_index', 'pixel_constants', 'applied_material_props')}
            for row in report.get('material_assignments') or ()
            if isinstance(row, Mapping) and (row.get('pixel_constants') or row.get('applied_material_props'))
        ][:24],
        'filtered_lod_components': list(report.get('filtered_lod_components') or ())[:32],
        'cross_ib_materials': [
            {key: row.get(key) for key in ('object', 'component', 'source_index', 'material_component',
                                           'material_target', 'source_material', 'alpha_test')}
            for row in report.get('material_assignments') or ()
            if isinstance(row, Mapping) and row.get('material_component') not in (None, row.get('component'))
        ][:24],
    }


def run_trial_conversion(
    mod_root: Path | str,
    supplement_or_profile: Mapping[str, Any] | None,
    *,
    character: str | None = None,
    official_package: Path | str | None = None,
    settings: Mapping[str, Any] | None = None,
    resource_root: Path | None = None,
    timeout_sec: int = 150,
    keep_report_dir: Path | str | None = None,
    cancel_check: Callable[[], bool] | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
    runner_override: Callable[[list[str], Path], tuple[int, str]] | None = None,
) -> dict[str, Any]:
    """Run an isolated LOD0 trial conversion and offline ``analyze.py`` audit.

    Validates the supplement first; validation errors return immediately with
    ``quota_consumed=False`` so Blender is never launched for an invalid patch.
    """
    mod_path = Path(mod_root).resolve()
    if not mod_path.is_dir():
        return {
            'ok': False,
            'stage': 'input',
            'quota_consumed': False,
            'error': f'mod directory not found: {mod_path}',
        }

    pkg_dir = resolve_official_package_for_mod(
        mod_path,
        character=character,
        official_package=official_package,
    )
    profile, sup = _normalize_candidate_profile(mod_path, supplement_or_profile)
    val = validate_supplement(mod_path, {'supplement': sup}, official_package=pkg_dir)
    if not val.get('valid'):
        return {
            'ok': False,
            'stage': 'validation',
            'quota_consumed': False,
            'validation': val,
            'error': 'Supplement failed deterministic validation; fix validation errors before running trial conversion.',
        }

    if on_event is not None:
        on_event({'kind': 'trial_convert', 'message': 'Running sandboxed LOD0 trial conversion'})

    started_at = time.monotonic()
    with tempfile.TemporaryDirectory(prefix='efmi-trial-convert-') as tmp_str:
        tmp = Path(tmp_str)
        profile_file = tmp / 'candidate-efmi2eff.json'
        out_dir = tmp / 'out'
        work_dir = tmp / 'work'
        reports_dir = tmp / 'reports'
        out_dir.mkdir()
        work_dir.mkdir()
        reports_dir.mkdir()
        profile_file.write_text(
            json.dumps(profile, ensure_ascii=False, indent=2),
            encoding='utf-8',
        )

        argv = _resolve_convert_argv(
            mod_path=mod_path,
            profile_path=profile_file,
            out_dir=out_dir,
            work_dir=work_dir,
            reports_dir=reports_dir,
            character=character,
            official_package=pkg_dir,
            settings=settings,
            resource_root=resource_root,
        )

        if runner_override is not None:
            exit_code, combined_log = runner_override(argv, tmp)
        else:
            log_chunks: list[str] = []
            creation_flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0
            proc = subprocess.Popen(
                argv,
                cwd=str(Path(resource_root) if resource_root else _RESOURCE_ROOT),
                stdin=subprocess.DEVNULL,
                start_new_session=os.name != 'nt',
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding='utf-8',
                errors='replace',
                env=clean_subprocess_env(),
                creationflags=creation_flags,
            )

            last_step = 'startup'

            def _pump() -> None:
                nonlocal last_step
                if proc.stdout is None:
                    return
                try:
                    for line in iter(proc.stdout.readline, ''):
                        log_chunks.append(line)
                        event = parse_progress_line(line)
                        if event:
                            last_step = str(event.get('step') or event.get('stage') or last_step)
                finally:
                    try:
                        proc.stdout.close()
                    except OSError:
                        pass

            pump_thread = threading.Thread(target=_pump, daemon=True)
            pump_thread.start()
            deadline = started_at + max(20, int(timeout_sec or 150))
            cancelled = False
            timed_out = False
            while proc.poll() is None:
                if cancel_check is not None and cancel_check():
                    cancelled = True
                    kill_process_tree(proc)
                    break
                if time.monotonic() > deadline:
                    timed_out = True
                    kill_process_tree(proc)
                    break
                time.sleep(0.2)

            if cancelled or timed_out:
                try:
                    proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2.0)
            pump_thread.join(timeout=3.0)

            if cancelled:
                raise RuntimeError('AI diagnosis cancelled by user')
            if timed_out:
                return {
                    'ok': False,
                    'stage': 'convert',
                    'quota_consumed': True,
                    'duration_sec': round(time.monotonic() - started_at, 2),
                    'last_step': last_step,
                    'error': f'Trial conversion timed out after {int(timeout_sec)}s at {last_step}',
                    'log_tail': ''.join(log_chunks)[-2000:],
                }
            exit_code = int(proc.returncode or 0)
            combined_log = ''.join(log_chunks)

        duration_sec = round(time.monotonic() - started_at, 2)
        if exit_code != 0:
            lines = [ln for ln in combined_log.splitlines() if ln.strip()]
            return {
                'ok': False,
                'stage': 'convert',
                'quota_consumed': True,
                'exit_code': exit_code,
                'duration_sec': duration_sec,
                'error': f'Trial conversion exited with code {exit_code}',
                'log_tail': '\n'.join(lines[-35:])[-2500:],
            }

        exported_pkg = _find_exported_package(out_dir)
        report_candidates = sorted(
            (p for p in reports_dir.rglob('*conversion-report.json') if p.is_file()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if not report_candidates and exported_pkg is not None:
            for name in ('conversion-report.json', 'efmi2eff-report.json'):
                cand = exported_pkg / name
                if cand.is_file():
                    report_candidates.append(cand)

        trial_report_summary: dict[str, Any] = {}
        rep_data = {}
        saved_trial_report: str = ''
        if report_candidates:
            rep_file = report_candidates[0]
            try:
                rep_data = json.loads(rep_file.read_text(encoding='utf-8-sig'))
                if isinstance(rep_data, dict):
                    trial_report_summary = _summarize_trial_report(rep_data)
            except (OSError, ValueError):
                pass
            if keep_report_dir is not None:
                kdir = Path(keep_report_dir)
                kdir.mkdir(parents=True, exist_ok=True)
                dest_rep = kdir / f'trial-report-{int(time.time() * 1000)}.json'
                try:
                    shutil.copy2(rep_file, dest_rep)
                    saved_trial_report = str(dest_rep)
                except OSError:
                    pass

        try:
            audit = verify_material_edits(exported_pkg, pkg_dir, rep_data, sup['material_decisions'])
        except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
            audit = {'status': 'unverified', 'reason': str(exc)}
        trial_report_summary['material_audit'] = audit
        ini_audit = (
            audit_exported_mod_ini_defaults(exported_pkg)
            if exported_pkg is not None
            else {'available': False, 'error': 'exported package directory not found'}
        )

        analyze_summary: dict[str, Any] = {'available': False}
        if exported_pkg is not None:
            if on_event is not None:
                on_event({'kind': 'trial_analyze', 'message': 'Auditing trial-converted EFF package with analyze.py'})
            try:
                from studio.cli.analyze import _load_eiem_format, analyze_one

                eiem = _load_eiem_format()
                raw_analyze = analyze_one(
                    exported_pkg,
                    mod_path,
                    pkg_dir,
                    eiem,
                    profile=profile,
                )
                analyze_summary = {
                    'available': True,
                    **compact_analyze_report(raw_analyze),
                }
            except Exception as exc:  # noqa: BLE001
                analyze_summary = {
                    'available': False,
                    'error': str(exc),
                }

        return {
            'ok': audit['status'] in ('ok', 'skip'),
            **({'stage': 'material_audit', 'error': 'Material edits not verified; inspect report_summary.material_audit'}
               if audit['status'] not in ('ok', 'skip') else {}),
            'quota_consumed': True,
            'duration_sec': duration_sec,
            'exported_package_name': exported_pkg.name if exported_pkg else '',
            'report_summary': trial_report_summary,
            'exported_mod_ini_audit': ini_audit,
            'analyze_report': analyze_summary,
            'trial_report_path': saved_trial_report,
        }
