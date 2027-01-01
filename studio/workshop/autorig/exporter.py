"""Host-side EFF Format 3 exporter for solved Auto-Rig & Auto-Weight cloth packages."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from studio.core.characters import list_characters, resolve_character
from studio.core.mod_library.scanner import build_char_token_map, detect_mod_folder_char
from studio.core.official_sources import find_official_character_source
from studio.deps.resolver import DependencyResolver
from studio.paths import Work, data_root as resolve_data_root, export_data_root_env, resource_root
from studio.pipeline.efmi.ini_parser import parse_ini
from studio.platform_compat import run_tool
from studio.workshop.package_io import BACKUP_ROOT_DIR, create_backup_snapshot, inspect_workshop_package
from .quality import evaluate_motion, package_stamp, verify_physics

_AUTORIG_MARKER_START = '; === STUDIO_AUTORIG_BEGIN ==='
_AUTORIG_MARKER_END = '; === STUDIO_AUTORIG_END ==='


def _resolve_blender_and_addon(data_root: Path, settings: dict[str, Any] | None = None) -> tuple[Path, Path | None]:
    cfg = settings or {}
    resolver = DependencyResolver(
        data_root,
        interactive=False,
        assume_yes=False,
        allow_download=False,
    )
    blender = resolver.resolve_blender(cfg.get('blender_path'))
    addon_dir = resolver.resolve_eff_addon(cfg.get('eff_addon_path'))
    return Path(blender).resolve(), (Path(addon_dir).resolve() if addon_dir else None)


def _resolve_official_source_for_package(pkg_dir: Path, data_root: Path) -> Path | None:
    """Resolve the unpacked official character ``.eff`` source package for ``pkg_dir``."""
    rroot = resource_root()
    try:
        roster = list_characters(rroot)
        token_map = build_char_token_map(rroot, characters=roster)
        char_id = detect_mod_folder_char(rroot, pkg_dir, token_map, roster=roster)
        if not char_id or char_id == 'other':
            return None
        entry = resolve_character(rroot, char_id, roster=roster)
        return find_official_character_source(
            data_root,
            internal=str(entry.get('internal') or ''),
            actor=str(entry.get('actor') or ''),
            resource_root=rroot,
            configured_dir=entry.get('official_source_dir'),
            prefab=str(entry.get('prefab') or ''),
        )
    except Exception:
        return None


def _prune_old_autorig_jobs(jobs_root: Path, *, keep_solve: int = 12, keep_apply: int = 8) -> None:
    """Keep disk usage bounded by pruning older staging/solve artifacts under ``Work.AUTO_RIG_JOBS``."""
    if not jobs_root.is_dir():
        return
    for prefix, limit in (('solve_', keep_solve), ('apply_', keep_apply)):
        try:
            dirs = sorted(
                (d for d in jobs_root.iterdir() if d.is_dir() and d.name.startswith(prefix)),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
        except OSError:
            continue
        for stale in dirs[limit:]:
            shutil.rmtree(stale, ignore_errors=True)


def _copy_package_lightweight(src: Path, dst: Path) -> None:
    """Copy a package directory while hardlinking untouched files on the same volume (95%+ disk savings)."""
    if dst.exists():
        shutil.rmtree(dst)
    for root, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if d != BACKUP_ROOT_DIR]
        rel = Path(root).relative_to(src)
        out_dir = dst / rel
        out_dir.mkdir(parents=True, exist_ok=True)
        for fn in files:
            s_file = Path(root) / fn
            d_file = out_dir / fn
            try:
                os.link(s_file, d_file)
            except OSError:
                shutil.copy2(s_file, d_file)


def _safe_replace_file(src: Path, dst: Path) -> None:
    """Unlink any hardlinked target before copying fresh bytes so the source package is never mutated."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() or dst.is_symlink():
        dst.unlink()
    shutil.copy2(src, dst)


def _remove_ini_sections(raw_ini: str, names_to_remove: set[str]) -> str:
    """Remove any INI sections whose exact header name is in ``names_to_remove``."""
    if not names_to_remove:
        return raw_ini
    out_lines: list[str] = []
    skipping = False
    for line in raw_ini.splitlines():
        stripped = line.strip()
        if stripped.startswith('[') and stripped.endswith(']'):
            sec = stripped[1:-1].strip()
            skipping = sec in names_to_remove
        if not skipping:
            out_lines.append(line)
    return '\n'.join(out_lines)


def _merge_surgical_autorig_export(
    pkg_dir: Path,
    partial_staging: Path,
    merged_dir: Path,
    sol: dict[str, Any],
) -> dict[str, Any]:
    """Surgically merge the freshly compiled mesh, EFFSKEL v2, and EFFPHYS v5 resources into a copy of ``pkg_dir``.

    Every untouched part, material, texture, KeySwitch, ShapeControl, and sidecar stays byte-identical.
    """
    _copy_package_lightweight(pkg_dir, merged_dir)

    partial_ini = partial_staging / 'mod.ini'
    if not partial_ini.is_file():
        raise RuntimeError(f'Partial EFF export missing mod.ini: {partial_staging}')
    _p_pre, p_secs = parse_ini(partial_ini)

    # 1. Identify exported Skeleton, Physics, and Mesh sections from partial export
    skel_secs = [s for s in p_secs if s.name.startswith('Skeleton') or str(s.kv.get('type') or '').lower() == 'skeleton']
    phys_secs = [s for s in p_secs if str(s.kv.get('type') or '').lower() == 'physics']
    mesh_secs = [s for s in p_secs if s.name.startswith('Mesh')]

    # Inspect original package to map target partId -> original meshId + replaceId
    orig_info = inspect_workshop_package(pkg_dir)
    orig_parts_by_id = {str(p.get('id') or ''): p for p in (orig_info.get('parts') or [])}
    sol_lods = sol.get('lods') or []

    # Copy skeleton & physics resource files into merged_dir under autorig_resources/
    copied_files: list[str] = []
    added_blocks: list[str] = []
    skel_sec_name = ''

    # Strip any previous autorig block first so we know which sections truly belong to the original package
    orig_ini_path = merged_dir / ('mod.ini' if (merged_dir / 'mod.ini').is_file() else 'mod.ini.off')
    raw_ini = orig_ini_path.read_text(encoding='utf-8-sig', errors='replace')
    if _AUTORIG_MARKER_START in raw_ini and _AUTORIG_MARKER_END in raw_ini:
        pre, rest = raw_ini.split(_AUTORIG_MARKER_START, 1)
        _, post = rest.split(_AUTORIG_MARKER_END, 1)
        raw_ini = pre.rstrip() + '\n' + post.lstrip()
    existing_sections = {m.group(1).strip() for m in re.finditer(r'^\s*\[([^\]]+)\]\s*$', raw_ini, re.MULTILINE)}
    sections_to_replace: set[str] = set()

    def _copy_rel(rel_str: str, dst_rel_override: str | None = None) -> str:
        rel = rel_str.replace('\\', '/').strip()
        src = partial_staging / rel
        if not src.is_file():
            raise FileNotFoundError(f'Exported resource missing: {src}')
        out_rel = (dst_rel_override or rel).replace('\\', '/').strip()
        dst = merged_dir / out_rel
        _safe_replace_file(src, dst)
        copied_files.append(out_rel)
        return out_rel

    for s in skel_secs:
        sec_name = s.name
        kv = dict(s.kv)
        rel = str(kv.get('path') or kv.get('file') or '').strip()
        # Format 3 .effres files bake their section ID and relative path into the binary header,
        # so keep the exact EFF_Blender-emitted section name and path; replace any colliding header.
        if sec_name in existing_sections:
            sections_to_replace.add(sec_name)
        if rel:
            _copy_rel(rel)
        skel_sec_name = sec_name
        lines = [f'[{sec_name}]'] + [f'{k}={v}' for k, v in kv.items()]
        added_blocks.append('\n'.join(lines))

    # Overwrite target mesh .effres files in merged_dir (keeping original section names & paths!)
    updated_mesh_ids: dict[str, str] = {}  # orig_mesh_section -> new_rel_path
    replace_targets: list[str] = []
    exported_parts = {s.name: s.kv.get('mesh') for s in p_secs if s.name.startswith('Part')}
    for lspec in sol_lods:
        pid = str(lspec.get('partId') or '')
        orig_p = orig_parts_by_id.get(pid)
        if not orig_p:
            raise ValueError(f'Missing source part: {pid}')
        orig_mesh_id = str(orig_p.get('meshId') or '')
        orig_mesh_rel = str(orig_p.get('meshPath') or '').replace('\\', '/').strip()
        rep_id = str(orig_p.get('replaceId') or '')
        if rep_id and rep_id not in replace_targets:
            replace_targets.append(rep_id)
        exported_id = exported_parts.get(pid, orig_mesh_id)
        cand = next((ms for ms in mesh_secs if ms.name == exported_id), None)
        if cand is None:
            raise ValueError(f'Missing exported mesh for {pid}: {exported_id}')
        new_rel = str(cand.kv.get('path') or cand.kv.get('file') or '').replace('\\', '/').strip()
        if not new_rel:
            raise ValueError(f'Empty mesh resource: {pid}')
        src_mesh = partial_staging / new_rel
        if not src_mesh.is_file():
            raise FileNotFoundError(src_mesh)
        dst_rel = orig_mesh_rel or new_rel
        dst_mesh = merged_dir / dst_rel
        _safe_replace_file(src_mesh, dst_mesh)
        copied_files.append(dst_rel)
        updated_mesh_ids[orig_mesh_id] = dst_rel

    # Build exact mapping from partial_staging [Replace*] rule name -> original mod.ini [Replace*] rule name
    # via target.asset so Format 3 physics `bind.<i>.rule` stays 1:1 with the binary .effres binding table.
    orig_replace_by_asset: dict[str, str] = {}
    for op in orig_parts_by_id.values():
        t_asset = str(op.get('targetAsset') or '').strip().lower()
        r_id = str(op.get('replaceId') or '').strip()
        if t_asset and r_id and t_asset not in orig_replace_by_asset:
            orig_replace_by_asset[t_asset] = r_id
    partial_rule_to_orig: dict[str, str] = {}
    for ps in p_secs:
        if ps.name.startswith('Replace'):
            t_asset = str(ps.kv.get('target.asset') or ps.kv.get('target') or '').strip().lower()
            if t_asset and t_asset in orig_replace_by_asset:
                partial_rule_to_orig[ps.name] = orig_replace_by_asset[t_asset]

    emitted_phys_names: list[str] = []
    for s in phys_secs:
        sec_name = s.name
        kv = dict(s.kv)
        rel = str(kv.get('path') or kv.get('file') or '').strip()
        # Keep the exact Format 3 section ID and path baked into the binary physics .effres header.
        if sec_name in existing_sections:
            sections_to_replace.add(sec_name)
        if rel:
            _copy_rel(rel)
        emitted_phys_names.append(sec_name)
        has_bind_rules = any(k.startswith('bind.') and k.endswith('.rule') for k in kv)
        if has_bind_rules:
            # Keep exact bind.* entries emitted by EFF_Blender (matching the binary physics .effres),
            # only remapping partial [Replace*] names to the original mod.ini's [Replace*] names.
            for k, v in list(kv.items()):
                if k.startswith('bind.') and k.endswith('.rule') and v in partial_rule_to_orig:
                    kv[k] = partial_rule_to_orig[v]
        elif replace_targets:
            kv['targets'] = ','.join(replace_targets)
        lines = [f'[{sec_name}]'] + [f'{k}={v}' for k, v in kv.items()]
        added_blocks.append('\n'.join(lines))

    if sections_to_replace:
        raw_ini = _remove_ini_sections(raw_ini, sections_to_replace)

    # EFF mod.ini references [Skeleton<id>] via skeleton=<id> (without the leading "Skeleton" prefix)
    skel_ref_id = (
        skel_sec_name[len('Skeleton'):]
        if skel_sec_name.startswith('Skeleton') and len(skel_sec_name) > len('Skeleton')
        else skel_sec_name
    )

    # Bind skeleton=<skel_ref_id> on updated [Mesh*] sections
    if skel_ref_id and updated_mesh_ids:
        out_lines: list[str] = []
        cur_sec = ''
        wrote_skel_for: set[str] = set()
        for line in raw_ini.splitlines():
            stripped = line.strip()
            if stripped.startswith('[') and stripped.endswith(']'):
                if cur_sec in updated_mesh_ids and cur_sec not in wrote_skel_for:
                    out_lines.append(f'skeleton={skel_ref_id}')
                    wrote_skel_for.add(cur_sec)
                cur_sec = stripped[1:-1].strip()
                out_lines.append(line)
                continue
            if cur_sec in updated_mesh_ids and stripped.lower().startswith('skeleton='):
                out_lines.append(f'skeleton={skel_ref_id}')
                wrote_skel_for.add(cur_sec)
                continue
            out_lines.append(line)
        if cur_sec in updated_mesh_ids and cur_sec not in wrote_skel_for:
            out_lines.append(f'skeleton={skel_ref_id}')
        raw_ini = '\n'.join(out_lines)

    if added_blocks:
        block = (
            '\n\n'
            + _AUTORIG_MARKER_START
            + '\n'
            + '\n\n'.join(added_blocks)
            + '\n'
            + _AUTORIG_MARKER_END
            + '\n'
        )
        raw_ini = raw_ini.rstrip() + block

    if orig_ini_path.exists():
        orig_ini_path.unlink()
    orig_ini_path.write_text(raw_ini, encoding='utf-8', newline='\n')
    if not skel_sec_name or not phys_secs or len(updated_mesh_ids) != len(sol_lods):
        raise ValueError('Incomplete skeleton, physics or mesh export')
    config = {k: sol[k] for k in ('partId', 'physicsParams', 'colliders', 'layers')}
    config.update(version=1, groupName=sol['rig']['groupName'], garmentType=sol.get('garmentType') or 'skirt')
    cfg_path = merged_dir / 'studio_autocloth.json'
    if cfg_path.exists():
        cfg_path.unlink()
    cfg_path.write_text(json.dumps(config, ensure_ascii=False), encoding='utf8')
    copied_files.extend([orig_ini_path.name, 'studio_autocloth.json'])
    return {
        'skeletonSection': skel_sec_name,
        'physicsSections': emitted_phys_names,
        'updatedMeshes': list(updated_mesh_ids.keys()),
        'replaceTargets': replace_targets,
        'copiedFiles': copied_files,
    }


def stage_autorig_solution(
    solution_path: str | Path,
    *,
    data_root: Path | None = None,
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Prepare a private candidate. No user package is modified here."""
    sol_file = Path(solution_path).resolve()
    if not sol_file.is_file():
        raise FileNotFoundError(f'Solution file not found: {sol_file}')
    sol = json.loads(sol_file.read_text(encoding='utf-8'))
    pkg_dir = Path(sol['packageDir']).resolve()
    if not pkg_dir.is_dir():
        raise FileNotFoundError(f'Source package directory not found: {pkg_dir}')
    if package_stamp(pkg_dir) != sol.get('sourceStamp'):
        raise ValueError('原包已变化或方案已过期，请重新求解')
    if not sol['evaluation']['indicesValid'] or sol['evaluation']['maxNormalizationError'] > .001:
        raise ValueError('无效的顶点权重')

    eff_data_root = Path(data_root).resolve() if data_root is not None else resolve_data_root()
    export_data_root_env(eff_data_root)
    blender_exe, addon_dir = _resolve_blender_and_addon(eff_data_root, settings)

    run_id = f'apply_{int(time.time() * 1000)}_{os.getpid()}'
    jobs_root = eff_data_root / Work.AUTO_RIG_JOBS
    _prune_old_autorig_jobs(jobs_root)
    work_dir = jobs_root / run_id
    staging_dir = work_dir / 'staging'
    report_json = work_dir / 'apply_report.json'
    verify_json = work_dir / 'verify_import.json'
    work_dir.mkdir(parents=True, exist_ok=True)

    official_source = _resolve_official_source_for_package(pkg_dir, eff_data_root)
    script = resource_root() / 'studio' / 'pipeline' / 'blender' / 'autorig_apply.py'
    blender_args = [
        '-b',
        '-noaudio',
        '--python',
        str(script),
        '--',
        str(sol_file),
        str(staging_dir),
        str(report_json),
    ]
    if official_source is not None:
        blender_args.extend(['--official-source', str(official_source)])
    env = os.environ.copy()
    env['PYTHONUTF8'] = '1'
    env['EFF_STUDIO_IMPORT_VIEW_ROOT'] = str(work_dir)
    if addon_dir is not None:
        env['EFF_ADDON_DIR'] = str(addon_dir)

    cp = run_tool(blender_exe, blender_args, env=env, capture=True, timeout=600)
    if cp.returncode != 0 or not report_json.is_file():
        tail = (cp.stderr or cp.stdout or '')[-1200:]
        raise RuntimeError(f'Blender Auto-Rig 编包失败 (rc={cp.returncode}): {tail}')

    apply_report = json.loads(report_json.read_text(encoding='utf-8'))

    # Surgically merge the freshly compiled mesh, EFFSKEL v2, and EFFPHYS v5 resources into a full package copy
    merged_dir = work_dir / 'merged'
    merge_info = _merge_surgical_autorig_export(pkg_dir, staging_dir, merged_dir, sol)
    apply_report['merge'] = merge_info

    if not apply_report.get('ok') or apply_report.get('transformFitError', 1) > .001:
        raise ValueError('Blender transform mismatch')
    verify_script = resource_root() / 'studio' / 'pipeline' / 'blender' / 'audits' / 'verify_import.py'
    v_args = ['-b', '-noaudio', '--python', str(verify_script), '--', str(merged_dir), str(verify_json), '--include-physics']
    v_cp = run_tool(blender_exe, v_args, env=env, capture=True, timeout=300)
    if v_cp.returncode or not verify_json.is_file():
        raise RuntimeError(f"EFF_Blender 回读失败: {(v_cp.stderr or v_cp.stdout or '')[-800:]}")
    verify_report = json.loads(verify_json.read_text(encoding='utf-8'))

    objects = verify_report.get('physics_objects', [])
    group = next((o for o in objects if o['kind'] == 'GROUP' and o['name'] == apply_report['physicsGroup']), None)
    if ('FINISHED' not in verify_report.get('import_result', []) or not group
            or group['nodes'] != apply_report['createdBones']
            or group['colliders'] != len(sol['colliders'])
            or not set(apply_report['createdColliders']).issubset({o['name'] for o in objects})):
        raise ValueError(f'EFF_Blender 回读未通过: {verify_json}')
    verify_physics(group, sol['physicsParams'])
    stamp = package_stamp(merged_dir)
    record = dict(solveId=sol['solveId'], candidateId=run_id, stamp=stamp, applyReport=apply_report,
                  sourceStamp=sol['sourceStamp'], packageDir=str(pkg_dir))
    (work_dir / 'candidate.json').write_text(json.dumps(record), encoding='utf8')
    return dict(ok=True, targetDir=str(merged_dir), candidateId=run_id, applyReport=apply_report)


def apply_autorig_solution(solution_path, *, candidate_id='', motion=None, data_root=None,
                           output_dir=None, backup_label='自动裙摆加骨与物理', **_):
    """Promote exactly the round-tripped package measured by the viewer."""
    if not re.fullmatch(r'apply_\d+_\d+', candidate_id) or not motion:
        raise ValueError('缺少实测动作对照，已阻止写回，请在工坊执行动作验收')
    sol = json.loads(Path(solution_path).read_text(encoding='utf8'))
    job = Path(data_root or resolve_data_root()) / Work.AUTO_RIG_JOBS / candidate_id
    record = json.loads((job / 'candidate.json').read_text(encoding='utf8'))
    pkg_dir, merged = Path(record['packageDir']), job / 'merged'
    if (not motion.get('source') or not motion.get('candidate')
            or Path(motion['source']).resolve() != pkg_dir or Path(motion['candidate']).resolve() != merged.resolve()
            or record['solveId'] != sol['solveId'] or record['candidateId'] != candidate_id
            or record['sourceStamp'] != package_stamp(pkg_dir) or record['stamp'] != package_stamp(merged)):
        raise ValueError('原包或候选包已变化，请重新求解')
    report = evaluate_motion(motion, sol)
    (job / 'motion.json').write_text(json.dumps(dict(report=report, motion=motion), indent=2), encoding='utf8')
    result = dict(ok=report['passed'], motion=report, applyReport=record['applyReport'], targetDir='')
    if not report['passed']:
        return result
    target = Path(output_dir).resolve() if output_dir else pkg_dir
    if target != pkg_dir:
        if target.is_relative_to(pkg_dir) or target.is_relative_to(merged):
            raise ValueError('Output must be outside the source package')
        shutil.copytree(merged, target)
    else:
        files = record['applyReport']['merge']['copiedFiles']
        result['backup'] = create_backup_snapshot(pkg_dir, backup_label, files)
        try:
            for rel in files:
                dst = target / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(merged / rel, dst)
        except OSError:
            from studio.workshop.package_io import restore_backup_snapshot
            restore_backup_snapshot(pkg_dir, result['backup']['id'])
            raise
    result['targetDir'] = str(target)
    return result
