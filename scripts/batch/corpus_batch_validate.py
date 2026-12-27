"""Resumable batch conversion + validation orchestrator for the unified EFMI corpus.

Stages implemented by this script:
  1. prepare: fully extract source archives, resolve every inventoried mod root,
     fingerprint content, and deduplicate repeated copies of the same mod;
  2. convert: run the production EFMI→EFF CLI with hard Blender audits, grouped by
     character to avoid official-source cache lock contention;
  3. validate: build per-mod quantitative verdicts from source parser statistics,
     conversion reports, Blender re-import audits, and static EFF package checks;
  4. visual: capture viewer contact sheets / animation-frame probes and fold the
     machine-readable capture metadata into the final report.

Nothing is installed into the game plugin directories; all artifacts stay under
``data/work/corpus/full-corpus`` by default.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import concurrent.futures as cf
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.audit.batch_audit_packages import static_ini_scan  # noqa: E402
from studio.paths import Work, data_root  # noqa: E402
from studio.core.mod_library.importer import _find_7z  # noqa: E402

VENV_PY = ROOT / '.venv' / 'Scripts' / 'python.exe'
PYTHON = str(VENV_PY) if VENV_PY.is_file() else sys.executable
DEFAULT_INVENTORY = data_root() / Work.FULL_CORPUS / 'inventory.json'
DEFAULT_RUN_ROOT = data_root() / Work.FULL_CORPUS
CONVERTER = ROOT / 'studio' / 'cli' / 'convert.py'

WINDOWS_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
SLUG_SEP = re.compile(r'[\s\-_\.]+')


def atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(path)


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, json.JSONDecodeError):
        return default


def slugify(text: str, fallback: str = 'mod', max_len: int = 44) -> str:
    text = WINDOWS_INVALID.sub('-', text.strip())
    # Keep Unicode letters/numbers (including CJK/Korean) but collapse punctuation.
    parts: list[str] = []
    for ch in SLUG_SEP.sub('-', text):
        if ch.isalnum() or ch == '-':
            parts.append(ch)
        else:
            parts.append('-')
    slug = ''.join(parts)
    slug = re.sub(r'-{2,}', '-', slug).strip('-').lower()
    if not slug:
        slug = fallback
    return slug[:max_len].strip('-') or fallback


def sha256_file_sample(path: Path) -> str:
    """Hash small files fully and large files by size+edge samples.

    This is a deduplication key, not a security boundary; sampling keeps the
    multi-GB corpus pass I/O bounded while making accidental collisions across
    same-sized mod payloads extremely unlikely.
    """
    size = path.stat().st_size
    h = hashlib.sha256()
    h.update(str(size).encode('ascii'))
    edge = 128 * 1024
    with path.open('rb') as fh:
        if size <= edge * 2:
            for chunk in iter(lambda: fh.read(1024 * 1024), b''):
                h.update(chunk)
        else:
            h.update(fh.read(edge))
            fh.seek(max(0, size - edge))
            h.update(fh.read(edge))
    return h.hexdigest()


def fingerprint_mod_root(mod_root: Path) -> dict[str, Any]:
    h = hashlib.sha256()
    file_count = 0
    total_size = 0
    ext_counts: Counter[str] = Counter()
    skipped_dirs = {'.git', '.svn', '__pycache__'}
    files = sorted(
        p for p in mod_root.rglob('*')
        if p.is_file() and not any(part in skipped_dirs for part in p.parts)
    )
    for path in files:
        rel = path.relative_to(mod_root).as_posix().casefold()
        try:
            size = path.stat().st_size
            digest = sha256_file_sample(path)
        except OSError:
            continue
        file_count += 1
        total_size += size
        ext_counts[path.suffix.lower()] += 1
        h.update(rel.encode('utf-8', errors='replace'))
        h.update(b'\0')
        h.update(str(size).encode('ascii'))
        h.update(b'\0')
        h.update(digest.encode('ascii'))
        h.update(b'\n')
    return {
        'fingerprint': h.hexdigest(),
        'file_count': file_count,
        'total_size': total_size,
        'ext_counts': dict(ext_counts),
    }


def extraction_id(source_id: str, source_name: str) -> str:
    digest = hashlib.sha1(source_id.encode('utf-8', errors='replace')).hexdigest()[:10]
    return f'{slugify(Path(source_name).stem, max_len=32)}-{digest}'


def extraction_marker_valid(marker: Path, archive: Path) -> bool:
    data = read_json(marker)
    if not isinstance(data, dict):
        return False
    try:
        st = archive.stat()
    except OSError:
        return False
    return (
        data.get('archive') == str(archive)
        and int(data.get('size') or -1) == st.st_size
        and int(data.get('mtime_ns') or -1) == st.st_mtime_ns
    )


def extract_archive(archive: Path, dest: Path, log_dir: Path) -> tuple[bool, str]:
    marker = dest / '.full-extract.json'
    if extraction_marker_valid(marker, archive):
        return True, 'cached'
    seven_z = _find_7z()
    if not seven_z:
        return False, '7z_not_found'
    dest.mkdir(parents=True, exist_ok=True)
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / f'{dest.name}.extract.log'
    cmd = [seven_z, 'x', '-y', '-sccUTF-8', '-p', f'-o{dest}', str(archive)]
    with log_file.open('w', encoding='utf-8', errors='replace') as stream:
        cp = subprocess.run(cmd, stdout=stream, stderr=subprocess.STDOUT,
                            encoding='utf-8', errors='replace')
    if cp.returncode != 0:
        tail = ''
        try:
            tail = '\n'.join(log_file.read_text(encoding='utf-8', errors='replace').splitlines()[-10:])
        except OSError:
            pass
        return False, f'7z_exit_{cp.returncode}: {tail[-400:]}'
    try:
        st = archive.stat()
        atomic_write_json(marker, {
            'archive': str(archive),
            'size': st.st_size,
            'mtime_ns': st.st_mtime_ns,
            'extracted_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        })
    except OSError:
        pass
    return True, 'extracted'


def resolve_mod_root(base: Path, rel_root: str, primary_ini: str = '') -> Path | None:
    if rel_root in ('', '.'):
        candidate = base
    else:
        candidate = base / Path(rel_root)
    if candidate.is_dir():
        return candidate.resolve()
    # Encoding or wrapper-layout mismatch fallback: locate the primary INI by
    # basename and choose the shallowest matching directory.
    ini_name = Path(primary_ini).name if primary_ini else ''
    candidates: list[Path] = []
    if ini_name:
        candidates = sorted(p.parent for p in base.rglob(ini_name) if p.is_file())
    if not candidates:
        ini_files = sorted(base.rglob('*.ini'))
        candidates = sorted({p.parent for p in ini_files}, key=lambda p: (len(p.parts), str(p).casefold()))
    if candidates:
        return min(candidates, key=lambda p: (len(p.relative_to(base).parts), str(p).casefold())).resolve()
    return None


def find_preview_path(base: Path, rel_paths: list[str]) -> str:
    for rel in rel_paths or []:
        candidate = base / Path(rel)
        if candidate.is_file():
            return str(candidate.resolve())
    # Some wrappers put preview images beside the mod root rather than at the
    # archive root; use the first shallow image as a visual reference.
    images = sorted(
        p for p in base.rglob('*')
        if p.is_file() and p.suffix.lower() in {'.png', '.jpg', '.jpeg', '.webp'}
    )
    if images:
        best = min(images, key=lambda p: (len(p.relative_to(base).parts), str(p).casefold()))
        return str(best.resolve())
    return ''


def source_priority(occ: dict[str, Any]) -> tuple[int, int, str]:
    scope_rank = {'inputs-efmi-mods': 0, 'telegram-done': 1, 'd3dx-endfield': 2}
    name = (occ.get('source_name') or '').casefold()
    disabled = 1 if name.startswith('disabled') else 0
    return (scope_rank.get(occ.get('source_scope'), 9), disabled, name)


def load_inventory(path: Path) -> dict[str, Any]:
    data = read_json(path)
    if not isinstance(data, dict) or not isinstance(data.get('mod_roots'), list):
        raise SystemExit(f'inventory missing or invalid: {path}; run scripts/batch/corpus_inventory.py first')
    return data


def prepare_plan(inventory_path: Path, run_root: Path, workers: int, only: str = '') -> dict[str, Any]:
    inventory = load_inventory(inventory_path)
    occurrences = list(inventory.get('mod_roots') or [])
    if only:
        keys = [x.strip().casefold() for x in only.split(',') if x.strip()]
        occurrences = [
            occ for occ in occurrences
            if any(k in (occ.get('source_name') or '').casefold()
                   or k in (occ.get('rel_root') or '').casefold()
                   or k in (occ.get('occurrence_id') or '').casefold()
                   for k in keys)
        ]

    extract_root = run_root / 'extracted'
    extract_logs = run_root / 'logs' / 'extract'
    extract_root.mkdir(parents=True, exist_ok=True)
    extract_locks: dict[str, threading.Lock] = {}
    extract_locks_guard = threading.Lock()

    def prepare_occurrence(occ: dict[str, Any]) -> dict[str, Any]:
        item = dict(occ)
        item['prepare_status'] = 'pending'
        item['prepare_error'] = ''
        source_type = item.get('source_type')
        container = Path(item.get('container_path') or item.get('archive') or '')
        if source_type == 'archive':
            ext_id = extraction_id(item.get('source_id') or item.get('source_name') or 'source', item.get('source_name') or 'source')
            base = extract_root / ext_id
            item['extracted_root'] = str(base.resolve())
            lock_key = str(container.resolve()).casefold()
            with extract_locks_guard:
                archive_lock = extract_locks.setdefault(lock_key, threading.Lock())
            with archive_lock:
                ok, msg = extract_archive(container, base, extract_logs)
            item['extraction_status'] = msg
            if not ok:
                item['prepare_status'] = 'error'
                item['prepare_error'] = f'extraction failed: {msg}'
                return item
        else:
            base = container
            item['extracted_root'] = str(base.resolve()) if base.exists() else ''
            item['extraction_status'] = 'loose'
        if not base.is_dir():
            item['prepare_status'] = 'error'
            item['prepare_error'] = f'mod container missing: {base}'
            return item
        mod_root = resolve_mod_root(base, item.get('rel_root') or '.', item.get('primary_ini') or '')
        if mod_root is None:
            item['prepare_status'] = 'error'
            item['prepare_error'] = f"mod root not found under {base}: {item.get('rel_root')}"
            return item
        item['mod_root'] = str(mod_root)
        fp_info = fingerprint_mod_root(mod_root)
        item.update(fp_info)
        item['preview_path'] = find_preview_path(mod_root, item.get('preview_images') or [])
        if not item['preview_path']:
            item['preview_path'] = find_preview_path(base, item.get('preview_images') or [])
        item['prepare_status'] = 'ok'
        return item

    prepared: list[dict[str, Any]] = []
    with cf.ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futs = {pool.submit(prepare_occurrence, occ): occ for occ in occurrences}
        done = 0
        for fut in cf.as_completed(futs):
            prepared.append(fut.result())
            done += 1
            if done % 20 == 0 or done == len(occurrences):
                print(f'[prepare] {done}/{len(occurrences)} occurrences', flush=True)

    ok_items = [item for item in prepared if item.get('prepare_status') == 'ok']
    by_fp: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in ok_items:
        by_fp[item['fingerprint']].append(item)

    canonical_by_fp: dict[str, dict[str, Any]] = {}
    groups: list[dict[str, Any]] = []
    for fp, items in sorted(by_fp.items()):
        ordered = sorted(items, key=source_priority)
        canonical = ordered[0]
        leaf = Path((canonical.get('rel_root') or '').replace('\\', '/')).name
        if not leaf or leaf == '.':
            leaf = Path(canonical.get('source_name') or 'mod').stem
        canonical_id = f"{slugify(leaf)}-{fp[:10]}"
        # Extremely defensive: never let two different fingerprints share an id.
        existing = {g['canonical_id'] for g in groups}
        if canonical_id in existing:
            canonical_id = f'{canonical_id[:34]}-{fp[:16]}'
        package_name = f'{canonical_id}-eff'
        group = {
            'canonical_id': canonical_id,
            'fingerprint': fp,
            'package_name': package_name,
            'canonical_occurrence_id': canonical['occurrence_id'],
            'character_id': canonical.get('character_id') or '',
            'cluster_key': canonical.get('cluster_key') or '',
            'mod_root': canonical['mod_root'],
            'rel_root': canonical.get('rel_root') or '.',
            'source_name': canonical.get('source_name') or '',
            'source_scope': canonical.get('source_scope') or '',
            'preview_path': canonical.get('preview_path') or '',
            'source_stats': {
                'component_count': canonical.get('component_count') or 0,
                'draw_count': canonical.get('draw_count') or 0,
                'total_triangles': canonical.get('total_triangles') or 0,
                'texture_ref_count': canonical.get('texture_ref_count') or 0,
                'key_swap_count': canonical.get('key_swap_count') or 0,
                'flags': canonical.get('flags') or [],
                'parse_ok': bool(canonical.get('parse_ok')),
                'parse_error': canonical.get('parse_error') or '',
            },
            'file_count': canonical.get('file_count') or 0,
            'total_size': canonical.get('total_size') or 0,
            'ext_counts': canonical.get('ext_counts') or {},
            'occurrences': [],
        }
        canonical_by_fp[fp] = group
        groups.append(group)
        for item in ordered:
            item['canonical_id'] = canonical_id
            item['duplicate_of'] = canonical['occurrence_id']
            item['is_canonical'] = item is canonical or item['occurrence_id'] == canonical['occurrence_id']
            group['occurrences'].append({
                'occurrence_id': item['occurrence_id'],
                'source_scope': item.get('source_scope'),
                'source_name': item.get('source_name'),
                'rel_root': item.get('rel_root'),
                'mod_root': item.get('mod_root'),
                'is_canonical': item['is_canonical'],
            })

    for item in prepared:
        if item.get('prepare_status') != 'ok':
            item['canonical_id'] = ''
            item['duplicate_of'] = ''
            item['is_canonical'] = False

    groups.sort(key=lambda g: ((g.get('character_id') or 'zz'), g['canonical_id']))
    plan = {
        'generated_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        'inventory': str(inventory_path),
        'run_root': str(run_root),
        'occurrence_count': len(prepared),
        'prepared_count': len(ok_items),
        'prepare_error_count': len(prepared) - len(ok_items),
        'unique_mod_count': len(groups),
        'duplicate_occurrence_count': sum(len(g['occurrences']) - 1 for g in groups),
        'groups': groups,
        'occurrences': sorted(prepared, key=lambda x: (x.get('source_name') or '', x.get('rel_root') or '')),
    }
    atomic_write_json(run_root / 'plan.json', plan)
    print(f"[prepare] unique={len(groups)} occurrences={len(prepared)} duplicates={plan['duplicate_occurrence_count']} errors={plan['prepare_error_count']}", flush=True)
    return plan


def classify_conversion_error(text: str, returncode: int | None) -> tuple[str, str]:
    low = text.casefold()
    patterns = [
        ('official_source_missing', 'official .eff package is required'),
        ('official_source_missing', 'official source missing'),
        ('source_lock_contention', '解包来源正被其他导出'),
        ('no_reconstructed_objects', 'no reconstructed efmi objects'),
        ('export_object_selection_empty', '请选择要导出的 eff mesh'),
        ('degenerate_uv_tangent', 'uv0 退化三角形'),
        ('degenerate_uv_tangent', '无法生成可用切线'),
        ('native_bad_alloc', 'bad allocation'),
        ('unsupported_effmat_edit', 'unsupported effmat edit'),
        ('post_export_audit_failed', 'post-export blender audit failed'),
        ('blender_crash', 'blender process crashed'),
        ('dependency_missing', 'dependency') ,
        ('parse_zero_draws', 'zero draws'),
    ]
    for code, needle in patterns:
        if needle in low:
            lines = [ln for ln in text.splitlines() if needle in ln.casefold()]
            detail = lines[-1][:500] if lines else text[-500:]
            return code, detail
    tail = '\n'.join(text.splitlines()[-10:])[:700]
    if returncode is None:
        return 'timeout_or_missing_process', tail
    return f'exit_{returncode}', tail


def first_report_file(report_dir: Path, suffix: str) -> Path | None:
    if not report_dir.is_dir():
        return None
    files = sorted(report_dir.glob(f'*-{suffix}'))
    return files[0] if files else None


def summarize_reports(report_dir: Path) -> dict[str, Any]:
    out: dict[str, Any] = {}
    conv_p = first_report_file(report_dir, 'conversion-report.json')
    if conv_p and (conv := read_json(conv_p)) is not None:
        bindings = conv.get('bindings') or []
        out['conversion_report'] = str(conv_p)
        out['export'] = conv.get('export') or {}
        out['binding_count'] = len(bindings)
        out['binding_vertices'] = sum(int(b.get('vertices') or 0) for b in bindings)
        out['binding_triangles'] = sum(int(b.get('triangles') or 0) for b in bindings)
        out['switches'] = len(conv.get('switches') or [])
        out['skipped_unmodified_targets'] = len(conv.get('skipped_unmodified_targets') or [])
        out['skipped_unmapped_components'] = len(conv.get('skipped_unmapped_components') or [])
        out['hidden_targets'] = len(conv.get('hidden_targets') or [])
    bone_p = first_report_file(report_dir, 'audit-bone-sources.json')
    if bone_p and (bone := read_json(bone_p)) is not None:
        counts = bone.get('counts') or {}
        out['bone_audit'] = {
            'path': str(bone_p),
            'checked_groups': counts.get('checked_groups', 0),
            'mismatched_groups': counts.get('mismatched_groups', 0),
            'mismatch_objects': counts.get('mismatch_objects', 0),
            'slot_collisions': len(bone.get('slot_collisions') or []),
        }
    imp_p = first_report_file(report_dir, 'audit-import.json')
    if imp_p and (imp := read_json(imp_p)) is not None:
        objects = imp.get('objects') or []
        out['import_audit'] = {
            'path': str(imp_p),
            'import_result': imp.get('import_result'),
            'objects': len(objects),
            'vertices': sum(int(o.get('vertices') or 0) for o in objects),
            'triangles': sum(int(o.get('triangles') or 0) for o in objects),
        }
    geom_p = first_report_file(report_dir, 'audit-geometry.json')
    if geom_p and (geom := read_json(geom_p)) is not None:
        objects = geom.get('objects') or []
        out['geometry_audit'] = {
            'path': str(geom_p),
            'objects': len(objects),
            'bad_or_huge_vertices': sum(int(o.get('bad_or_huge_vertices') or 0) for o in objects),
            'bad_weight_values': sum(int(o.get('bad_weight_values') or 0) for o in objects),
            'bad_weight_sums': sum(int(o.get('bad_weight_sums') or 0) for o in objects),
            'huge_edge_tris': sum(int(o.get('huge_edge_tris') or 0) for o in objects),
            'vertices': sum(int(o.get('vertices') or 0) for o in objects),
            'triangles': sum(int(o.get('polygons') or 0) for o in objects),
        }
    return out


def validate_quantitative(group: dict[str, Any], result: dict[str, Any], package_dir: Path) -> dict[str, Any]:
    issues: list[dict[str, str]] = []
    stats = summarize_reports(Path(result['report_dir']))
    static = static_ini_scan(package_dir) if package_dir.is_dir() else {}
    if result.get('status') != 'ok':
        issues.append({'severity': 'error', 'code': 'CONVERSION_FAILED', 'detail': result.get('error_detail') or result.get('error_class') or 'conversion failed'})
    imp = stats.get('import_audit') or {}
    geom = stats.get('geometry_audit') or {}
    bone = stats.get('bone_audit') or {}
    export = stats.get('export') or {}
    source = group.get('source_stats') or {}

    if result.get('status') == 'ok':
        if imp.get('import_result') != ['FINISHED']:
            issues.append({'severity': 'error', 'code': 'IMPORT_NOT_FINISHED', 'detail': str(imp.get('import_result'))})
        mesh_count = int(imp.get('objects') or 0)
        export_meshes = int(export.get('meshes') or 0)
        if export_meshes and mesh_count != export_meshes:
            issues.append({'severity': 'error', 'code': 'MESH_COUNT_MISMATCH', 'detail': f'export meshes={export_meshes}, reimport objects={mesh_count}'})
        if mesh_count == 0 and int(source.get('total_triangles') or 0) > 0:
            issues.append({'severity': 'error', 'code': 'NO_OUTPUT_MESHES', 'detail': 'source has geometry but reimport produced zero mesh objects'})
        if int(imp.get('triangles') or 0) == 0 and int(source.get('total_triangles') or 0) > 0:
            issues.append({'severity': 'error', 'code': 'NO_OUTPUT_TRIANGLES', 'detail': 'source triangles > 0 but output triangles = 0'})
        for key, code in [
            ('bad_or_huge_vertices', 'BAD_OR_HUGE_VERTICES'),
            ('bad_weight_values', 'BAD_WEIGHT_VALUES'),
            ('bad_weight_sums', 'BAD_WEIGHT_SUMS'),
            ('huge_edge_tris', 'HUGE_EDGE_TRIS'),
        ]:
            if int(geom.get(key) or 0) > 0:
                issues.append({'severity': 'error', 'code': code, 'detail': f'{key}={geom.get(key)}'})
        if int(bone.get('mismatched_groups') or 0) > 0 or int(bone.get('slot_collisions') or 0) > 0:
            issues.append({'severity': 'error', 'code': 'BONE_SOURCE_MISMATCH', 'detail': f"mismatches={bone.get('mismatched_groups')} slot_collisions={bone.get('slot_collisions')}"})
        if static.get('reserved_hotkeys'):
            issues.append({'severity': 'error', 'code': 'RESERVED_HOTKEY', 'detail': ','.join(static['reserved_hotkeys'])})
        if static.get('bad_skeleton_sections'):
            issues.append({'severity': 'error', 'code': 'BAD_SKELETON_SECTIONS', 'detail': str(static['bad_skeleton_sections'])})
        if static.get('bad_effmat_edits'):
            issues.append({'severity': 'error', 'code': 'UNSUPPORTED_EFFMAT_EDIT', 'detail': '; '.join(list(static['bad_effmat_edits'])[:4])})
        src_dds = int((group.get('ext_counts') or {}).get('.dds') or 0)
        if src_dds and int(static.get('tex_files') or 0) == 0:
            issues.append({'severity': 'warning', 'code': 'SOURCE_DDS_NOT_EXPORTED', 'detail': f'source dds={src_dds}, exported texture files=0'})
        if int(source.get('total_triangles') or 0) > 0 and int(stats.get('binding_count') or 0) == 0:
            issues.append({'severity': 'error', 'code': 'NO_RECONSTRUCTED_BINDINGS', 'detail': 'conversion report has zero mesh bindings'})
        if int(stats.get('skipped_unmapped_components') or 0) > 0:
            issues.append({'severity': 'warning', 'code': 'UNMAPPED_COMPONENTS', 'detail': str(stats.get('skipped_unmapped_components'))})
    worst = 'clean'
    if any(i['severity'] == 'error' for i in issues):
        worst = 'error'
    elif issues:
        worst = 'warning'
    return {
        'verdict': worst,
        'issues': issues,
        'stats': stats,
        'static': static,
        'comparison': {
            'source_components': source.get('component_count') or 0,
            'source_draws': source.get('draw_count') or 0,
            'source_triangles': source.get('total_triangles') or 0,
            'binding_vertices': stats.get('binding_vertices') or 0,
            'binding_triangles': stats.get('binding_triangles') or 0,
            'output_mesh_objects': (stats.get('import_audit') or {}).get('objects') or 0,
            'output_vertices': (stats.get('import_audit') or {}).get('vertices') or 0,
            'output_triangles': (stats.get('import_audit') or {}).get('triangles') or 0,
            'output_materials': (stats.get('export') or {}).get('materials') or static.get('mat_files') or 0,
            'output_texture_files': static.get('tex_files') or 0,
            'switches': stats.get('switches') or 0,
        },
    }


def convert_group(group: dict[str, Any], run_root: Path, force: bool = False) -> dict[str, Any]:
    canonical_id = group['canonical_id']
    out_dir = run_root / 'exports' / group['package_name']
    work_dir = run_root / 'workdirs' / canonical_id
    report_dir = run_root / 'conversion-reports' / canonical_id
    log_file = run_root / 'logs' / 'convert' / f'{canonical_id}.log'
    for path in (out_dir.parent, work_dir, report_dir, log_file.parent):
        path.mkdir(parents=True, exist_ok=True)

    result: dict[str, Any] = {
        'canonical_id': canonical_id,
        'package_name': group['package_name'],
        'character_id': group.get('character_id') or '',
        'source_name': group.get('source_name') or '',
        'mod_root': group.get('mod_root') or '',
        'out_dir': str(out_dir),
        'work_dir': str(work_dir),
        'report_dir': str(report_dir),
        'log': str(log_file),
        'status': 'pending',
    }
    if not force and out_dir.is_dir() and (out_dir / 'mod.ini').is_file() and first_report_file(report_dir, 'conversion-report.json'):
        result.update({'status': 'ok', 'cached': True, 'seconds': 0.0, 'returncode': 0})
        return result

    cmd = [
        PYTHON, str(CONVERTER),
        '--mod', group['mod_root'],
        '--out', str(out_dir),
        '--work', str(work_dir),
        '--reports', str(report_dir),
        '--audit',
        '--lods', '0,1,2,3',
        '--backend', 'blender-exe',
        '--yes',
        '--non-interactive',
    ]
    if group.get('character_id'):
        cmd += ['--character', group['character_id']]

    env = os.environ.copy()
    env['PYTHONIOENCODING'] = 'utf-8'
    t0 = time.time()
    cp: subprocess.CompletedProcess[str] | None = None
    text = ''
    max_attempts = 3
    for attempt in range(1, max_attempts + 1):
        with log_file.open('w', encoding='utf-8', errors='replace') as stream:
            cp = subprocess.run(cmd, cwd=ROOT, stdout=stream, stderr=subprocess.STDOUT,
                                encoding='utf-8', errors='replace', env=env)
        try:
            text = log_file.read_text(encoding='utf-8', errors='replace')
        except OSError:
            text = ''
        if cp.returncode == 0 or '解包来源正被其他导出' not in text:
            break
        time.sleep(15 * attempt)
    seconds = round(time.time() - t0, 1)
    rc = cp.returncode if cp is not None else None
    result.update({
        'seconds': seconds,
        'returncode': rc,
        'cached': False,
        'audit_warnings': len(re.findall(r'\[audit\] WARNING', text)),
    })
    if rc == 0 and out_dir.is_dir() and (out_dir / 'mod.ini').is_file():
        result['status'] = 'ok'
    else:
        code, detail = classify_conversion_error(text, rc)
        result.update({'status': 'failed', 'error_class': code, 'error_detail': detail})
    return result


def conversion_groups_by_character(groups: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    by_char: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for group in groups:
        by_char[group.get('character_id') or f'unknown:{group["canonical_id"]}'].append(group)
    # Large groups first improves load balance because each character bucket is serial.
    return sorted(by_char.values(), key=lambda items: (-len(items), min(g['canonical_id'] for g in items)))


def run_conversions(plan: dict[str, Any], run_root: Path, workers: int, force: bool = False) -> dict[str, Any]:
    groups = [g for g in plan.get('groups') or []]
    buckets = conversion_groups_by_character(groups)
    print(f'[convert] {len(groups)} unique mods in {len(buckets)} character buckets, workers={workers}', flush=True)
    results: dict[str, dict[str, Any]] = {}
    state_path = run_root / 'conversion-results.json'
    if not force:
        old = read_json(state_path, {}) or {}
        for item in old.get('results') or []:
            if item.get('canonical_id') and item.get('status') == 'ok':
                results[item['canonical_id']] = item

    def run_bucket(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for group in items:
            print(f"[convert] START {group['canonical_id']} ({group.get('character_id') or '?'})", flush=True)
            res = convert_group(group, run_root, force=force)
            print(f"[convert] {res['status'].upper()} {group['canonical_id']} in {res.get('seconds', 0)}s", flush=True)
            out.append(res)
        return out

    with cf.ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futs = [pool.submit(run_bucket, bucket) for bucket in buckets]
        done_groups = 0
        for fut in cf.as_completed(futs):
            for res in fut.result():
                results[res['canonical_id']] = res
                done_groups += 1
                snapshot = {
                    'generated_at': time.strftime('%Y-%m-%d %H:%M:%S'),
                    'total': len(groups),
                    'completed': len(results),
                    'ok': sum(1 for r in results.values() if r.get('status') == 'ok'),
                    'failed': sum(1 for r in results.values() if r.get('status') != 'ok'),
                    'results': sorted(results.values(), key=lambda r: r['canonical_id']),
                }
                atomic_write_json(state_path, snapshot)
            print(f'[convert] progress {len(results)}/{len(groups)}', flush=True)
    final = read_json(state_path, {}) or {}
    print(f"[convert] done ok={final.get('ok')} failed={final.get('failed')}", flush=True)
    return final


def build_validation_report(plan: dict[str, Any], conversion: dict[str, Any], run_root: Path) -> dict[str, Any]:
    results_by_id = {r['canonical_id']: r for r in conversion.get('results') or []}
    entries: list[dict[str, Any]] = []
    for group in plan.get('groups') or []:
        result = results_by_id.get(group['canonical_id'], {
            'canonical_id': group['canonical_id'],
            'status': 'missing',
            'error_class': 'not_run',
            'error_detail': 'no conversion result',
            'report_dir': str(run_root / 'conversion-reports' / group['canonical_id']),
            'out_dir': str(run_root / 'exports' / group['package_name']),
        })
        package_dir = Path(result.get('out_dir') or (run_root / 'exports' / group['package_name']))
        validation = validate_quantitative(group, result, package_dir)
        entry = {
            'canonical_id': group['canonical_id'],
            'package_name': group['package_name'],
            'character_id': group.get('character_id') or '',
            'source_name': group.get('source_name') or '',
            'source_scope': group.get('source_scope') or '',
            'rel_root': group.get('rel_root') or '.',
            'occurrence_count': len(group.get('occurrences') or []),
            'occurrences': group.get('occurrences') or [],
            'conversion': result,
            'validation': validation,
        }
        entries.append(entry)
    counts = Counter(e['validation']['verdict'] for e in entries)
    failure_classes = Counter(
        (e['conversion'].get('error_class') or 'validation_error')
        for e in entries if e['validation']['verdict'] == 'error'
    )
    report = {
        'generated_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        'totals': {
            'unique_mods': len(entries),
            'clean': counts.get('clean', 0),
            'warning': counts.get('warning', 0),
            'error': counts.get('error', 0),
            'conversion_ok': sum(1 for e in entries if e['conversion'].get('status') == 'ok'),
            'conversion_failed': sum(1 for e in entries if e['conversion'].get('status') != 'ok'),
            'duplicate_occurrences': plan.get('duplicate_occurrence_count') or 0,
            'occurrences': plan.get('occurrence_count') or 0,
        },
        'failure_classes': dict(failure_classes),
        'entries': entries,
    }
    atomic_write_json(run_root / 'quantitative-report.json', report)
    render_quantitative_markdown(report, run_root / 'quantitative-report.md')
    print(f"[validate] clean={counts.get('clean', 0)} warning={counts.get('warning', 0)} error={counts.get('error', 0)}", flush=True)
    return report


def render_quantitative_markdown(report: dict[str, Any], path: Path) -> None:
    t = report['totals']
    lines = [
        '# EFMI 批量转换定量验证报告',
        '',
        f"生成时间：{report['generated_at']}",
        '',
        f"- 唯一模组：**{t['unique_mods']}**（来源 occurrence {t['occurrences']}，重复 {t['duplicate_occurrences']}）",
        f"- 转换成功：**{t['conversion_ok']}**；转换失败/未跑：**{t['conversion_failed']}**",
        f"- 定量验证：**{t['clean']} clean / {t['warning']} warning / {t['error']} error**",
        '',
        '## 错误类别',
        '',
        '| 类别 | 数量 |',
        '| --- | ---: |',
    ]
    for key, count in sorted(report.get('failure_classes', {}).items(), key=lambda kv: (-kv[1], kv[0])):
        lines.append(f'| `{key}` | {count} |')
    lines.extend([
        '',
        '## 逐项结果',
        '',
        '| 状态 | 模组 | 角色 | 源 tris | 绑定 v/t | 输出 mesh/v/t | 材质 | 贴图 | 问题 |',
        '| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |',
    ])
    order = {'error': 0, 'warning': 1, 'clean': 2}
    for e in sorted(report['entries'], key=lambda x: (order.get(x['validation']['verdict'], 9), x['canonical_id'])):
        c = e['validation']['comparison']
        issues = '<br>'.join(f"{i['severity']}/{i['code']}: {i['detail']}" for i in e['validation']['issues'][:4])
        icon = {'error': '❌', 'warning': '⚠️', 'clean': '✅'}[e['validation']['verdict']]
        lines.append(
            f"| {icon} | `{e['canonical_id']}` | `{e['character_id'] or '?'}` | {c['source_triangles']} | "
            f"{c['binding_vertices']}/{c['binding_triangles']} | {c['output_mesh_objects']}/{c['output_vertices']}/{c['output_triangles']} | "
            f"{c['output_materials']} | {c['output_texture_files']} | {issues.replace('|', '\\|')} |"
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')


def port_open(port: int, host: str = 'localhost') -> bool:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        return False
    for family, socktype, proto, _canon, sockaddr in infos:
        sock = socket.socket(family, socktype, proto)
        sock.settimeout(0.5)
        try:
            sock.connect(sockaddr)
            sock.close()
            return True
        except OSError:
            sock.close()
    return False


def build_visual_batch(plan: dict[str, Any], validation: dict[str, Any], run_root: Path) -> list[dict[str, Any]]:
    validation_by_id = {e['canonical_id']: e for e in validation.get('entries') or []}
    entries: list[dict[str, Any]] = []
    for group in plan.get('groups') or []:
        ent = validation_by_id.get(group['canonical_id'])
        if not ent or ent['conversion'].get('status') != 'ok':
            continue
        package_dir = run_root / 'exports' / group['package_name']
        if not (package_dir / 'mod.ini').is_file():
            continue
        entries.append({
            'id': group['canonical_id'],
            'packageDir': str(package_dir.resolve()),
            'previewPath': group.get('preview_path') or '',
            'switchSheet': True,
        })
    return entries


def validate_visual_metadata(meta_path: Path) -> dict[str, Any]:
    meta = read_json(meta_path)
    if not isinstance(meta, dict):
        return {'verdict': 'error', 'issues': [{'severity': 'error', 'code': 'NO_VISUAL_META', 'detail': 'capture metadata missing'}]}
    issues: list[dict[str, str]] = []
    if meta.get('error'):
        issues.append({'severity': 'error', 'code': 'VIEWER_LOAD_ERROR', 'detail': str(meta.get('error'))[:300]})
    if not int(meta.get('partsCount') or 0):
        issues.append({'severity': 'error', 'code': 'VIEWER_ZERO_PARTS', 'detail': 'viewer reports zero parts'})
    if not int(meta.get('visiblePartsCount') or 0):
        issues.append({'severity': 'error', 'code': 'VIEWER_ZERO_VISIBLE_PARTS', 'detail': 'viewer reports zero visible parts'})
    perf = meta.get('perfStats') or {}
    if not int(perf.get('triangles') or 0):
        issues.append({'severity': 'error', 'code': 'VIEWER_ZERO_TRIANGLES', 'detail': 'viewer render stats triangles=0'})
    tiles = meta.get('tiles') or []
    anim_tile = next((t for t in tiles if str(t.get('label') or '').startswith('4. Anim')), None)
    if anim_tile is None:
        issues.append({'severity': 'warning', 'code': 'NO_ANIMATION_CLIP', 'detail': f"no animation keyframe tile; usedClip={meta.get('usedClip')}"})
    elif not anim_tile.get('ok'):
        issues.append({'severity': 'error', 'code': 'ANIMATION_TILE_CAPTURE_FAILED', 'detail': str(anim_tile.get('label'))})
    if int(meta.get('noopSwitchesCount') or 0) > 0:
        issues.append({'severity': 'warning', 'code': 'NOOP_SWITCHES', 'detail': f"{meta.get('noopSwitchesCount')} probed switches had no visible effect"})
    if meta.get('pageErrors'):
        issues.append({'severity': 'warning', 'code': 'PAGE_ERRORS', 'detail': '; '.join(str(x) for x in (meta.get('pageErrors') or [])[:2])[:300]})
    verdict = 'clean'
    if any(i['severity'] == 'error' for i in issues):
        verdict = 'error'
    elif issues:
        verdict = 'warning'
    return {
        'verdict': verdict,
        'issues': issues,
        'meta_path': str(meta_path),
        'png': meta.get('outPng') or '',
        'switch_sheet': meta.get('switchSheet') or '',
        'partsCount': meta.get('partsCount') or 0,
        'visiblePartsCount': meta.get('visiblePartsCount') or 0,
        'triangles': perf.get('triangles') or 0,
        'textures': perf.get('textures') or 0,
        'drawCalls': perf.get('drawCalls') or 0,
        'clipsCount': meta.get('clipsCount') or 0,
        'usedClip': meta.get('usedClip') or '',
        'switchesCount': meta.get('switchesCount') or 0,
        'probedSwitchesCount': meta.get('probedSwitchesCount') or 0,
        'effectiveSwitchesCount': meta.get('effectiveSwitchesCount') or 0,
        'noopSwitchesCount': meta.get('noopSwitchesCount') or 0,
    }


def run_visual_captures(plan: dict[str, Any], validation: dict[str, Any], run_root: Path,
                        visual_workers: int, max_switches: int, force: bool = False) -> dict[str, Any]:
    entries = build_visual_batch(plan, validation, run_root)
    sheets_dir = run_root / 'visual' / 'sheets'
    logs_dir = run_root / 'logs' / 'visual'
    sheets_dir.mkdir(parents=True, exist_ok=True)
    logs_dir.mkdir(parents=True, exist_ok=True)
    if not entries:
        result = {'generated_at': time.strftime('%Y-%m-%d %H:%M:%S'), 'total': 0, 'entries': []}
        atomic_write_json(run_root / 'visual-report.json', result)
        return result

    # Skip already-captured entries unless force is requested.
    todo: list[dict[str, Any]] = []
    for item in entries:
        meta_path = sheets_dir / f"{item['id']}.json"
        png_path = sheets_dir / f"{item['id']}.png"
        if force or not (meta_path.is_file() and png_path.is_file()):
            todo.append(item)
    print(f'[visual] {len(entries)} eligible packages, {len(todo)} need capture', flush=True)

    capture_script = ROOT / 'apps' / 'studio-desktop' / 'scripts' / 'capture-contact-sheet.mjs'
    node_cwd = ROOT / 'apps' / 'studio-desktop'
    desktop_exe = ROOT / 'apps' / 'studio-desktop' / 'src-tauri' / 'target' / 'debug' / 'studio-desktop.exe'
    spawned: list[subprocess.Popen] = []
    capture_procs: list[subprocess.Popen] = []
    try:
        if not port_open(3100):
            print('[visual] dev server :3100 is not running; visual capture requires the Studio dev server', flush=True)
        if todo:
            if not desktop_exe.is_file():
                raise SystemExit(f'studio-desktop debug executable missing: {desktop_exe}')
            workers = max(1, min(visual_workers, len(todo)))
            shards: list[list[dict[str, Any]]] = [[] for _ in range(workers)]
            for idx, item in enumerate(todo):
                shards[idx % workers].append(item)
            shards = [s for s in shards if s]
            for wi, shard in enumerate(shards):
                port = 9222 + wi
                profile = run_root / 'visual' / f'cdp-profile-{wi}'
                profile.mkdir(parents=True, exist_ok=True)
                if not port_open(port):
                    env = os.environ.copy()
                    env['WEBVIEW2_USER_DATA_FOLDER'] = str(profile)
                    env['WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS'] = f'--remote-debugging-port={port}'
                    log = open(logs_dir / f'desktop-{wi}.log', 'w', encoding='utf-8', errors='replace')
                    proc = subprocess.Popen([str(desktop_exe)], stdout=log, stderr=subprocess.STDOUT, env=env, cwd=ROOT)
                    spawned.append(proc)
                    deadline = time.time() + 25
                    while not port_open(port) and time.time() < deadline:
                        time.sleep(0.5)
                shard_path = run_root / 'visual' / f'shard-{wi}.json'
                atomic_write_json(shard_path, shard)
                env = os.environ.copy()
                env['CDP_ENDPOINT'] = f'http://127.0.0.1:{port}'
                cmd = [
                    'node', str(capture_script),
                    '--batch', str(shard_path),
                    '--out-dir', str(sheets_dir),
                    '--max-switches', str(max_switches),
                    '--timeout', '180000',
                ]
                log = open(logs_dir / f'capture-{wi}.log', 'w', encoding='utf-8', errors='replace')
                cp = subprocess.Popen(cmd, cwd=node_cwd, stdout=log, stderr=subprocess.STDOUT, env=env)
                capture_procs.append(cp)
            for cp in capture_procs:
                cp.wait()
    finally:
        # Only stop desktop instances launched by this script. A pre-existing
        # user-owned CDP instance on the same port is never touched.
        for proc in spawned:
            if proc.poll() is None:
                try:
                    proc.terminate()
                except OSError:
                    pass
        for proc in spawned:
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                except OSError:
                    pass

    visual_entries: list[dict[str, Any]] = []
    for item in entries:
        meta_path = sheets_dir / f"{item['id']}.json"
        vv = validate_visual_metadata(meta_path)
        vv['canonical_id'] = item['id']
        vv['package_dir'] = item['packageDir']
        visual_entries.append(vv)
    counts = Counter(v['verdict'] for v in visual_entries)
    result = {
        'generated_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        'total': len(visual_entries),
        'clean': counts.get('clean', 0),
        'warning': counts.get('warning', 0),
        'error': counts.get('error', 0),
        'entries': sorted(visual_entries, key=lambda x: x['canonical_id']),
    }
    atomic_write_json(run_root / 'visual-report.json', result)
    render_visual_markdown(result, run_root / 'visual-report.md')
    print(f"[visual] clean={result['clean']} warning={result['warning']} error={result['error']}", flush=True)
    return result


def render_visual_markdown(report: dict[str, Any], path: Path) -> None:
    lines = [
        '# EFMI 转换后 3D 视觉验证报告',
        '',
        f"生成时间：{report['generated_at']}",
        '',
        f"- 抓拍模组：**{report['total']}**",
        f"- 结果：**{report.get('clean', 0)} clean / {report.get('warning', 0)} warning / {report.get('error', 0)} error**",
        '',
        '| 状态 | 模组 | parts | tris/tex/draws | 动画关键帧 | 开关探针 | 截图 | 问题 |',
        '| --- | --- | ---: | ---: | --- | --- | --- | --- |',
    ]
    order = {'error': 0, 'warning': 1, 'clean': 2}
    for e in sorted(report.get('entries') or [], key=lambda x: (order.get(x['verdict'], 9), x['canonical_id'])):
        icon = {'error': '❌', 'warning': '⚠️', 'clean': '✅'}[e['verdict']]
        issues = '<br>'.join(f"{i['severity']}/{i['code']}: {i['detail']}" for i in e.get('issues', [])[:3])
        png = e.get('png') or ''
        png_link = f"[sheet]({Path(png).name})" if png else ''
        clip = e.get('usedClip') or ('none' if not e.get('clipsCount') else '?')
        lines.append(
            f"| {icon} | `{e['canonical_id']}` | {e.get('visiblePartsCount')}/{e.get('partsCount')} | "
            f"{e.get('triangles')}/{e.get('textures')}/{e.get('drawCalls')} | {clip} | "
            f"{e.get('effectiveSwitchesCount')}/{e.get('probedSwitchesCount')} | {png_link} | {issues.replace('|', '\\|')} |"
        )
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')


def merge_final_report(plan: dict[str, Any], quantitative: dict[str, Any], visual: dict[str, Any], run_root: Path) -> dict[str, Any]:
    visual_by_id = {e['canonical_id']: e for e in visual.get('entries') or []}
    entries: list[dict[str, Any]] = []
    for qe in quantitative.get('entries') or []:
        cid = qe['canonical_id']
        ve = visual_by_id.get(cid)
        qv = qe['validation']['verdict']
        vv = ve['verdict'] if ve else 'missing'
        if qv == 'error' or vv == 'error':
            final_verdict = 'error'
        elif qv == 'warning' or vv == 'warning':
            final_verdict = 'warning'
        elif vv == 'missing':
            final_verdict = 'warning' if qv == 'clean' else qv
        else:
            final_verdict = 'clean'
        entry = dict(qe)
        entry['visual'] = ve
        entry['final_verdict'] = final_verdict
        entries.append(entry)
    counts = Counter(e['final_verdict'] for e in entries)
    final = {
        'generated_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        'totals': {
            'unique_mods': len(entries),
            'clean': counts.get('clean', 0),
            'warning': counts.get('warning', 0),
            'error': counts.get('error', 0),
            'quantitative': quantitative.get('totals'),
            'visual': {k: visual.get(k) for k in ('total', 'clean', 'warning', 'error')},
        },
        'entries': entries,
    }
    atomic_write_json(run_root / 'final-report.json', final)
    render_final_markdown(final, run_root / 'final-report.md')
    return final


def render_final_markdown(report: dict[str, Any], path: Path) -> None:
    t = report['totals']
    lines = [
        '# EFMI 全量批量转换最终验收报告',
        '',
        f"生成时间：{report['generated_at']}",
        '',
        f"- 唯一模组：**{t['unique_mods']}**",
        f"- 最终状态：**{t['clean']} clean / {t['warning']} warning / {t['error']} error**",
        f"- 定量：{json.dumps(t.get('quantitative'), ensure_ascii=False)}",
        f"- 视觉：{json.dumps(t.get('visual'), ensure_ascii=False)}",
        '',
        '| 最终 | 模组 | 角色 | 定量 | 视觉 | 源→输出 tris | mesh | 材质/贴图 | 关键帧动画 | 问题摘要 |',
        '| --- | --- | --- | --- | --- | ---: | ---: | ---: | --- | --- |',
    ]
    order = {'error': 0, 'warning': 1, 'clean': 2}
    for e in sorted(report.get('entries') or [], key=lambda x: (order.get(x['final_verdict'], 9), x['canonical_id'])):
        icon = {'error': '❌', 'warning': '⚠️', 'clean': '✅'}[e['final_verdict']]
        comp = e['validation']['comparison']
        visual = e.get('visual') or {}
        qissues = [f"Q/{i['code']}" for i in e['validation'].get('issues', [])]
        vissues = [f"V/{i['code']}" for i in (visual.get('issues') or [])]
        issue_text = ', '.join((qissues + vissues)[:6])
        lines.append(
            f"| {icon} | `{e['canonical_id']}` | `{e.get('character_id') or '?'}` | {e['validation']['verdict']} | {visual.get('verdict', 'missing')} | "
            f"{comp.get('source_triangles')}→{comp.get('output_triangles')} | {comp.get('output_mesh_objects')} | "
            f"{comp.get('output_materials')}/{comp.get('output_texture_files')} | {visual.get('usedClip', '')} | {issue_text.replace('|', '\\|')} |"
        )
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description='Batch convert and validate the unified EFMI corpus.')
    ap.add_argument('--inventory', default=str(DEFAULT_INVENTORY))
    ap.add_argument('--run-root', default=str(DEFAULT_RUN_ROOT))
    ap.add_argument('--workers', type=int, default=3, help='conversion worker buckets')
    ap.add_argument('--extract-workers', type=int, default=4)
    ap.add_argument('--visual-workers', type=int, default=2)
    ap.add_argument('--max-switches', type=int, default=3)
    ap.add_argument('--only', default='', help='comma-separated source/root/id substrings for debugging')
    ap.add_argument('--force', action='store_true', help='rerun even when cached outputs exist')
    ap.add_argument('--prepare-only', action='store_true')
    ap.add_argument('--skip-prepare', action='store_true')
    ap.add_argument('--skip-convert', action='store_true')
    ap.add_argument('--skip-visual', action='store_true')
    ap.add_argument('--visual-only', action='store_true')
    args = ap.parse_args(argv)

    run_root = Path(args.run_root).resolve()
    run_root.mkdir(parents=True, exist_ok=True)
    plan_path = run_root / 'plan.json'
    if args.skip_prepare or args.visual_only:
        plan = read_json(plan_path)
        if not isinstance(plan, dict) or not plan.get('groups'):
            raise SystemExit(f'missing valid plan: {plan_path}')
    else:
        plan = prepare_plan(Path(args.inventory).resolve(), run_root, args.extract_workers, only=args.only)
    if args.prepare_only:
        return 0

    if args.visual_only:
        conversion = read_json(run_root / 'conversion-results.json', {}) or {}
        quantitative = read_json(run_root / 'quantitative-report.json', {}) or {}
        if not quantitative.get('entries'):
            quantitative = build_validation_report(plan, conversion, run_root)
        visual = run_visual_captures(plan, quantitative, run_root, args.visual_workers, args.max_switches, force=args.force)
        merge_final_report(plan, quantitative, visual, run_root)
        return 0

    if args.skip_convert:
        conversion = read_json(run_root / 'conversion-results.json', {}) or {}
    else:
        conversion = run_conversions(plan, run_root, args.workers, force=args.force)
    quantitative = build_validation_report(plan, conversion, run_root)
    if args.skip_visual:
        merge_final_report(plan, quantitative, {'entries': []}, run_root)
    else:
        visual = run_visual_captures(plan, quantitative, run_root, args.visual_workers, args.max_switches, force=args.force)
        merge_final_report(plan, quantitative, visual, run_root)
    final = read_json(run_root / 'final-report.json', {}) or {}
    errors = ((final.get('totals') or {}).get('error') or 0)
    return 1 if errors else 0


if __name__ == '__main__':
    raise SystemExit(main())
