"""Offline BEM audit suite (parallel to studio/pipeline/blender/audits/).

1. ``validate_bem_manifest``: Manifest numeric/nesting validation (allowing finite
   floats inside ``prop_offsets``, ``material_overrides``, ``floats``, ``colors``,
   ``vectors``, ``translation``, and ``drivers``, matching upstream ``bem_v1.py:146``)
   plus BEM 1.6 ``prop_offsets`` and ``skeletons`` sanity validation.
2. ``audit_bem_package``: Header/manifest/payload integrity + vertex/index bounds +
   skin weight sum tolerance (65535 ± 655) + palette donor verification + BEM 1.6 checks.
3. ``audit_catalog_vs_eff``: Cross-check BEM catalog ``bone_names`` order against an
   official AnimeStudio-exported ``*_postmodel.eff`` package.

CLI usage::
    python -m studio.ecosystems.bem.audits --bem <out.bem> [--eff-source <chr_postmodel.eff>]
"""
from __future__ import annotations

import argparse
import json
import math
import struct
from pathlib import Path
from typing import Any

import numpy as np

from studio.ecosystems.bem.reader import read_bem_manifest, read_bem_payloads

_SKIN12_DTYPE = np.dtype([('w', '<u2', (4,)), ('b', 'u1', (4,))])

# Matches upstream Better-Endfield tools/CustomModel/bem_v1.py:146
MANIFEST_FLOAT_ALLOWED_KEYS = frozenset({
    'material_overrides',
    'floats',
    'colors',
    'vectors',
    'translation',
    'prop_offsets',
    'drivers',
})

_BEM16_TRS_BYTES = 40
_BEM16_MATRIX_BYTES = 64
_BEM16_MAX_NODES = 65536
_BEM16_F32_MAX = 3.4028234663852886e38


def _is_valid_bem_path(value: Any) -> bool:
    if not isinstance(value, str) or not value:
        return False
    if '\\' in value or ':' in value or '\0' in value or value.startswith('/') or value.endswith('/'):
        return False
    return all(part not in ('', '.', '..') for part in value.split('/'))


def _payload_len(payload_lengths: list[int] | dict[int, int] | None, pid: int) -> int | None:
    if payload_lengths is None:
        return None
    if isinstance(payload_lengths, dict):
        return payload_lengths.get(pid)
    if 0 <= pid < len(payload_lengths):
        return payload_lengths[pid]
    return None


def _validate_prop_offsets(target: dict[str, Any], declared: set[str], errors: list[str]) -> None:
    if 'prop_offsets' not in target:
        return
    if 'prop-offsets-v1' not in declared:
        errors.append('target.prop_offsets requires required_capabilities to include prop-offsets-v1')
    offsets = target['prop_offsets']
    if not isinstance(offsets, dict) or not offsets:
        errors.append('target.prop_offsets must be a non-empty object')
        return

    if 'resources' in target and isinstance(target['resources'], list):
        resource_ids = {str(r.get('id') or '') for r in target['resources'] if isinstance(r, dict) and r.get('id')}
    else:
        resource_ids = {
            str(target[k])
            for k in ('world_resource', 'ui_resource')
            if isinstance(target.get(k), str) and target.get(k)
        }
    if resource_ids and not (set(offsets) <= resource_ids):
        unknown = sorted(set(offsets) - resource_ids)
        errors.append(f'target.prop_offsets references unknown target resource(s): {", ".join(unknown)}')

    def _check_vec(values: Any, size: int, label: str) -> list[float] | None:
        if not isinstance(values, list) or len(values) != size:
            errors.append(f'{label} must be a list of {size} finite numbers')
            return None
        out: list[float] = []
        for v in values:
            if type(v) not in (int, float) or not math.isfinite(v) or abs(v) > _BEM16_F32_MAX:
                errors.append(f'{label} contains non-finite or out-of-range float32 value')
                return None
            out.append(float(v))
        return out

    for rid, entries in offsets.items():
        if not isinstance(entries, list) or not (1 <= len(entries) <= 64):
            errors.append(f'target.prop_offsets[{rid!r}] must contain 1..64 entries')
            continue
        selectors: dict[str, set[str]] = {}
        for idx, entry in enumerate(entries):
            prefix = f'target.prop_offsets[{rid!r}][{idx}]'
            if not isinstance(entry, dict) or ('translation' not in entry and 'rotation' not in entry):
                errors.append(f'{prefix} requires translation or rotation')
                continue
            anchor = entry.get('anchor_path')
            if not _is_valid_bem_path(anchor) or len(anchor.encode('utf-8')) > 4096:
                errors.append(f'{prefix}.anchor_path is invalid')
                continue
            prop_name = ''
            if 'prop_name' in entry:
                pname = entry['prop_name']
                if (
                    not _is_valid_bem_path(pname)
                    or '/' in pname
                    or pname.endswith('(Clone)')
                    or len(pname.encode('utf-8')) > 256
                ):
                    errors.append(f'{prefix}.prop_name is invalid')
                else:
                    prop_name = pname
            seen_names = selectors.setdefault(anchor, set())
            if '' in seen_names or (not prop_name and seen_names) or prop_name in seen_names:
                errors.append(f'{prefix}: overlapping prop offset selector for {anchor!r}')
            else:
                seen_names.add(prop_name)
            if 'translation' in entry:
                _check_vec(entry['translation'], 3, f'{prefix}.translation')
            if 'rotation' in entry:
                rot = _check_vec(entry['rotation'], 4, f'{prefix}.rotation')
                if rot is not None:
                    norm_sq = sum(v * v for v in rot)
                    if abs(norm_sq - 1.0) > 0.001:
                        errors.append(f'{prefix}.rotation must be a unit quaternion (norm^2={norm_sq:.6f})')


def _validate_bem16_skeletons(
    target: dict[str, Any],
    declared: set[str],
    payload_count: int | None,
    payload_lengths: list[int] | dict[int, int] | None,
    errors: list[str],
) -> None:
    if 'skeletons' not in target:
        if any(
            isinstance(c, dict) and ('bone_paths' in c or 'bind_space' in c)
            for c in (target.get('components') or [])
        ):
            errors.append('Component bone_paths/bind_space require target.skeletons')
        return

    if 'skeleton-v1' not in declared:
        errors.append('target.skeletons requires required_capabilities to include skeleton-v1')

    skeletons = target['skeletons']
    if not isinstance(skeletons, dict) or not skeletons:
        errors.append('target.skeletons must be a non-empty object')
        return

    resource_nodes: dict[str, set[str]] = {}
    needs_animation = False

    for rid, skel in skeletons.items():
        prefix = f'target.skeletons[{rid!r}]'
        if not isinstance(skel, dict):
            errors.append(f'{prefix} must be an object')
            continue
        if skel.get('coordinate_system') != 'unity-y-up-left-handed':
            errors.append(f'{prefix}.coordinate_system must be unity-y-up-left-handed')
        root_path = skel.get('root_path')
        if not _is_valid_bem_path(root_path):
            errors.append(f'{prefix}.root_path is invalid')
        nodes = skel.get('nodes')
        if not isinstance(nodes, list) or not (1 <= len(nodes) <= _BEM16_MAX_NODES):
            errors.append(f'{prefix}.nodes must contain 1..{_BEM16_MAX_NODES} entries')
            continue

        paths: set[str] = set()
        source_paths: set[str] = set()
        source_count = 0
        roots: list[str] = []
        for nidx, node in enumerate(nodes):
            npref = f'{prefix}.nodes[{nidx}]'
            if not isinstance(node, dict):
                errors.append(f'{npref} must be an object')
                continue
            npath = node.get('path')
            if not _is_valid_bem_path(npath):
                errors.append(f'{npref}.path is invalid')
                continue
            if npath in paths:
                errors.append(f'{npref}: duplicate skeleton node path {npath!r}')
                continue
            paths.add(npath)

            parent = node.get('parent')
            if parent is None:
                roots.append(npath)
                if npath != root_path:
                    errors.append(f'{npref}: root node {npath!r} differs from root_path {root_path!r}')
            else:
                if not _is_valid_bem_path(parent) or parent not in paths or not npath.startswith(parent + '/'):
                    errors.append(f'{npref}: skeleton parent {parent!r} must precede child {npath!r}')

            src_path = node.get('source_path')
            if src_path is not None:
                if not _is_valid_bem_path(src_path):
                    errors.append(f'{npref}.source_path is invalid')
                elif src_path in source_paths:
                    errors.append(f'{npref}: duplicate source_path {src_path!r}')
                else:
                    source_paths.add(src_path)
                    source_count += 1

            driver = node.get('driver')
            if not isinstance(driver, dict) or driver.get('mode') not in ('identity', 'retarget_source', 'follow_source'):
                errors.append(f'{npref}.driver has unsupported mode')
            else:
                mode = driver['mode']
                if mode == 'follow_source':
                    follow_src = driver.get('source_path')
                    if src_path is not None or not _is_valid_bem_path(follow_src) or follow_src not in source_paths:
                        errors.append(f'{npref}.driver: follow_source requires new node and prior native source_path')
                    needs_animation = True
                elif mode == 'retarget_source':
                    if src_path is None:
                        errors.append(f'{npref}.driver: retarget_source requires a native source_path')
                    needs_animation = True

        if len(roots) != 1:
            errors.append(f'{prefix}: skeleton must have exactly one root (found {len(roots)})')

        poses = skel.get('rest_poses')
        if not isinstance(poses, dict) or poses.get('encoding') != 'trs-f32-le-v1':
            errors.append(f'{prefix}.rest_poses must declare encoding trs-f32-le-v1')
        else:
            if poses.get('source_count') != source_count or poses.get('target_count') != len(nodes):
                errors.append(f'{prefix}.rest_poses count disagrees with skeleton nodes')
            for pfield, cfield in (('source_payload', 'source_count'), ('target_payload', 'target_count')):
                pid = poses.get(pfield)
                cnt = poses.get(cfield)
                if type(pid) is not int or pid < 0 or (payload_count is not None and pid >= payload_count):
                    errors.append(f'{prefix}.rest_poses.{pfield} is out of range')
                else:
                    plen = _payload_len(payload_lengths, pid)
                    if plen is not None and type(cnt) is int and plen != cnt * _BEM16_TRS_BYTES:
                        errors.append(f'{prefix}.rest_poses.{pfield}: length {plen} != {cnt * _BEM16_TRS_BYTES}')

        resource_nodes[rid] = paths

    if needs_animation and 'skeleton-animation-retarget-v1' not in declared:
        errors.append('Animated skeleton drivers require required_capabilities to include skeleton-animation-retarget-v1')

    for comp in target.get('components') or []:
        if not isinstance(comp, dict):
            continue
        cid = comp.get('id')
        bpaths = comp.get('bone_paths')
        bspace = comp.get('bind_space')
        if bpaths is None and bspace is None:
            continue
        if not isinstance(bpaths, dict) or not isinstance(bspace, dict) or set(bpaths) != set(bspace):
            errors.append(f'target.components[{cid}]: bone_paths and bind_space must be declared for the same resources')
            continue
        for rid, palette in bpaths.items():
            valid_paths = resource_nodes.get(rid)
            if valid_paths is None:
                errors.append(f'target.components[{cid}].bone_paths[{rid!r}]: missing skeleton resource')
                continue
            if (
                not isinstance(palette, list)
                or not (1 <= len(palette) <= _BEM16_MAX_NODES)
                or len(palette) != len(set(palette))
                or not all(isinstance(p, str) and p in valid_paths for p in palette)
            ):
                errors.append(f'target.components[{cid}].bone_paths[{rid!r}]: invalid or unknown bone path')
            binding = bspace.get(rid)
            if (
                not isinstance(binding, dict)
                or binding.get('mode') != 'package'
                or binding.get('encoding') != 'matrix4x4-f32-colmajor'
                or type(binding.get('count')) is not int
                or binding.get('count') != len(palette)
            ):
                errors.append(f'target.components[{cid}].bind_space[{rid!r}]: invalid bind_space declaration')
                continue
            pid = binding.get('poses')
            if type(pid) is not int or pid < 0 or (payload_count is not None and pid >= payload_count):
                errors.append(f'target.components[{cid}].bind_space[{rid!r}].poses is out of range')
            else:
                plen = _payload_len(payload_lengths, pid)
                if plen is not None and plen != len(palette) * _BEM16_MATRIX_BYTES:
                    errors.append(
                        f'target.components[{cid}].bind_space[{rid!r}].poses: '
                        f'length {plen} != {len(palette) * _BEM16_MATRIX_BYTES}'
                    )


def validate_bem_manifest(
    manifest: dict[str, Any],
    *,
    payload_count: int | None = None,
    payload_lengths: list[int] | dict[int, int] | None = None,
    minor: int | None = None,
) -> list[str]:
    """Validate BEM manifest numeric rules (including decimal ``prop_offsets``) and BEM 1.6 fields."""
    errors: list[str] = []

    def _walk(value: Any, path: str, depth: int, allow_float: bool) -> None:
        if depth > 48:
            errors.append(f'{path}: manifest nesting exceeds 48')
            return
        if isinstance(value, dict):
            for k, v in value.items():
                if isinstance(k, str) and '\0' in k:
                    errors.append(f'{path}: NUL byte in manifest key')
                next_allow = allow_float or (k in MANIFEST_FLOAT_ALLOWED_KEYS)
                _walk(v, f'{path}.{k}', depth + 1, next_allow)
        elif isinstance(value, list):
            for idx, v in enumerate(value):
                _walk(v, f'{path}[{idx}]', depth + 1, allow_float)
        elif type(value) in (int, float):
            if allow_float:
                if not math.isfinite(value):
                    errors.append(f'{path}: manifest float must be finite')
            else:
                if type(value) is not int or not (0 <= value <= 0xFFFFFFFF):
                    errors.append(f'{path}: manifest integer must be UInt32 (got {value!r})')
        elif isinstance(value, str):
            if '\0' in value:
                errors.append(f'{path}: NUL byte in manifest string')

    if not isinstance(manifest, dict):
        return ['manifest must be a JSON object']
    _walk(manifest, 'manifest', 0, False)

    target = manifest.get('target')
    declared = set(manifest.get('required_capabilities') or [])
    if isinstance(target, dict):
        uses_bem16 = (
            'skeletons' in target
            or 'prop_offsets' in target
            or bool(declared & {'skeleton-v1', 'skeleton-animation-retarget-v1', 'prop-offsets-v1'})
        )
        if uses_bem16 and minor is not None and minor < 6:
            errors.append(f'BEM 1.6 features require header minor 6 (got 1.{minor})')
        _validate_prop_offsets(target, declared, errors)
        _validate_bem16_skeletons(target, declared, payload_count, payload_lengths, errors)

    return errors


def audit_bem_package(bem_path: Path) -> dict[str, Any]:
    p = Path(bem_path).resolve()
    version, manifest, entries = read_bem_manifest(p)

    # For binary BEM packages, only decompress mesh stream & index payloads —
    # skipping 50–200 MB of DDS texture payloads while still validating every
    # payload's decoded_size via the payload table entries.
    if entries:
        needed_pids: set[int] = set()
        for mesh in manifest.get('meshes') or []:
            for stream in mesh.get('streams') or []:
                pid = int(stream['payload'])
                if 0 <= pid < len(entries):
                    needed_pids.add(pid)
            if 'indices' in mesh:
                pid = int(mesh['indices'])
                if 0 <= pid < len(entries):
                    needed_pids.add(pid)
            else:
                for d in mesh.get('draws') or []:
                    pid = int(d['indices'])
                    if 0 <= pid < len(entries):
                        needed_pids.add(pid)
        payloads = read_bem_payloads(p, needed_pids) if needed_pids else {}
        payload_count = len(entries)
        payload_lengths: dict[int, int] = {
            pid: ent.decoded_size for pid, ent in enumerate(entries)
        }
    else:
        payloads = read_bem_payloads(p)
        payload_count = len(payloads)
        payload_lengths = {pid: len(raw) for pid, raw in payloads.items()}

    parsed_minor: int | None = None
    if '.' in version:
        try:
            parsed_minor = int(version.split('.', 1)[1])
        except ValueError:
            parsed_minor = None

    target = manifest.get('target') or {}
    target_comps = {int(c['id']): c for c in (target.get('components') or [])}
    errors: list[str] = validate_bem_manifest(
        manifest,
        payload_count=payload_count,
        payload_lengths=payload_lengths,
        minor=parsed_minor,
    )
    mesh_reports: list[dict[str, Any]] = []

    for midx, mesh in enumerate(manifest.get('meshes') or []):
        vcount = int(mesh['vertex_count'])
        isize = int(mesh['index_size'])
        bones = list(mesh.get('bones') or [])
        is_static = str(mesh.get('renderer_kind') or '') == 'static'

        if not is_static and not (1 <= len(bones) <= 256):
            errors.append(f'mesh[{midx}]: invalid bone palette length {len(bones)}')

        for bidx, bone in enumerate(bones):
            comp = target_comps.get(int(bone['component']))
            if comp is None:
                errors.append(f'mesh[{midx}].bones[{bidx}]: unknown target component {bone["component"]}')
                continue
            bnames = comp.get('bone_names') or []
            ni = int(bone['index'])
            if ni < 0 or ni >= len(bnames) or bnames[ni] != bone['name']:
                errors.append(
                    f'mesh[{midx}].bones[{bidx}]: expected {bnames[ni] if 0 <= ni < len(bnames) else "OOB"} '
                    f'at comp {bone["component"]}[{ni}], got {bone["name"]}'
                )

        # Verify vertex stream lengths
        for sidx, stream in enumerate(mesh.get('streams') or []):
            pid = int(stream['payload'])
            raw = payloads.get(pid)
            if raw is None:
                errors.append(f'mesh[{midx}].streams[{sidx}]: payload {pid} out of range')
                continue
            expected_len = vcount * int(stream['stride'])
            if len(raw) != expected_len:
                errors.append(f'mesh[{midx}].streams[{sidx}]: length {len(raw)} != {expected_len}')

        # Verify index buffer bounds (BEM 1.0 mesh-level OR BEM 1.1+ per-draw indices)
        idx_dtype = np.dtype('<u2' if isize == 2 else '<u4')
        if 'indices' in mesh:
            icount = int(mesh['index_count'])
            ib_pid = int(mesh['indices'])
            ib_raw = payloads.get(ib_pid)
            if ib_raw is None:
                errors.append(f'mesh[{midx}].indices: payload {ib_pid} out of range')
            elif len(ib_raw) != icount * isize:
                errors.append(f'mesh[{midx}].indices: length {len(ib_raw)} != {icount * isize}')
            else:
                oob = int(np.count_nonzero(np.frombuffer(ib_raw, dtype=idx_dtype) >= vcount))
                if oob:
                    errors.append(f'mesh[{midx}].indices: {oob} out-of-range vertex indices')
        else:
            icount = 0
            for didx, d in enumerate(mesh.get('draws') or []):
                dcnt = int(d['count'])
                icount += dcnt
                dib_pid = int(d['indices'])
                dib = payloads.get(dib_pid)
                if dib is None:
                    errors.append(f'mesh[{midx}].draws[{didx}].indices: payload {dib_pid} out of range')
                elif len(dib) != dcnt * isize:
                    errors.append(f'mesh[{midx}].draws[{didx}].indices: length {len(dib)} != {dcnt * isize}')
                else:
                    oob = int(np.count_nonzero(np.frombuffer(dib, dtype=idx_dtype) >= vcount))
                    if oob:
                        errors.append(f'mesh[{midx}].draws[{didx}].indices: {oob} out-of-range vertex indices')

        # Verify skin stream (stream 2) weights & bone indices
        bad_bone_refs = 0
        bad_weight_sums = 0
        stride = 0
        streams = mesh.get('streams') or []
        if not is_static and len(streams) >= 3:
            skin = streams[2]
            stride = int(skin['stride'])
            sbuf = payloads.get(int(skin['payload']))
            if sbuf is not None:
                nbones = len(bones)
                if stride == 4:
                    usable = (len(sbuf) // 4) * 4
                    if usable:
                        bone_ids = np.frombuffer(sbuf, dtype=np.uint8, count=usable).reshape(-1, 4)[:, 0]
                        bad_bone_refs = int(np.count_nonzero(bone_ids >= nbones))
                elif stride == 12:
                    usable = (len(sbuf) // 12) * 12
                    if usable:
                        skin_arr = np.frombuffer(sbuf, dtype=_SKIN12_DTYPE, count=usable // 12)
                        wsum = skin_arr['w'].astype(np.int32).sum(axis=1)
                        bad_weight_sums = int(np.count_nonzero(np.abs(wsum - 65535) > 655))
                        bad_bone_refs = int(np.count_nonzero(skin_arr['b'].max(axis=1) >= nbones))
            if bad_bone_refs:
                errors.append(f'mesh[{midx}].skin: {bad_bone_refs} vertices reference out-of-range palette bone')
            if bad_weight_sums:
                errors.append(f'mesh[{midx}].skin: {bad_weight_sums} vertices violate unorm16 weight sum 65535±655')

        mesh_reports.append({
            'mesh_index': midx,
            'vertices': vcount,
            'indices': icount,
            'palette_bones': len(bones),
            'skin_stride': stride,
            'draws': len(mesh.get('draws') or []),
            'bad_bone_refs': bad_bone_refs,
            'bad_weight_sums': bad_weight_sums,
        })

    return {
        'ok': len(errors) == 0,
        'path': str(p),
        'format_version': version,
        'package_id': manifest.get('package_id', ''),
        'character_id': target.get('character_id', target.get('id', '')),
        'has_skeletons': bool(target.get('skeletons')),
        'has_prop_offsets': bool(target.get('prop_offsets')),
        'meshes': mesh_reports,
        'texture_count': len(manifest.get('textures') or []),
        'error_count': len(errors),
        'errors': errors,
    }


def audit_catalog_vs_eff(bem_path: Path, eff_source_dir: Path) -> dict[str, Any]:
    """Cross-verify BEM target component ``bone_names`` against official ``*_postmodel.eff`` meshes."""
    from studio.core.effmesh_io import read_effmesh_bone_paths

    _ver, manifest, _entries = read_bem_manifest(Path(bem_path))
    target = manifest.get('target') or {}
    eff_dir = Path(eff_source_dir).resolve()
    eff_meshes_by_name: dict[str, list[str]] = {}
    for mf in sorted((eff_dir / 'meshes').glob('*.mesh')):
        try:
            mesh_name, bone_paths = read_effmesh_bone_paths(mf)
            leaves = [bp.rsplit('/', 1)[-1] for bp in bone_paths]
            eff_meshes_by_name[mf.stem.casefold()] = leaves
            if mesh_name:
                eff_meshes_by_name[mesh_name.casefold()] = leaves
        except (OSError, ValueError):
            continue

    checked = 0
    bones_checked = 0
    mismatches: list[dict[str, Any]] = []
    for comp in target.get('components') or []:
        mname = str(comp.get('mesh_name') or '')
        eff_leaves = eff_meshes_by_name.get(mname.casefold())
        if eff_leaves is None:
            continue
        checked += 1
        cat_bones = list(comp.get('bone_names') or [])
        if len(cat_bones) != len(eff_leaves):
            mismatches.append({
                'mesh_name': mname,
                'reason': 'count_mismatch',
                'catalog_count': len(cat_bones),
                'eff_count': len(eff_leaves),
            })
            continue
        for idx, (cb, eb) in enumerate(zip(cat_bones, eff_leaves)):
            bones_checked += 1
            if cb != eb:
                mismatches.append({'mesh_name': mname, 'index': idx, 'catalog': cb, 'eff': eb})
    return {
        'ok': len(mismatches) == 0,
        'components_compared': checked,
        'bones_checked': bones_checked,
        'mismatches': mismatches,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description='Audit a converted BEM package')
    ap.add_argument('--bem', required=True, help='Path to .bem file')
    ap.add_argument('--eff-source', default=None, help='Optional official *_postmodel.eff directory for bone-order cross-check')
    args = ap.parse_args(argv)

    pkg_report = audit_bem_package(Path(args.bem))
    out: dict[str, Any] = {'package_audit': pkg_report}
    ok = pkg_report['ok']
    if args.eff_source:
        cross = audit_catalog_vs_eff(Path(args.bem), Path(args.eff_source))
        out['eff_cross_check'] = cross
        ok = ok and cross['ok']
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
