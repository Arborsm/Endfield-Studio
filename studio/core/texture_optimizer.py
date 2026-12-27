"""Optional VRAM / Texture Optimizer for EFF Format 3 Mod packages.

Downscales oversized 8K/4K DDS textures (e.g. 8192x8192 = 64 MB each) and
compresses uncompressed RGBA8 textures to hardware-friendly BC7_UNORM /
BC7_UNORM_SRGB (or preserves BC5_UNORM for normal maps) using texconv.exe.

EFF Format 3 mod.ini references textures purely by relative path (`dds=textures/...`)
and reads width/height/format from the DDS header at runtime, so optimizing DDS
in-place is 100% compatible without re-exporting meshes or materials.
"""
from __future__ import annotations

import argparse
from collections.abc import Callable
import concurrent.futures
import json
import os
from pathlib import Path
import re
import shutil
import struct
import sys
import tempfile
import time
from typing import Any

from studio import platform_compat as pc
from studio.deps.native_tools import LOCAL_TOOLS_ONLY_ENV
from studio.deps.progress import ensure_utf8_stdio
from studio.deps.resolver import DependencyResolver
from studio.i18n import tr
from studio.paths import data_root as default_data_root, migrate_work_layout, resource_root

BACKUP_DIR_NAME = '.orig_textures_backup'

# DXGI format IDs
DXGI_R8G8B8A8_UNORM = 28
DXGI_R8G8B8A8_UNORM_SRGB = 29
DXGI_BC1_UNORM_SRGB = 72
DXGI_BC2_UNORM_SRGB = 75
DXGI_BC3_UNORM_SRGB = 78
DXGI_BC5_UNORM = 83
DXGI_BC5_SNORM = 84
DXGI_B8G8R8A8_UNORM_SRGB = 91
DXGI_B8G8R8X8_UNORM_SRGB = 93
DXGI_BC7_UNORM = 98
DXGI_BC7_UNORM_SRGB = 99
_SRGB_DXGI_FORMATS = frozenset({
    DXGI_R8G8B8A8_UNORM_SRGB,
    DXGI_BC1_UNORM_SRGB,
    DXGI_BC2_UNORM_SRGB,
    DXGI_BC3_UNORM_SRGB,
    DXGI_B8G8R8A8_UNORM_SRGB,
    DXGI_B8G8R8X8_UNORM_SRGB,
    DXGI_BC7_UNORM_SRGB,
})


def find_texconv(root: Path) -> Path | None:
    resolver = DependencyResolver(
        root,
        interactive=False,
        assume_yes=False,
        allow_download=False,
    )
    tools_dir = resolver.find_eff_native_tools()
    if tools_dir:
        cand = tools_dir / 'nativepack' / 'texconv.exe'
        if cand.is_file():
            return cand.resolve()
    if os.environ.get(LOCAL_TOOLS_ONLY_ENV) == '1':
        return None
    which = shutil.which('texconv')
    return Path(which).resolve() if which else None


def read_dds_info(path: Path) -> dict[str, Any] | None:
    """Parse basic DDS header (width, height, mips, fourcc, dxgi_format, is_srgb, is_uncompressed)."""
    try:
        with path.open('rb') as stream:
            hdr = stream.read(148)
    except OSError:
        return None
    if len(hdr) < 128 or hdr[:4] != b'DDS ':
        return None
    h, w, _pitch, _depth, mips = struct.unpack_from('<IIIII', hdr, 12)
    pf_flags, fourcc, rgb_bits = struct.unpack_from('<I4sI', hdr, 80)
    dxgi = struct.unpack_from('<I', hdr, 128)[0] if (fourcc == b'DX10' and len(hdr) >= 148) else 0
    is_bc5 = (dxgi in (DXGI_BC5_UNORM, DXGI_BC5_SNORM)) or (fourcc in (b'ATI2', b'BC5U', b'BC5S'))
    is_bc7 = dxgi in (DXGI_BC7_UNORM, DXGI_BC7_UNORM_SRGB)
    is_uncompressed = (dxgi in (DXGI_R8G8B8A8_UNORM, DXGI_R8G8B8A8_UNORM_SRGB)) or (
        fourcc == b'\x00\x00\x00\x00' and bool(pf_flags & 0x40) and rgb_bits >= 24
    )
    is_srgb = dxgi in _SRGB_DXGI_FORMATS
    return {
        'width': int(w),
        'height': int(h),
        'mips': max(1, int(mips)),
        'dxgi': int(dxgi),
        'is_bc5': is_bc5,
        'is_bc7': is_bc7,
        'is_uncompressed': is_uncompressed,
        'is_srgb': is_srgb,
        'size': path.stat().st_size,
    }


def texconv_png_decode_format(path: Path) -> str:
    """Return an explicit RGBA8 DXGI format for ``texconv -ft png``.

    WIC's PNG encoder rejects non-RGBA intermediate formats such as ``R8G8_UNORM``
    (produced when decompressing ``BC5_UNORM`` / ``BC5_SNORM`` normal maps) with
    ``0x80070032`` (``ERROR_NOT_SUPPORTED``). Passing ``-f R8G8B8A8_UNORM`` for
    linear inputs and ``-f R8G8B8A8_UNORM_SRGB`` for sRGB inputs guarantees WIC
    compatibility without unwanted gamma conversion.
    """
    info = read_dds_info(path)
    if info and info.get('is_srgb'):
        return 'R8G8B8A8_UNORM_SRGB'
    return 'R8G8B8A8_UNORM'


def parse_ini_texture_linear_map(mod_dir: Path) -> dict[str, bool]:
    """Read `dds=textures/...` + `linear=true/false` from mod.ini / mod.ini.off."""
    return _texture_linear_settings(mod_dir)[0]


def _texture_linear_settings(mod_dir: Path) -> tuple[dict[str, bool], set[str]]:
    from studio.pipeline.efmi.vanilla_base import _read_ini

    ini = next((p for name in ('mod.ini', 'mod.ini.off') if (p := mod_dir / name).is_file()), None)
    if ini is None:
        return {}, set()
    _, sections, _ = _read_ini(ini)
    by_path: dict[str, set[bool | None]] = {}
    for section in sections:
        if not section.name.startswith('Texture'):
            continue
        fields = {k.strip(): v.strip() for line in section.lines if '=' in line for k, v in [line.split('=', 1)]}
        if path := fields.get('dds'):
            rel = path.replace('\\', '/').lower()
            raw = fields.get('linear', '').lower()
            by_path.setdefault(rel, set()).add(None if not raw else raw in ('true', '1'))
    return (
        {rel: True in values for rel, values in by_path.items() if len(values) == 1 and None not in values},
        {rel for rel, values in by_path.items() if len(values) > 1},
    )


def _choose_target_spec(
    dds_path: Path,
    mod_dir: Path,
    info: dict[str, Any],
    linear_map: dict[str, bool],
    max_dim: int,
    compress_rgba: bool,
    half_step: bool = False,
    generate_mips: bool = False,
) -> tuple[int, int, str] | None:
    """Return (new_w, new_h, texconv_format) if file needs optimization, else None."""
    w, h = info['width'], info['height']
    if w <= 0 or h <= 0:
        return None

    longest = max(w, h)
    if half_step:
        if longest >= 4096:
            target_long = max(2048, longest // 2)
            need_resize = target_long < longest
        else:
            target_long = longest
            need_resize = False
    else:
        target_long = max_dim
        need_resize = max_dim > 0 and longest > max_dim

    need_compress = compress_rgba and info['is_uncompressed']
    need_mips = generate_mips and info['mips'] <= 1 and max(w, h) >= 32
    if not need_resize and not need_compress and not need_mips:
        return None

    if need_resize:
        scale = float(target_long) / float(longest)
        new_w = max(4, (int(round(w * scale)) // 4) * 4)
        new_h = max(4, (int(round(h * scale)) // 4) * 4)
    else:
        new_w, new_h = w, h

    rel = dds_path.relative_to(mod_dir).as_posix().lower()
    if info['is_bc5']:
        fmt = 'BC5_UNORM'
    elif rel in linear_map:
        fmt = 'BC7_UNORM' if linear_map[rel] else 'BC7_UNORM_SRGB'
    elif info['is_srgb']:
        fmt = 'BC7_UNORM_SRGB'
    elif re.search(
        r'(?:normal|_n\.|_hn\.|lightmap|_p\.|_m\.|emissive|emission)',
        dds_path.name,
        re.IGNORECASE,
    ):
        fmt = 'BC7_UNORM'
    else:
        fmt = 'BC7_UNORM_SRGB' if info['dxgi'] == DXGI_BC7_UNORM_SRGB else 'BC7_UNORM'
    return new_w, new_h, fmt


def _iter_package_dds(mod_dir: Path) -> list[Path]:
    tex_dir = mod_dir / 'textures'
    if not tex_dir.is_dir():
        return []
    return sorted(p for p in tex_dir.rglob('*.dds') if p.is_file())


def scan_dds_inventory(mod_dir: Path) -> list[dict[str, Any]]:
    """Return lightweight DDS-header inventory for one EFF package."""
    out: list[dict[str, Any]] = []
    for path in _iter_package_dds(Path(mod_dir)):
        info = read_dds_info(path)
        if not info:
            continue
        out.append({'path': path, **info})
    return out


def estimate_direct_resize_mb(
    inventory: list[dict[str, Any]],
    *,
    max_dim: int,
    compress_rgba: bool = True,
    generate_mips: bool = True,
) -> dict[str, float]:
    """Conservative byte estimate for direct resize/compression, without UV repacking."""
    before = 0
    after = 0
    candidates = 0
    for info in inventory:
        size = int(info.get('size') or 0)
        longest = max(int(info.get('width') or 0), int(info.get('height') or 0))
        if longest <= 0 or size <= 0:
            continue
        scale = 1.0
        if max_dim > 0 and longest > max_dim:
            scale = float(max_dim) / float(longest)
        changed = scale < 1.0
        est = float(size) * scale * scale
        if compress_rgba and info.get('is_uncompressed'):
            est *= 0.25
            changed = True
        if generate_mips and int(info.get('mips') or 1) <= 1 and longest >= 32:
            est *= 1.33
            changed = True
        if changed:
            candidates += 1
            before += size
            after += est
    return {
        'beforeMb': round(before / 1048576, 1),
        'afterMb': round(after / 1048576, 1),
        'savedMb': round(max(0.0, before - after) / 1048576, 1),
        'candidates': candidates,
    }


def analyze_packages(
    mod_dirs: list[Path],
    max_dim: int = 2048,
    compress_rgba: bool = True,
    half_step: bool = False,
    generate_mips: bool = False,
) -> dict[str, Any]:
    """Scan packages and estimate VRAM / disk savings before running texconv."""
    total_dds = 0
    candidate_dds = 0
    before_bytes = 0
    est_after_bytes = 0
    backup_mods = 0

    for md in mod_dirs:
        if (md / BACKUP_DIR_NAME).is_dir():
            backup_mods += 1
        lmap, mixed_paths = _texture_linear_settings(md)
        for p in _iter_package_dds(md):
            info = read_dds_info(p)
            if not info:
                continue
            total_dds += 1
            if p.relative_to(md).as_posix().lower() in mixed_paths:
                continue
            spec = _choose_target_spec(
                p, md, info, lmap, max_dim, compress_rgba, half_step=half_step, generate_mips=generate_mips
            )
            if spec is not None:
                nw, nh, _fmt = spec
                candidate_dds += 1
                before_bytes += info['size']
                bpp = 1.0
                mip_factor = 1.33 if info['mips'] > 1 else 1.0
                est_after_bytes += int(nw * nh * bpp * mip_factor)

    return {
        'mod_count': len(mod_dirs),
        'total_dds': total_dds,
        'candidate_dds': candidate_dds,
        'before_mb': round(before_bytes / 1048576, 1),
        'est_after_mb': round(est_after_bytes / 1048576, 1),
        'est_saved_mb': round(max(0, before_bytes - est_after_bytes) / 1048576, 1),
        'backup_mods': backup_mods,
    }


def optimize_eff_packages(
    root: Path,
    mod_dirs: list[Path],
    max_dim: int = 2048,
    compress_rgba: bool = True,
    half_step: bool = False,
    backup: bool = False,
    generate_mips: bool = False,
    progress_cb: Callable[[int, int, str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    max_workers: int = 4,
    skip_rel_paths: set[str] | None = None,
    backup_source_dir: str | None = None,
) -> dict[str, Any]:
    """Optimize oversized/uncompressed DDS textures across one or more EFF packages."""
    texconv = find_texconv(root)
    if texconv is None:
        raise RuntimeError(tr('texture_optimizer.errors.texconv_missing'))

    skip_low = {s.replace('\\', '/').lower() for s in (skip_rel_paths or ())}
    tasks: list[tuple[Path, Path, Path, dict[str, Any], int, int, str]] = []
    skipped = 0
    for md in mod_dirs:
        md = Path(md).resolve()
        lmap, mixed_paths = _texture_linear_settings(md)
        for p in _iter_package_dds(md):
            rel_posix = p.relative_to(md).as_posix().lower()
            if rel_posix in skip_low or rel_posix in mixed_paths:
                skipped += 1
                continue
            src_p = p
            if backup_source_dir:
                cand = md / backup_source_dir / p.relative_to(md)
                if cand.is_file():
                    src_p = cand
            info = read_dds_info(src_p)
            if not info:
                skipped += 1
                continue
            spec = _choose_target_spec(
                p, md, info, lmap, max_dim, compress_rgba, half_step=half_step,
                generate_mips=generate_mips,
            )
            if spec is not None:
                tasks.append((md, p, src_p, info, spec[0], spec[1], spec[2]))
            else:
                skipped += 1

    total = len(tasks)
    if total == 0:
        return {
            'optimized': 0,
            'skipped': skipped,
            'failed': 0,
            'before_mb': 0.0,
            'after_mb': 0.0,
            'saved_mb': 0.0,
        }

    def _run_one(
        item: tuple[Path, Path, Path, dict[str, Any], int, int, str],
    ) -> tuple[str, int, int, str]:
        if cancel_check and cancel_check():
            return 'cancelled', 0, 0, ''
        md, dds_path, src_path, info, nw, nh, fmt = item
        orig_sz = dds_path.stat().st_size if dds_path.is_file() else info['size']
        mips_arg = '0' if (generate_mips or info['mips'] != 1) else '1'
        with tempfile.TemporaryDirectory(prefix='eff_texopt_') as td:
            args = [
                '-f',
                fmt,
                '-dx10',
                '-w',
                str(nw),
                '-h',
                str(nh),
                '-m',
                mips_arg,
                '-y',
                '-nologo',
                '-o',
                td,
                str(src_path),
            ]
            cp = pc.run_tool(texconv, args, capture=True)
            out_file = Path(td) / (src_path.stem + '.dds')
            if cp.returncode != 0 or not out_file.is_file():
                tail = (cp.stdout or '').strip()[-160:]
                return 'failed', orig_sz, orig_sz, f'{dds_path.name}: {tail}'
            new_sz = out_file.stat().st_size
            if new_sz < 148:
                return 'failed', orig_sz, orig_sz, f'{dds_path.name}: output too small'
            if backup:
                bdir = md / BACKUP_DIR_NAME
                rel = dds_path.relative_to(md)
                bdst = bdir / rel
                if not bdst.is_file():
                    bdst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(dds_path, bdst)
            shutil.copy2(out_file, dds_path)
            return 'ok', orig_sz, new_sz, f'{md.name}/{dds_path.name} ({info["width"]}→{nw})'

    optimized = 0
    failed = 0
    before_bytes = 0
    after_bytes = 0
    errors: list[str] = []
    done = 0

    workers = max(1, min(max_workers, os.cpu_count() or 4, total))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(_run_one, t) for t in tasks]
        for fut in concurrent.futures.as_completed(futs):
            status, b_sz, a_sz, msg = fut.result()
            done += 1
            if status == 'ok':
                optimized += 1
                before_bytes += b_sz
                after_bytes += a_sz
            elif status == 'failed':
                failed += 1
                errors.append(msg)
            if progress_cb:
                progress_cb(done, total, msg)

    return {
        'optimized': optimized,
        'skipped': skipped,
        'failed': failed,
        'before_mb': round(before_bytes / 1048576, 1),
        'after_mb': round(after_bytes / 1048576, 1),
        'saved_mb': round(max(0, before_bytes - after_bytes) / 1048576, 1),
        'errors': errors[:10],
    }


def restore_texture_backups(mod_dirs: list[Path]) -> dict[str, int]:
    """Restore original DDS textures saved in .orig_textures_backup and clean backup dirs."""
    restored_files = 0
    restored_mods = 0
    for md in mod_dirs:
        bdir = Path(md) / BACKUP_DIR_NAME
        if not bdir.is_dir():
            continue
        any_here = False
        for src in bdir.rglob('*.dds'):
            if not src.is_file():
                continue
            rel = src.relative_to(bdir)
            dst = Path(md) / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            restored_files += 1
            any_here = True
        shutil.rmtree(bdir, ignore_errors=True)
        if any_here:
            restored_mods += 1
    return {'restored_mods': restored_mods, 'restored_files': restored_files}


def emit_texopt_progress(done: int, total: int, name: str) -> None:
    """Emit a structured `[PROGRESS]` line for job-stream consumers."""
    percent = round(done / total * 100, 1) if total else 100.0
    payload = {
        'stage': 'texopt',
        'step': 'optimize',
        'name': name,
        'percent': percent,
        'done': done,
        'total': total,
    }
    print(f'[PROGRESS] {json.dumps(payload, ensure_ascii=True)}', flush=True)


def run_texopt_cli(argv: list[str] | None = None) -> int:
    """Execute texture optimization CLI arguments and stream progress."""
    ensure_utf8_stdio()
    ap = argparse.ArgumentParser()
    ap.add_argument('--mods', required=True, help='JSON file containing a list of mod directories')
    ap.add_argument('--max-dim', type=int, default=2048)
    ap.add_argument('--no-compress', action='store_true')
    ap.add_argument('--half-step', action='store_true')
    ap.add_argument('--backup', action='store_true')
    ap.add_argument('--generate-mips', action='store_true')
    ap.add_argument('--sampling-tier', choices=['lossless', '4k', '2k', '1k'], default=None)
    ap.add_argument('--skip-textures', action='store_true')
    ap.add_argument('--generate-lods', action='store_true')
    ap.add_argument('--lod-preset', choices=['quality', 'balanced', 'performance'], default='quality')
    ap.add_argument('--no-lod-protect-face', action='store_true')
    ap.add_argument('--no-lod-protect-hair', action='store_true')
    ap.add_argument('--data-root', default=None, help='Optional data root containing official .eff sources')
    ap.add_argument('--analyze-only', action='store_true')
    ap.add_argument('--delete-mods-file', action='store_true')
    args = ap.parse_args(argv)

    mods_file = Path(args.mods)
    try:
        mod_dirs = [Path(p) for p in json.loads(mods_file.read_text(encoding='utf-8'))]
    finally:
        if args.delete_mods_file:
            mods_file.unlink(missing_ok=True)
    root = resource_root()
    d_root = Path(args.data_root).resolve() if args.data_root else default_data_root()
    migrate_work_layout(d_root)

    if args.analyze_only:
        result = analyze_packages(
            mod_dirs,
            max_dim=args.max_dim,
            compress_rgba=not args.no_compress,
            half_step=args.half_step,
            generate_mips=args.generate_mips,
        )
        print(f'ANALYSIS {json.dumps(result)}', flush=True)
        return 0

    if args.sampling_tier or args.generate_lods:
        from studio.ecosystems.eff.atlas_repacker import _save_backup_file, optimize_package_textures

        tier = args.sampling_tier or '4k'
        cap_by_tier = {'lossless': 4096, '4k': 4096, '2k': 2048, '1k': 1024}
        cap = cap_by_tier[tier]
        total = len(mod_dirs)
        optimized_mods = 0
        failed_mods = 0
        repacked_textures = 0
        repacked_meshes = 0
        direct_optimized = 0
        lod_mods = 0
        lod_meshes = 0
        lod_skipped = 0
        saved_mb = 0.0
        errors: list[str] = []

        def _write_batch_meta(md: Path, direct: dict[str, Any], *, uv_mode: str | None) -> None:
            meta_path = md / '.studio-tex-opt.json'
            existing: dict[str, Any] = {}
            try:
                if meta_path.is_file():
                    existing = json.loads(meta_path.read_text(encoding='utf-8'))
            except (OSError, ValueError, TypeError):
                existing = {}
            meta = {
                **existing,
                'version': 1,
                'mode': uv_mode or existing.get('mode') or 'downscale',
                'maxDim': cap,
                'generateMips': bool(args.generate_mips),
                'optimizedAt': time.strftime('%Y-%m-%d %H:%M:%S'),
                'optimized': int(direct.get('optimized') or 0),
                'directSavedMb': float(direct.get('saved_mb') or 0.0),
            }
            try:
                meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding='utf-8')
            except OSError:
                pass

        for index, md in enumerate(mod_dirs, 1):
            emit_texopt_progress(index - 1, total, f'{md.name} ({index}/{total})')
            mod_ok = True
            if not args.skip_textures and args.sampling_tier:
                try:
                    mode = 'lossless' if tier == 'lossless' else 'tight4k'
                    res = optimize_package_textures(
                        md,
                        mode=mode,
                        max_dim=cap,
                        generate_mips=args.generate_mips,
                        compress_rgba=not args.no_compress,
                        backup=args.backup,
                        data_root=d_root,
                        resource_root=root,
                        progress_cb=None,
                    )
                    repacked = int(res.get('repackedTextures') or 0)
                    repacked_paths = {
                        str(p).replace('\\', '/').lower()
                        for p in (res.get('repackedTexturePaths') or [])
                    }
                    repacked_textures += repacked
                    repacked_meshes += int(res.get('repackedMeshes') or 0)
                    saved_mb += float(res.get('savedMb') or 0.0)

                    # For textures not handled by UV repacking (wrap/offset UVs or
                    # single-mesh non-atlas textures), run the direct hardware pass
                    # while skipping just-repacked textures. Only read from the backup
                    # directory when no meshes were backed up (meaning meshes stay in
                    # original UV space) so generational quality is preserved safely.
                    if tier != 'lossless':
                        if args.backup:
                            tex_dir = md / 'textures'
                            if tex_dir.is_dir():
                                for dds in tex_dir.rglob('*.dds'):
                                    if dds.is_file():
                                        _save_backup_file(md, dds.relative_to(md).as_posix())
                        has_mesh_backup = (md / '.studio-tex-backup' / 'meshes').is_dir()
                        direct_backup_src = (
                            '.studio-tex-backup'
                            if (md / '.studio-tex-backup').is_dir() and not has_mesh_backup
                            else None
                        )
                        direct = optimize_eff_packages(
                            d_root,
                            [md],
                            max_dim=cap,
                            compress_rgba=not args.no_compress,
                            half_step=False,
                            backup=False,
                            generate_mips=args.generate_mips,
                            progress_cb=None,
                            skip_rel_paths=repacked_paths,
                            backup_source_dir=direct_backup_src,
                        )
                        direct_optimized += int(direct.get('optimized') or 0)
                        saved_mb += float(direct.get('saved_mb') or direct.get('savedMb') or 0.0)
                        if int(direct.get('optimized') or 0) > 0 or repacked > 0:
                            _write_batch_meta(md, direct, uv_mode=mode if repacked > 0 else None)
                except Exception as exc:  # noqa: BLE001 - batch must continue across mods
                    if tier != 'lossless':
                        try:
                            if args.backup:
                                tex_dir = md / 'textures'
                                if tex_dir.is_dir():
                                    for dds in tex_dir.rglob('*.dds'):
                                        if dds.is_file():
                                            _save_backup_file(md, dds.relative_to(md).as_posix())
                            has_mesh_backup = (md / '.studio-tex-backup' / 'meshes').is_dir()
                            direct_backup_src = (
                                '.studio-tex-backup'
                                if (md / '.studio-tex-backup').is_dir() and not has_mesh_backup
                                else None
                            )
                            direct = optimize_eff_packages(
                                d_root,
                                [md],
                                max_dim=cap,
                                compress_rgba=not args.no_compress,
                                half_step=False,
                                backup=False,
                                generate_mips=args.generate_mips,
                                progress_cb=None,
                                backup_source_dir=direct_backup_src,
                            )
                            direct_optimized += int(direct.get('optimized') or 0)
                            saved_mb += float(direct.get('saved_mb') or direct.get('savedMb') or 0.0)
                            if int(direct.get('optimized') or 0) > 0:
                                _write_batch_meta(md, direct, uv_mode=None)
                            errors.append(f'{md.name}: UV repack unavailable, used direct resize ({exc})')
                        except Exception as direct_exc:  # noqa: BLE001
                            mod_ok = False
                            errors.append(f'{md.name}: {exc}; direct fallback failed: {direct_exc}')
                    else:
                        if total == 1 and not args.generate_lods:
                            mod_ok = False
                        errors.append(f'{md.name}: {exc}')

            # Exact reduction is independent of the Windows UV authoring DLL.
            if not args.skip_textures and args.sampling_tier:
                try:
                    exact = optimize_package_textures(md, mode='exact', backup=args.backup)
                    saved_mb += exact['savedBytes'] / 1048576
                    direct_optimized += exact['optimized']
                    if tier == 'lossless' and exact['optimized']:
                        mod_ok = True
                except (OSError, ValueError) as exc:
                    mod_ok = False
                    errors.append(f'{md.name}: exact DDS optimization failed ({exc})')

            if args.generate_lods:
                try:
                    from studio.ecosystems.eff.lod_generator import (
                        generate_package_lods,
                        inspect_package_lods,
                    )

                    lod_info = inspect_package_lods(md, data_root=d_root, resource_root=root)
                    current_stats = lod_info.get('currentLodStats') or {}
                    has_real_lods = bool(lod_info.get('hasRealLods')) or any(
                        int(k) > 0 and not bool(v.get('sharedWithLod0'))
                        for k, v in current_stats.items()
                        if str(k).isdigit()
                    )
                    has_custom_lods = has_real_lods and not bool(lod_info.get('hasAutoLod'))
                    target_levels = [
                        int(lvl)
                        for lvl in (
                            lod_info.get('targetLodLevels')
                            or [
                                x
                                for x in (lod_info.get('availableLodLevels') or [])
                                if int(x) > 0
                            ]
                        )
                        if int(lvl) in (1, 2, 3)
                    ]
                    if has_custom_lods:
                        lod_skipped += 1
                        print(f'[lod] skip {md.name}: already has authored multi-LOD', flush=True)
                    elif not lod_info.get('hasOfficialSource'):
                        lod_skipped += 1
                        errors.append(f'{md.name}: LOD skipped (official .eff source not found)')
                    elif not target_levels:
                        lod_skipped += 1
                        print(f'[lod] skip {md.name}: no target LOD1~3 levels available', flush=True)
                    else:
                        emit_texopt_progress(
                            index - 1,
                            total,
                            f'{md.name} LOD ({args.lod_preset}) ({index}/{total})',
                        )
                        lod_res = generate_package_lods(
                            md,
                            levels=target_levels,
                            preset=args.lod_preset,
                            protect_face=not args.no_lod_protect_face,
                            protect_hair=not args.no_lod_protect_hair,
                            backup=args.backup,
                            data_root=d_root,
                            resource_root=root,
                        )
                        gen_cnt = int(lod_res.get('generatedMeshes') or 0)
                        if gen_cnt > 0:
                            lod_mods += 1
                            lod_meshes += gen_cnt
                            print(
                                f'[lod] ok {md.name}: generated {gen_cnt} LOD meshes ({args.lod_preset})',
                                flush=True,
                            )
                        else:
                            lod_skipped += 1
                except Exception as lod_exc:  # noqa: BLE001 - continue batch on per-mod LOD error
                    if args.skip_textures:
                        mod_ok = False
                    errors.append(f'{md.name}: LOD failed ({lod_exc})')

            if mod_ok:
                optimized_mods += 1
            else:
                failed_mods += 1
            emit_texopt_progress(index, total, f'{md.name} ({index}/{total})')

        print(
            f"RESULT mods={optimized_mods} failed={failed_mods} "
            f"repacked_textures={repacked_textures} repacked_meshes={repacked_meshes} "
            f"direct_optimized={direct_optimized} saved_mb={saved_mb:.1f} "
            f"lod_mods={lod_mods} lod_meshes={lod_meshes} lod_skipped={lod_skipped}",
            flush=True,
        )
        done_payload = {'stage': 'texopt', 'step': 'done', 'name': 'done', 'percent': 100}
        print(f'[PROGRESS] {json.dumps(done_payload, ensure_ascii=False)}', flush=True)
        for err in errors[:10]:
            print(f'[texopt] {err}', file=sys.stderr, flush=True)
        return 0 if failed_mods == 0 else 1

    result = optimize_eff_packages(
        d_root,
        mod_dirs,
        max_dim=args.max_dim,
        compress_rgba=not args.no_compress,
        half_step=args.half_step,
        backup=args.backup,
        generate_mips=args.generate_mips,
        progress_cb=emit_texopt_progress,
    )
    skipped = result.get('skipped', 0)
    print(
        f"RESULT optimized={result['optimized']} skipped={skipped} "
        f"failed={result['failed']} saved_mb={result['saved_mb']:.1f}",
        flush=True,
    )
    done_payload = {'stage': 'texopt', 'step': 'done', 'name': 'done', 'percent': 100}
    print(f'[PROGRESS] {json.dumps(done_payload, ensure_ascii=False)}', flush=True)
    for err in (result.get('errors') or [])[:10]:
        print(f'[texopt] {err}', file=sys.stderr, flush=True)
    return 0 if result['failed'] == 0 else 1
