"""Trace static EFMI draw textures to actual EFF Part bindings, after package optimization."""
from __future__ import annotations

from collections import Counter, defaultdict
from functools import lru_cache
from hashlib import file_digest
from pathlib import Path
from struct import error as StructError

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


def _comparator():
    # Cache only digests and small previews for the duration of one export.
    @lru_cache(maxsize=1024)
    def digest(path):
        with path.open('rb') as stream:
            return file_digest(stream, 'sha256').digest()

    @lru_cache(maxsize=128)
    def pixels(path):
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
            return image.size, sha256(rgba.tobytes()).digest(), preview

    @lru_cache(maxsize=1024)
    def compare(src, dst):
        if not src or not dst:
            return {'result': 'missing_source' if not src else 'missing_dds'}
        try:
            src_size = src.stat().st_size
            dst_size = dst.stat().st_size
            if max(src_size, dst_size) > 128 << 20:
                return {'result': 'unverified', 'reason': 'file exceeds budget'}
            info = {'dxgi': [dds_dxgi_format(src), dds_dxgi_format(dst)]}
            if src_size == dst_size and digest(src) == digest(dst):
                return dict(info, result='identical')
            from PIL import ImageChops, ImageStat
            a, ah, ap = pixels(src)
            b, bh, bp = pixels(dst)
            if a == b and ah == bh:
                return dict(info, result='same_pixels', sizes=[a, b])
            diff = ImageStat.Stat(ImageChops.difference(ap, bp))
            return dict(info, result='changed', sizes=[a, b],
                        mean_abs_rgba=[round(v, 3) for v in diff.mean],
                        max_abs_rgba=[hi for lo, hi in diff.extrema])
        except (OSError, ValueError, SyntaxError, NotImplementedError, ImportError, StructError) as exc:
            return {'result': 'unverified', 'reason': str(exc)[:120]}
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


def check_texture_parity(source: Path, package: Path, parsed, report=None, *, lod_duplicates=()):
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
    compare = _comparator()
    checks = []
    for row in report.get('material_assignments', []):
        cid, idx = row.get('component'), row.get('source_index')
        if (cid not in filtered and parts.get((cid, idx)) and row.get('bound_resources')
                and not assignment_part(row, sections)):
            checks.append(dict(component=cid, source_index=idx, result='unmatched_pass',
                               object=row.get('object'), resources=row['bound_resources']))
    for cid, comp in parsed.components.items():
        if cid in filtered:
            continue
        for idx, draw in enumerate(comp.draws):
            refs = {**comp.texture_refs, **draw.texture_refs}
            matches = parts.get((cid, idx))
            if not matches and refs and cid not in lod_duplicates:
                checks.append(dict(component=cid, source_index=idx, result='unmatched_draw', resources=refs))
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
                    src = _local(source, resource_path(source, res)) if res and res.normalized_filename else None
                    if not slots and src:
                        # A generic mask has no universal shader slot. Recover only a unique
                        # content match (old reports and standalone analysis lack binding IDs).
                        found = [k[8:] for k, tid in mat.items() if k.startswith('texture.')
                                 and (rel := sections.get(tid, {}).get('dds'))
                                 and compare(src, _local(package, package / rel))['result']
                                 in ('identical', 'same_pixels')]
                        if len(found) == 1:
                            slots = tuple(found)
                            record['slot_evidence'] = 'content_only'
                    slot = next((k for k in slots if mat.get('texture.' + k)), None)
                    if not slot:
                        checks.append(dict(record, result='missing_slot' if slots else 'unmapped',
                                           expected_slots=slots, available_slots=[k[8:] for k in mat if k.startswith('texture.')]))
                        continue
                    texture = sections.get(mat['texture.' + slot], {})
                    dds = texture.get('dds', '')
                    delta = compare(src, _local(package, package / dds))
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
                    checks.append(record)
    counts = Counter(c['result'] for c in checks)
    issues = [c for c in checks if c.get('colorspace_review')
              or c['result'] not in ('identical', 'same_pixels', 'variant_or_bake')]
    return {'status': 'warn' if issues else 'ok' if checks else 'skip', 'counts': dict(counts),
            'issue_count': len(issues), 'issues': issues[:24], 'checks': checks}


def parity_summary(report):
    audit = (report or {}).get('texture_parity') or {}
    return {k: audit[k] for k in ('status', 'counts', 'issue_count', 'issues', 'reason') if k in audit}
