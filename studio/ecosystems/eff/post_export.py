"""Post-export diffuse baking, audit verification, preview copy, install, and health summary."""
from __future__ import annotations

import itertools
import json
import os
from pathlib import Path
import re
import shutil
import sys
from datetime import datetime
from typing import Any

from studio.core.fs_utils import safe_rmtree
from studio.deps.progress import emit_progress
from studio.i18n import tr
from studio.pipeline.blender.export.outguard import OutputDirError


def bake_diffuse_variants(
    mod: Path,
    work: Path,
    *,
    unconditional_only: bool = False,
    profile: dict[str, Any] | None = None,
    adapter_switches: dict[str, bool] | None = None,
    parsed: Any = None,
) -> Path | None:
    """Pre-bake untinted diffuse variants for EFMI panel color switches and virtual copies."""
    from studio.pipeline.blender.export.textures import bake_untinted_diffuse
    from studio.pipeline.efmi.compute_diffuse import panel_diffuse_recipes
    from studio.pipeline.efmi.parser import parse_mod

    if parsed is None:
        parsed = parse_mod(
            mod,
            profile=profile,
            adapter_switches=adapter_switches,
            copy=False,
        )
    baked: dict[str, list[dict[str, Any]]] = {}
    texture_cache: dict[tuple[Any, ...], str] = {}
    for output, recipes in panel_diffuse_recipes(parsed).items():
        if unconditional_only and not (
            len(recipes) == 1 and not recipes[0].get('conditions')
        ):
            continue
        baked[output] = []
        for recipe in recipes:
            inputs = tuple(Path(path) if path else None for path in recipe['inputs'])
            preserve_alpha = recipe.get('preserve_base_alpha', False)
            opacity = recipe.get('opacity', 1.0)
            cache_key = (inputs, preserve_alpha, opacity)
            if cache_key not in texture_cache:
                texture_cache[cache_key] = str(
                    bake_untinted_diffuse(
                        inputs[0],
                        inputs[1:],
                        work / 'baked-diffuse',
                        preserve_base_alpha=preserve_alpha,
                        opacity=opacity,
                    )
                )
            baked[output].append(
                {'conditions': recipe['conditions'], 'texture': texture_cache[cache_key],
                 'base_input': str(inputs[0])}
            )
    if not baked:
        return None
    diffuse_manifest = work / 'diffuse-variants.json'
    diffuse_manifest.write_text(json.dumps(baked, ensure_ascii=False), encoding='utf-8')
    return diffuse_manifest


_MATERIAL_BINDING = re.compile(
    r'^\s*(?:ps-t(?:\d+|\[[^]]+\])|this|Resource\\(?:EFMITTL|RabbitFX)\\[\w.-]+)\s*=\s*'
    r'(?:(?:ref|res|reference|copy)\s+)?(Resource[\\\w.-]+)\s*$', re.I,
)


def _resolve_declared_file(root: Path, relative: str) -> Path | None:
    """Resolve an INI-declared ``relative`` path on a possibly differently-cased tree."""
    path = Path(relative.replace('\\', '/'))
    if path.is_absolute():
        return None
    parts = [part for part in path.parts if part not in ('', '.')]
    if not parts or '..' in parts:
        return None
    current = root
    for part in parts:
        candidate = current / part
        if not candidate.exists():
            try:
                matches = [
                    entry for entry in current.iterdir()
                    if entry.name.casefold() == part.casefold()
                ]
            except OSError:
                return None
            if len(matches) != 1:
                return None
            candidate = matches[0]
        current = candidate
    return current if current.is_file() else None


def _model_texture_sources(mod: Path) -> list[str]:
    """Return declared .dds files an EFMI model pass binds, ignoring UI and unused ones.

    Only passes outside the Present phase count: menu/UI command lists and
    preview images never become exported material textures.  A texture that
    the INI declares but no non-Resource section mentions is unused, and one
    that is missing from the package cannot have been exported.
    """
    from studio.pipeline.efmi.pass_graph import build_pass_graph
    from studio.pipeline.efmi.parser import parse_mod

    parsed = parse_mod(mod)
    declared: dict[str, str] = {}
    for name, resource in parsed.resources.items():
        filename = resource.normalized_filename
        if filename and filename.casefold().endswith('.dds'):
            declared[name.casefold()] = filename
    if not declared:
        return []
    model_sections = {
        (Path(node.ini_file).as_posix().casefold(), node.section.casefold())
        for node in build_pass_graph(mod).nodes
        if node.phase != 2
    }
    root = mod.resolve()
    bound: dict[str, str] = {}
    for section in parsed.all_sections or parsed.sections:
        if section.name.casefold().startswith('resource'):
            continue
        rel = ''
        if section.source_ini is not None:
            try:
                rel = section.source_ini.resolve().relative_to(root).as_posix()
            except (OSError, ValueError):
                rel = section.source_ini.name
        if (rel.casefold(), section.name.casefold()) not in model_sections:
            continue
        for raw in section.lines:
            binding = _MATERIAL_BINDING.match(raw.partition(';')[0])
            if binding and (filename := declared.get(binding[1].casefold())):
                bound.setdefault(filename.casefold(), filename)
    return [
        filename for filename in bound.values()
        if _resolve_declared_file(mod, filename) is not None
    ]


def _count_exported_dds(out: Path) -> int:
    """Count .dds files under ``out/textures``, matching the extension case-insensitively."""
    textures = out / 'textures'
    if not textures.is_dir():
        return 0
    return sum(
        1 for path in textures.rglob('*')
        if path.is_file() and path.suffix.casefold() == '.dds'
    )


def validate_export_audits(
    mod: Path,
    out: Path,
    bone_rep: Path,
    import_rep: Path,
    geom_rep: Path,
    *,
    materials_enabled: bool = True,
) -> None:
    """Validate post-export Blender audit reports, hotkeys, and exported textures."""
    emit_progress(
        stage='pipeline',
        step='audit_check',
        name=tr('cli.progress.validate_audits'),
        percent=93,
    )

    audit_errors: list[str] = []
    bdata = json.loads(bone_rep.read_text(encoding='utf-8'))
    bc = bdata.get('counts') or {}
    if int(bc.get('mismatched_groups', 0)) > 0:
        audit_errors.append(
            f'bone_sources mismatch: {bc["mismatched_groups"]} groups '
            f'across {bc.get("mismatch_objects", 0)} objects'
        )
    idata = json.loads(import_rep.read_text(encoding='utf-8'))
    if idata.get('import_result') != ['FINISHED']:
        audit_errors.append(f'verify_eff_import failed: {idata.get("import_result")}')
    gdata = json.loads(geom_rep.read_text(encoding='utf-8'))
    for o in gdata.get('objects') or []:
        if o.get('name') == 'Cube' and not o.get('section'):
            continue
        if int(o.get('bad_or_huge_vertices', 0)) > 0:
            audit_errors.append(
                f'geometry bad_or_huge_vertices in {o["name"]}: {o["bad_or_huge_vertices"]}'
            )
        if int(o.get('bad_weight_values', 0)) > 0:
            audit_errors.append(
                f'geometry bad_weight_values in {o["name"]}: {o["bad_weight_values"]}'
            )
        if int(o.get('huge_edge_tris', 0)) > 0:
            audit_errors.append(
                f'geometry huge_edge_tris (>0.85m) in {o["name"]}: '
                f'{o["huge_edge_tris"]} (max_edge={o.get("max_edge_len")}m)'
            )
    reserved_keys = frozenset(
        {'F9', 'F10', 'F11', 'F12', 'INSERT', 'INS', 'HOME', 'END', 'ESCAPE', 'ALT+F4'}
    )
    mi_txt = (out / 'mod.ini').read_text(encoding='utf-8', errors='replace')
    cur_sec = ''
    for line in mi_txt.splitlines():
        s = line.strip()
        if s.startswith('['):
            cur_sec = s
        elif cur_sec.startswith('[KeySwitch') and s.lower().startswith('key='):
            k = s.split('=', 1)[1].strip().upper()
            if k in reserved_keys:
                audit_errors.append(f'reserved global key overlap in {cur_sec}: {k}')
    exp_dds = _count_exported_dds(out)
    imported_meshes = int(
        (idata.get('counts') or {}).get('meshes') or len(idata.get('objects') or [])
    )
    if materials_enabled and imported_meshes > 0 and not exp_dds:
        bound = _model_texture_sources(mod)
        if bound:
            audit_errors.append(
                f'exported 0 .dds textures for {imported_meshes} imported mesh(es) but '
                f'the EFMI source binds {len(bound)} model texture(s) '
                f'(e.g. {bound[0]})'
            )
    print(
        f'[audit] bones_checked={bc.get("checked_groups", 0)} '
        f'bone_mismatches={bc.get("mismatched_groups", 0)} '
        f'import={idata.get("import_result")} '
        f'geom_objs={len(gdata.get("objects") or [])} '
        f'exp_dds={exp_dds} errors={len(audit_errors)} warnings=0',
        flush=True,
    )
    if audit_errors:
        for e in audit_errors:
            print(f'[audit] FAIL: {e}', file=sys.stderr, flush=True)
        raise SystemExit('Post-export Blender audit failed: ' + '; '.join(audit_errors))


def check_install_target(out: Path, install_root: Path, *, force: bool = False) -> Path:
    """Refuse an install target that must not be replaced; return the target.

    The target is ``<install_root>/<name of out>``.  The orchestrator calls
    this before the export starts, and ``install_exported_package`` calls it
    again right before it deletes anything.  An existing non-empty target is
    replaced only with `force`, whatever it holds: its export manifest, if
    any, only says which export the package was installed from, and the
    user's switches and preview live beside it.  Never replaced, `force` or
    not: the install root itself, an existing file, the export directory
    (``out``) itself, or a directory above ``out``, which would delete the
    export that is to be installed.
    """
    target = Path(install_root).resolve() / Path(out).name
    resolved_out = Path(out).resolve()
    resolved = target.resolve()
    if resolved == target.parent:
        raise OutputDirError(f'install target is the install directory itself: {target}')
    if resolved == resolved_out or resolved in resolved_out.parents:
        raise OutputDirError(f'install target is the export directory or above it: {target}')
    if target.exists() and not target.is_dir():
        raise OutputDirError(f'install target exists and is not a directory: {target}')
    if target.is_dir() and not force and any(target.iterdir()):
        raise OutputDirError(
            f'install target is not empty; pass --force-out to replace it: {target}'
        )
    return target


#: Backups of replaced packages live beside the game's mod folders, not inside
#: them: EFF loads every sub-directory of ``plugin/mods`` and
#: ``plugin/mod_library`` as a mod, so a backup kept inside would show up as a
#: second copy of the package.  ``plugin/_studio_backups`` is a sibling of both,
#: which also keeps the move on the same filesystem.
BACKUP_DIR_NAME = '_studio_backups'


def backup_replaced_target(target: Path, *, stamp: str | None = None) -> Path:
    """Move ``target`` into the backup folder and return where it went.

    A forced install deletes the package it replaces, including the user's
    switches and preview.  Keeping a copy first is the only way back.  The
    move is a rename when the backup folder is on the same filesystem and a
    copy followed by a removal otherwise; on return ``target`` no longer
    exists and the backup holds what it did.  A symlinked ``target`` is
    backed up as the link: the directory it points at is never moved.

    On failure ``OutputDirError`` is raised and nothing is replaced.  The
    target is untouched unless the copy completed and only removing the
    original failed; the error then names the complete backup.  A partial
    copy is removed.
    """
    target = Path(target)
    # Resolve the parent only: resolving ``target`` would follow a symlinked
    # package to wherever it points and move that directory instead.
    target = target.parent.resolve() / target.name
    backup_root = target.parent.parent / BACKUP_DIR_NAME
    stamp = stamp or datetime.now().strftime('%Y%m%d-%H%M%S')
    backup = backup_root / f'{target.name}.backup-{stamp}'
    for suffix in itertools.count(1):
        if not backup.exists() and not backup.is_symlink():
            break
        candidate = backup_root / f'{target.name}.backup-{stamp}-{suffix}'
        if not candidate.exists() and not candidate.is_symlink():
            backup = candidate
            break
    try:
        backup_root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise OutputDirError(
            f'cannot create the backup folder {backup_root} for the replaced package '
            f'{target}; nothing was replaced: {exc}'
        ) from exc
    try:
        os.replace(target, backup)
        return backup
    except OSError as exc:
        if target.is_symlink():
            raise OutputDirError(
                f'could not move the replaced package link {target} to {backup}; '
                f'nothing was replaced: {exc}'
            ) from exc
    try:
        shutil.copytree(target, backup)
    except (OSError, shutil.Error) as exc:
        safe_rmtree(backup, ignore_errors=True)
        raise OutputDirError(
            f'could not copy the replaced package {target} to {backup}; '
            f'nothing was replaced: {exc}'
        ) from exc
    try:
        safe_rmtree(target)
    except OSError as exc:
        raise OutputDirError(
            f'backed up the replaced package to {backup}, but removing {target} '
            f'failed part-way; nothing was installed: {exc}'
        ) from exc
    return backup


def install_exported_package(
    out: Path,
    install_root: Path,
    *,
    keep_out_copy: bool,
    dry: bool = False,
    force: bool = False,
) -> Path:
    """Install the exported package into ``mods`` or ``mod_library``."""
    target_root = Path(install_root).resolve()
    is_library = target_root.name.lower() == 'mod_library'
    # The check reads the disk only, so a dry run refuses the same targets.
    target = check_install_target(out, target_root, force=force)
    emit_progress(
        stage='pipeline',
        step='install',
        name=(
            tr('cli.progress.install_to_library')
            if is_library
            else tr('cli.progress.install_to_mods')
        ),
        percent=95,
    )
    final_out = out
    if not dry:
        target_root.mkdir(parents=True, exist_ok=True)
        if target.exists():
            backup = backup_replaced_target(target)
            print('BACKUP', backup, flush=True)
        if not keep_out_copy:
            try:
                shutil.move(str(out), str(target))
            except OSError:
                shutil.copytree(out, target)
                safe_rmtree(out, ignore_errors=True)
            final_out = target
        else:
            shutil.copytree(out, target)
        if is_library:
            for ini_file in target.rglob('mod.ini'):
                if ini_file.is_file():
                    ini_file.rename(ini_file.with_name('mod.ini.off'))
    print('INSTALLED', target, flush=True)
    return final_out


def summarize_export_health(pkg_dir: Path, logs_dir: Path | None = None) -> dict[str, Any]:
    """Compute a concise post-export health summary for UI badges & diagnostics."""
    ini_path = pkg_dir / 'mod.ini'
    if not ini_path.is_file():
        ini_path = pkg_dir / 'mod.ini.off'
    switches = 0
    controls = 0
    has_physics = False
    if ini_path.is_file():
        ini_txt = ini_path.read_text(encoding='utf-8', errors='replace')
        switches = len(
            re.findall(r'^\[KeySwitch[^\]]*\]', ini_txt, re.MULTILINE | re.IGNORECASE)
        )
        controls = len(
            re.findall(
                r'^\[(?:(?:Shape)?Control|ParameterEfmiShape_|Parameter_efmi_shape_)[^\]]*\]',
                ini_txt,
                re.MULTILINE | re.IGNORECASE,
            )
        )
        has_physics = bool(
            re.search(r'^\[ResourcePhysics[^\]]*\]', ini_txt, re.MULTILINE | re.IGNORECASE)
        )
    ignored = {'ui', '.studio-tex-audit', '.studio-tex-backup', '.studio-tex-journal', '.orig_textures_backup'}
    mesh_files: set[Path] = {
        p.resolve() for p in pkg_dir.rglob('*.mesh')
        if p.relative_to(pkg_dir).parts[0] not in ignored and p.is_file()
    }
    meshes_subdir = pkg_dir / 'meshes'
    if meshes_subdir.is_dir():
        mesh_files.update(
            p.resolve() for p in meshes_subdir.rglob('*.effres') if p.is_file()
        )
    meshes = len(mesh_files)
    textures = sum(
        1
        for p in pkg_dir.rglob('*')
        if p.is_file()
        and p.suffix.lower() in ('.dds', '.png')
        and p.relative_to(pkg_dir).parts[0] not in ignored
        and not p.stem.lower().startswith('preview')
    )
    has_preview = any(
        (pkg_dir / f'preview{ext}').is_file() for ext in ('.jpg', '.jpeg', '.png', '.webp')
    )
    repaired = 0
    if logs_dir and logs_dir.is_dir():
        for lf in logs_dir.glob('*.log'):
            try:
                txt = lf.read_text(encoding='utf-8', errors='replace')
                for m in re.finditer(
                    r'DEGENERATE_TRIANGLES_REPAIRED\s+\S+\s+uv=(\d+)\s+position=(\d+)\s+normals=(\d+)',
                    txt,
                ):
                    repaired += int(m.group(1)) + int(m.group(2)) + int(m.group(3))
            except OSError:
                pass
    return {
        'meshes': meshes,
        'textures': textures,
        'switches': switches,
        'controls': controls,
        'physics': has_physics,
        'repairedTriangles': repaired,
        'hasPreview': has_preview,
    }


def find_mod_preview_image(mod_root: Path) -> Path | None:
    """Locate the best preview image in ``mod_root`` or its wrapper parent."""
    exts = ('.png', '.jpg', '.jpeg', '.webp')
    bad_stems = frozenset(
        {
            'logo',
            'icon',
            'button',
            'slot',
            'slothover',
            'menu',
            'bg',
            'ui',
            'panel',
            'eff',
            'k',
            'mme',
            'panel_icon',
        }
    )
    skip_parents = frozenset(
        {'efmi-mods', 'downloads', 'reconvert-inputs', 'work', 'jobs', 'inputs', 'mods'}
    )
    search_dirs = [mod_root]
    cur = mod_root.parent
    for _ in range(2):
        if (
            cur != mod_root
            and cur.is_dir()
            and cur.name.lower() not in skip_parents
            and cur.parent.name.lower() not in skip_parents
        ):
            try:
                subdirs = [d for d in cur.iterdir() if d.is_dir()]
                if len(subdirs) <= 3:
                    search_dirs.append(cur)
                    cur = cur.parent
                    continue
            except OSError:
                pass
        break

    candidates: list[tuple[tuple[int, int, int, int], Path]] = []
    for depth, sdir in enumerate(search_dirs):
        try:
            entries = list(sdir.iterdir())
        except OSError:
            continue
        for p in entries:
            if not p.is_file() or p.suffix.lower() not in exts:
                continue
            stem = p.stem.lower()
            if (
                stem in bad_stems
                or any(stem.startswith(b) for b in ('bg_', 'ui_', 'slot', 'icon_', 'btn_'))
                or (stem.startswith('ui') and stem[2:].isdigit())
            ):
                continue
            try:
                sz = p.stat().st_size
            except OSError:
                continue
            if sz < 8192:
                continue
            if stem == 'preview':
                prio = 100
            elif stem in ('1', '0', 'cover', 'thumb', 'thumbnail', 'banner'):
                prio = 90
            elif any(tok in stem for tok in ('preview', 'cover', '展示', '预览', '效果')):
                prio = 80
            else:
                prio = 50 - depth * 5
            candidates.append(((1 if prio >= 80 else 0, 1 if depth == 0 else 0, prio, sz), p))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]


def copy_official_skeletons(eff_source: Path, out_dir: Path, dry: bool = False) -> list[str]:
    """Copy the official package's EFFSKEL rest-hierarchy sidecars into the export.

    The viewer rebuilds skeleton rest poses from mesh inverse-bind matrices, but
    physics-chain intermediate bones (e.g. ``hair_L_d_01_jnt``) carry no skin
    weights and therefore have no inverse-bind entry. AnimeStudio's ``.skeleton``
    sidecar is the authoritative rest hierarchy for those nodes; without it the
    parent-chain inheritance breaks during clip retargeting and hair/physics
    geometry trails behind in rest position (visible as stretched "curtain"
    artifacts in animated poses).

    The files are viewer-only sidecars and must NOT be registered as
    ``[Skeleton*]`` sections in ``mod.ini``: the EFF runtime parses every
    declared skeleton as a Format-3 kind-8 resource (``type=skeleton`` plus a
    sha256-enveloped payload), and any deviation rejects the *entire* Mod at
    catalog build time (``DEMAND-AUTHOR-MOD-SKIP``). The runtime only consumes
    an author skeleton when a ``[Mesh*]`` section references it through
    ``skeleton=<id>`` and the rig adds non-source bones, neither of which
    applies to EFMI conversions, so registration never benefits the game.
    The viewer discovers the sidecars by scanning ``skeletons/`` directly.
    """
    src_dir = Path(eff_source) / 'skeletons'
    if not src_dir.is_dir():
        return []
    copied: list[str] = []
    if not dry:
        dst_dir = Path(out_dir) / 'skeletons'
        dst_dir.mkdir(parents=True, exist_ok=True)
        for skl in sorted(src_dir.glob('*.skeleton')):
            target = dst_dir / skl.name
            if not target.exists() or target.stat().st_size != skl.stat().st_size:
                shutil.copy2(skl, target)
            copied.append(skl.name)
    else:
        copied = [skl.name for skl in sorted(src_dir.glob('*.skeleton'))]
    return copied


def copy_mod_preview(mod_root: Path, out_dir: Path, dry: bool = False) -> Path | None:
    """Copy or convert the best source mod preview image into ``<out_dir>/preview.jpg``."""
    src = find_mod_preview_image(mod_root)
    if src is None:
        return None
    if dry:
        return out_dir / 'preview.jpg'
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob('preview.*'):
        old.unlink(missing_ok=True)
    dst = out_dir / 'preview.jpg'
    try:
        from PIL import Image
        with Image.open(src) as im:
            rgb = im.convert('RGB')
            rgb.thumbnail((768, 768), Image.Resampling.LANCZOS)
            rgb.save(dst, format='JPEG', quality=88, optimize=True)
        print(
            f'[preview] saved {dst.name} from {src.name} ({dst.stat().st_size // 1024} KB)',
            flush=True,
        )
        return dst
    except (ImportError, OSError, ValueError):
        ext = src.suffix.lower()
        if ext in ('.jpg', '.jpeg', '.png'):
            fallback = out_dir / f'preview{ext}'
            shutil.copy2(src, fallback)
            print(f'[preview] copied {fallback.name} from {src.name}', flush=True)
            return fallback
        return None
