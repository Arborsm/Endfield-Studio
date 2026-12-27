"""End-to-end NO-CACHE benchmark for Endfield Studio conversion + viewer/animation chains.

Runs inside an isolated temporary data root so existing caches in ``work/`` and
``inputs/`` are NEVER touched or polluted, while reusing the installed toolchain
(Blender, EFF_Blender, AnimeStudio, endfield_assets.eidx) via ``EFMI2EFF_DEPS_DIR``.

Usage:
    python scripts/dev/bench_cold_pipeline.py [--mod <efmi_mod_dir>] [--character ardelia] [--skip-convert] [--skip-viewer]
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.paths import Work, data_root, resolve_deps_dir  # noqa: E402


def _section(title: str) -> None:
    print(f'\n==================== {title} ====================', flush=True)


def _fmt(sec: float) -> str:
    return f'{sec * 1000:7.1f} ms' if sec < 1.0 else f'{sec:7.2f} s '


def bench_viewer_and_animation(character: str, mod_pkg: Path | None) -> dict:
    _section(f'COLD VIEWER + ANIMATION BENCHMARK (character={character})')
    from studio.server.context import ServerContext
    from studio.server.methods import build_registry

    results: dict[str, float] = {}
    with tempfile.TemporaryDirectory(prefix='bench-viewer-') as td:
        temp_data = Path(td).resolve()
        old_deps = os.environ.get('EFMI2EFF_DEPS_DIR')
        os.environ['EFMI2EFF_DEPS_DIR'] = str(resolve_deps_dir())
        try:
            ctx = ServerContext(ROOT, temp_data, io.BytesIO())
            ctx.roots.register('resource', ROOT)
            ctx.roots.register('data', temp_data)
            reg = build_registry()

            # 1. Cold viewer.listPackages (no prefab-catalog.json cache)
            t0 = time.perf_counter()
            lp1 = reg['viewer.listPackages'](ctx, {'language': 'zh-CN'})
            results['viewer.listPackages (cold)'] = time.perf_counter() - t0
            print(f"  viewer.listPackages (cold) : {_fmt(results['viewer.listPackages (cold)'])} ({len(lp1['packages'])} pkgs)", flush=True)

            # 2. Warm viewer.listPackages (disk cache hit, clearing lru_cache to simulate restart)
            from studio.core import viewer_index
            viewer_index._paths_cached.cache_clear()
            t0 = time.perf_counter()
            lp2 = reg['viewer.listPackages'](ctx, {'language': 'zh-CN'})
            results['viewer.listPackages (disk-cached)'] = time.perf_counter() - t0
            print(f"  viewer.listPackages (warm) : {_fmt(results['viewer.listPackages (disk-cached)'])} ({len(lp2['packages'])} pkgs)", flush=True)

            # 3. Cold viewer.clips (Warfarin version discovery + catalog + 8 JSON manifests)
            t0 = time.perf_counter()
            clips_res = reg['viewer.clips'](ctx, {'character': character})
            results['viewer.clips (cold)'] = time.perf_counter() - t0
            matched = clips_res.get('matched') or character
            clip_count = len(clips_res.get('clips') or [])
            default_clip = clips_res.get('defaultClip') or ''
            print(f"  viewer.clips (cold)        : {_fmt(results['viewer.clips (cold)'])} (matched={matched}, clips={clip_count}, default={default_clip})", flush=True)

            # 4. Cold viewer.faceRig
            t0 = time.perf_counter()
            face_res = reg['viewer.faceRig'](ctx, {'character': matched})
            results['viewer.faceRig (cold)'] = time.perf_counter() - t0
            print(f"  viewer.faceRig (cold)      : {_fmt(results['viewer.faceRig (cold)'])} (has_face={bool(face_res.get('face'))})", flush=True)

            # 5. Cold viewer.fetchClip for all parts of defaultClip (@overview)
            programs = clips_res.get('programs') or {}
            if default_clip and default_clip in programs:
                part_files = list(dict.fromkeys(
                    p['file'] for p in (programs[default_clip].get('parts') or []) if p.get('file')
                ))
            elif default_clip:
                part_files = [default_clip]
            else:
                part_files = [c['file'] for c in (clips_res.get('clips') or [])[:1]]

            total_clip_bytes = 0
            t_clips_start = time.perf_counter()
            for pf in part_files:
                t0 = time.perf_counter()
                fc = reg['viewer.fetchClip'](ctx, {'character': matched, 'file': pf})
                dt = time.perf_counter() - t0
                fsize = 0
                for entry in ctx.roots.snapshot():
                    if entry['id'] == fc['rootId']:
                        fp = Path(entry['path']) / fc['relativePath']
                        if fp.is_file():
                            fsize = fp.stat().st_size
                            break
                total_clip_bytes += fsize
                mb = fsize / (1024 * 1024)
                mbps = (mb / dt) if dt > 0 else 0
                print(f"  viewer.fetchClip {pf:22s}: {_fmt(dt)} ({mb:5.2f} MB, {mbps:5.2f} MB/s)", flush=True)
            results['viewer.fetchClip (overview total)'] = time.perf_counter() - t_clips_start
            print(f"  viewer.fetchClip TOTAL     : {_fmt(results['viewer.fetchClip (overview total)'])} ({len(part_files)} files, {total_clip_bytes/1024/1024:.2f} MB)", flush=True)

            # 6. Cold motionAsset downloads referenced by overview parts
            asset_clips = clips_res.get('assetClips') or {}
            descriptors = clips_res.get('assets') or {}
            motion_items = []
            seen_assets = set()
            for pf in part_files:
                for aid in (asset_clips.get(pf) or {}):
                    desc = descriptors.get(aid)
                    if not desc or not desc.get('file'):
                        continue
                    kind = desc.get('assetKind') or ('props' if desc.get('kind') in ('static', 'deco') else 'effects')
                    key = (kind, desc['file'])
                    if key not in seen_assets:
                        seen_assets.add(key)
                        motion_items.append(key)
            if motion_items:
                t_ma = time.perf_counter()
                for kind, fname in motion_items:
                    t0 = time.perf_counter()
                    try:
                        ma = reg['viewer.motionAsset'](ctx, {'kind': kind, 'file': fname})
                        dt = time.perf_counter() - t0
                        deps_n = len(ma.get('dependencies') or {})
                        print(f"  viewer.motionAsset {kind}/{fname}: {_fmt(dt)} (tex_deps={deps_n})", flush=True)
                    except Exception as exc:
                        print(f"  viewer.motionAsset {kind}/{fname}: ERROR {exc}", flush=True)
                results['viewer.motionAsset (overview total)'] = time.perf_counter() - t_ma

            # 7. Cold viewer.describe + viewer.texture on a real mod package (if available)
            if mod_pkg and mod_pkg.is_dir():
                t0 = time.perf_counter()
                desc = reg['viewer.describe'](ctx, {'path': str(mod_pkg)})
                results['viewer.describe (mod)'] = time.perf_counter() - t0
                dds_files = [tinfo['dds'] for tinfo in (desc.get('textures') or {}).values() if tinfo.get('dds')]
                print(f"  viewer.describe (mod)      : {_fmt(results['viewer.describe (mod)'])} (meshes={len(desc.get('meshes') or {})}, dds={len(dds_files)})", flush=True)
                if dds_files:
                    sample_dds = dds_files[:4]
                    t0 = time.perf_counter()
                    for dds in sample_dds:
                        reg['viewer.texture'](ctx, {'packageDir': str(mod_pkg), 'dds': dds, 'maxSize': 2048})
                    results['viewer.texture (4 DDS cold)'] = time.perf_counter() - t0
                    print(f"  viewer.texture (4 DDS cold): {_fmt(results['viewer.texture (4 DDS cold)'])}", flush=True)
        finally:
            if old_deps is None:
                os.environ.pop('EFMI2EFF_DEPS_DIR', None)
            else:
                os.environ['EFMI2EFF_DEPS_DIR'] = old_deps
    return results


def bench_conversion(mod_dir: Path, character: str | None) -> dict:
    _section(f'COLD CONVERSION BENCHMARK (mod={mod_dir.name})')
    results: dict[str, float] = {}
    with tempfile.TemporaryDirectory(prefix='bench-convert-') as td:
        temp_data = Path(td).resolve()
        install_dir = temp_data / 'installed_library'
        env = dict(os.environ)
        env['EFMI2EFF_DATA_ROOT'] = str(temp_data)
        env['EFMI2EFF_DEPS_DIR'] = str(resolve_deps_dir())
        env['PYTHONUTF8'] = '1'
        # Use .venv python if available so pythonnet in-process exporter is exercised
        venv_py = ROOT / '.venv' / 'Scripts' / 'python.exe'
        py = str(venv_py) if venv_py.is_file() else sys.executable

        cmd = [
            py, str(ROOT / 'studio' / 'cli' / 'convert.py'),
            '--mod', str(mod_dir),
            '--lods', '0,1,2,3',
            '--install', str(install_dir),
            '--yes', '--no-download', '--non-interactive',
        ]
        if character:
            cmd += ['--character', character]

        t0 = time.perf_counter()
        stage_ts = t0
        last_label = 'startup'
        proc = subprocess.Popen(
            cmd, cwd=str(ROOT), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding='utf-8', errors='replace',
        )
        assert proc.stdout is not None
        lines = []
        for raw in proc.stdout:
            line = raw.rstrip('\n')
            lines.append(line)
            now = time.perf_counter()
            if line.startswith('[source] ') or line.startswith('[character] ') or line.startswith('[PROGRESS] ') or line.startswith('INSTALLED ') or line.startswith('DONE '):
                if line.startswith('[PROGRESS] '):
                    try:
                        payload = json.loads(line[11:])
                        label = f"{payload.get('stage')}:{payload.get('step') or payload.get('name')}"
                    except Exception:
                        label = line[:60]
                else:
                    label = line[:72]
                print(f'  +{now - t0:6.2f}s  {label}', flush=True)
                last_label = label
                stage_ts = now
        rc = proc.wait()
        total = time.perf_counter() - t0
        results['convert.total (cold)'] = total
        print(f'  CONVERSION EXIT={rc}, TOTAL={total:.2f}s', flush=True)

        # Print internal Blender fast-pipeline stage breakdown from log
        for log_file in sorted((temp_data / Work.CONVERT).rglob('01_fast_pipeline.log')):
            print('  --- Blender fast_pipeline breakdown ---', flush=True)
            for l in log_file.read_text(encoding='utf-8', errors='replace').splitlines():
                if any(tok in l for tok in ('[FAST-', '[EFF] ', 'EXPORT_START', 'EXPORT_RESULT', 'DEGENERATE_TRIANGLES')):
                    print('   ', l, flush=True)
        if rc != 0:
            print('  --- tail ---', flush=True)
            for l in lines[-25:]:
                print('   ', l, flush=True)
    return results


def main() -> int:
    ap = argparse.ArgumentParser(description='Cold (no-cache) benchmark for Studio conversion and viewer/animation loading')
    ap.add_argument('--character', default='ardelia', help='character hint for viewer/animation benchmark (default: ardelia)')
    ap.add_argument('--mod', default='', help='EFMI mod directory for cold conversion benchmark')
    ap.add_argument('--mod-pkg', default='', help='EFF package directory for cold viewer.describe/texture benchmark')
    ap.add_argument('--skip-convert', action='store_true')
    ap.add_argument('--skip-viewer', action='store_true')
    args = ap.parse_args()

    mod_pkg = Path(args.mod_pkg).resolve() if args.mod_pkg else None
    if mod_pkg is None:
        exports = data_root() / 'outputs' / 'exports'
        if exports.is_dir():
            mod_pkg = next((d for d in sorted(exports.iterdir()) if d.is_dir() and (d / 'mod.ini').is_file()), None)

    if not args.skip_viewer:
        bench_viewer_and_animation(args.character, mod_pkg)

    if not args.skip_convert:
        if args.mod:
            mod_dir = Path(args.mod).resolve()
        else:
            candidates = [
                data_root() / Work.DROPPED / 'ardeliansfw_e2c27' / 'ardeliansfw_e2c27' / 'ArdeliaNSFW',
                data_root() / Work.DROPPED / 'perlica Crimson Rumor 1.7',
            ]
            mod_dir = next((c for c in candidates if c.is_dir()), None)
        if mod_dir is None or not mod_dir.is_dir():
            print('No default EFMI mod found; pass --mod <path>', file=sys.stderr)
        else:
            bench_conversion(mod_dir, None)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
