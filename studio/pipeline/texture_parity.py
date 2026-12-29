"""Trace static EFMI draw textures to actual EFF Part bindings, after package optimization."""
from __future__ import annotations

from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from hashlib import file_digest
from pathlib import Path
from struct import error as StructError
import threading

from studio.pipeline.efmi.dds_files import dds_dxgi_format, resolve_case_folded
from studio.pipeline.efmi.material_decisions import decode_material_decision
from studio.pipeline.efmi.material_slots import texture_slots
from studio.pipeline.efmi.resources import resource_path


def _local(root, path):
    path = path.resolve()
    if not path.is_relative_to(root):
        return None
    found = resolve_case_folded(path)
    return found if found and found.resolve().is_relative_to(root) else None


def _comparator(known_digests=None):
    # Cache only digests and small previews for the duration of one export.
    digest_cache: dict[Path, bytes] = dict(known_digests) if known_digests else {}
    pixels_cache: dict[Path, tuple] = {}
    compare_cache: dict[tuple[Path | None, Path | None], dict] = {}
    digest_locks: dict[Path, threading.Lock] = {}
    pixels_locks: dict[Path, threading.Lock] = {}
    meta_lock = threading.Lock()

    def _get_lock(table, key):
        with meta_lock:
            lock = table.get(key)
            if lock is None:
                lock = threading.Lock()
                table[key] = lock
            return lock

    def digest(path):
        with meta_lock:
            cached = digest_cache.get(path)
        if cached is not None:
            return cached
        with _get_lock(digest_locks, path):
            with meta_lock:
                cached = digest_cache.get(path)
            if cached is not None:
                return cached
            with path.open('rb') as stream:
                val = file_digest(stream, 'sha256').digest()
            with meta_lock:
                digest_cache[path] = val
            return val

    def pixels(path):
        with meta_lock:
            cached = pixels_cache.get(path)
        if cached is not None:
            return cached
        with _get_lock(pixels_locks, path):
            with meta_lock:
                cached = pixels_cache.get(path)
            if cached is not None:
                return cached
            from PIL import Image
            from hashlib import sha256
            try:
                opened = Image.open(path, formats=('DDS', 'PNG', 'TGA', 'JPEG', 'BMP'))
            except Image.DecompressionBombError as exc:
                raise ValueError('image exceeds decode budget') from exc
            with opened as image:
                if image.width * image.height > 4096 ** 2:
                    raise ValueError('image exceeds decode budget')
                rgba = image.convert('RGBA')
                # Resize channels independently: RGB in transparent data maps is significant.
                preview = Image.merge('RGBA', [band.resize((128, 128), Image.Resampling.BOX)
                                               for band in rgba.split()])
                val = (image.size, sha256(rgba.tobytes()).digest(), preview)
            with meta_lock:
                pixels_cache[path] = val
            return val

    def compare(src, dst):
        key = (src, dst)
        with meta_lock:
            cached = compare_cache.get(key)
        if cached is not None:
            return cached
        if not src or not dst:
            result = {'result': 'missing_source' if not src else 'missing_dds'}
        else:
            try:
                src_size = src.stat().st_size
                dst_size = dst.stat().st_size
                if max(src_size, dst_size) > 128 << 20:
                    result = {'result': 'unverified', 'reason': 'file exceeds budget'}
                else:
                    info = {'dxgi': [dds_dxgi_format(src), dds_dxgi_format(dst)]}
                    if src_size == dst_size and digest(src) == digest(dst):
                        result = dict(info, result='identical')
                    else:
                        from PIL import ImageChops, ImageStat
                        a, ah, ap = pixels(src)
                        b, bh, bp = pixels(dst)
                        if a == b and ah == bh:
                            result = dict(info, result='same_pixels', sizes=[a, b])
                        else:
                            diff = ImageStat.Stat(ImageChops.difference(ap, bp))
                            result = dict(info, result='changed', sizes=[a, b],
                                          mean_abs_rgba=[round(v, 3) for v in diff.mean],
                                          max_abs_rgba=[hi for lo, hi in diff.extrema])
            except (OSError, ValueError, SyntaxError, NotImplementedError, ImportError, StructError) as exc:
                result = {'result': 'unverified', 'reason': str(exc)[:120]}
        with meta_lock:
            compare_cache[key] = result
        return result

    return compare


def assignment_part(row, sections):
    from studio.cli.analyze import part_identities
    if not row.get('object'):
        return None
    suffix = f"_mat{row['material_slot']}" if row.get('material_slot') else ''
    names = {'Part' + key + suffix for key in part_identities(row['object'])}
    matches = [name for name in names if name in sections]
    return next(iter(matches)) if len(matches) == 1 else None


def _bindings(parsed, sections, report):
    from studio.cli.analyze import draw_key_map, resolve_part_candidates, source_draw_identities
    parts = defaultdict(dict)
    for row in report.get('material_assignments', []):
        part = assignment_part(row, sections)
        if part and row.get('source_index') is not None:
            parts[row['component'], row['source_index']][part] = row
    if not report:
        meshes = {k: v.get('mesh', '') for k, v in sections.items() if k.startswith('Part')}
        identities = source_draw_identities(parsed)
        by_name = {identities[key]: pair for pair, key in draw_key_map(parsed).items()}
        for part, candidates in resolve_part_candidates(meshes, parsed, meshes).items():
            if len(candidates) == 1 and (pair := by_name.get(next(iter(candidates)))) is not None:
                parts[pair][part] = {}
    return parts


def check_texture_parity(
    source: Path,
    package: Path,
    parsed,
    report=None,
    *,
    lod_duplicates=(),
    known_digests=None,
):
    from studio.cli.analyze import parse_export_ini
    ini = package / 'mod.ini'
    if not ini.is_file():
        ini = package / 'mod.ini.off'
    if not parsed or not source or not ini.is_file():
        return {'status': 'skip', 'reason': 'no EFMI or package'}
    source, package = source.resolve(), package.resolve()
    sections = parse_export_ini(ini)['sections']
    report = report or {}
    parts = _bindings(parsed, sections, report)
    filtered = {item['component'] for item in report.get('filtered_lod_components', [])}
    compare = _comparator(known_digests=known_digests)
    checks = []
    # Collect comparison pairs upfront so unique texture comparisons run in parallel
    # while keeping exact output order.
    pending_slots = []
    pending_content = []
    unique_pairs: dict[tuple[Path | None, Path | None], None] = {}
    local_cache: dict[tuple[Path, Path], Path | None] = {}

    def local_cached(root: Path, path: Path) -> Path | None:
        key = (root, path)
        if key not in local_cache:
            local_cache[key] = _local(root, path)
        return local_cache[key]

    for row in report.get('material_assignments', []):
        cid, idx = row.get('component'), row.get('source_index')
        if (cid not in filtered and parts.get((cid, idx)) and row.get('bound_resources')
                and not assignment_part(row, sections)):
            checks.append(dict(component=cid, source_index=idx, result='unmatched_pass',
                               object=row.get('object'), resources=row['bound_resources']))
    work_items = []
    for cid, comp in parsed.components.items():
        if cid in filtered:
            continue
        for idx, draw in enumerate(comp.draws):
            refs = {**comp.texture_refs, **draw.texture_refs}
            matches = parts.get((cid, idx))
            if not matches and refs and cid not in lod_duplicates:
                work_items.append(('literal', dict(component=cid, source_index=idx, result='unmatched_draw', resources=refs)))
            for part, row in (matches or {}).items():
                mid = sections[part].get('material')
                mat = sections.get(mid, {})
                bound = row.get('bound_resources') or {}
                decision = decode_material_decision(row.get('material_decision'))
                bakes = {r.target_slot: r.op for r in decision.bake_recipes} if decision else {}
                # Include explicitly added bindings without hiding any original resource.
                expected = dict(refs)
                expected.update({slot: name for slot, name in bound.items() if name not in refs.values()})
                for kind, name in expected.items():
                    record = dict(component=cid, source_index=idx, part=part, material=mid,
                                  kind=kind, resource=name)
                    slots = texture_slots(kind) or tuple(k for k, v in bound.items() if v == name)
                    res = parsed.resources.get(name)
                    src = local_cached(source, resource_path(source, res)) if res and res.normalized_filename else None
                    candidates = None
                    if not slots and src:
                        # A generic mask has no universal shader slot. Recover only a unique
                        # content match (old reports and standalone analysis lack binding IDs).
                        candidates = []
                        for k, tid in mat.items():
                            if k.startswith('texture.') and (rel := sections.get(tid, {}).get('dds')):
                                dst = local_cached(package, package / rel)
                                candidates.append((k[8:], src, dst))
                                unique_pairs[(src, dst)] = None
                        pending_content.append((len(work_items), record, slots, mat, src, candidates, kind, draw, bakes))
                        work_items.append(('content', None))
                        continue
                    slot = next((k for k in slots if mat.get('texture.' + k)), None)
                    if not slot:
                        work_items.append(('literal', dict(record, result='missing_slot' if slots else 'unmapped',
                                                           expected_slots=slots, available_slots=[k[8:] for k in mat if k.startswith('texture.')])))
                        continue
                    texture = sections.get(mat['texture.' + slot], {})
                    dds = texture.get('dds', '')
                    dst = local_cached(package, package / dds)
                    unique_pairs[(src, dst)] = None
                    pending_slots.append((len(work_items), record, slot, texture, dds, src, dst, kind, draw, bakes))
                    work_items.append(('slot', None))

    pairs_list = list(unique_pairs)
    if len(pairs_list) >= 2:
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(compare, src, dst) for src, dst in pairs_list]
            for fut in futures:
                fut.result()
    elif pairs_list:
        compare(*pairs_list[0])

    def _finalize_slot(record, slot, texture, dds, src, dst, kind, draw, bakes):
        delta = compare(src, dst)
        record.update(slot=slot, dds=dds, linear=texture.get('linear'), **delta)
        # Only compare unambiguous DX10 declarations. A shader may override the view.
        dxgi = delta.get('dxgi', [None])[0]
        if dxgi in (28, 29, 71, 72, 74, 75, 77, 78, 87, 88, 91, 93, 98, 99):
            srgb = dxgi in (29, 72, 75, 78, 91, 93, 99)
            if record['linear'] == str(srgb).lower():
                record['colorspace_review'] = True
        if delta['result'] == 'changed':
            if slot in bakes or (kind == 'Diffuse' and (draw.ttl or draw.cutout_refs)) or any(
                kind in arm for arm in draw.color_bindings.values()
            ):
                record['result'] = 'variant_or_bake'
                record['operation'] = bakes.get(slot, 'conditional')
        return record

    for pos, record, slot, texture, dds, src, dst, kind, draw, bakes in pending_slots:
        work_items[pos] = ('literal', _finalize_slot(record, slot, texture, dds, src, dst, kind, draw, bakes))

    for pos, record, slots, mat, src, candidates, kind, draw, bakes in pending_content:
        found = [
            slot_name
            for slot_name, c_src, c_dst in candidates
            if compare(c_src, c_dst)['result'] in ('identical', 'same_pixels')
        ]
        if len(found) == 1:
            slots = tuple(found)
            record['slot_evidence'] = 'content_only'
        slot = next((k for k in slots if mat.get('texture.' + k)), None)
        if not slot:
            work_items[pos] = ('literal', dict(record, result='missing_slot' if slots else 'unmapped',
                                               expected_slots=slots, available_slots=[k[8:] for k in mat if k.startswith('texture.')]))
            continue
        texture = sections.get(mat['texture.' + slot], {})
        dds = texture.get('dds', '')
        dst = local_cached(package, package / dds)
        work_items[pos] = ('literal', _finalize_slot(record, slot, texture, dds, src, dst, kind, draw, bakes))

    checks.extend(item for _, item in work_items)
    counts = Counter(c['result'] for c in checks)
    issues = [c for c in checks if c.get('colorspace_review')
              or c['result'] not in ('identical', 'same_pixels', 'variant_or_bake')]
    return {'status': 'warn' if issues else 'ok' if checks else 'skip', 'counts': dict(counts),
            'issue_count': len(issues), 'issues': issues[:24], 'checks': checks}


def parity_summary(report):
    audit = (report or {}).get('texture_parity') or {}
    return {k: audit[k] for k in ('status', 'counts', 'issue_count', 'issues', 'reason') if k in audit}
