"""Build a unified EFMI mod inventory across archive corpora and loose folders.

The scanner intentionally reuses the production parser and the pre-scan heuristics
from ``scripts/audit/prescan_efmi_corpus.py`` so the inventory reflects what the
converter itself sees rather than a filename-based guess.

Default corpus roots:
  - E:/Downloads/Telegram Desktop/done
  - E:/Downloads/d3dx-Endfield
  - data/inputs/efmi-mods
"""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
import re
import sys
import time
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.audit.prescan_efmi_corpus import (  # noqa: E402
    ARCHIVE_EXTS,
    BUF_EXTS,
    PREVIEW_EXTS,
    _analyze_mod_root,
    _compute_cluster_key,
    _discover_mod_roots,
    _EFF_MOD_RE,
    _scan_one_archive,
    _SHADER_ONLY_RE,
)
from studio.paths import Work, data_root  # noqa: E402
from studio.core.characters import list_characters  # noqa: E402
from studio.core.mod_library.importer import _find_7z  # noqa: E402

DEFAULT_ROOTS = [
    ('telegram-done', Path(r'E:/Downloads/Telegram Desktop/done')),
    ('d3dx-endfield', Path(r'E:/Downloads/d3dx-Endfield')),
    ('inputs-efmi-mods', data_root() / 'inputs' / 'efmi-mods'),
]


def sha256_texts(parts: list[str]) -> str:
    h = hashlib.sha256()
    for part in parts:
        data = part.encode('utf-8', errors='replace')
        h.update(len(data).to_bytes(8, 'little'))
        h.update(data)
    return h.hexdigest()


def stable_source_id(scope: str, path: Path) -> str:
    stem = path.stem if path.is_file() else path.name
    stem = stem.strip() or 'unnamed'
    digest = hashlib.sha1(str(path).casefold().encode('utf-8', errors='replace')).hexdigest()[:8]
    return f'{scope}:{stem}#{digest}'


def scan_loose_container(container: Path, scope: str, roster_by_id: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Scan one loose directory using the same record shape as archive pre-scan."""
    t0 = time.perf_counter()
    container = container.resolve()
    record: dict[str, Any] = {
        'id': stable_source_id(scope, container),
        'archive': str(container),
        'archive_name': container.name,
        'source_type': 'loose_dir',
        'source_scope': scope,
        'container_path': str(container),
        'size_mb': 0.0,
        'category': 'unknown',
        'error': '',
        'inner_roots': [container.name],
        'file_counts': {},
        'uncompressed_mb': 0.0,
        'preview_images': [],
        'mods': [],
    }
    try:
        files = sorted(p for p in container.rglob('*') if p.is_file())
    except OSError as exc:
        record['category'] = 'archive_error'
        record['error'] = f'loose_scan_exception:{type(exc).__name__}'
        record['cluster_key'] = _compute_cluster_key(record)
        return record

    total_size = 0
    ext_counts: Counter[str] = Counter()
    rel_files: list[str] = []
    previews: list[str] = []
    for path in files:
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        total_size += size
        rel = path.relative_to(container).as_posix()
        rel_files.append(rel)
        ext = path.suffix.lower()
        ext_counts[ext] += 1
        if ext in PREVIEW_EXTS:
            previews.append(rel)

    record['file_counts'] = {
        'total_files': len(files),
        'ini': ext_counts['.ini'],
        'buf': sum(ext_counts[x] for x in BUF_EXTS),
        'dds': ext_counts['.dds'],
        'images': sum(ext_counts[x] for x in PREVIEW_EXTS),
        'mesh': ext_counts['.mesh'],
        'tex': ext_counts['.tex'],
    }
    record['size_mb'] = round(total_size / (1024 * 1024), 2)
    record['uncompressed_mb'] = record['size_mb']
    record['preview_images'] = previews[:6]

    ini_files = sorted(container.rglob('*.ini'))
    ini_texts: list[str] = []
    is_eff = False
    for ini in ini_files:
        try:
            text = ini.read_text(encoding='utf-8', errors='replace')
        except OSError:
            continue
        ini_texts.append(text)
        if _EFF_MOD_RE.search(text) and 'target.path=' in text.lower():
            is_eff = True

    if not ini_files:
        record['category'] = 'no_ini'
    elif is_eff and ext_counts['.mesh'] > 0:
        record['category'] = 'eff_already'
    else:
        joined = '\n'.join(ini_texts)
        low = joined.lower()
        has_draw = 'drawindexed' in low
        has_buf = record['file_counts']['buf'] > 0
        texture_assets_only = (
            ext_counts['.dds'] and not has_buf
            and not any(re.search(
                r'^\s*(?:(?:pre|post)\s+)?(?:draw\w*|ib|vb\d+)\s*=',
                text, re.I | re.M,
            ) for text in ini_texts)
        )
        mod_roots = [] if texture_assets_only else _discover_mod_roots(container)
        if mod_roots:
            archive_file_set = {rel.casefold() for rel in rel_files}
            record['category'] = 'efmi_character'
            record['mods'] = [
                _analyze_mod_root(mod_root, container, archive_file_set, roster_by_id)
                for mod_root in mod_roots
            ]
        elif texture_assets_only or (not has_draw and not has_buf and (
            ext_counts['.dds'] > 0 or 'ps-t' in low or _SHADER_ONLY_RE.search(joined)
        )):
            record['category'] = 'texture_or_shader_only'
        else:
            record['category'] = 'other_ini'

    record['ini_digest'] = sha256_texts(ini_texts) if ini_texts else ''
    record['cluster_key'] = _compute_cluster_key(record)
    record['elapsed_s'] = round(time.perf_counter() - t0, 2)
    return record


def scan_corpus_root(scope: str, root: Path, workers: int, roster_by_id: dict[str, dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """Scan archives directly under *root* and loose mod containers if applicable."""
    notes: list[str] = []
    records: list[dict[str, Any]] = []
    if not root.is_dir():
        notes.append(f'missing root: {root}')
        return records, notes

    seven_z = _find_7z()
    archives = sorted(p for p in root.iterdir() if p.is_file() and p.suffix.lower() in ARCHIVE_EXTS)
    loose_containers: list[Path] = []

    # data/inputs/efmi-mods is a container of mod directories rather than a single mod.
    # Archive-only corpus roots normally contain no loose mod directories; still
    # scan any direct child that contains INI evidence so mixed corpora work.
    direct_dirs = sorted(p for p in root.iterdir() if p.is_dir())
    if scope == 'inputs-efmi-mods':
        loose_containers = direct_dirs
    else:
        loose_containers = [
            p for p in direct_dirs
            if any(child.is_file() and child.suffix.lower() == '.ini' for child in p.rglob('*.ini'))
        ]

    jobs: list[tuple[str, Path]] = [('archive', p) for p in archives] + [('loose', p) for p in loose_containers]
    if not jobs:
        notes.append(f'no archives or loose mod folders under {root}')
        return records, notes

    def scan_one(kind: str, path: Path) -> dict[str, Any]:
        if kind == 'archive':
            if not seven_z:
                return {
                    'id': stable_source_id(scope, path),
                    'archive': str(path),
                    'archive_name': path.name,
                    'source_type': 'archive',
                    'source_scope': scope,
                    'container_path': str(path),
                    'category': 'archive_error',
                    'error': '7z_not_found',
                    'inner_roots': [],
                    'file_counts': {},
                    'uncompressed_mb': 0.0,
                    'preview_images': [],
                    'mods': [],
                    'cluster_key': 'skip:archive_error:7z_not_found',
                }
            rec = _scan_one_archive(path, seven_z, roster_by_id)
            rec['id'] = stable_source_id(scope, path)
            rec['source_type'] = 'archive'
            rec['source_scope'] = scope
            rec['container_path'] = str(path)
            return rec
        return scan_loose_container(path, scope, roster_by_id)

    done = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futs = {pool.submit(scan_one, kind, path): (kind, path) for kind, path in jobs}
        for fut in as_completed(futs):
            records.append(fut.result())
            done += 1
            if done % 25 == 0 or done == len(jobs):
                print(f'[{scope}] {done}/{len(jobs)} scanned', flush=True)
    records.sort(key=lambda r: (r.get('archive_name') or '').casefold())
    return records, notes


def build_flat_mod_index(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Flatten occurrence-level mod roots for downstream conversion planning."""
    flat: list[dict[str, Any]] = []
    for rec in records:
        for idx, mod in enumerate(rec.get('mods') or []):
            rel_root = mod.get('rel_root') or '.'
            key_src = '|'.join([
                rec.get('source_scope') or '',
                (rec.get('archive_name') or '').casefold(),
                rel_root.casefold(),
                str(mod.get('primary_ini') or '').casefold(),
                str(mod.get('character_id') or ''),
                str(mod.get('draw_count') or 0),
                str(mod.get('total_triangles') or 0),
                str(mod.get('component_count') or 0),
            ])
            occurrence_id = hashlib.sha1(key_src.encode('utf-8', errors='replace')).hexdigest()[:12]
            flat.append({
                'occurrence_id': occurrence_id,
                'source_id': rec['id'],
                'source_scope': rec.get('source_scope'),
                'source_type': rec.get('source_type'),
                'source_name': rec.get('archive_name'),
                'container_path': rec.get('container_path'),
                'mod_index': idx,
                'rel_root': rel_root,
                'category': rec.get('category'),
                'cluster_key': rec.get('cluster_key'),
                'preview_images': rec.get('preview_images') or [],
                **mod,
            })
    flat.sort(key=lambda m: (
        m.get('source_scope') or '',
        m.get('source_name') or '',
        m.get('rel_root') or '',
    ))
    return flat


def render_inventory_markdown(manifest: dict[str, Any]) -> str:
    summary = manifest['summary']
    lines = [
        '# EFMI 模组统一清单',
        '',
        f"生成时间：{manifest['generated_at']}",
        '',
        '## 总览',
        '',
        f"- 扫描输入容器/压缩包：**{summary['total_sources']}**",
        f"- 展开出的 EFMI 模组根（occurrence，含重复来源）：**{summary['mod_root_occurrences']}**",
        f"- `ready:*` 来源：**{summary['ready_sources']}**；`blocked/fail/warn` 来源：**{summary['attention_sources']}**；非 EFMI/跳过来源：**{summary['skip_sources']}**",
        '',
        '## 输入目录统计',
        '',
        '| 输入范围 | 路径 | 容器/包数 | EFMI 模组根 | ready 来源 |',
        '| --- | --- | ---: | ---: | ---: |',
    ]
    for scope, info in sorted(summary['scopes'].items()):
        lines.append(
            f"| `{scope}` | `{info['root']}` | {info['sources']} | {info['mod_roots']} | {info['ready_sources']} |"
        )
    lines.extend([
        '',
        '## 分类统计',
        '',
        '| 分类 | 来源数 |',
        '| --- | ---: |',
    ])
    for key, count in sorted(summary['cluster_counts'].items(), key=lambda kv: (-kv[1], kv[0])):
        lines.append(f'| `{key}` | {count} |')
    lines.extend([
        '',
        '## 模组根明细（按来源）',
        '',
        '| 来源 | 模组根 | 角色 | draws | tris | 组件 | 分类 | 特征 |',
        '| --- | --- | --- | ---: | ---: | ---: | --- | --- |',
    ])
    for mod in manifest['mod_roots']:
        flags = ','.join(mod.get('flags') or [])
        lines.append(
            '| {source} | `{root}` | `{char}` | {draws} | {tris} | {components} | `{cluster}` | {flags} |'.format(
                source=(mod.get('source_name') or '').replace('|', '\\|'),
                root=(mod.get('rel_root') or '.').replace('|', '\\|'),
                char=mod.get('character_id') or '?',
                draws=mod.get('draw_count') or 0,
                tris=mod.get('total_triangles') or 0,
                components=mod.get('component_count') or 0,
                cluster=mod.get('cluster_key') or '',
                flags=flags.replace('|', '\\|'),
            )
        )
    lines.append('')
    return '\n'.join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description='Build a unified EFMI mod inventory across multiple corpus roots.')
    ap.add_argument('--out', default=str(data_root() / Work.FULL_CORPUS / 'inventory.json'))
    ap.add_argument('--report', default=str(data_root() / Work.FULL_CORPUS / 'inventory.md'))
    ap.add_argument('--workers', type=int, default=8)
    ap.add_argument('--root', action='append', default=[], help='scope=path override; repeatable')
    args = ap.parse_args(argv)

    if args.root:
        roots: list[tuple[str, Path]] = []
        for item in args.root:
            scope, sep, value = item.partition('=')
            if not sep:
                raise SystemExit(f'--root must use scope=path, got: {item}')
            roots.append((scope, Path(value)))
    else:
        roots = DEFAULT_ROOTS

    roster = list_characters()
    roster_by_id = {entry['id']: entry for entry in roster}
    all_records: list[dict[str, Any]] = []
    notes: list[str] = []
    t0 = time.perf_counter()
    for scope, root in roots:
        print(f'[inventory] scanning {scope}: {root}', flush=True)
        records, root_notes = scan_corpus_root(scope, root, args.workers, roster_by_id)
        all_records.extend(records)
        notes.extend(root_notes)

    flat_mods = build_flat_mod_index(all_records)
    cluster_counts = Counter(str(r.get('cluster_key') or 'unknown') for r in all_records)
    category_counts = Counter(str(r.get('category') or 'unknown') for r in all_records)
    scopes: dict[str, dict[str, Any]] = {}
    for scope, root in roots:
        recs = [r for r in all_records if r.get('source_scope') == scope]
        mods = [m for m in flat_mods if m.get('source_scope') == scope]
        scopes[scope] = {
            'root': str(root),
            'sources': len(recs),
            'mod_roots': len(mods),
            'ready_sources': sum(1 for r in recs if str(r.get('cluster_key') or '').startswith('ready:')),
        }

    summary = {
        'elapsed_s': round(time.perf_counter() - t0, 2),
        'total_sources': len(all_records),
        'mod_root_occurrences': len(flat_mods),
        'ready_sources': sum(v for k, v in cluster_counts.items() if k.startswith('ready:')),
        'attention_sources': sum(v for k, v in cluster_counts.items() if k.startswith(('blocked:', 'fail:', 'warn:'))),
        'skip_sources': sum(v for k, v in cluster_counts.items() if k.startswith('skip:')),
        'category_counts': dict(category_counts),
        'cluster_counts': dict(cluster_counts),
        'scopes': scopes,
    }
    manifest = {
        'generated_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        'roots': [{'scope': scope, 'path': str(path)} for scope, path in roots],
        'notes': notes,
        'summary': summary,
        'sources': all_records,
        'mod_roots': flat_mods,
    }

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    report = Path(args.report)
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(render_inventory_markdown(manifest), encoding='utf-8')
    print(f'[inventory] sources={len(all_records)} mod_roots={len(flat_mods)} -> {out}', flush=True)
    print(f'[inventory] report -> {report}', flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
