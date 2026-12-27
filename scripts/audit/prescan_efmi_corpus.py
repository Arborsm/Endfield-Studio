"""Fast no-Blender pre-scan and clustering tool for an EFMI/XXMI mod corpus.

Inspects a directory of .7z/.zip/.rar archives (or unpacked folders), lists
archive contents via 7z, extracts only *.ini files into temporary workspaces,
runs the real EFMI parser + character auto-detector, classifies framework
features and failure modes, clusters all entries, and selects representative
samples for iterative converter improvement.

Usage:
    python scripts/audit/prescan_efmi_corpus.py --corpus "E:/Downloads/d3dx-Endfield"
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.paths import Work, data_root  # noqa: E402
from studio.core.characters import auto_detect_character, list_characters
from studio.core.mod_library.efmi_scan import _looks_like_efmi_character_mod, scan_efmi_mods_dir
from studio.core.mod_library.importer import _find_7z
from studio.pipeline.efmi.parser import parse_mod

ARCHIVE_EXTS = {'.7z', '.zip', '.rar'}
PREVIEW_EXTS = {'.png', '.jpg', '.jpeg', '.webp'}
BUF_EXTS = {'.buf', '.ib', '.vb', '.raw'}

_KATTHEDEV_RE = re.compile(r'katmodular|advshapekey|position_shape_linear|commandlist\\[^\\\r\n]+\\', re.I)
_GUI_PANEL_RE = re.compile(
    r'superguimenu|togglepanel|linogui|zfgui|ssmtdrag|slothover|commandlistprocesstoggles|ui_show_|zfgui_show_|\$menu\w*|\$gui_\w+|\$mouse|\$cpx|\$cpy',
    re.I,
)
_SHAPEKEY_RE = re.compile(r'advshapekey|position_shape_linear|shapekey|cs-t\d+\s*=.*delta', re.I)
_TTL_RE = re.compile(r'efmittl|\$ttl_alpha_', re.I)
_COLOR_RE = re.compile(r'ps-cb\d+|\$color|\$tint|\$hue|\$skin_?color', re.I)
_CROSSIB_RE = re.compile(r'checktextureoverride|crossib', re.I)
_SHADER_ONLY_RE = re.compile(r'\[shaderoverride|\[shaderregex|\[customshader', re.I)
_EFF_MOD_RE = re.compile(r'^\s*\[mod\]\s*$', re.I | re.M)


def _run_7z(seven_z: str, args: list[str], timeout: int = 90) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [seven_z, *args],
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        timeout=timeout,
    )


def _list_archive_entries(seven_z: str, archive_path: Path) -> tuple[list[dict[str, Any]], str | None]:
    """Return list of {path, size, is_dir} from `7z l -slt` or an error string."""
    try:
        proc = _run_7z(seven_z, ['l', '-slt', '-sccUTF-8', '-p', str(archive_path)], timeout=60)
    except subprocess.TimeoutExpired:
        return [], 'list_timeout'
    except Exception as exc:
        return [], f'list_exception:{type(exc).__name__}'

    if proc.returncode != 0:
        err_text = (proc.stderr or proc.stdout or '').strip()
        if 'wrong password' in err_text.lower() or 'encrypted' in err_text.lower():
            return [], 'encrypted_archive'
        return [], f'list_failed_rc{proc.returncode}:{err_text[:140]}'

    entries: list[dict[str, Any]] = []
    cur: dict[str, str] = {}
    in_body = False
    for raw_line in proc.stdout.splitlines():
        line = raw_line.strip()
        if line == '----------':
            in_body = True
            cur = {}
            continue
        if not in_body:
            continue
        if not line:
            if cur.get('Path'):
                is_dir = cur.get('Folder') == '+' or cur.get('Attributes', '').startswith('D')
                try:
                    size = int(cur.get('Size') or 0)
                except ValueError:
                    size = 0
                entries.append({
                    'path': cur['Path'].replace('\\', '/'),
                    'size': size,
                    'is_dir': is_dir,
                })
            cur = {}
            continue
        if ' = ' in line:
            k, v = line.split(' = ', 1)
            cur[k.strip()] = v.strip()
    if cur.get('Path'):
        is_dir = cur.get('Folder') == '+' or cur.get('Attributes', '').startswith('D')
        try:
            size = int(cur.get('Size') or 0)
        except ValueError:
            size = 0
        entries.append({
            'path': cur['Path'].replace('\\', '/'),
            'size': size,
            'is_dir': is_dir,
        })
    return entries, None


def _extract_inis(seven_z: str, archive_path: Path, target_dir: Path) -> str | None:
    """Extract only *.ini files preserving relative paths."""
    try:
        proc = _run_7z(
            seven_z,
            ['x', '-y', '-sccUTF-8', '-p', f'-o{target_dir}', str(archive_path), '*.ini', '-r'],
            timeout=90,
        )
    except subprocess.TimeoutExpired:
        return 'extract_timeout'
    except Exception as exc:
        return f'extract_exception:{type(exc).__name__}'
    if proc.returncode != 0:
        err_text = (proc.stderr or proc.stdout or '').strip()
        if 'wrong password' in err_text.lower() or 'encrypted' in err_text.lower():
            return 'encrypted_archive'
        return f'extract_failed_rc{proc.returncode}:{err_text[:140]}'
    return None


def _has_pose_pass(text: str) -> bool:
    """Match the base, blend, pose and output slots of one armature pass."""
    required = {'cs-t110', 'cs-t111', 'cs-t112', 'cs-u5'}
    bound: set[str] = set()
    for raw in text.splitlines():
        line = raw.partition(';')[0].strip().casefold()
        if line.startswith('['):
            bound.clear()
        key, sep, value = line.partition('=')
        if sep and key.strip() in required and value.strip() not in ('', 'null'):
            bound.add(key.strip())
            if bound == required:
                return True
    return False


def _infer_flags(ini_texts: list[str], parsed: Any | None, ini_count: int) -> list[str]:
    joined = '\n'.join(ini_texts)
    flags: list[str] = []
    if _KATTHEDEV_RE.search(joined):
        flags.append('katthedev')
    if _GUI_PANEL_RE.search(joined):
        flags.append('gui_panel')
    if _SHAPEKEY_RE.search(joined):
        flags.append('shapekey')
    if any(_has_pose_pass(text) for text in ini_texts):
        flags.append('pose_t112')
    if _TTL_RE.search(joined):
        flags.append('ttl')
    if _CROSSIB_RE.search(joined):
        flags.append('crossib')
    if _COLOR_RE.search(joined):
        flags.append('color_variants')
    if ini_count > 1:
        flags.append('secondary_inis')
    if parsed is not None:
        if parsed.has_merged_skeleton:
            flags.append('merged_skeleton')
        else:
            flags.append('no_merged_skeleton')
        flags.append('raw_crossib' if parsed.parse_path == 'raw_crossib' else 'main_parse')
        if parsed.key_swaps:
            flags.append('key_swaps')
        if any(getattr(c, 'cpu_posed', False) for c in parsed.components.values()):
            flags.append('cpu_posed')
    return sorted(set(flags))


def _discover_mod_roots(extract_root: Path) -> list[Path]:
    """Find convertible EFMI mod roots inside an extracted INI tree."""
    roots: list[Path] = []
    if _looks_like_efmi_character_mod(extract_root) is not None:
        roots.append(extract_root)
    else:
        scanned = scan_efmi_mods_dir(extract_root)
        roots.extend(Path(item['path']) for item in scanned)

    # Fallback: if an archive has DrawIndexed + TextureOverride inside a deeper or
    # single-subfolder layout that scan_efmi_mods_dir skipped (e.g. name tokens).
    if not roots:
        ini_dirs: list[Path] = []
        for ini in sorted(extract_root.rglob('*.ini')):
            if ini.parent not in ini_dirs:
                ini_dirs.append(ini.parent)
        for d in ini_dirs:
            if _looks_like_efmi_character_mod(d) is not None:
                if not any(r == d or r in d.parents for r in roots):
                    roots.append(d)
    return roots


def _analyze_mod_root(
    mod_root: Path,
    extract_root: Path,
    archive_file_set: set[str],
    roster_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    rel_root = mod_root.relative_to(extract_root).as_posix()
    if rel_root == '.':
        rel_root = ''
    ini_files = sorted(mod_root.rglob('*.ini'))
    ini_texts: list[str] = []
    for p in ini_files:
        try:
            ini_texts.append(p.read_text(encoding='utf-8', errors='replace'))
        except OSError:
            pass

    parsed = None
    parse_ok = False
    parse_error = ''
    parse_error_type = ''
    try:
        parsed = parse_mod(mod_root)
        parse_ok = True
    except Exception as exc:
        parse_error = f'{type(exc).__name__}: {exc}'
        parse_error_type = type(exc).__name__

    char_id, char_reason = auto_detect_character(None, mod_root, parsed=parsed)
    # Fallback: if mod_root is '.' (archive root), check parent/archive inner folder aliases
    if not char_id and rel_root:
        haystack = rel_root.lower()
        best: tuple[int, str, str] | None = None
        for cid, entry in roster_by_id.items():
            for alias in entry.get('aliases', []):
                if len(alias) >= 2 and alias in haystack:
                    if best is None or len(alias) > best[0]:
                        best = (len(alias), cid, alias)
        if best:
            char_id = best[1]
            char_reason = f'archive_path_alias:{best[2]}'

    has_source = bool(char_id and roster_by_id.get(char_id, {}).get('has_source'))

    component_count = 0
    draw_count = 0
    total_triangles = 0
    zero_draw_components = 0
    cpu_posed_components = 0
    key_swap_count = 0
    default_var_count = 0
    texture_ref_count = 0
    resource_file_refs = 0
    missing_resource_files: list[str] = []

    if parsed is not None:
        component_count = len(parsed.components)
        key_swap_count = len(parsed.key_swaps)
        default_var_count = len(parsed.defaults)
        for comp in parsed.components.values():
            draw_count += len(comp.draws)
            total_triangles += sum(d.triangle_count for d in comp.draws)
            texture_ref_count += len(comp.texture_refs)
            for d in comp.draws:
                texture_ref_count += len(d.texture_refs)
            if comp.cpu_posed:
                cpu_posed_components += 1
            elif not comp.draws:
                zero_draw_components += 1

        prefix = (rel_root + '/') if rel_root else ''
        for res in parsed.resources.values():
            fn = res.normalized_filename
            if not fn:
                continue
            resource_file_refs += 1
            candidate = (prefix + fn).lstrip('/').lower()
            # Normalize ./ and ../ segments coarsely
            norm_parts: list[str] = []
            for part in candidate.split('/'):
                if part in ('', '.'):
                    continue
                if part == '..' and norm_parts:
                    norm_parts.pop()
                else:
                    norm_parts.append(part)
            norm_path = '/'.join(norm_parts)
            if archive_file_set and norm_path not in archive_file_set:
                missing_resource_files.append(fn)

    flags = _infer_flags(ini_texts, parsed, len(ini_files))

    return {
        'rel_root': rel_root or '.',
        'ini_count': len(ini_files),
        'primary_ini': parsed.ini_path.relative_to(mod_root).as_posix() if parsed else (ini_files[0].name if ini_files else ''),
        'parse_ok': parse_ok,
        'parse_error': parse_error[:300],
        'parse_error_type': parse_error_type,
        'character_id': char_id,
        'character_reason': char_reason,
        'has_official_source': has_source,
        'component_count': component_count,
        'draw_count': draw_count,
        'total_triangles': total_triangles,
        'zero_draw_components': zero_draw_components,
        'cpu_posed_components': cpu_posed_components,
        'key_swap_count': key_swap_count,
        'default_var_count': default_var_count,
        'texture_ref_count': texture_ref_count,
        'resource_file_refs': resource_file_refs,
        'missing_resource_count': len(missing_resource_files),
        'missing_resource_samples': missing_resource_files[:5],
        'flags': flags,
    }


def _compute_cluster_key(record: dict[str, Any]) -> str:
    cat = record['category']
    if cat != 'efmi_character':
        if cat == 'archive_error':
            err_head = (record.get('error') or 'unknown').split(':', 1)[0]
            return f'skip:archive_error:{err_head}'
        return f'skip:{cat}'

    mods = record.get('mods') or []
    if not mods:
        return 'skip:efmi_empty'

    primary = mods[0]
    if not primary['parse_ok']:
        return f"fail:parse_error:{primary['parse_error_type'] or 'Exception'}"
    if primary['component_count'] == 0 or primary['draw_count'] == 0:
        if primary['cpu_posed_components'] > 0:
            return 'warn:cpu_posed_only'
        tag = 'crossib' if 'crossib' in primary['flags'] else ('katthedev' if 'katthedev' in primary['flags'] else 'generic')
        return f'fail:zero_draws:{tag}'
    if primary['missing_resource_count'] > 0 and primary['missing_resource_count'] >= max(1, primary['resource_file_refs'] // 2):
        return 'fail:missing_buffers_or_textures'
    if not primary['character_id']:
        return 'warn:unmatched_character'
    if not primary['has_official_source']:
        return f"blocked:no_official_source:{primary['character_id']}"

    # Group ready-to-convert mods by structural framework complexity
    fset = set(primary['flags'])
    tags: list[str] = []
    if len(mods) > 1:
        tags.append('multi_mod')
    if 'katthedev' in fset:
        tags.append('katthedev')
    if 'gui_panel' in fset:
        tags.append('gui_panel')
    if 'shapekey' in fset:
        tags.append('shapekey')
    if 'pose_t112' in fset:
        tags.append('pose_t112')
    if 'raw_crossib' in fset:
        tags.append('raw_crossib')
    if 'no_merged_skeleton' in fset:
        tags.append('no_merged_skeleton')
    if 'crossib' in fset:
        tags.append('crossib_text')
    if 'ttl' in fset:
        tags.append('ttl')
    if 'key_swaps' in fset:
        tags.append('key_swaps')
    if not tags:
        tags.append('standard_static')
    return 'ready:' + '+'.join(tags)


def _scan_one_archive(
    archive_path: Path,
    seven_z: str,
    roster_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    t0 = time.perf_counter()
    size_mb = round(archive_path.stat().st_size / (1024 * 1024), 2)
    base_record: dict[str, Any] = {
        'id': archive_path.stem,
        'archive': str(archive_path),
        'archive_name': archive_path.name,
        'size_mb': size_mb,
        'category': 'unknown',
        'error': '',
        'inner_roots': [],
        'file_counts': {},
        'uncompressed_mb': 0.0,
        'preview_images': [],
        'mods': [],
    }

    entries, list_err = _list_archive_entries(seven_z, archive_path)
    if list_err:
        base_record['category'] = 'archive_error'
        base_record['error'] = list_err
        base_record['cluster_key'] = _compute_cluster_key(base_record)
        base_record['elapsed_s'] = round(time.perf_counter() - t0, 2)
        return base_record

    files = [e for e in entries if not e['is_dir']]
    archive_file_set = {e['path'].lower() for e in files}
    ext_counts = Counter(Path(e['path']).suffix.lower() for e in files)
    base_record['file_counts'] = {
        'total_files': len(files),
        'ini': ext_counts['.ini'],
        'buf': sum(ext_counts[x] for x in BUF_EXTS),
        'dds': ext_counts['.dds'],
        'images': sum(ext_counts[x] for x in PREVIEW_EXTS),
        'mesh': ext_counts['.mesh'],
        'tex': ext_counts['.tex'],
    }
    base_record['uncompressed_mb'] = round(sum(e['size'] for e in files) / (1024 * 1024), 2)
    top_roots = sorted({e['path'].split('/', 1)[0] for e in entries if '/' in e['path']})
    base_record['inner_roots'] = top_roots[:8]
    previews = [e['path'] for e in files if Path(e['path']).suffix.lower() in PREVIEW_EXTS]
    base_record['preview_images'] = previews[:6]

    if ext_counts['.ini'] == 0:
        base_record['category'] = 'no_ini'
        base_record['cluster_key'] = _compute_cluster_key(base_record)
        base_record['elapsed_s'] = round(time.perf_counter() - t0, 2)
        return base_record

    with tempfile.TemporaryDirectory(prefix='efmi_prescan_') as td:
        tmp_dir = Path(td)
        ext_err = _extract_inis(seven_z, archive_path, tmp_dir)
        if ext_err:
            base_record['category'] = 'archive_error'
            base_record['error'] = ext_err
            base_record['cluster_key'] = _compute_cluster_key(base_record)
            base_record['elapsed_s'] = round(time.perf_counter() - t0, 2)
            return base_record

        all_inis = sorted(tmp_dir.rglob('*.ini'))
        if len(all_inis) != ext_counts['.ini']:
            # The listing already counted the INIs, so a shortfall here means
            # 7z extracted nothing (it exits 0 when a non-recursive wildcard
            # matches no file at the archive root) rather than an INI-free mod.
            base_record['category'] = 'archive_error'
            base_record['error'] = f'extract_shortfall:{len(all_inis)}/{ext_counts[".ini"]}'
            base_record['cluster_key'] = _compute_cluster_key(base_record)
            base_record['elapsed_s'] = round(time.perf_counter() - t0, 2)
            return base_record

        all_ini_texts: list[str] = []
        is_eff = False
        for ini in all_inis:
            try:
                txt = ini.read_text(encoding='utf-8', errors='replace')
            except OSError:
                continue
            all_ini_texts.append(txt)
            low = txt.lower()
            if _EFF_MOD_RE.search(txt) and 'target.path=' in low:
                is_eff = True

        if is_eff and ext_counts['.mesh'] > 0:
            base_record['category'] = 'eff_already'
            base_record['cluster_key'] = _compute_cluster_key(base_record)
            base_record['elapsed_s'] = round(time.perf_counter() - t0, 2)
            return base_record

        # Texture-only packages often call EFMI helpers in texture overrides,
        # enough to score as a candidate root. Require executable geometry
        # evidence before treating an archive of textures as a character mesh.
        texture_assets_only = (
            ext_counts['.dds'] and not base_record['file_counts']['buf']
            and not any(re.search(
                r'^\s*(?:(?:pre|post)\s+)?(?:draw\w*|ib|vb\d+)\s*=',
                text, re.I | re.M,
            ) for text in all_ini_texts)
        )
        mod_roots = [] if texture_assets_only else _discover_mod_roots(tmp_dir)
        if mod_roots:
            base_record['category'] = 'efmi_character'
            mods_info = [
                _analyze_mod_root(mr, tmp_dir, archive_file_set, roster_by_id)
                for mr in mod_roots
            ]
            base_record['mods'] = mods_info
        else:
            joined = '\n'.join(all_ini_texts)
            low = joined.lower()
            has_draw = 'drawindexed' in low
            has_buf = base_record['file_counts']['buf'] > 0
            if texture_assets_only or (not has_draw and not has_buf and (
                ext_counts['.dds'] > 0 or 'ps-t' in low or _SHADER_ONLY_RE.search(joined)
            )):
                base_record['category'] = 'texture_or_shader_only'
            else:
                base_record['category'] = 'other_ini'

    base_record['cluster_key'] = _compute_cluster_key(base_record)
    base_record['elapsed_s'] = round(time.perf_counter() - t0, 2)
    return base_record


def _select_representatives(records: list[dict[str, Any]], max_per_cluster: int = 2) -> dict[str, list[str]]:
    by_cluster: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rec in records:
        by_cluster[rec['cluster_key']].append(rec)

    reps: dict[str, list[str]] = {}
    for ckey, items in sorted(by_cluster.items()):
        # Prefer smaller archives that have a preview image and clean character match
        def _rank(r: dict[str, Any]) -> tuple[int, int, float, str]:
            has_prev = 0 if r.get('preview_images') else 1
            mods = r.get('mods') or []
            single = 0 if len(mods) <= 1 else 1
            return (has_prev, single, float(r.get('size_mb') or 9999.0), r['id'])

        ranked = sorted(items, key=_rank)
        reps[ckey] = [r['id'] for r in ranked[:max_per_cluster]]
    return reps


def _render_markdown_report(manifest: dict[str, Any]) -> str:
    s = manifest['summary']
    lines = [
        '# EFMI Corpus Pre-Scan Report',
        '',
        f"- Corpus: `{manifest['corpus']}`",
        f"- Scanned archives: **{s['total_archives']}** (elapsed `{s['elapsed_s']}s`)",
        f"- EFMI character archives: **{s['category_counts'].get('efmi_character', 0)}**",
        f"  - Ready to convert (matched character + official source + draws > 0): **{s['ready_count']}**",
        f"  - Needs parser/detection fixes (`fail:*` / `warn:*`): **{s['issue_count']}**",
        f"  - Blocked by missing official source (`blocked:*`): **{s['blocked_count']}**",
        f"- Skipped / non-EFMI (`skip:*`): **{s['skip_count']}**",
        '',
        '## Category Breakdown',
        '',
        '| Category | Count |',
        '| --- | ---: |',
    ]
    for cat, cnt in sorted(s['category_counts'].items(), key=lambda kv: (-kv[1], kv[0])):
        lines.append(f'| `{cat}` | {cnt} |')

    lines.extend([
        '',
        '## Cluster Breakdown & Representative Samples',
        '',
        '| Cluster | Count | Representatives (archive id -> inner root / char) |',
        '| --- | ---: | --- |',
    ])
    by_id = {r['id']: r for r in manifest['records']}
    for ckey, cnt in sorted(s['cluster_counts'].items(), key=lambda kv: (
        0 if kv[0].startswith('fail:') else 1 if kv[0].startswith('warn:') else 2 if kv[0].startswith('ready:') else 3 if kv[0].startswith('blocked:') else 4,
        -kv[1],
        kv[0],
    )):
        rep_descs: list[str] = []
        for rid in manifest['representatives'].get(ckey, []):
            r = by_id[rid]
            inner = (r['inner_roots'][0] if r['inner_roots'] else r['archive_name'])[:32]
            char = (r['mods'][0].get('character_id') if r.get('mods') else None) or '-'
            prev_tag = ' [img]' if r.get('preview_images') else ''
            rep_descs.append(f'`{rid[:10]}` ({inner}, char={char}{prev_tag})')
        lines.append(f"| `{ckey}` | {cnt} | {', '.join(rep_descs)} |")

    if s['character_counts']:
        lines.extend([
            '',
            '## Detected Character Distribution (EFMI Mods)',
            '',
            '| Character | Mods | Official Source |',
            '| --- | ---: | --- |',
        ])
        for cid, info in sorted(s['character_counts'].items(), key=lambda kv: (-kv[1]['count'], kv[0])):
            src = 'yes' if info['has_source'] else 'MISSING'
            lines.append(f"| `{cid}` | {info['count']} | {src} |")

    if s['flag_counts']:
        lines.extend([
            '',
            '## Framework & Feature Flags (across EFMI Mods)',
            '',
            '| Flag | Count |',
            '| --- | ---: |',
        ])
        for flag, cnt in sorted(s['flag_counts'].items(), key=lambda kv: (-kv[1], kv[0])):
            lines.append(f'| `{flag}` | {cnt} |')

    return '\n'.join(lines) + '\n'


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description='Fast pre-scan and clustering of an EFMI archive corpus.')
    ap.add_argument('--corpus', default=r'E:\Downloads\d3dx-Endfield', help='Directory containing .7z/.zip/.rar mod archives')
    ap.add_argument('--out', default=str(data_root() / Work.MANIFEST), help='Output manifest JSON path')
    ap.add_argument('--report', default=str(data_root() / Work.PRESCAN), help='Output Markdown report path')
    ap.add_argument('--workers', type=int, default=8, help='Parallel worker threads')
    ap.add_argument('--limit', type=int, default=0, help='Optional limit for quick testing (0 = all)')
    args = ap.parse_args(argv)

    corpus_dir = Path(args.corpus)
    if not corpus_dir.is_dir():
        print(f'ERROR: corpus directory not found: {corpus_dir}', file=sys.stderr)
        return 2

    seven_z = _find_7z()
    if not seven_z:
        print('ERROR: 7z.exe not found on PATH or standard install locations', file=sys.stderr)
        return 2

    archives = sorted(p for p in corpus_dir.iterdir() if p.is_file() and p.suffix.lower() in ARCHIVE_EXTS)
    if args.limit > 0:
        archives = archives[:args.limit]

    roster = list_characters()
    roster_by_id = {entry['id']: entry for entry in roster}

    t0 = time.perf_counter()
    records: list[dict[str, Any]] = []
    workers = max(1, min(args.workers, len(archives) or 1))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(_scan_one_archive, a, seven_z, roster_by_id): a for a in archives}
        done = 0
        for fut in as_completed(futs):
            rec = fut.result()
            records.append(rec)
            done += 1
            if done % 25 == 0 or done == len(archives):
                print(f'[{done}/{len(archives)}] scanned ({time.perf_counter() - t0:.1f}s)', flush=True)

    records.sort(key=lambda r: r['id'])
    representatives = _select_representatives(records, max_per_cluster=2)

    cat_counts = Counter(r['category'] for r in records)
    cluster_counts = Counter(r['cluster_key'] for r in records)
    char_counts: dict[str, dict[str, Any]] = {}
    flag_counts: Counter[str] = Counter()
    for r in records:
        for m in r.get('mods') or []:
            cid = m.get('character_id') or '(unmatched)'
            if cid not in char_counts:
                char_counts[cid] = {'count': 0, 'has_source': bool(m.get('has_official_source'))}
            char_counts[cid]['count'] += 1
            for f in m.get('flags') or []:
                flag_counts[f] += 1

    ready_count = sum(v for k, v in cluster_counts.items() if k.startswith('ready:'))
    issue_count = sum(v for k, v in cluster_counts.items() if k.startswith(('fail:', 'warn:')))
    blocked_count = sum(v for k, v in cluster_counts.items() if k.startswith('blocked:'))
    skip_count = sum(v for k, v in cluster_counts.items() if k.startswith('skip:'))

    manifest = {
        'corpus': str(corpus_dir),
        'generated_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        'summary': {
            'total_archives': len(records),
            'elapsed_s': round(time.perf_counter() - t0, 2),
            'category_counts': dict(cat_counts),
            'cluster_counts': dict(cluster_counts),
            'character_counts': char_counts,
            'flag_counts': dict(flag_counts),
            'ready_count': ready_count,
            'issue_count': issue_count,
            'blocked_count': blocked_count,
            'skip_count': skip_count,
        },
        'representatives': representatives,
        'records': records,
    }

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')

    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_text = _render_markdown_report(manifest)
    report_path.write_text(report_text, encoding='utf-8')

    print(f'Wrote {out_path} and {report_path}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
