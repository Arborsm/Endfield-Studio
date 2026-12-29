"""Glow Flow Studio baking engines:
1. ``v3_track``   - Zero-VRAM EFF v3 cyclic ``.effanim`` scalar tracks driving
                    ``_EmissionColor`` & ``_EmissionBrightness``.
2. ``flipbook_a`` - Scheme A texture-level directional sweep flipbook (N baked
                    DDS frames + cloned EFFMATs + ``visible=`` phase slices +
                    ``.effanim`` ramp).
3. ``geometry_b`` - Scheme B ring/band unidirectional flow (cylindrical angle
                    sweep baked onto N frames + ``.effanim`` ramp + staged
                    visible parts; optionally rewrites mesh UV when needed).
"""
from __future__ import annotations

import concurrent.futures
import math
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from studio import platform_compat as pc
from studio.core.effanim import encode_animation_samples_v1
from studio.core.texture_optimizer import find_texconv
from studio.paths import data_root as default_data_root
from studio.workshop.effanim import (
    build_gradient_rgb_curves,
    build_ramp_curve,
    sample_gradient_stops,
)
from studio.workshop.mask_extractor import compute_mask_array, load_texture_rgba
from studio.workshop.package_io import clone_effmat_resource


def _slug(raw: str, fallback: str = 'Flow') -> str:
    cleaned = re.sub(r'[^A-Za-z0-9_]', '', str(raw or ''))
    if not cleaned or cleaned[0].isdigit():
        cleaned = f'{fallback}{cleaned}'
    return cleaned[:40]


def estimate_glow_vram(
    mode: str,
    steps: int = 24,
    resolution: int = 1024,
    *,
    mipmaps: bool = False,
) -> dict[str, Any]:
    """Estimate disk & GPU VRAM overhead of a Glow Flow configuration."""
    m = (mode or 'v3_track').strip().lower()
    if m == 'v3_track':
        return {
            'mode': m,
            'textureCount': 0,
            'vramMb': 0.0,
            'diskMb': 0.02,
            'note': 'zero_vram_track',
        }
    n_steps = max(4, min(64, int(steps or 24)))
    res = max(256, min(4096, int(resolution or 1024)))
    # BC7 = 1 byte/pixel; mipmaps add ~33%
    per_tex_bytes = res * res * (1.33 if mipmaps else 1.0)
    total_mb = round((n_steps * per_tex_bytes) / (1024.0 * 1024.0), 2)
    return {
        'mode': m,
        'textureCount': n_steps,
        'vramMb': total_mb,
        'diskMb': total_mb,
        'note': 'flipbook_bc7',
    }


def _encode_tga_files_to_dds_batch(
    jobs: list[tuple[Path, Path, str]],
    *,
    texconv: Path,
    max_workers: int | None = None,
) -> None:
    """Encode pre-written uncompressed 32-bit TGA files to DDS in parallel chunks."""
    if not jobs:
        return
    by_fmt: dict[str, list[tuple[Path, Path]]] = {}
    for src_tga, out_dds, fmt in jobs:
        out_dds.parent.mkdir(parents=True, exist_ok=True)
        by_fmt.setdefault(fmt, []).append((src_tga, out_dds))

    total_jobs = len(jobs)
    worker_cap = max_workers if max_workers is not None else min(6, os.cpu_count() or 1)
    workers = max(1, min(worker_cap, total_jobs))

    with tempfile.TemporaryDirectory(prefix='ws_enc_out_') as out_td:
        out_root = Path(out_td)
        chunks: list[tuple[str, Path, list[tuple[Path, Path]]]] = []
        chunk_idx = 0
        for fmt, items in by_fmt.items():
            # Split each format bucket across available workers for parallel texconv execution
            n_chunks = min(workers, len(items))
            chunk_size = math.ceil(len(items) / n_chunks)
            for i in range(0, len(items), chunk_size):
                c_dir = out_root / f'c{chunk_idx}'
                c_dir.mkdir(parents=True, exist_ok=True)
                chunks.append((fmt, c_dir, items[i:i + chunk_size]))
                chunk_idx += 1

        def _run_chunk(task: tuple[str, Path, list[tuple[Path, Path]]]) -> None:
            fmt, c_dir, chunk_items = task
            args = ['-f', fmt]
            if fmt.endswith('_SRGB'):
                args.append('-srgbi')
            args.extend(['-dx10', '-m', '1', '-y', '-nologo', '-o', str(c_dir)])
            args.extend(str(src_tga) for src_tga, _ in chunk_items)
            cp = pc.run_tool(texconv, args, capture=True, timeout=max(90, 30 * len(chunk_items)))
            if cp.returncode != 0:
                names = ', '.join(dst.name for _, dst in chunk_items[:3])
                raise RuntimeError(f'texconv encode failed for {names}: {(cp.stdout or "")[-180:]}')
            for src_tga, out_dds in chunk_items:
                produced = c_dir / (src_tga.stem + '.dds')
                if not produced.is_file():
                    raise RuntimeError(f'texconv did not produce expected DDS for {out_dds.name}')
                shutil.copy2(produced, out_dds)

        if len(chunks) == 1:
            _run_chunk(chunks[0])
        else:
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(workers, len(chunks))) as ex:
                futures = [ex.submit(_run_chunk, ch) for ch in chunks]
                for fut in futures:
                    fut.result()


def _encode_rgba_batch_to_dds(
    items: list[tuple[Image.Image, Path, str]],
    *,
    data_root: Path | None = None,
    max_workers: int | None = None,
) -> None:
    """Batch-encode RGBA PIL Images to DDS using uncompressed temp TGAs + parallel texconv."""
    if not items:
        return
    texconv = find_texconv(data_root or default_data_root())
    if texconv is None:
        # Clean fallback in headless test environments without texconv.exe.
        for rgba_img, out_dds, _ in items:
            out_dds.parent.mkdir(parents=True, exist_ok=True)
            rgba_img.save(out_dds, format='PNG')
        return
    with tempfile.TemporaryDirectory(prefix='ws_enc_') as td:
        td_p = Path(td)
        tga_jobs: list[tuple[Path, Path, str]] = []
        for idx, (rgba_img, out_dds, fmt) in enumerate(items):
            src_tga = td_p / f'{idx:04d}_{out_dds.stem}.tga'
            rgba_img.save(src_tga, format='TGA')
            tga_jobs.append((src_tga, out_dds, fmt))
        _encode_tga_files_to_dds_batch(tga_jobs, texconv=texconv, max_workers=max_workers)


def _encode_rgba_to_dds(
    rgba_img: Image.Image,
    out_dds: Path,
    *,
    fmt: str = 'BC7_UNORM_SRGB',
    data_root: Path | None = None,
) -> None:
    """Encode an RGBA PIL Image to DDS via ``texconv.exe`` (fallback PNG if unavailable)."""
    _encode_rgba_batch_to_dds([(rgba_img, out_dds, fmt)], data_root=data_root)


def _direction_field(h: int, w: int, direction: str) -> np.ndarray:
    """Normalized ``[0, 1]`` spatial coordinate field for directional glow sweeps."""
    ys = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    xs = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]
    d = (direction or 'horizontal').strip().lower()
    if d == 'vertical':
        return np.broadcast_to(ys, (h, w)).copy()
    if d == 'diagonal':
        return ((xs + ys) * 0.5).astype(np.float32)
    if d == 'radial':
        cx, cy = xs - 0.5, ys - 0.5
        return np.clip(np.sqrt(cx * cx + cy * cy) * 1.4142, 0.0, 1.0).astype(np.float32)
    if d == 'ring':
        cx, cy = xs - 0.5, ys - 0.5
        ang = (np.arctan2(cy, cx) + math.pi) / (2.0 * math.pi)
        return ang.astype(np.float32)
    return np.broadcast_to(xs, (h, w)).copy()


def build_glow_flow_ini_and_assets(
    pkg_dir: Path,
    flow: dict[str, Any],
    pkg_info: dict[str, Any],
    *,
    write_files: bool = True,
    data_root: Path | None = None,
) -> dict[str, Any]:
    """Generate INI sections, replace-part additions, and optional baked files for one glow flow."""
    fid = _slug(flow.get('id') or 'Glow', 'Glow')
    mode = str(flow.get('mode') or 'v3_track').strip().lower()
    part_id = str(flow.get('partId') or '').strip()
    label = str(flow.get('label') or fid).strip()
    duration = max(0.25, float(flow.get('duration') or 3.0))
    steps = max(4, min(64, int(flow.get('steps') or 24)))
    sample_rate = max(15, min(120, int(flow.get('sampleRate') or 60)))
    resolution = max(256, min(2048, int(flow.get('resolution') or 1024)))
    direction = str(flow.get('direction') or ('ring' if mode == 'geometry_b' else 'horizontal'))
    br_min = max(0.0, float(flow.get('brightnessMin') if flow.get('brightnessMin') is not None else 1.0))
    br_max = max(0.0, float(flow.get('brightnessMax') if flow.get('brightnessMax') is not None else 2.2))
    toggle_key = str(flow.get('toggleKey') or '').strip()
    stops = flow.get('stops') or [
        {'pos': 0.0, 'color': '#ff2a85'},
        {'pos': 0.5, 'color': '#00e5ff'},
    ]

    parts_by_id = {p['id']: p for p in pkg_info.get('parts') or []}
    is_official_base = part_id.startswith('base_')
    part_info = None if is_official_base else parts_by_id.get(part_id)
    if not part_info and not is_official_base and pkg_info.get('parts'):
        part_info = pkg_info['parts'][0]
        part_id = part_info['id']

    var_on = f'$ws_glow_{fid.lower()}_on'
    var_spd = f'$ws_glow_{fid.lower()}_speed'
    var_br = f'$ws_glow_{fid.lower()}_bright'
    anim_rel = f'animations/ws_glow_{fid.lower()}.effanim'

    ini_blocks: list[str] = []
    replace_appends: dict[str, list[str]] = {}
    written_files: list[str] = []

    # Shared toggle / speed parameters
    ini_blocks.append(
        f'[ParameterWsGlow{fid}On]\n'
        f'variable={var_on}\n'
        f'type=bool\n'
        f'default=true\n'
        f'persist=true\n'
        f'public=true\n'
        f'label={label} 开关\n'
    )
    ini_blocks.append(
        f'[ParameterWsGlow{fid}Speed]\n'
        f'variable={var_spd}\n'
        f'type=float\n'
        f'default=1.0\n'
        f'min=0.1\n'
        f'max=4.0\n'
        f'persist=true\n'
        f'public=true\n'
        f'label={label} 速度\n'
        f'ui.type=slider\n'
    )
    if toggle_key:
        ini_blocks.append(
            f'[KeyWsGlow{fid}]\n'
            f'key={toggle_key}\n'
            f'type=cycle\n'
            f'variable={var_on}\n'
            f'values=0,1\n'
            f'label={label}\n'
        )

    if mode == 'v3_track' or not part_info:
        # Mode 1: EFF v3 zero-VRAM material scalar animation tracks
        n_samples = max(16, int(round(duration * sample_rate)))
        rs, gs, bs, brs = build_gradient_rgb_curves(
            stops, n_samples, brightness_min=br_min, brightness_max=br_max
        )
        v_r = f'$ws_glow_{fid.lower()}_r'
        v_g = f'$ws_glow_{fid.lower()}_g'
        v_b = f'$ws_glow_{fid.lower()}_b'
        v_e = f'$ws_glow_{fid.lower()}_e'

        if write_files:
            out_anim = pkg_dir / anim_rel
            out_anim.parent.mkdir(parents=True, exist_ok=True)
            out_anim.write_bytes(encode_animation_samples_v1([rs, gs, bs, brs]))
            written_files.append(anim_rel)

        ini_blocks.append(
            f'[ParameterWsGlow{fid}Bright]\n'
            f'variable={var_br}\n'
            f'type=float\n'
            f'default=1.0\n'
            f'min=0.0\n'
            f'max=4.0\n'
            f'persist=true\n'
            f'public=true\n'
            f'label={label} 亮度倍率\n'
            f'ui.type=slider\n'
        )
        ini_blocks.append(
            f'[ResourceSamplesWsGlow{fid}]\n'
            f'type=animation-samples\n'
            f'path={anim_rel}\n'
        )
        ini_blocks.append(
            f'[AnimationWsGlow{fid}]\n'
            f'label={label}\n'
            f'duration={duration:.3f}\n'
            f'speed=1\n'
            f'speed_variable={var_spd}\n'
            f'loop=1\n'
            f'autoplay=1\n'
            f'sample_rate={sample_rate}\n'
            f'samples=ResourceSamplesWsGlow{fid}\n'
            f'track.0={v_r}\n'
            f'track.1={v_g}\n'
            f'track.2={v_b}\n'
            f'track.3={v_e}\n'
        )
        extra_when = str(flow.get('whenExpr') or '').strip()
        cond_expr = f'{var_on} && ({extra_when}) && animation.sampled({v_r})' if extra_when else f'{var_on} && animation.sampled({v_r})'
        if is_official_base:
            slot_hint = re.sub(r'^base_', '', part_id).strip()
            slot_token = re.sub(r'[^A-Za-z0-9_.-]', '', slot_hint)
            where_line = f'where=target.name ~= "*{slot_token}*"\n' if slot_token else ''
            ini_blocks.append(
                f'[RuleWsGlow{fid}]\n'
                f'target=game.character.renderers\n'
                f'{where_line}'
                f'when={cond_expr}\n'
                f'do=\n'
                f'    target.material.keyword._EMISSION = true\n'
                f'    target.material.float._UseEmission = 1\n'
                f'    target.material.color._EmissionColor = {v_r}, {v_g}, {v_b}, 1\n'
                f'    target.material.float._EmissionBrightness = {v_e} * {var_br}\n'
            )
        else:
            target_ref = f'{part_id}.material_slots[0]' if part_id else 'game.character.renderers'
            ini_blocks.append(
                f'[RuleWsGlow{fid}]\n'
                f'target={target_ref}\n'
                f'when={cond_expr}\n'
                f'do=\n'
                f'    target.material.keyword._EMISSION = true\n'
                f'    target.material.float._UseEmission = 1\n'
                f'    target.material.color._EmissionColor = {v_r}, {v_g}, {v_b}, 1\n'
                f'    target.material.float._EmissionBrightness = {v_e} * {var_br}\n'
            )
        # If user specified a mask texture (or extracted one) for v3_track, bake a single
        # emission mask DDS and patch texture._EmissionMap so non-emissive materials actually glow in-game!
        mat_patches: dict[str, dict[str, str | None]] = {}
        mask_tex_rel = str(flow.get('maskTexturePath') or '').strip()
        mat_rel_path = str(part_info.get('materialPath') or '') if part_info else ''
        if mask_tex_rel and mat_rel_path:
            mask_tex_sec = f'TextureWsGlow{fid}Mask'
            mask_dds_rel = f'textures/ws_glow_{fid.lower()}_mask.dds'
            if write_files and (pkg_dir / mask_tex_rel).is_file():
                src_im = load_texture_rgba(pkg_dir / mask_tex_rel, max_dim=resolution, data_root=data_root)
                mask_cfg = flow.get('maskConfig') if isinstance(flow.get('maskConfig'), dict) else {}
                key_rgb_raw = mask_cfg.get('keyRgb') or [255, 255, 255]
                key_rgb = (int(key_rgb_raw[0]), int(key_rgb_raw[1]), int(key_rgb_raw[2]))
                mask_arr = compute_mask_array(
                    src_im,
                    mode=str(mask_cfg.get('mode') or 'luma'),
                    threshold=float(mask_cfg.get('threshold') if mask_cfg.get('threshold') is not None else 0.35),
                    invert=bool(mask_cfg.get('invert', False)),
                    key_rgb=key_rgb,
                    tolerance=float(mask_cfg.get('tolerance') if mask_cfg.get('tolerance') is not None else 0.2),
                    softness=float(mask_cfg.get('softness') if mask_cfg.get('softness') is not None else 0.08),
                )
                m_u8 = np.clip(np.round(mask_arr * 255.0), 0, 255).astype(np.uint8)
                rgba_u8 = np.stack([m_u8, m_u8, m_u8, np.full_like(m_u8, 255)], axis=-1)
                _encode_rgba_to_dds(
                    Image.fromarray(rgba_u8, mode='RGBA'),
                    pkg_dir / mask_dds_rel,
                    fmt='BC7_UNORM_SRGB',
                    data_root=data_root,
                )
                written_files.append(mask_dds_rel)
            ini_blocks.append(
                f'[{mask_tex_sec}]\n'
                f'dds={mask_dds_rel}\n'
                f'linear=false\n'
            )
            mat_patches[mat_rel_path] = {
                'float._UseEmission': '1',
                'keyword._EMISSION': 'true',
                'texture._EmissionMap': mask_tex_sec,
            }
        return {
            'iniBlocks': ini_blocks,
            'replaceAppends': replace_appends,
            'writtenFiles': written_files,
            'materialFilePatches': mat_patches,
            'vramEstimate': estimate_glow_vram('v3_track'),
            'declaredVars': [v_r, v_g, v_b, v_e],
        }

    # Mode 2 (flipbook_a) & Mode 3 (geometry_b): N-frame baked emission flipbook
    var_t = f'$ws_glow_{fid.lower()}_t'
    n_samples = max(steps * 2, int(round(duration * sample_rate)))
    ramp = build_ramp_curve(n_samples, loop_end=1.0)
    if write_files:
        out_anim = pkg_dir / anim_rel
        out_anim.parent.mkdir(parents=True, exist_ok=True)
        out_anim.write_bytes(encode_animation_samples_v1([ramp]))
        written_files.append(anim_rel)

    ini_blocks.append(
        f'[ResourceSamplesWsGlow{fid}]\n'
        f'type=animation-samples\n'
        f'path={anim_rel}\n'
    )
    ini_blocks.append(
        f'[AnimationWsGlow{fid}]\n'
        f'label={label}\n'
        f'duration={duration:.3f}\n'
        f'speed=1\n'
        f'speed_variable={var_spd}\n'
        f'loop=1\n'
        f'autoplay=1\n'
        f'sample_rate={sample_rate}\n'
        f'samples=ResourceSamplesWsGlow{fid}\n'
        f'track.0={var_t}\n'
    )

    # Resolve template material & mask texture for baking
    mat_path = pkg_dir / str(part_info.get('materialPath') or '')
    mask_tex_rel = str(flow.get('maskTexturePath') or '').strip()
    if not mask_tex_rel:
        mats_by_id = {m['id']: m for m in pkg_info.get('materials') or []}
        tex_by_id = {t['id']: t for t in pkg_info.get('textures') or []}
        mat_info = mats_by_id.get(part_info.get('materialId') or '', {})
        for slot in ('_EmissionMap', '_BaseMap'):
            tid = (mat_info.get('textures') or {}).get(slot, '')
            if tid in tex_by_id and tex_by_id[tid].get('path'):
                mask_tex_rel = tex_by_id[tid]['path']
                break

    mask_arr: np.ndarray | None = None
    if write_files:
        if mask_tex_rel and (pkg_dir / mask_tex_rel).is_file():
            src_im = load_texture_rgba(pkg_dir / mask_tex_rel, max_dim=resolution, data_root=data_root)
            if src_im.size != (resolution, resolution):
                src_im = src_im.resize((resolution, resolution), Image.Resampling.BILINEAR)
            mask_cfg = flow.get('maskConfig') if isinstance(flow.get('maskConfig'), dict) else {}
            key_rgb_raw = mask_cfg.get('keyRgb') or [255, 255, 255]
            key_rgb = (int(key_rgb_raw[0]), int(key_rgb_raw[1]), int(key_rgb_raw[2]))
            mask_arr = compute_mask_array(
                src_im,
                mode=str(mask_cfg.get('mode') or 'luma'),
                threshold=float(mask_cfg.get('threshold') if mask_cfg.get('threshold') is not None else 0.35),
                invert=bool(mask_cfg.get('invert', False)),
                key_rgb=key_rgb,
                tolerance=float(mask_cfg.get('tolerance') if mask_cfg.get('tolerance') is not None else 0.2),
                softness=float(mask_cfg.get('softness') if mask_cfg.get('softness') is not None else 0.08),
            )
        else:
            mask_arr = np.ones((resolution, resolution), dtype=np.float32)

    field = _direction_field(resolution, resolution, 'ring' if mode == 'geometry_b' else direction) if write_files else None
    base_vis = str(part_info.get('visibleExpr') or '').strip()
    mesh_id = str(part_info.get('meshId') or '').strip()
    replace_id = str(part_info.get('replaceId') or '').strip()
    added_parts: list[str] = []
    lut = (
        np.array([sample_gradient_stops(stops, i / 64.0) for i in range(64)], dtype=np.float32)
        if write_files
        else None
    )
    texconv = find_texconv(data_root or default_data_root()) if write_files else None
    tga_tmp: tempfile.TemporaryDirectory[str] | None = (
        tempfile.TemporaryDirectory(prefix='ws_glow_tga_')
        if (write_files and texconv is not None)
        else None
    )
    tga_jobs: list[tuple[Path, Path, str]] = []

    try:
        tga_dir = Path(tga_tmp.name) if tga_tmp is not None else None
        alpha_u8: np.ndarray | None = None
        rgba_u8: np.ndarray | None = None
        mask_3d: np.ndarray | None = None
        lut_255: np.ndarray | None = None
        if write_files and mask_arr is not None and field is not None and lut is not None:
            alpha_u8 = np.clip(mask_arr * 255.0, 0, 255).astype(np.uint8)
            rgba_u8 = np.empty((resolution, resolution, 4), dtype=np.uint8)
            rgba_u8[..., 3] = alpha_u8
            mask_3d = mask_arr[..., None]
            lut_255 = (lut * 255.0).astype(np.float32)

        for k in range(steps):
            t0 = k / steps
            t1 = (k + 1) / steps
            tex_sec = f'TextureWsGlow{fid}_{k:02d}'
            mat_sec = f'MaterialWsGlow{fid}_{k:02d}'
            part_sec = f'PartWsGlow{fid}_{k:02d}'
            tex_rel = f'textures/ws_glow_{fid.lower()}_{k:02d}.dds'
            mat_rel = f'materials/ws_glow_{fid.lower()}_{k:02d}.effres'

            if (
                write_files
                and mask_3d is not None
                and field is not None
                and lut_255 is not None
                and rgba_u8 is not None
            ):
                phase = (field - t0) % 1.0
                # Quantize phase into 64 precomputed LUT bins for fast vectorized gradient lookup
                idx = np.clip((phase * 64.0).astype(np.int32), 0, 63)
                if mode == 'geometry_b':
                    # Unidirectional bright head with smooth trailing tail
                    tail = np.exp(-((phase * 3.2) ** 2))
                    gain = (0.12 + 0.88 * tail)[..., None] * mask_3d
                    frame_rgb = lut_255[idx]
                    frame_rgb *= gain
                else:
                    frame_rgb = lut_255[idx]
                    frame_rgb *= mask_3d
                np.rint(frame_rgb, out=frame_rgb)
                np.clip(frame_rgb, 0, 255, out=frame_rgb)
                rgba_u8[..., :3] = frame_rgb
                frame_img = Image.fromarray(rgba_u8, mode='RGBA')
                out_dds = pkg_dir / tex_rel
                if tga_dir is not None:
                    src_tga = tga_dir / f'{k:04d}_{out_dds.stem}.tga'
                    frame_img.save(src_tga, format='TGA')
                    tga_jobs.append((src_tga, out_dds, 'BC7_UNORM_SRGB'))
                else:
                    out_dds.parent.mkdir(parents=True, exist_ok=True)
                    frame_img.save(out_dds, format='PNG')
                written_files.append(tex_rel)

                mat_edits = {
                    'float._UseEmission': '1',
                    'float._EmissionBrightness': f'{br_max:.3f}',
                    'color._EmissionColor': '1, 1, 1, 1',
                    'keyword._EMISSION': 'true',
                    'texture._EmissionMap': tex_sec,
                }
                if mat_path.is_file():
                    clone_effmat_resource(mat_path, pkg_dir / mat_rel, mat_edits)
                else:
                    txt = 'format=EFFMAT\n' + '\n'.join(f'{ek}={ev}' for ek, ev in mat_edits.items()) + '\n'
                    (pkg_dir / mat_rel).parent.mkdir(parents=True, exist_ok=True)
                    (pkg_dir / mat_rel).write_text(txt, encoding='utf-8')
                written_files.append(mat_rel)

            ini_blocks.append(
                f'[{tex_sec}]\n'
                f'dds={tex_rel}\n'
                f'linear=false\n'
            )
            ini_blocks.append(
                f'[{mat_sec}]\n'
                f'path={mat_rel}\n'
            )
            if k == steps - 1:
                slice_cond = f'(({var_on} == 1) && ({var_t} >= {t0:.6f}))'
            else:
                slice_cond = f'(({var_on} == 1) && ({var_t} >= {t0:.6f}) && ({var_t} < {t1:.6f}))'
            vis_expr = f'(({base_vis}) && {slice_cond})' if base_vis else slice_cond
            ini_blocks.append(
                f'[{part_sec}]\n'
                f'mesh={mesh_id}\n'
                f'material={mat_sec}\n'
                f'visible={vis_expr}\n'
            )
            added_parts.append(part_sec)

        if tga_jobs and texconv is not None:
            _encode_tga_files_to_dds_batch(tga_jobs, texconv=texconv)
    finally:
        if tga_tmp is not None:
            tga_tmp.cleanup()

    if replace_id and added_parts:
        replace_appends[replace_id] = added_parts

    return {
        'iniBlocks': ini_blocks,
        'replaceAppends': replace_appends,
        'writtenFiles': written_files,
        'vramEstimate': estimate_glow_vram(mode, steps, resolution),
        'declaredVars': [var_t],
    }
