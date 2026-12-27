"""Build per-mod before/after data diffs for the unified EFMI corpus.

This report is intentionally data-oriented: source EFMI component/draw/texture
inventory versus conversion bindings and final re-imported EFF mesh/material/
texture outputs. It complements the visual contact sheets; it does not try to
render the source EFMI scene.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import sys
import time
import zlib
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.paths import Work, data_root  # noqa: E402
from studio.pipeline.efmi import parse_mod  # noqa: E402
from studio.viewer.package_descriptor import parse_package_ini  # noqa: E402

IMAGE_EXTS = {'.dds', '.png', '.jpg', '.jpeg', '.tga', '.bmp', '.webp'}
PREVIEW_TOKENS = ('preview', 'screenshot', 'cover', 'icon', 'logo')
DIFF_VERSION = 2


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError):
        return default


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(path)


def norm_path(path: str | Path) -> str:
    return str(path).replace('/', chr(92)).casefold()


def crc32_file(path: Path) -> str:
    """Fast content fingerprint for equality clustering inside one mod."""
    crc = 0
    size = 0
    with path.open('rb') as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b''):
            crc = zlib.crc32(chunk, crc)
            size += len(chunk)
    return f'{size:x}:{crc & 0xFFFFFFFF:08x}'


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def is_probably_texture_file(path: Path, root: Path) -> bool:
    ext = path.suffix.lower()
    if ext == '.dds':
        return True
    if ext not in IMAGE_EXTS:
        return False
    rel = path.relative_to(root).as_posix().casefold() if path.is_relative_to(root) else path.name.casefold()
    if any(tok in path.stem.casefold() for tok in PREVIEW_TOKENS):
        return False
    return 'texture' in rel or '/tex' in rel or rel.startswith('tex')


def resource_file(root: Path, filename: str | None) -> Path | None:
    if not filename:
        return None
    p = Path(filename)
    if not p.is_absolute():
        p = root / p
    return p.resolve()


def vertex_count_from_resource(root: Path, resources: dict[str, Any], resource_name: str | None) -> int | None:
    if not resource_name:
        return None
    res = resources.get(resource_name)
    if res is None or not res.filename or not res.stride:
        return None
    path = resource_file(root, res.filename)
    if path is None or not path.is_file():
        return None
    return path.stat().st_size // max(1, int(res.stride))


def build_source_semantics(group: dict[str, Any], cache_dir: Path, refresh: bool = False) -> dict[str, Any]:
    cid = group['canonical_id']
    cache_path = cache_dir / f'{cid}.json'
    if not refresh and cache_path.is_file():
        cached = read_json(cache_path)
        if isinstance(cached, dict) and cached.get('version') == DIFF_VERSION:
            return cached
    root = Path(group['mod_root'])
    out: dict[str, Any] = {
        'version': DIFF_VERSION,
        'canonical_id': cid,
        'mod_root': str(root),
        'parse_ok': False,
        'parse_error': '',
        'components': [],
        'textures': [],
        'totals': {},
    }
    try:
        parsed = parse_mod(root)
        out['parse_ok'] = True
    except Exception as exc:  # keep batch report going; parse failure itself is data
        out['parse_error'] = f'{type(exc).__name__}: {exc}'
        write_json(cache_path, out)
        return out

    texture_records: dict[str, dict[str, Any]] = {}
    referenced: dict[str, list[str]] = defaultdict(list)

    def add_texture(path: Path | None, *, declared: bool, ref: str = '') -> None:
        if path is None:
            return
        try:
            rel = path.relative_to(root).as_posix()
        except ValueError:
            rel = path.name
        key = norm_path(path)
        rec = texture_records.setdefault(key, {
            'path': rel,
            'abs_path': str(path),
            'exists': path.is_file(),
            'size': path.stat().st_size if path.is_file() else 0,
            'declared': False,
            'referenced_by': [],
            'loose_file': False,
        })
        rec['declared'] = rec['declared'] or declared
        if ref and ref not in rec['referenced_by']:
            rec['referenced_by'].append(ref)
        if ref:
            referenced[key].append(ref)

    for rname, res in parsed.resources.items():
        if not res.filename:
            continue
        path = resource_file(root, res.filename)
        if path and path.suffix.lower() in IMAGE_EXTS:
            add_texture(path, declared=True)

    components: list[dict[str, Any]] = []
    for cid_num, comp in sorted(parsed.components.items()):
        draw_tris = sum(int(d.triangle_count or 0) for d in comp.draws)
        vc = vertex_count_from_resource(root, parsed.resources, comp.resources.get('vb0'))
        if vc is None:
            commented = [d.commented_vertex_count for d in comp.draws if d.commented_vertex_count]
            vc = max(commented) if commented else None
        tex_list: list[dict[str, str]] = []
        for d in comp.draws:
            for kind, rname in sorted((d.texture_refs or {}).items()):
                res = parsed.resources.get(rname)
                path = resource_file(root, res.filename if res else None)
                if path and path.suffix.lower() in IMAGE_EXTS:
                    ref = f'C{cid_num}:{kind}'
                    add_texture(path, declared=res is not None, ref=ref)
                    tex_list.append({
                        'kind': kind,
                        'resource': rname,
                        'path': path.relative_to(root).as_posix() if path.is_relative_to(root) else path.name,
                    })
        resource_names = {
            str(slot): str(rname)
            for slot, rname in (comp.resources or {}).items()
            if rname
        }

        def slot_crc(slot: str) -> str:
            rname = resource_names.get(slot) or ''
            res = parsed.resources.get(rname)
            path = resource_file(root, res.filename if res else None)
            if path and path.is_file():
                try:
                    return crc32_file(path)
                except OSError:
                    return ''
            return ''

        components.append({
            'component': cid_num,
            'hash': comp.hash or '',
            'match_index_count': comp.match_index_count,
            'match_triangles': (comp.match_index_count or 0) // 3 if comp.match_index_count else None,
            'vertex_count': vc,
            'draw_count': len(comp.draws),
            'draw_triangles': draw_tris,
            'textures': tex_list,
            'cpu_posed': bool(comp.cpu_posed),
            'texture_only_passthrough': bool(comp.texture_only_passthrough),
            'ib_skip_only': bool(comp.ib_skip_only),
            'pass_through_count': len(comp.pass_through_conditions or []),
            'degenerate_draw_count': int(comp.degenerate_draw_count or 0),
            'resource_names': resource_names,
            'ib_crc': slot_crc('ib'),
            'pos_crc': slot_crc('vb0'),
        })

    # Add real texture files that were not declared as resources. Preview/cover
    # files are excluded so they do not look like missing conversion textures.
    declared_keys = set(texture_records)
    for path in root.rglob('*'):
        if not path.is_file() or not is_probably_texture_file(path, root):
            continue
        key = norm_path(path.resolve())
        if key in declared_keys:
            continue
        add_texture(path.resolve(), declared=False)
        texture_records[key]['loose_file'] = True

    textures = sorted(texture_records.values(), key=lambda x: x['path'])
    out['components'] = components
    out['textures'] = textures
    out['totals'] = {
        'components': len(components),
        'components_with_draws': sum(1 for c in components if c['draw_count']),
        'draws': sum(c['draw_count'] for c in components),
        'draw_triangles': sum(c['draw_triangles'] for c in components),
        'vertices': sum(int(c['vertex_count'] or 0) for c in components),
        'declared_textures': sum(1 for t in textures if t['declared']),
        'referenced_textures': sum(1 for t in textures if t['referenced_by']),
        'texture_files': len(textures),
    }
    write_json(cache_path, out)
    return out


def parse_output_package(package_dir: Path) -> dict[str, Any]:
    textures: list[dict[str, Any]] = []
    meshes: list[dict[str, Any]] = []
    materials: list[dict[str, Any]] = []
    ini_path = package_dir / 'mod.ini'
    sections = parse_package_ini(ini_path) if ini_path.is_file() else {}
    for sec, fields in sections.items():
        if sec.startswith('Texture'):
            rel = fields.get('dds') or fields.get('path') or ''
            textures.append({'section': sec, 'path': rel, 'linear': fields.get('linear', '')})
        elif sec.startswith('Mesh'):
            meshes.append({'section': sec, 'path': fields.get('path', '')})
        elif sec.startswith('Material'):
            materials.append({
                'section': sec,
                'path': fields.get('path', ''),
                'texture_slots': sorted(k for k in fields if k.startswith('texture.')),
            })
    files = [p for p in (package_dir / 'textures').glob('*.dds')] if (package_dir / 'textures').is_dir() else []
    return {
        'texture_sections': textures,
        'mesh_sections': meshes,
        'material_sections': materials,
        'texture_files': [{
            'path': p.name,
            'abs_path': str(p),
            'size': p.stat().st_size,
        } for p in sorted(files)],
    }


def component_status_rows(source: dict[str, Any], conv: dict[str, Any]) -> list[dict[str, Any]]:
    bindings_by_comp: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for b in conv.get('bindings') or []:
        try:
            bindings_by_comp[int(b.get('component'))].append(b)
        except (TypeError, ValueError):
            continue
    unmapped = {int(x) for x in (conv.get('skipped_unmapped_components') or []) if str(x).lstrip('-').isdigit()}
    unmodified_ids = set()
    for item in conv.get('skipped_unmodified_targets') or []:
        m = re.search(r'C(\d+)_', str((item or {}).get('object') or ''))
        if m:
            unmodified_ids.add(int(m.group(1)))
    rows = []
    for comp in source.get('components') or []:
        cid = int(comp['component'])
        binds = bindings_by_comp.get(cid, [])
        if binds:
            status = 'exported'
        elif cid in unmodified_ids:
            status = 'unmodified_passthrough'
        elif cid in unmapped:
            status = 'unmapped_missing'
        elif comp.get('texture_only_passthrough') or comp.get('cpu_posed') or comp.get('ib_skip_only'):
            status = 'non_geometry_passthrough'
        elif not comp.get('draw_count'):
            status = 'no_draws'
        else:
            status = 'not_exported_unclassified'
        rows.append({
            **comp,
            'status': status,
            'binding_objects': len(binds),
            'binding_vertices': sum(int(b.get('vertices') or 0) for b in binds),
            'binding_triangles': sum(int(b.get('triangles') or 0) for b in binds),
            'target_assets': sorted({str(b.get('target_asset') or '') for b in binds if b.get('target_asset')}),
            'output_materials': sorted({m for b in binds for m in (b.get('materials') or []) if m}),
        })

    # Reclassify rows whose "missing" appearance is explained by geometry
    # duplication or native redraw semantics, using content fingerprints.
    exported_sigs: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        if row['status'] == 'exported' and row.get('ib_crc'):
            exported_sigs.setdefault((row['ib_crc'], row.get('pos_crc') or ''), row)
    for row in rows:
        if row['status'] == 'unmapped_missing' and row.get('ib_crc'):
            twin = exported_sigs.get((row['ib_crc'], row.get('pos_crc') or ''))
            if twin is not None:
                row['status'] = 'duplicate_geometry_alias'
                row['twin_component'] = twin['component']
                continue
            ib_only = next(
                (r for r in rows
                 if r['status'] in ('exported', 'duplicate_geometry_alias')
                 and r.get('ib_crc') and r.get('ib_crc') == row.get('ib_crc')),
                None,
            )
            if ib_only is not None:
                row['ib_twin_component'] = ib_only['component']
        if row['status'] == 'not_exported_unclassified':
            resnames = row.get('resource_names') or {}
            ib_name = str(resnames.get('ib') or '')
            if not resnames:
                row['status'] = 'native_geometry_redraw'
                row['redraw_kind'] = 'plain_native_draw'
            elif ib_name.startswith('ResourceNative'):
                row['status'] = 'native_geometry_redraw'
                row['redraw_kind'] = 'native_index_buffer'
            elif 'vb0' not in resnames:
                row['status'] = 'native_geometry_redraw'
                row['redraw_kind'] = 'native_position_stream'
    return rows


def diff_textures(source: dict[str, Any], conv: dict[str, Any], package: dict[str, Any], mod_root: Path, comp_status: dict[int, str] | None = None) -> dict[str, Any]:
    out_files = package.get('texture_files') or []
    out_hash: dict[str, list[dict[str, Any]]] = defaultdict(list)
    out_sizes = {o.get('size') for o in out_files}
    for rec in out_files:
        try:
            rec['sha256'] = sha256_file(Path(rec['abs_path']))
            out_hash[rec['sha256']].append(rec)
        except OSError:
            rec['sha256'] = ''

    transcodes = conv.get('transcoded_dds') or []
    transcoded_source_keys = {norm_path(x.get('source') or '') for x in transcodes if x.get('source')}
    cache_hashes: dict[str, str] = {}
    for x in transcodes:
        cache = Path(x.get('output') or '')
        if cache.is_file():
            try:
                cache_hashes[norm_path(x.get('source') or '')] = sha256_file(cache)
            except OSError:
                pass

    consumed_source_keys = set()
    transformed_cache_hashes = set()
    root_resolved = mod_root.resolve()
    for row in conv.get('material_assignments') or []:
        for _slot, raw in (row.get('texture_overrides') or {}).items():
            if not raw:
                continue
            p = Path(raw)
            try:
                resolved = p.resolve()
                resolved.relative_to(root_resolved)
                consumed_source_keys.add(norm_path(resolved))
            except (ValueError, OSError):
                if p.is_file():
                    try:
                        transformed_cache_hashes.add(sha256_file(p))
                    except OSError:
                        pass

    source_hashes: dict[str, dict[str, Any]] = {}
    source_rows = []
    counts = Counter()
    for tex in source.get('textures') or []:
        key = norm_path(tex.get('abs_path') or '')
        digest = ''
        path = Path(tex.get('abs_path') or '')
        if path.is_file() and tex.get('size') in out_sizes:
            try:
                digest = sha256_file(path)
                source_hashes[digest] = tex
            except OSError:
                pass
        exact = bool(digest and digest in out_hash)
        transcoded = key in transcoded_source_keys and cache_hashes.get(key) in out_hash
        consumed = key in consumed_source_keys
        if exact:
            status = 'exported_exact'
        elif transcoded:
            status = 'exported_transcoded'
        elif consumed:
            status = 'consumed_transformed_or_unresolved'
        elif tex.get('referenced_by'):
            # Split the raw "mentioned in the INI but not exported" bucket by
            # who references the texture. Final-material usage is already
            # captured by consumed_source_keys above, so anything left here
            # was not consumed by an exported material.
            ref_comps = set()
            for ref in tex.get('referenced_by') or []:
                m = re.match(r'C(\d+):', str(ref))
                if m:
                    ref_comps.add(int(m.group(1)))
            statuses = {((comp_status or {}).get(c) or 'unknown') for c in ref_comps}
            if ref_comps and statuses <= {'unmapped_missing', 'not_exported_unclassified', 'no_draws', 'duplicate_geometry_alias'}:
                # Only referenced by geometry that never made it into the
                # output (or by a duplicate whose exported twin carries the
                # same materials); the texture miss is a cascade of the
                # component miss, not an independent texture defect.
                status = 'unexported_component_reference'
            else:
                # Referenced from exported/passthrough geometry but not part
                # of any final material override: a conditional branch that
                # was not taken, or a slot the material model does not carry.
                status = 'unused_branch_reference'
        elif tex.get('declared'):
            status = 'declared_not_exported'
        else:
            status = 'loose_not_exported'
        counts[status] += 1
        source_rows.append({
            'path': tex.get('path'),
            'size': tex.get('size') or 0,
            'declared': bool(tex.get('declared')),
            'referenced_by': tex.get('referenced_by') or [],
            'loose_file': bool(tex.get('loose_file')),
            'status': status,
            'exact_outputs': [x['path'] for x in out_hash.get(digest, [])] if digest else [],
        })

    out_rows = []
    out_counts = Counter()
    transcode_hash_set = set(cache_hashes.values())
    for rec in out_files:
        digest = rec.get('sha256') or ''
        if digest in source_hashes:
            cls = 'exact_source_copy'
        elif digest in transcode_hash_set:
            cls = 'transcoded_source_copy'
        elif digest in transformed_cache_hashes:
            cls = 'generated_or_transformed_copy'
        else:
            cls = 'generated_or_unknown'
        out_counts[cls] += 1
        out_rows.append({'path': rec['path'], 'size': rec['size'], 'classification': cls})

    return {
        'source_counts': dict(counts),
        'output_counts': dict(out_counts),
        'source_textures': source_rows,
        'output_textures': out_rows,
        'transcoded_count': len(transcodes),
    }


def audit_object_rows(stats: dict[str, Any], key: str) -> list[dict[str, Any]]:
    path = Path(((stats.get(key) or {}).get('path')) or '')
    data = read_json(path, {}) if path.is_file() else {}
    return data.get('objects') or []


def build_entry(group: dict[str, Any], qe: dict[str, Any], source: dict[str, Any]) -> dict[str, Any]:
    conv_result = qe.get('conversion') or {}
    report_path = Path((qe.get('validation', {}).get('stats') or {}).get('conversion_report') or '')
    conv = read_json(report_path, {}) if report_path.is_file() else {}
    package_dir = Path(conv_result.get('out_dir') or '')
    package = parse_output_package(package_dir) if package_dir.is_dir() else {'texture_files': [], 'texture_sections': [], 'mesh_sections': [], 'material_sections': []}
    comp_rows = component_status_rows(source, conv)
    comp_status = {int(r['component']): str(r['status']) for r in comp_rows}
    texture_diff = diff_textures(source, conv, package, Path(group['mod_root']), comp_status)
    stats = qe.get('validation', {}).get('stats') or {}
    imp = stats.get('import_audit') or {}
    geom = stats.get('geometry_audit') or {}
    import_rows = audit_object_rows(stats, 'import_audit')
    geom_rows = {str(r.get('name') or ''): r for r in audit_object_rows(stats, 'geometry_audit')}
    output_mesh_rows = []
    for row in import_rows:
        grow = geom_rows.get(str(row.get('name') or ''), {})
        output_mesh_rows.append({
            'name': row.get('name'),
            'vertices': row.get('vertices') or 0,
            'triangles': row.get('triangles') or 0,
            'target_asset': row.get('eiem_target_asset') or grow.get('target_asset') or '',
            'materials': row.get('materials') or [],
            'vertex_groups': row.get('vertex_groups') or 0,
            'hide_render': bool(row.get('hide_render')),
            'bad_or_huge_vertices': grow.get('bad_or_huge_vertices') or 0,
            'huge_edge_tris': grow.get('huge_edge_tris') or 0,
            'max_edge_len': grow.get('max_edge_len') or 0,
        })
    src_tot = dict(source.get('totals') or {})
    unknown_vertex_components = sum(
        1 for row in comp_rows
        if int(row.get('draw_count') or 0) > 0 and row.get('vertex_count') is None
    )
    src_tot['vertices_unknown_components'] = unknown_vertex_components
    src_tot['vertices_incomplete'] = bool(unknown_vertex_components)
    binding_vertices = int(stats.get('binding_vertices') or 0)
    binding_tris = int(stats.get('binding_triangles') or 0)
    source_tris = int(src_tot.get('draw_triangles') or 0)
    source_vertices = int(src_tot.get('vertices') or 0)
    output_vertices = int(imp.get('vertices') or 0)
    output_tris = int(imp.get('triangles') or 0)
    notes = []
    if binding_tris == output_tris:
        notes.append('binding 三角形数与 EFF reimport 三角形数一致')
    if output_vertices > binding_vertices:
        notes.append('EFF reimport 顶点数高于绑定顶点数，通常是法线/UV/材质 seam split，不能按 1:1 顶点数判丢失')
    if source_tris > binding_tris:
        notes.append('源 draw 三角形未全部进入绑定，需看 unmapped/unmodified/passthrough/条件变体行')
    if binding_tris > source_tris:
        notes.append('绑定三角形高于源 draw 总数，通常是条件变体或 multi-pass 展开')
    mats = conv.get('material_assignments') or []
    return {
        'canonical_id': group['canonical_id'],
        'character_id': group.get('character_id') or '',
        'conversion_status': conv_result.get('status'),
        'validation_verdict': qe.get('validation', {}).get('verdict'),
        'source': src_tot,
        'binding': {
            'objects': len(conv.get('bindings') or []),
            'vertices': binding_vertices,
            'triangles': binding_tris,
        },
        'output': {
            'mesh_objects': imp.get('objects') or 0,
            'vertices': output_vertices,
            'triangles': output_tris,
            'mesh_files': len(package.get('mesh_sections') or []),
            'material_files': len(package.get('material_sections') or []),
            'texture_files': len(package.get('texture_files') or []),
            'bad_or_huge_vertices': geom.get('bad_or_huge_vertices') or 0,
            'huge_edge_tris': geom.get('huge_edge_tris') or 0,
        },
        'ratios': {
            'binding_triangles_per_source': round(binding_tris / source_tris, 4) if source_tris else None,
            'output_triangles_per_binding': round(output_tris / binding_tris, 4) if binding_tris else None,
            'output_vertices_per_binding': round(output_vertices / binding_vertices, 4) if binding_vertices else None,
            'source_vertices': source_vertices,
            'source_vertices_incomplete': bool(src_tot.get('vertices_incomplete')),
            'source_vertices_unknown_components': unknown_vertex_components,
        },
        'notes': notes,
        'component_rows': comp_rows,
        'output_mesh_rows': output_mesh_rows,
        'component_status_counts': dict(Counter(r['status'] for r in comp_rows)),
        'materials': {
            'assignment_count': len(mats),
            'unique_source_materials': len({r.get('source_material') for r in mats if r.get('source_material')}),
            'unique_exported_materials': len({r.get('exported_material') for r in mats if r.get('exported_material')}),
            'texture_override_slots': sum(len(r.get('texture_overrides') or {}) for r in mats),
            'warnings': [w for r in mats for w in (r.get('warnings') or [])],
            'rows': mats,
        },
        'textures': texture_diff,
        'degenerate_triangles_repaired': conv.get('degenerate_triangles_repaired') or [],
        'skipped_unmodified_targets': conv.get('skipped_unmodified_targets') or [],
        'hidden_targets': conv.get('hidden_targets') or [],
        'conversion_report': str(report_path),
    }


def render_markdown(report: dict[str, Any], path: Path) -> None:
    t = report['totals']
    lines = [
        '# EFMI 转换前后顶点 / 贴图 / Mesh 数据差异报告',
        '',
        f"生成时间：{report['generated_at']}",
        '',
        f"- 模组：{t['mods']}；成功 diff：{t['ok']}；失败/不可 diff：{t['failed']}",
        f"- 组件状态：{json.dumps(t['component_status_counts'], ensure_ascii=False)}",
        f"- 源贴图状态：{json.dumps(t['texture_source_status_counts'], ensure_ascii=False)}",
        f"- 输出贴图分类：{json.dumps(t['texture_output_class_counts'], ensure_ascii=False)}",
        '',
        '解释：binding 顶点接近源 authored 顶点；EFF reimport 顶点经常更高，因为导出格式会按法线/UV/材质 seam 拆角。源顶点带 `~` 表示至少一个组件由运行时 copy/生成顶点流，静态 authored 顶点数不完整。三角形差异需要结合 unmapped、unmodified passthrough、条件变体和 multi-pass 展开解释；`not_exported_unclassified` 是启发式待查分类，不直接等同真实缺失。',
        '',
        '组件状态口径：',
        '',
        '- `exported`：组件已绑定导出到 EFF。',
        '- `duplicate_geometry_alias`：未单独导出，但 IB+Position 文件内容与某个已导出组件完全一致（作者把同一几何复制进多个 LOD/hash 入口），EFF 侧由孪生组件覆盖全部 LOD，属于预期行为而非丢失；`twin_component` 字段给出孪生组件号。',
        '- `native_geometry_redraw`：组件没有自定义几何（无资源、native index buffer、或仅贴图/混合流覆盖而位置流是原生 CPU 数据），本身就没有可导出的 mesh，属于预期行为；`redraw_kind` 区分 `plain_native_draw` / `native_index_buffer` / `native_position_stream`。',
        '- `unmapped_missing`：有自定义几何但没找到官方目标也没导出，是真正需要人工审计的候选；`ib_twin_component` 存在时说明 IB 与已导出组件一致但顶点流不同，可能只是 UV/法线变体。',
        '- `unmodified_passthrough` / `non_geometry_passthrough` / `no_draws`：原本就不产生替换几何。',
        '',
        '贴图状态口径：',
        '',
        '- `exported_exact` / `exported_transcoded`：源贴图原样或转码后进入输出包。',
        '- `consumed_transformed_or_unresolved`：被最终材质引用且经变换消耗（通道重排/合成），按引用关系确认未丢失。',
        '- `unexported_component_reference`：仅被未导出组件引用，属于组件缺失的级联结果，不是独立贴图缺陷。',
        '- `unused_branch_reference`：在 INI draw 里被引用，但未进入任何最终材质 override——未启用的条件分支或材质模型不承载的高级槽位，不等于最终缺失。',
        '- `declared_not_exported` / `loose_not_exported`：声明/散置但没有任何 draw 引用，通常是未使用变体或预览素材。',
        '- 真正危险的 `final_material_missing`（最终材质要用但文件缺失）在当前实现下会表现为 `consumed_transformed_or_unresolved` 之外的矛盾状态；本报告口径下最终材质引用的贴图必定已被复制或变换消耗，若出现引用且无任何输出文件需人工核查。',
        '',
        '| 模组 | 组件 exported/unmapped/pass | 源顶点→绑定→输出 | 源三角形→绑定→输出 | 材质 源/出 | 贴图 exact/trans/notexp | 状态 |',
        '| --- | --- | --- | --- | --- | --- | --- |',
    ]
    for e in report['entries']:
        if e.get('error'):
            lines.append(f"| `{e['canonical_id']}` | - | - | - | - | - | conversion failed |")
            continue
        cs = Counter(e.get('component_status_counts') or {})
        ts = Counter((e.get('textures') or {}).get('source_counts') or {})
        notexp = ts.get('referenced_not_exported', 0) + ts.get('unexported_component_reference', 0) + ts.get('unused_branch_reference', 0) + ts.get('declared_not_exported', 0)
        ratios = e.get('ratios') or {}
        src_v = str(ratios.get('source_vertices'))
        if ratios.get('source_vertices_incomplete'):
            src_v = '~' + src_v
        lines.append(
            f"| `{e['canonical_id']}` | {cs.get('exported',0)}/{cs.get('unmapped_missing',0)}/{cs.get('unmodified_passthrough',0)+cs.get('non_geometry_passthrough',0)} | "
            f"{src_v}→{(e.get('binding') or {}).get('vertices')}→{(e.get('output') or {}).get('vertices')} | "
            f"{(e.get('source') or {}).get('draw_triangles')}→{(e.get('binding') or {}).get('triangles')}→{(e.get('output') or {}).get('triangles')} | "
            f"{(e.get('materials') or {}).get('unique_source_materials')}/{(e.get('materials') or {}).get('unique_exported_materials')} | "
            f"{ts.get('exported_exact',0)}/{ts.get('exported_transcoded',0)}/{notexp} | {e.get('validation_verdict')} |"
        )
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--run-root', default=str(data_root() / Work.FULL_CORPUS))
    ap.add_argument('--only', default='')
    ap.add_argument('--refresh-source', action='store_true')
    args = ap.parse_args(argv)
    run_root = Path(args.run_root)
    plan = read_json(run_root / 'plan.json', {}) or {}
    quant = read_json(run_root / 'quantitative-report.json', {}) or {}
    q_by_id = {e['canonical_id']: e for e in quant.get('entries') or []}
    only = [x.casefold() for x in args.only.split(',') if x.strip()]
    entries = []
    source_cache = run_root / 'source-semantics'
    groups = []
    for group in plan.get('groups') or []:
        if only and not any(x in group['canonical_id'].casefold() or x in (group.get('source_name') or '').casefold() for x in only):
            continue
        groups.append(group)
    for idx, group in enumerate(groups, 1):
        qe = q_by_id.get(group['canonical_id'])
        if not qe or (qe.get('conversion') or {}).get('status') != 'ok':
            entries.append({
                'canonical_id': group['canonical_id'],
                'conversion_status': ((qe or {}).get('conversion') or {}).get('status', 'missing'),
                'error': 'conversion not successful; no before/after output diff',
            })
            continue
        source = build_source_semantics(group, source_cache, refresh=args.refresh_source)
        entries.append(build_entry(group, qe, source))
        if idx % 25 == 0 or idx == len(groups):
            print(f'[diff] {idx}/{len(groups)}', flush=True)
    ok_entries = [e for e in entries if not e.get('error')]
    comp_counts = Counter()
    tex_src_counts = Counter()
    tex_out_counts = Counter()
    for e in ok_entries:
        comp_counts.update(e.get('component_status_counts') or {})
        tex_src_counts.update((e.get('textures') or {}).get('source_counts') or {})
        tex_out_counts.update((e.get('textures') or {}).get('output_counts') or {})
    report = {
        'generated_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        'totals': {
            'mods': len(entries),
            'ok': len(ok_entries),
            'failed': len(entries) - len(ok_entries),
            'component_status_counts': dict(comp_counts),
            'texture_source_status_counts': dict(tex_src_counts),
            'texture_output_class_counts': dict(tex_out_counts),
        },
        'entries': entries,
    }
    write_json(run_root / 'before-after-diff.json', report)
    render_markdown(report, run_root / 'before-after-diff.md')
    print(f"[diff] ok={len(ok_entries)} failed={len(entries)-len(ok_entries)} components={dict(comp_counts)} textures={dict(tex_src_counts)}", flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
