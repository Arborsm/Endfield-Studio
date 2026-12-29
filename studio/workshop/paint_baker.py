"""3D Viewport Brush texture baker for Endfield Studio Workshop.

Takes base64 PNG UV-space layers painted directly on 3D character meshes in the
Workshop viewport and composites/encodes them into EFF Format 3 BC7 DDS textures
plus validated EFFMAT edits:
- ``glow_mask`` : encodes standalone ``_EmissionMap`` DDS (and feeds Glow Flow).
- ``opacity``   : multiplies painted alpha mask into cloned ``_BaseMap`` DDS +
                  sets verified Alpha Blend or Alpha Test properties.
- ``color``     : composites painted RGB layer (normal / multiply) over cloned
                  ``_BaseMap`` DDS.
- ``pbr_gloss`` : composites painted Metallic (R) & Smoothness (G) channels into
                  cloned ``_MetallicGlossMap`` DDS.

When a single part has both ``color`` and ``opacity`` painted layers, both are
composited cleanly into ONE shared cloned ``_BaseMap`` DDS so neither overwrites
the other.
"""
from __future__ import annotations

import base64
import io
import re
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from studio.workshop.glow_flow import _encode_rgba_batch_to_dds
from studio.workshop.mask_extractor import load_texture_rgba


def _slug(raw: str, fallback: str = 'Paint') -> str:
    cleaned = re.sub(r'[^A-Za-z0-9_]', '', str(raw or ''))
    if not cleaned or cleaned[0].isdigit():
        cleaned = f'{fallback}{cleaned}'
    return cleaned[:36]


def decode_data_url_rgba(data_url: str) -> Image.Image:
    """Decode a ``data:image/png;base64,...`` string into an RGBA PIL Image."""
    raw = str(data_url or '').strip()
    if ',' in raw and raw.startswith('data:'):
        raw = raw.split(',', 1)[1]
    blob = base64.b64decode(raw)
    return Image.open(io.BytesIO(blob)).convert('RGBA')


def _find_part_texture_path(
    pkg_dir: Path,
    part_info: dict[str, Any] | None,
    pkg_info: dict[str, Any],
    prop_names: tuple[str, ...],
) -> Path | None:
    if not part_info:
        return None
    mats_by_id = {m['id']: m for m in pkg_info.get('materials') or []}
    tex_by_id = {t['id']: t for t in pkg_info.get('textures') or []}
    mat = mats_by_id.get(part_info.get('materialId') or '')
    if not mat:
        return None
    mat_textures = mat.get('textures') or {}
    for prop in prop_names:
        for k, tex_id in mat_textures.items():
            if k.lower() == prop.lower():
                tinfo = tex_by_id.get(tex_id)
                if tinfo and tinfo.get('path'):
                    cand = pkg_dir / tinfo['path']
                    if cand.is_file():
                        return cand
    return None


def bake_painted_textures(
    pkg_dir: Path,
    painted_layers: list[dict[str, Any]],
    pkg_info: dict[str, Any],
    *,
    write_files: bool = True,
    data_root: Path | None = None,
) -> dict[str, Any]:
    """Compile all 3D-painted UV layers into INI ``[Texture*]`` blocks and material patches."""
    parts_by_id = {p['id']: p for p in pkg_info.get('parts') or []}
    ini_blocks: list[str] = []
    material_patches: dict[str, dict[str, str | None]] = {}
    written_files: list[str] = []
    warnings: list[str] = []
    encode_jobs: list[tuple[Image.Image, Path, str]] = []

    # Group layers by partId so color + opacity merge into a single _BaseMap DDS cleanly
    by_part: dict[str, dict[str, dict[str, Any]]] = {}
    for layer in painted_layers:
        if not isinstance(layer, dict) or not layer.get('dataUrl'):
            continue
        part_id = str(layer.get('partId') or '').strip()
        channel = str(layer.get('channel') or '').strip().lower()
        if not part_id or channel not in ('glow_mask', 'opacity', 'color', 'pbr_gloss'):
            continue
        by_part.setdefault(part_id, {})[channel] = layer

    for part_id, channels in by_part.items():
        part_info = parts_by_id.get(part_id)
        if not part_info or not part_info.get('materialPath'):
            warnings.append(
                f'Painted brush layer on {part_id} skipped: part has no editable mod.ini material file'
            )
            continue
        mat_rel = str(part_info['materialPath'])
        pslug = _slug(part_id, 'Part')
        mat_bucket = material_patches.setdefault(mat_rel, {})

        # 1. Glow Mask -> _EmissionMap
        if 'glow_mask' in channels:
            layer = channels['glow_mask']
            tex_sec = f'TextureWsPaintEm_{pslug}'
            dds_rel = f'textures/ws_paint_em_{pslug.lower()}.dds'
            if write_files:
                mask_im = decode_data_url_rgba(layer['dataUrl'])
                arr = np.asarray(mask_im, dtype=np.uint8)
                # Convert painted alpha/RGB into clean white-on-black emission mask
                luma = np.maximum(arr[:, :, 0], np.maximum(arr[:, :, 1], arr[:, :, 2]))
                val = ((luma.astype(np.float32) * (arr[:, :, 3].astype(np.float32) / 255.0))).clip(0, 255).astype(np.uint8)
                out_arr = np.stack([val, val, val, np.full_like(val, 255)], axis=-1)
                encode_jobs.append((
                    Image.fromarray(out_arr, mode='RGBA'),
                    pkg_dir / dds_rel,
                    'BC7_UNORM_SRGB',
                ))
                written_files.append(dds_rel)
            ini_blocks.append(f'[{tex_sec}]\ndds={dds_rel}\nlinear=false\n')
            mat_bucket['texture._EmissionMap'] = tex_sec
            mat_bucket['float._UseEmission'] = '1'
            mat_bucket['keyword._EMISSION'] = 'true'

        # 2. Color and/or Opacity -> merged cloned _BaseMap
        if 'color' in channels or 'opacity' in channels:
            tex_sec = f'TextureWsPaintBase_{pslug}'
            dds_rel = f'textures/ws_paint_base_{pslug.lower()}.dds'
            if write_files:
                src_base_path = _find_part_texture_path(
                    pkg_dir, part_info, pkg_info, ('_BaseMap', '_MainTex', '_BaseColorMap')
                )
                if src_base_path is not None:
                    base_im = load_texture_rgba(src_base_path, max_dim=2048, data_root=data_root)
                else:
                    base_im = Image.new('RGBA', (1024, 1024), (255, 255, 255, 255))
                bw, bh = base_im.size
                base_f = np.asarray(base_im, dtype=np.float32) / 255.0

                if 'color' in channels:
                    col_layer = channels['color']
                    col_im = decode_data_url_rgba(col_layer['dataUrl']).resize((bw, bh), Image.Resampling.BILINEAR)
                    col_f = np.asarray(col_im, dtype=np.float32) / 255.0
                    a = col_f[:, :, 3:4]
                    blend = str(col_layer.get('blendMode') or 'normal').strip().lower()
                    if blend == 'multiply':
                        mixed = base_f[:, :, :3] * col_f[:, :, :3]
                        base_f[:, :, :3] = base_f[:, :, :3] * (1.0 - a) + mixed * a
                    else:
                        base_f[:, :, :3] = base_f[:, :, :3] * (1.0 - a) + col_f[:, :, :3] * a

                if 'opacity' in channels:
                    op_layer = channels['opacity']
                    op_im = decode_data_url_rgba(op_layer['dataUrl']).resize((bw, bh), Image.Resampling.BILINEAR)
                    op_f = np.asarray(op_im, dtype=np.float32) / 255.0
                    # Opacity paint layer stores painted transparency strength in alpha (0=unchanged, 1=erased)
                    erase_strength = op_f[:, :, 3]
                    base_f[:, :, 3] = np.clip(base_f[:, :, 3] * (1.0 - erase_strength), 0.0, 1.0)

                out_u8 = np.clip(np.round(base_f * 255.0), 0, 255).astype(np.uint8)
                encode_jobs.append((
                    Image.fromarray(out_u8, mode='RGBA'),
                    pkg_dir / dds_rel,
                    'BC7_UNORM_SRGB',
                ))
                written_files.append(dds_rel)

            ini_blocks.append(f'[{tex_sec}]\ndds={dds_rel}\nlinear=false\n')
            mat_bucket['texture._BaseMap'] = tex_sec
            if 'opacity' in channels:
                op_mode = str(channels['opacity'].get('opacityMode') or 'blend').strip().lower()
                if op_mode == 'cutout':
                    mat_bucket['float._EnableAlphaTest'] = '1'
                    mat_bucket['float._AlphaClipThreshold'] = '0.500'
                else:
                    mat_bucket['float._SurfaceType'] = '1'
                    mat_bucket['float._SrcBlend'] = '5'
                    mat_bucket['float._DstBlend'] = '10'
                    mat_bucket['float._AlphaSrcBlend'] = '1'
                    mat_bucket['float._AlphaDstBlend'] = '10'
                    mat_bucket['float._ZWrite'] = '0'
                    mat_bucket['render_queue'] = '3000'

        # 3. PBR Metallic / Smoothness Brush -> _MetallicGlossMap
        if 'pbr_gloss' in channels:
            pbr_layer = channels['pbr_gloss']
            tex_sec = f'TextureWsPaintPbr_{pslug}'
            dds_rel = f'textures/ws_paint_pbr_{pslug.lower()}.dds'
            if write_files:
                src_pbr = _find_part_texture_path(
                    pkg_dir, part_info, pkg_info, ('_MetallicGlossMap', '_MaterialMap', '_ParamMap')
                )
                if src_pbr is not None:
                    pbr_im = load_texture_rgba(src_pbr, max_dim=2048, data_root=data_root)
                else:
                    pbr_im = Image.new('RGBA', (1024, 1024), (0, 128, 255, 255))
                pw, ph = pbr_im.size
                pbr_f = np.asarray(pbr_im, dtype=np.float32) / 255.0
                paint_im = decode_data_url_rgba(pbr_layer['dataUrl']).resize((pw, ph), Image.Resampling.BILINEAR)
                paint_f = np.asarray(paint_im, dtype=np.float32) / 255.0
                a = paint_f[:, :, 3:4]
                # R = metallic, G = smoothness/specular
                pbr_f[:, :, :2] = pbr_f[:, :, :2] * (1.0 - a) + paint_f[:, :, :2] * a
                out_u8 = np.clip(np.round(pbr_f * 255.0), 0, 255).astype(np.uint8)
                encode_jobs.append((
                    Image.fromarray(out_u8, mode='RGBA'),
                    pkg_dir / dds_rel,
                    'BC7_UNORM',
                ))
                written_files.append(dds_rel)
            ini_blocks.append(f'[{tex_sec}]\ndds={dds_rel}\nlinear=true\n')
            mat_bucket['texture._MetallicGlossMap'] = tex_sec
            mat_bucket['keyword._METALLICSPECGLOSSMAP'] = 'true'

    if encode_jobs:
        _encode_rgba_batch_to_dds(encode_jobs, data_root=data_root)

    return {
        'iniBlocks': ini_blocks,
        'materialFilePatches': material_patches,
        'writtenFiles': written_files,
        'warnings': warnings,
    }
