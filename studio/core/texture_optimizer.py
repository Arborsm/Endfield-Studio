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
import tempfile
from typing import Any

from studio import platform_compat as pc
from studio.deps.resolver import DependencyResolver
from studio.i18n import tr
from studio.paths import resource_root

BACKUP_DIR_NAME = '.orig_textures_backup'

# DXGI format IDs
DXGI_R8G8B8A8_UNORM = 28
DXGI_R8G8B8A8_UNORM_SRGB = 29
DXGI_BC5_UNORM = 83
DXGI_BC5_SNORM = 84
DXGI_BC7_UNORM = 98
DXGI_BC7_UNORM_SRGB = 99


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
    is_srgb = dxgi in (DXGI_BC7_UNORM_SRGB, DXGI_R8G8B8A8_UNORM_SRGB)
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


def parse_ini_texture_linear_map(mod_dir: Path) -> dict[str, bool]:
    """Read `dds=textures/...` + `linear=true/false` from mod.ini / mod.ini.off."""
    linear_map: dict[str, bool] = {}
    inis = list(mod_dir.glob('mod.ini')) + list(mod_dir.glob('mod.ini.off'))
    if not inis:
        return linear_map
    cur_dds = ''
    for raw in inis[0].read_text(encoding='utf-8', errors='ignore').splitlines():
        s = raw.strip()
        if s.startswith('['):
            cur_dds = ''
            continue
        low = s.lower()
        if low.startswith('dds='):
            cur_dds = s.split('=', 1)[1].strip().replace('\\', '/').lower()
        elif low.startswith('linear=') and cur_dds:
            linear_map[cur_dds] = low.split('=', 1)[1].strip() == 'true'
    return linear_map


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


def analyze_packages(
    mod_dirs: list[Path],
    max_dim: int = 2048,
    compress_rgba: bool = True,
    half_step: bool = False,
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
        lmap = parse_ini_texture_linear_map(md)
        for p in _iter_package_dds(md):
            info = read_dds_info(p)
            if not info:
                continue
            total_dds += 1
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
) -> dict[str, Any]:
    """Optimize oversized/uncompressed DDS textures across one or more EFF packages."""
    texconv = find_texconv(root)
    if texconv is None:
        raise RuntimeError(tr('texture_optimizer.errors.texconv_missing'))

    tasks: list[tuple[Path, Path, dict[str, Any], int, int, str]] = []
    skipped = 0
    for md in mod_dirs:
        md = Path(md).resolve()
        lmap = parse_ini_texture_linear_map(md)
        for p in _iter_package_dds(md):
            info = read_dds_info(p)
            if not info:
                skipped += 1
                continue
            spec = _choose_target_spec(
                p, md, info, lmap, max_dim, compress_rgba, half_step=half_step
            )
            if spec is not None:
                tasks.append((md, p, info, spec[0], spec[1], spec[2]))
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
        item: tuple[Path, Path, dict[str, Any], int, int, str],
    ) -> tuple[str, int, int, str]:
        if cancel_check and cancel_check():
            return 'cancelled', 0, 0, ''
        md, dds_path, info, nw, nh, fmt = item
        orig_sz = info['size']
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
                str(dds_path),
            ]
            cp = pc.run_tool(texconv, args, capture=True)
            out_file = Path(td) / (dds_path.stem + '.dds')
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
    print(f'[PROGRESS] {json.dumps(payload, ensure_ascii=False)}', flush=True)


def run_texopt_cli(argv: list[str] | None = None) -> int:
    """Execute texture optimization CLI arguments and stream progress."""
    ap = argparse.ArgumentParser()
    ap.add_argument('--mods', required=True, help='JSON file containing a list of mod directories')
    ap.add_argument('--max-dim', type=int, default=2048)
    ap.add_argument('--no-compress', action='store_true')
    ap.add_argument('--half-step', action='store_true')
    ap.add_argument('--backup', action='store_true')
    ap.add_argument('--analyze-only', action='store_true')
    args = ap.parse_args(argv)

    mod_dirs = [Path(p) for p in json.loads(Path(args.mods).read_text(encoding='utf-8'))]
    root = resource_root()

    if args.analyze_only:
        result = analyze_packages(
            mod_dirs,
            max_dim=args.max_dim,
            compress_rgba=not args.no_compress,
            half_step=args.half_step,
        )
        print(f'ANALYSIS {json.dumps(result)}', flush=True)
        return 0

    result = optimize_eff_packages(
        root,
        mod_dirs,
        max_dim=args.max_dim,
        compress_rgba=not args.no_compress,
        half_step=args.half_step,
        backup=args.backup,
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
    return 0 if result['failed'] == 0 else 1
