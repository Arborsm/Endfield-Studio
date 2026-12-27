"""Comprehensive unit tests for EFMI / 3DMigoto / XXMI semantic engine (Subsystem B)."""
from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import struct
import tempfile
import unittest
import zlib

import numpy as np

from studio.pipeline.efmi import ConditionExpr
from studio.pipeline.efmi import ModComponent
from studio.pipeline.efmi import ModDraw
from studio.pipeline.efmi import ModModel
from studio.pipeline.efmi import ShapeControlSpec
from studio.pipeline.efmi import parse_mod
from studio.pipeline.efmi import scan_shape_controls
from studio.pipeline.efmi.buffers import compact_range
from studio.pipeline.efmi.buffers import load_mesh_buffers
from studio.pipeline.efmi.packed_shapes import interpolated_draw_shapes
from studio.pipeline.efmi.packed_shapes import packed_draw_shapes
from studio.pipeline.efmi.texture_hash import extract_conditional_texture_overrides
from studio.pipeline.efmi.texture_hash import resolve_texture_sections
from studio.pipeline.efmi.texture_hash import texture2d_hash
from studio.pipeline.efmi.texture_heuristics import TextureKindInference


def _write_minimal_png(path: Path, width: int, height: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ihdr = struct.pack('>IIBBBBB', width, height, 8, 6, 0, 0, 0)
    chunk = (
        struct.pack('>I', 13)
        + b'IHDR'
        + ihdr
        + struct.pack('>I', zlib.crc32(b'IHDR' + ihdr) & 0xFFFFFFFF)
    )
    iend = (
        struct.pack('>I', 0)
        + b'IEND'
        + struct.pack('>I', zlib.crc32(b'IEND') & 0xFFFFFFFF)
    )
    path.write_bytes(b'\x89PNG\r\n\x1a\n' + chunk + iend)


def _write_minimal_jpeg(path: Path, width: int, height: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    sof0 = b'\xff\xc0' + struct.pack('>HBHHB', 11, 8, height, width, 1) + b'\x01\x11\x00'
    path.write_bytes(b'\xff\xd8' + sof0 + b'\xff\xd9')


def _write_dummy_dds(
    path: Path, width: int = 64, height: int = 64, dxgi_fmt: int = 99
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    hdr = bytearray(148)
    hdr[:4] = b'DDS '
    hdr[4:8] = struct.pack('<I', 124)
    hdr[12:16] = struct.pack('<I', height)
    hdr[16:20] = struct.pack('<I', width)
    hdr[84:88] = b'DX10'
    hdr[128:132] = struct.pack('<I', dxgi_fmt)
    path.write_bytes(bytes(hdr))


_STOCKING_SHADER_VARIANT_INI = (
    '[Constants]\n'
    'global persist $stocking_mode = 0\n'
    'global persist $stocking_opacity = 0.7\n'
    'global $stocking_highlight_mode = 0\n'
    'global $stocking_debug = 0\n'
    '[KeySock]\n'
    'key = 8\n'
    'type = cycle\n'
    '$stocking_mode = 0,1\n'
    '[KeyOpacity]\n'
    'key = ctrl alt ,\n'
    'type = cycle\n'
    '$stocking_opacity = 1,0.85,0.7\n'
    '[KeyHi]\n'
    'key = ctrl alt .\n'
    'type = cycle\n'
    '$stocking_highlight_mode = 0,1\n'
    '[TextureOverride_EntryPoint_Component0]\n'
    'hash = 11112222\n'
    'match_index_count = 60\n'
    'CommandList\\EFMIv1\\Callback_Component_DrawCustom = ref CommandList_Draw_Component0\n'
    '[CommandList_Draw_Component0]\n'
    'ib = ref Resource_IB\n'
    'vb0 = ref Resource_VB0\n'
    'vb1 = ref Resource_VB1\n'
    'vb2 = ref Resource_VB2\n'
    'ps-t16 = ref Resource_Sock\n'
    'if $stocking_mode == 0\n'
    '    run = CommandListStockingSilkDraw\n'
    'endif\n'
    '[CommandListStockingSilkDraw]\n'
    'if $stocking_opacity < 1\n'
    '    Resource\\EFMITTL\\Mask = ref Resource_Mask\n'
    '    $\\EFMITTL\\first = 0\n'
    '    $\\EFMITTL\\count = 60\n'
    '    $\\EFMITTL\\alpha = $stocking_opacity / 0.3\n'
    '    if vs == 202 && ps == 1718.1 && $stocking_highlight_mode == 1\n'
    '        if $stocking_debug == 1\n'
    '            run = CustomShaderStockingAnisoTTLCheck\n'
    '        else\n'
    '            run = CustomShaderStockingAnisoTTL\n'
    '        endif\n'
    '    else\n'
    '        run = CommandList\\EFMITTL\\Draw\n'
    '    endif\n'
    'else\n'
    '    if vs == 202 && ps == 1718.1 && $stocking_highlight_mode == 1\n'
    '        if $stocking_debug == 1\n'
    '            run = CustomShaderStockingAnisoCheck\n'
    '        else\n'
    '            run = CustomShaderStockingAniso\n'
    '        endif\n'
    '    else\n'
    '        drawindexed = 60, 0, 0\n'
    '    endif\n'
    'endif\n'
    '[CustomShaderStockingAnisoTTLCheck]\n'
    'ps = .\\res\\aniso\\ty_aniso_probe.hlsl\n'
    'run = CommandList\\EFMITTL\\Draw\n'
    '[CustomShaderStockingAnisoTTL]\n'
    'ps = .\\res\\aniso\\ty_aniso_stocking.hlsl\n'
    'run = CommandList\\EFMITTL\\Draw\n'
    '[CustomShaderStockingAnisoCheck]\n'
    'ps = .\\res\\aniso\\ty_aniso_probe.hlsl\n'
    'drawindexed = 60, 0, 0\n'
    '[CustomShaderStockingAniso]\n'
    'ps = .\\res\\aniso\\ty_aniso_stocking.hlsl\n'
    'drawindexed = 60, 0, 0\n'
    '[Resource_Sock]\n'
    'filename = Textures/sock.dds\n'
    '[Resource_Mask]\n'
    'filename = Textures/mask.dds\n'
    '[Resource_IB]\n'
    'filename = ib.buf\n'
    '[Resource_VB0]\n'
    'filename = vb0.buf\n'
    '[Resource_VB1]\n'
    'filename = vb1.buf\n'
    '[Resource_VB2]\n'
    'filename = vb2.buf\n'
)


class TgEfmiParserTests(unittest.TestCase):
    """Unit tests covering general EFMI/3DMigoto semantic parsing and contracts."""

    def test_case_insensitive_ini_keys_and_condition_zero_dummy_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_dummy_dds(root / 'Textures' / 'glow.dds')
            (root / 'mod.ini').write_text(
                '[KeyGlow]\n'
                'Condition = $object_detected == 1\n'
                'Key = 9\n'
                'Type = cycle\n'
                '$glowToggle = 0,1\n'
                '\n'
                '[KeyDummyGui]\n'
                '; Horn toggle\n'
                'Condition = 0\n'
                'Key = 1\n'
                'Type = cycle\n'
                '$horn_mode = 0,1\n'
                '\n'
                '[KeyOpacity]\n'
                'condition = $object_detected\n'
                'key = ctrl alt ,\n'
                'type = cycle\n'
                '$stocking_opacity = 1,0.85,0.7,0.55,0.4\n'
                '\n'
                '[KeyMouseDrag]\n'
                'key = VK_LBUTTON\n'
                'type = hold\n'
                '$hold = 1\n'
                '\n'
                '[Constants]\n'
                'global $object_detected = 0\n'
                'global persist $glowToggle = 0\n'
                'global persist $horn_mode = 0\n'
                'global persist $stocking_opacity = 0.7\n'
                '\n'
                '[TextureOverride_EntryPoint_Component0]\n'
                'Hash = 11223344\n'
                'Match_Index_Count = 36\n'
                'CommandList\\EFMIv1\\Callback_Component_DrawCustom = ref CommandList_Draw_Component0\n'
                '\n'
                '[CommandList_Draw_Component0]\n'
                'ib = ref Resource_IB\n'
                'vb0 = ref Resource_VB0\n'
                'vb1 = ref Resource_VB1\n'
                'vb2 = ref Resource_VB2\n'
                'if $glowToggle == 0\n'
                '    Resource\\RabbitFX\\GlowMap = res Resource_Glow\n'
                'endif\n'
                'if $horn_mode == 0\n'
                '    drawindexed = 36, 0, 0\n'
                'endif\n'
                '\n'
                '[Resource_Glow]\n'
                'Filename = Textures/glow.dds\n'
                '[Resource_IB]\n'
                'filename = Meshes/ib.buf\n'
                '[Resource_VB0]\n'
                'filename = Meshes/vb0.buf\n'
                '[Resource_VB1]\n'
                'filename = Meshes/vb1.buf\n'
                '[Resource_VB2]\n'
                'filename = Meshes/vb2.buf\n',
                encoding='utf-8',
            )
            parsed = parse_mod(root)

        self.assertIsInstance(parsed, ModModel)
        self.assertIn('$glowToggle', parsed.key_swaps)
        self.assertEqual(parsed.key_swaps['$glowToggle']['key'], '9')
        self.assertIn('$horn_mode', parsed.key_swaps)
        self.assertEqual(parsed.key_swaps['$horn_mode']['key'], '')
        self.assertEqual(parsed.key_swaps['$horn_mode']['values'], [0, 1])
        self.assertEqual(parsed.key_swaps['$horn_mode'].get('label'), 'Horn toggle')
        self.assertNotIn('$hold', parsed.key_swaps)
        self.assertNotIn('$stocking_opacity', parsed.key_swaps)
        self.assertEqual(
            parsed.float_key_swaps['$stocking_opacity'],
            (1.0, 0.85, 0.7, 0.55, 0.4),
        )
        self.assertEqual(
            parsed.persist_variables,
            {'$glowToggle', '$horn_mode', '$stocking_opacity'},
        )
        self.assertTrue(
            parsed.persist_variables.isdisjoint(parsed.dynamic_variables)
        )
        draw = parsed.components[0].draws[0]
        self.assertIsInstance(draw, ModDraw)
        self.assertEqual(draw.texture_refs.get('Emissive'), 'Resource_Glow')
        self.assertEqual(
            dict(draw.color_bindings),
            {
                '$glowToggle == 0': {'Emissive': 'Resource_Glow'},
                '$glowToggle == 1': {'Emissive': ''},
            },
        )
        # Verify legacy ConditionExpr `.get('variable')` compatibility for server inspect.
        first_key = next(iter(draw.color_bindings))
        self.assertIsInstance(first_key, ConditionExpr)
        self.assertEqual(first_key.get('variable'), '$glowToggle')
        self.assertEqual(first_key.get('value'), 0)

    def test_elif_else_negation_dedup_orphan_skip_and_lod1_alias(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'mod.ini').write_text(
                '[Constants]\n'
                'global persist $mode_a = 0\n'
                'global persist $mode_b = 0\n'
                'global $lod_level = 0\n'
                '\n'
                '[KeyA]\n'
                'key = 6\n'
                'type = cycle\n'
                '$mode_a = 0,1,2\n'
                '[KeyB]\n'
                'key = 7\n'
                'type = cycle\n'
                '$mode_b = 0,1\n'
                '\n'
                '[TextureOverride_EntryPoint_Component0]\n'
                'hash = aaaaaaaa\n'
                'match_index_count = 300\n'
                '$\\EFMIv1\\component_id = 0\n'
                'CommandList\\EFMIv1\\Callback_Component_DrawCustom = ref CommandList_Draw_Component0\n'
                '\n'
                '[TextureOverride_EntryPoint_Component1_LOD1]\n'
                'hash = bbbbbbbb\n'
                'match_index_count = 150\n'
                '$\\EFMIv1\\component_id = 1\n'
                'CommandList\\EFMIv1\\Callback_Component_DrawCustom = ref CommandList_Draw_Component0\n'
                '\n'
                '[CommandList_Draw_Component0]\n'
                'ib = ref Resource_IB\n'
                'vb0 = ref Resource_VB0\n'
                'vb1 = ref Resource_VB1\n'
                'vb2 = ref Resource_VB2\n'
                'if $mode_a == 0\n'
                '    ; Draw provider Component 0 BodyA\n'
                '    drawindexed = 30, 0, 0\n'
                'elif $mode_a == 1 || $mode_b == 1\n'
                '    ; Draw Component 0 BodyB\n'
                '    drawindexed = 30, 30, 0\n'
                'else\n'
                '    ; Draw Component 0 BodyC\n'
                '    drawindexed = 30, 60, 0\n'
                'endif\n'
                '\n'
                '[CommandList_Draw_Component0]\n'
                'drawindexed = 30, 0, 0\n'
                '\n'
                '[CommandList_Draw_Component99]\n'
                'drawindexed = 30, 0, 0\n'
                '\n'
                '[Resource_IB]\n'
                'filename = ib.buf\n'
                '[Resource_VB0]\n'
                'filename = vb0.buf\n'
                '[Resource_VB1]\n'
                'filename = vb1.buf\n'
                '[Resource_VB2]\n'
                'filename = vb2.buf\n',
                encoding='utf-8',
            )
            parsed = parse_mod(root)

        self.assertNotIn(99, parsed.components)
        self.assertIn(1, parsed.components)
        self.assertIsInstance(parsed.components[1], ModComponent)
        self.assertEqual(parsed.components[1].draws, [])
        self.assertTrue(parsed.components[1].texture_only_passthrough)

        draws = parsed.components[0].draws
        self.assertEqual(len(draws), 3)
        self.assertEqual(draws[0].mesh_name, 'BodyA')
        self.assertEqual(draws[0].conditions, ['$mode_a == 0'])
        self.assertEqual(
            draws[1].conditions,
            ['!($mode_a == 0) && ($mode_a == 1 || $mode_b == 1)'],
        )
        self.assertEqual(
            draws[2].conditions,
            ['!($mode_a == 0) && !($mode_a == 1 || $mode_b == 1)'],
        )

    def test_backup_ini_defaults_and_helper_texture_variants(self) -> None:
        """Backup/original INI constants drive deterministic nested texture-variant extraction."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for fn in ('dark.dds', 'darkt.dds', 'pink.dds', 'pinkt.dds'):
                _write_dummy_dds(root / 'Textures' / fn)
            pink_var = '$\\Persist\\Bridge_test\\use_pink_textures'
            trans_var = '$\\Persist\\Bridge_test\\use_transparent_textures'
            (root / 'mod.ini').write_text(
                '[KeyColor]\n'
                'key = ctrl no_alt no_shift p\n'
                'type = cycle\n'
                f'{pink_var} = 0,1\n'
                '[KeyTransparency]\n'
                'key = ctrl no_alt no_shift o\n'
                'type = cycle\n'
                f'{trans_var} = 0,1\n'
                '\n'
                '[TextureOverride_EntryPoint_Component0]\n'
                'hash = 12345678\n'
                'match_index_count = 30\n'
                'CommandList\\EFMIv1\\Callback_Component_DrawCustom = ref CommandList_Draw_Component0\n'
                '\n'
                '[CommandList_BindOutfitTextures]\n'
                f'if {pink_var} == 0\n'
                f'    if {trans_var} == 0\n'
                '        ps-t[FilterTexture_BodyDiffuse] = ref Resource_DarkStd\n'
                '    else\n'
                '        ps-t[FilterTexture_BodyDiffuse] = ref Resource_DarkTrans\n'
                '    endif\n'
                'else\n'
                f'    if {trans_var} == 0\n'
                '        ps-t[FilterTexture_BodyDiffuse] = ref Resource_PinkStd\n'
                '    else\n'
                '        ps-t[FilterTexture_BodyDiffuse] = ref Resource_PinkTrans\n'
                '    endif\n'
                'endif\n'
                '\n'
                '[CommandList_Draw_Component0]\n'
                'ib = ref Resource_IB\n'
                'vb0 = ref Resource_VB0\n'
                'vb1 = ref Resource_VB1\n'
                'vb2 = ref Resource_VB2\n'
                'run = CommandList_BindOutfitTextures\n'
                '; Draw Component 0 Outfit\n'
                'drawindexed = 30, 0, 0\n'
                '\n'
                '[Resource_DarkStd]\nfilename = Textures/dark.dds\n'
                '[Resource_DarkTrans]\nfilename = Textures/darkt.dds\n'
                '[Resource_PinkStd]\nfilename = Textures/pink.dds\n'
                '[Resource_PinkTrans]\nfilename = Textures/pinkt.dds\n'
                '[Resource_IB]\nfilename = ib.buf\n'
                '[Resource_VB0]\nfilename = vb0.buf\n'
                '[Resource_VB1]\nfilename = vb1.buf\n'
                '[Resource_VB2]\nfilename = vb2.buf\n',
                encoding='utf-8',
            )
            # The authoring tool rewrites the primary INI and leaves the authoritative
            # persisted defaults only in this non-runtime backup copy.
            (root / 'mod.ini.persistbak').write_text(
                '[Constants]\n'
                'global persist $use_pink_textures = 0\n'
                'global persist $use_transparent_textures = 0\n',
                encoding='utf-8',
            )
            parsed = parse_mod(root)

        self.assertEqual(parsed.defaults.get('$use_pink_textures'), 0)
        self.assertEqual(parsed.defaults.get('$use_transparent_textures'), 0)
        draw = parsed.components[0].draws[0]
        self.assertEqual(draw.texture_refs.get('Diffuse'), 'Resource_DarkStd')
        self.assertEqual(len(draw.color_bindings), 3)
        flattened = {
            tuple(sorted(str(cond).split(' && '))): mapping.get('Diffuse')
            for cond, mapping in draw.color_bindings.items()
        }
        pink0 = f'{pink_var} == 0'
        pink1 = f'!({pink_var} == 0)'
        trans0 = f'{trans_var} == 0'
        trans1 = f'!({trans_var} == 0)'
        self.assertEqual(flattened[tuple(sorted((pink0, trans1)))], 'Resource_DarkTrans')
        self.assertEqual(flattened[tuple(sorted((pink1, trans0)))], 'Resource_PinkStd')
        self.assertEqual(flattened[tuple(sorted((pink1, trans1)))], 'Resource_PinkTrans')

    def test_structural_compound_color_bindings_scoped_backups_and_cutouts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for fn in (
                'd0.dds', 'd1.dds', 'd2.dds', 'd3.dds',
                'body.dds', 'cut1.dds', 'cut2.dds',
            ):
                _write_dummy_dds(root / 'Textures' / fn)
            for fn in ('n0.dds', 'n1.dds'):
                _write_dummy_dds(root / 'Textures' / fn, dxgi_fmt=83)
            (root / 'mod.ini').write_text(
                '[Constants]\n'
                'global persist $cloth = 0\n'
                'global persist $sock = 0\n'
                '[KeyCloth]\n'
                'key = 7\n'
                'type = cycle\n'
                '$cloth = 0,1\n'
                '[KeySock]\n'
                'key = 8\n'
                'type = cycle\n'
                '$sock = 0,1\n'
                '\n'
                '[TextureOverride_EntryPoint_Component0]\n'
                'hash = 12345678\n'
                'match_index_count = 90\n'
                'CommandList\\EFMIv1\\Callback_Component_DrawCustom = ref CommandList_Draw_Component0\n'
                '\n'
                '[CommandListTexturesBegin]\n'
                'ResourceSlotBackup16 = reference ps-t16\n'
                'ps-t16 = ref Resource_Body\n'
                '\n'
                '[CommandListTexturesEnd]\n'
                'ps-t16 = reference ResourceSlotBackup16\n'
                '\n'
                '[CommandListCutoutBegin]\n'
                'if $cloth == 0\n'
                '    ResourceCutoutSelected = ref ResourceFXMap_Cut1\n'
                'else\n'
                '    ResourceCutoutSelected = ref ResourceFXMap_Cut2\n'
                'endif\n'
                'ps-t116 = ref ResourceCutoutSelected\n'
                '\n'
                '[CommandListCutoutEnd]\n'
                'ps-t116 = null\n'
                'ResourceCutoutSelected = null\n'
                '\n'
                '[CommandList_Draw_Component0]\n'
                'ib = ref Resource_IB\n'
                'vb0 = ref Resource_VB0\n'
                'vb1 = ref Resource_VB1\n'
                'vb2 = ref Resource_VB2\n'
                '; Vanilla hair draw before TexturesBegin\n'
                'drawindexed = 30, 0, 0\n'
                'run = CommandListTexturesBegin\n'
                'run = CommandListCutoutBegin\n'
                'drawindexed = 30, 30, 0\n'
                'run = CommandListCutoutEnd\n'
                'run = CommandListTexturesEnd\n'
                '; Vanilla accessory draw after TexturesEnd\n'
                'drawindexed = 30, 60, 0\n'
                'if $cloth == 0 && $sock == 0\n'
                '    ps-t16 = Resource_D0\n'
                '    ps-t18 = Resource_N0\n'
                'elif $cloth == 1 && $sock == 0\n'
                '    ps-t16 = Resource_D1\n'
                '    ps-t18 = Resource_N0\n'
                'elif $cloth == 0 && $sock == 1\n'
                '    ps-t16 = Resource_D2\n'
                '    ps-t18 = Resource_N1\n'
                'elif $cloth == 1 && $sock == 1\n'
                '    ps-t16 = Resource_D3\n'
                '    ps-t18 = Resource_N1\n'
                'endif\n'
                '; Comment between color block and draw must NOT wipe color_bindings\n'
                '; Draw Component 0 Outfit\n'
                'drawindexed = 30, 90, 0\n'
                '\n'
                '[ResourceSlotBackup16]\n'
                '[ResourceCutoutSelected]\n'
                '[Resource_Body]\n'
                'filename = Textures/body.dds\n'
                '[ResourceFXMap_Cut1]\n'
                'filename = Textures/cut1.dds\n'
                '[ResourceFXMap_Cut2]\n'
                'filename = Textures/cut2.dds\n'
                '[Resource_D0]\n'
                'filename = Textures/d0.dds\n'
                '[Resource_D1]\n'
                'filename = Textures/d1.dds\n'
                '[Resource_D2]\n'
                'filename = Textures/d2.dds\n'
                '[Resource_D3]\n'
                'filename = Textures/d3.dds\n'
                '[Resource_N0]\n'
                'filename = Textures/n0.dds\n'
                '[Resource_N1]\n'
                'filename = Textures/n1.dds\n'
                '[Resource_IB]\n'
                'filename = ib.buf\n'
                '[Resource_VB0]\n'
                'filename = vb0.buf\n'
                '[Resource_VB1]\n'
                'filename = vb1.buf\n'
                '[Resource_VB2]\n'
                'filename = vb2.buf\n',
                encoding='utf-8',
            )
            parsed = parse_mod(root)

        comp = parsed.components[0]
        self.assertEqual(comp.texture_refs, {})
        self.assertEqual(len(comp.draws), 4)
        # Draw 0 & Draw 2 are vanilla draws before/after scoped backup/restore.
        self.assertEqual(comp.draws[0].texture_refs, {})
        self.assertEqual(comp.draws[0].cutout_refs, [])
        self.assertEqual(comp.draws[1].texture_refs, {'Diffuse': 'Resource_Body'})
        self.assertEqual(
            comp.draws[1].cutout_refs,
            [
                (('$cloth == 0',), 'ResourceFXMap_Cut1'),
                (('$cloth == 1',), 'ResourceFXMap_Cut2'),
            ],
        )
        self.assertEqual(comp.draws[2].texture_refs, {})
        self.assertEqual(comp.draws[2].cutout_refs, [])
        # Draw 3 gets default (0,0) textures AND exact 4-arm exhaustive color_bindings (no dead 5th arm).
        self.assertEqual(
            comp.draws[3].texture_refs,
            {'Diffuse': 'Resource_D0', 'NormalMap': 'Resource_N0'},
        )
        self.assertEqual(len(comp.draws[3].color_bindings), 4)
        self.assertEqual(
            comp.draws[3].color_bindings['$cloth == 1 && $sock == 1'],
            {'Diffuse': 'Resource_D3', 'NormalMap': 'Resource_N1'},
        )

    def test_static_weapon_buffers_mesh_lod_emissive_fold_and_ib_skip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_dummy_dds(root / 'Textures' / 'diff.dds')
            _write_dummy_dds(root / 'Textures' / 'diff_maxpot.dds')
            _write_dummy_dds(root / 'Textures' / 'em.dds')
            _write_dummy_dds(root / 'Textures' / 'em_maxpot.dds')
            (root / 'Meshes').mkdir()
            # 3 vertices, stride 40 (pos3 + norm3 + tan4 float32), stride 8 UV, R16 IB
            vb0_data = np.zeros((3, 10), dtype='<f4')
            vb0_data[:, 5] = 1.0
            vb0_data[:, 6] = 1.0
            vb0_data[:, 9] = 1.0
            (root / 'Meshes' / 'vb0.buf').write_bytes(vb0_data.tobytes())
            vb1_data = np.zeros((3, 2), dtype='<f4')
            (root / 'Meshes' / 'vb1.buf').write_bytes(vb1_data.tobytes())
            ib_data = np.array([0, 1, 2, 0, 2, 1], dtype='<u2')
            (root / 'Meshes' / 'ib.buf').write_bytes(ib_data.tobytes())

            (root / 'Wedge.ini').write_text(
                '[Constants]\n'
                'global $bones_count = 0\n'
                'global $mesh_lod = 0\n'
                'global $mod_enabled = 0\n'
                'global $object_detected = 0\n'
                '\n'
                '[TextureOverride_EntryPoint_Component0]\n'
                'hash = b12f268d\n'
                'match_index_count = 6\n'
                'CommandList\\EFMIv1\\Callback_Component_DrawCustom = ref CommandList_Draw_Component0\n'
                '\n'
                '[TextureOverride_ComponentSight]\n'
                'hash = 65e0164b\n'
                'match_index_count = 60\n'
                'if $object_detected && $mod_enabled\n'
                '    handling = skip\n'
                'endif\n'
                '\n'
                '[Filter_Diffuse_P0]\n'
                'match_format = BC7_UNORM_SRGB\n'
                '[Filter_Diffuse_MaxPot]\n'
                'match_format = BC7_UNORM_SRGB\n'
                '\n'
                '[CommandList_Draw_Component0]\n'
                'local $is_maxpot = 0\n'
                'if $mesh_lod == 0\n'
                '    ib = ref Resource_IB\n'
                '    vb0 = ref Resource_VB0\n'
                '    vb2 = ref Resource_VB0\n'
                '    vb1 = ref Resource_VB1\n'
                'elif $mesh_lod == 1\n'
                '    ib = ref Resource_IB_LOD1\n'
                'endif\n'
                'ps-t[Filter_Diffuse_P0] = ref Resource_Diff\n'
                'ps-t[Filter_Diffuse_MaxPot] = ref Resource_Diff_MaxPot\n'
                'if $mesh_lod == 0\n'
                '    drawindexed = 6, 0, 0\n'
                'elif $mesh_lod == 1\n'
                '    drawindexed = 3, 0, 0\n'
                'endif\n'
                'if $is_maxpot == 1\n'
                '    run = CustomShader_ArtfulEmissive_MaxPot\n'
                'else\n'
                '    run = CustomShader_ArtfulEmissive\n'
                'endif\n'
                '\n'
                '[CustomShader_ArtfulEmissive]\n'
                'blend[0] = ADD ONE ONE\n'
                'ps-t62 = ref Resource_Em\n'
                'if $mesh_lod == 0\n'
                '    drawindexed = 6, 0, 0\n'
                'endif\n'
                '\n'
                '[CustomShader_ArtfulEmissive_MaxPot]\n'
                'blend[0] = ADD ONE ONE\n'
                'ps-t62 = ref Resource_Em_MaxPot\n'
                'if $mesh_lod == 0\n'
                '    drawindexed = 6, 0, 0\n'
                'endif\n'
                '\n'
                '[Resource_Diff]\n'
                'filename = Textures/diff.dds\n'
                '[Resource_Diff_MaxPot]\n'
                'filename = Textures/diff_maxpot.dds\n'
                '[Resource_Em]\n'
                'filename = Textures/em.dds\n'
                '[Resource_Em_MaxPot]\n'
                'filename = Textures/em_maxpot.dds\n'
                '[Resource_IB]\n'
                'format = DXGI_FORMAT_R16_UINT\n'
                'stride = 6\n'
                'filename = Meshes/ib.buf\n'
                '[Resource_VB0]\n'
                'stride = 40\n'
                'filename = Meshes/vb0.buf\n'
                '[Resource_VB1]\n'
                'stride = 8\n'
                'filename = Meshes/vb1.buf\n',
                encoding='utf-8',
            )
            parsed = parse_mod(root)
            c0 = parsed.components[0]
            self.assertNotIn('$mesh_lod', parsed.key_swaps)
            self.assertEqual(len(c0.draws), 1)
            self.assertEqual(
                c0.draws[0].texture_refs,
                {'Diffuse': 'Resource_Diff', 'Emissive': 'Resource_Em'},
            )
            skip_comps = [c for c in parsed.components.values() if c.ib_skip_only]
            self.assertEqual(len(skip_comps), 1)
            self.assertEqual(skip_comps[0].match_index_count, 60)
            # The standalone ``handling = skip`` override hides the original
            # without redrawing; component 0's entry point does not skip.
            self.assertTrue(skip_comps[0].taken_over)
            self.assertFalse(c0.taken_over)

            bufs = load_mesh_buffers(root, parsed, c0.resources)
            self.assertEqual(bufs['blend_mode'], 'static')
            self.assertEqual(bufs['weights'].shape, (3, 0))
            compacted = compact_range(
                bufs['positions'],
                bufs['uv'],
                bufs['normals'],
                bufs['weights'],
                bufs['blend_indices'],
                bufs['ib'],
                0,
                6,
            )
            self.assertEqual(compacted['weights'].shape, (3, 0))

    def test_texture_hash_runtime_guards_and_conditional_overrides(self) -> None:
        mip = bytes(range(16))
        digest_static = texture2d_hash(mip, 4, 4, 1, 99)
        mip2 = bytes(reversed(range(16)))
        digest_cond = texture2d_hash(mip2, 4, 4, 1, 99)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'mod'
            pkg = Path(tmp) / 'pkg'
            _write_dummy_dds(root / 'Textures' / 'slot_tex.dds')
            _write_dummy_dds(root / 'Textures' / 'hair_alt.dds')
            (root / 'mod.ini').write_text(
                '[Constants]\n'
                'global $slot_active = 0\n'
                'global persist $bem_hair = 1\n'
                '[KeyHair]\n'
                'key = Alt 2\n'
                'type = cycle\n'
                '$bem_hair = 0,1\n'
                f'[TextureOverride_StaticSlot]\n'
                f'hash = {digest_static}\n'
                'if $slot_active == 1\n'
                '    this = res Resource_SlotTex\n'
                'endif\n'
                f'[TextureOverride_HairSwitch]\n'
                f'hash = {digest_cond}\n'
                'if $slot_active == 1\n'
                '    if $bem_hair == 1\n'
                '        this = Resource_HairAlt\n'
                '    endif\n'
                'endif\n'
                '[Resource_SlotTex]\n'
                'filename = Textures/slot_tex.dds\n'
                '[Resource_HairAlt]\n'
                'filename = Textures/hair_alt.dds\n',
                encoding='utf-8',
            )
            parsed = parse_mod(root)

            (pkg / 'source' / 'streams').mkdir(parents=True)
            (pkg / 'source' / 'streams' / 's.bytes').write_bytes(mip + mip2)
            manifest = {
                'resources': [
                    {
                        'type': 'Texture2D',
                        'authorSection': 'TextureSlotStatic',
                        'details': {
                            'format': 'BC7',
                            'colorSpace': 1,
                            'width': 4,
                            'height': 4,
                            'mipCount': 1,
                            'stream': {'path': 's', 'offset': 0, 'size': 16},
                        },
                    },
                    {
                        'type': 'Texture2D',
                        'authorSection': 'TextureHair',
                        'details': {
                            'format': 'BC7',
                            'colorSpace': 1,
                            'width': 4,
                            'height': 4,
                            'mipCount': 1,
                            'stream': {'path': 's', 'offset': 16, 'size': 16},
                        },
                    },
                ]
            }
            (pkg / 'source' / 'manifest.json').write_text(
                json.dumps(manifest), encoding='utf-8'
            )

            resolved, warnings = resolve_texture_sections(parsed, pkg)
            self.assertEqual(resolved, {'TextureSlotStatic': 'Textures/slot_tex.dds'})
            self.assertEqual(len(warnings), 1)
            self.assertEqual(len(parsed.conditional_texture_overrides), 1)
            ov = parsed.conditional_texture_overrides[0]
            self.assertEqual(ov['hash'], digest_cond)
            self.assertEqual(ov['conditions'], ('$bem_hair == 1',))
            self.assertEqual(ov['resource'], 'Resource_HairAlt')

    def test_cross_namespace_morphs_shape_controls_ttl_expr_and_image_dims(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp)
            mod_a = parent / 'ModA'
            mod_b = parent / 'ModB'
            mod_a.mkdir()
            mod_b.mkdir()
            _write_minimal_png(mod_b / 'Textures' / 'mask.png', 256, 128)
            _write_minimal_jpeg(mod_b / 'Textures' / 'light.jpg', 1024, 512)

            # Shared namespace controller in sibling ModA
            (mod_a / 'controller.ini').write_text(
                'namespace = SharedMenu\n'
                '[Constants]\n'
                'global persist $swapvar_toggle_morph = 0\n'
                '[CommandListMenuClick]\n'
                'if $clicked == 1\n'
                '    if $swapvar_toggle_morph == 0\n'
                '        $swapvar_toggle_morph = 1\n'
                '    else\n'
                '        $swapvar_toggle_morph = 0\n'
                '    endif\n'
                'endif\n',
                encoding='utf-8',
            )

            # 2-knot interpolated morph in ModB referencing $\SharedMenu\swapvar_toggle_morph
            (mod_b / 'morph.hlsl').write_text(
                'struct V { float3 position; uint tbn; };\n'
                'StructuredBuffer<V> key_from:register(t50);\n'
                'StructuredBuffer<V> key_to:register(t51);\n'
                'Texture1D<float4> IniParams:register(t120); RWBuffer<uint4> output:register(u5);\n'
                '[numthreads(2,1,1)] void main(uint3 id: SV_DispatchThreadID) {\n'
                'uint i=id.x; V a=key_from[i]; V b=key_to[i];\n'
                'float f=saturate(IniParams[88].z); V o; o.position=lerp(a.position,b.position,f);\n'
                'o.tbn=a.tbn; output[i]=uint4(asuint(o.position),o.tbn); }\n',
                encoding='utf-8',
            )
            base_v = np.zeros((2, 4), dtype='<f4')
            mid_v = np.array([[1, 0, 0, 0], [0, 1, 0, 0]], dtype='<f4')
            end_v = np.array([[2, 0, 0, 0], [0, 2, 0, 0]], dtype='<f4')
            (mod_b / 'b0.buf').write_bytes(base_v.tobytes())
            (mod_b / 'b1.buf').write_bytes(mid_v.tobytes())
            (mod_b / 'b2.buf').write_bytes(end_v.tobytes())

            (mod_b / 'mod.ini').write_text(
                '[Constants]\n'
                'global persist $jacket_mode = 1\n'
                'global persist $no_suit_weight = 0\n'
                'global persist $nipple_big_weight = 0.5\n'
                'global persist $opacity = 0.7\n'
                '[KeyJacket]\n'
                'condition = 0\n'
                'key = 1\n'
                'type = cycle\n'
                '$jacket_mode = 0,1\n'
                '[Present]\n'
                'if $jacket_mode == 0\n'
                '    $no_suit_weight = 0.0\n'
                'else\n'
                '    $no_suit_weight = 1.0\n'
                'endif\n'
                '[CommandListSetSlider]\n'
                '$current_slider_value = $nipple_big_weight / 2\n'
                'if $holdSlider == 1\n'
                '    $nipple_big_weight = $watchSelectedValue * 2\n'
                'endif\n'
                '[CustomShaderPacked]\n'
                'x100 = $nipple_big_weight\n'
                '; Nipple_big\n'
                'x101 = $no_suit_weight\n'
                '; No_Suit\n'
                'cs-t51 = copy Resource_B0\n'
                'cs-t52 = copy Resource_B0\n'
                'cs-t53 = copy Resource_B0\n'
                'cs-u5 = copy Resource_B0\n'
                'Dispatch = 1, 1, 1\n'
                '[CustomShaderInterp]\n'
                'cs = morph.hlsl\n'
                'if $\\SharedMenu\\swapvar_toggle_morph < 0.5\n'
                'cs-t50 = ref Resource_B0\n'
                'cs-t51 = ref Resource_B1\n'
                'z88 = $\\SharedMenu\\swapvar_toggle_morph * 2 - 0\n'
                'else\n'
                'cs-t50 = ref Resource_B1\n'
                'cs-t51 = ref Resource_B2\n'
                'z88 = $\\SharedMenu\\swapvar_toggle_morph * 2 - 1\n'
                'endif\n'
                'cs-u5 = ref Resource_Work\n'
                'dispatch = 1, 1, 1\n'
                '[TextureOverride_EntryPoint_Component0]\n'
                'hash = cafebabe\n'
                'match_index_count = 6\n'
                'CommandList\\EFMIv1\\Callback_Component_DrawCustom = ref CommandList_Draw_Component0\n'
                '[CommandList_Draw_Component0]\n'
                'ib = ref Resource_B0\n'
                'vb0 = ref Resource_B0\n'
                'vb1 = ref Resource_B0\n'
                'vb2 = ref Resource_B0\n'
                'if $\\SharedMenu\\swapvar_toggle_morph == 0\n'
                '    Resource\\EFMITTL\\Mask = ref Resource_Mask\n'
                '    $\\EFMITTL\\first = 0\n'
                '    $\\EFMITTL\\count = 6\n'
                '    $\\EFMITTL\\alpha = $opacity / 0.35\n'
                '    run = CommandList\\EFMITTL\\Draw\n'
                'endif\n'
                '[Resource_Work]\n'
                'type = RWBuffer\n'
                'format = R32G32B32A32_UINT\n'
                'array = 2\n'
                '[Resource_B0]\n'
                'stride = 16\n'
                'filename = b0.buf\n'
                '[Resource_B1]\n'
                'stride = 16\n'
                'filename = b1.buf\n'
                '[Resource_B2]\n'
                'stride = 16\n'
                'filename = b2.buf\n'
                '[Resource_Mask]\n'
                'filename = Textures/mask.png\n'
                '[Resource_Light]\n'
                'filename = Textures/light.jpg\n',
                encoding='utf-8',
            )
            parsed = parse_mod(mod_b)
            shapes = list(
                interpolated_draw_shapes(
                    mod_b, parsed.all_sections, parsed.resources
                )
            )
            ti = TextureKindInference(mod_b, parsed.resources)
            png_wh = ti.dds_dims(mod_b / 'Textures' / 'mask.png')
            jpg_wh = ti.dds_dims(mod_b / 'Textures' / 'light.jpg')

        self.assertEqual(png_wh, (256, 128))
        self.assertEqual(jpg_wh, (1024, 512))
        self.assertEqual(len(shapes), 2)
        self.assertEqual(shapes[0][1][0], 'swapvar_toggle_morph@50')
        self.assertEqual(shapes[0][1][1], 'swapvar_toggle_morph')
        self.assertEqual(shapes[1][1][0], 'swapvar_toggle_morph@100')
        self.assertIn(r'$\SharedMenu\swapvar_toggle_morph', parsed.key_swaps)

        draw = parsed.components[0].draws[0]
        self.assertTrue(draw.ttl)
        self.assertAlmostEqual(draw.ttl_alpha or 0.0, 2.0)
        self.assertEqual(draw.ttl_alpha_expr, '$opacity / 0.35')
        self.assertEqual(draw.texture_refs.get('Mask'), 'Resource_Mask')

        sc = parsed.shape_controls
        self.assertIsInstance(sc['$nipple_big_weight'], ShapeControlSpec)
        self.assertEqual(sc['$nipple_big_weight'].max_value, 2.0)
        self.assertEqual(sc['$nipple_big_weight'].label, 'Nipple_big')
        self.assertEqual(sc['$no_suit_weight'].driver_var, '$jacket_mode')
        self.assertEqual(sc['$no_suit_weight'].driver_values, {0: 0.0, 1: 1.0})

    def test_shader_variant_subbranches_collapsed_and_negated_guard_stripped(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_dummy_dds(root / 'Textures' / 'sock.dds')
            _write_dummy_dds(root / 'Textures' / 'mask.dds')
            (root / 'mod.ini').write_text(
                _STOCKING_SHADER_VARIANT_INI, encoding='utf-8',
            )
            parsed = parse_mod(root)

        draws = parsed.components[0].draws
        self.assertEqual(len(draws), 2)
        ttl_draws = [d for d in draws if d.ttl]
        non_ttl = [d for d in draws if not d.ttl]
        self.assertEqual(len(ttl_draws), 1)
        self.assertEqual(len(non_ttl), 1)
        self.assertEqual(
            ttl_draws[0].conditions,
            ['$stocking_mode == 0', '$stocking_opacity < 1'],
        )
        self.assertEqual(
            non_ttl[0].conditions,
            ['$stocking_mode == 0', '!($stocking_opacity < 1)'],
        )

    def test_dropped_shader_variants_are_reported_on_the_parse(self) -> None:
        # The same mod as the test above: its two probe branches are dropped.
        # Nothing is merged here, so ``collapsed`` stays empty.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_dummy_dds(root / 'Textures' / 'sock.dds')
            _write_dummy_dds(root / 'Textures' / 'mask.dds')
            (root / 'mod.ini').write_text(_STOCKING_SHADER_VARIANT_INI, encoding='utf-8')
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                parsed = parse_mod(root)

        self.assertEqual(parsed.shader_variants['collapsed'], [])
        dropped = parsed.shader_variants['dropped']
        shader_guard = 'vs == 202 && ps == 1718.1 && $stocking_highlight_mode == 1'
        self.assertEqual(
            [(row['component'], row['first'], row['count'], row['dropped'], row['conditions']) for row in dropped],
            [
                (0, 0, 60, 'CustomShaderStockingAnisoTTL', ['$stocking_mode == 0', '$stocking_opacity < 1', shader_guard]),
                (0, 0, 60, 'CustomShaderStockingAniso', ['$stocking_mode == 0', '!($stocking_opacity < 1)', shader_guard]),
            ],
        )
        # The stdout note is unchanged by the structured report.
        self.assertIn('SHADER_VARIANT_DRAWS_DROPPED 2', out.getvalue())
        self.assertNotIn('SHADER_VARIANT_DRAWS_COLLAPSED', out.getvalue())
        # What survived is what the test above expects.
        self.assertEqual(len(parsed.components[0].draws), 2)

    def test_key_swap_labels_ignore_commented_assigns_and_trailing_comments(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'mod.ini').write_text(
                '[KeySaveComment]\n'
                ';$save1 = $six1\n'
                'key = 6\n'
                'type = cycle\n'
                '$six1 = 0,1\n'
                '\n'
                '[KeyHighlight]\n'
                'key = ctrl alt .\n'
                'type = cycle\n'
                '$hi_mode = 0,1\n'
                '; Next section header comment that belongs to KeyOpacity\n'
                '[KeyOpacity]\n'
                '; Stocking opacity cycle\n'
                'key = ctrl alt ,\n'
                'type = cycle\n'
                '$op_step = 0,1,2\n',
                encoding='utf-8',
            )
            parsed = parse_mod(root)

        self.assertNotIn('label', parsed.key_swaps['$six1'])
        self.assertNotIn('label', parsed.key_swaps['$hi_mode'])
        self.assertEqual(
            parsed.key_swaps['$op_step'].get('label'), 'Stocking opacity cycle'
        )

    def test_branch_local_draw_variables_and_shader_passes_collapse(self) -> None:
        """Si-style branch-local draw ranges must not leak stale values or fan out passes."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ini = r"""[Constants]
global $v128 = 1

[TextureOverride_EntryPoint_Component0]
hash = 11112222
match_index_count = 300
CommandList\EFMIv1\Callback_Component_DrawCustom = ref CommandListDraw

[CommandListDraw]
ib = ref Resource001
vb0 = ref Resource002
vb1 = ref Resource003
vb2 = ref Resource004
$v954 = 5976
$v955 = 4902
if $v128
    if ps->cb_size(6) == 15 || vs->cb_size(3) == 14
        $v954 = 5112
        $v955 = 227859
        run = CommandList452
    else
        run = CustomShader076
    endif
endif

[CustomShader076]
$v954 = 5112
$v955 = 227859
run = CommandList452

[CommandList452]
if $v953 && (x245 == 100262)
    if $v941 == 1
        run = CustomShaderP1
    else
        drawindexed = $v954, $v955, 0
    endif
else
    drawindexed = $v954, $v955, 0
endif

[CustomShaderP1]
drawindexed = $v954, $v955, 0

[Resource001]
filename = ib.buf
[Resource002]
filename = vb0.buf
[Resource003]
filename = vb1.buf
[Resource004]
filename = vb2.buf
"""
            (root / 'mod.ini').write_text(ini, encoding='utf-8')
            comp = parse_mod(root).components[0]
        self.assertEqual(len(comp.draws), 1)
        draw = comp.draws[0]
        self.assertEqual((draw.count, draw.first), (5112, 227859))
        self.assertNotIn('ps->cb_size', ' && '.join(draw.conditions))
        self.assertNotIn('$v941', ' && '.join(draw.conditions))
        self.assertNotIn('x245', ' && '.join(draw.conditions))



    def test_material_pass_can_complete_matching_diffuse_branch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for number, fmt in ((1, 99), (2, 98), (3, 83), (4, 99)):
                _write_dummy_dds(root / f'{number}.dds', dxgi_fmt=fmt)
            ini = r"""[TextureOverride_EntryPoint_Component0]
hash = 11112222
match_index_count = 30
CommandList\EFMIv1\Callback_Component_DrawCustom = ref CommandListDraw

[CommandListDraw]
ib = ref ResourceIB
vb0 = ref ResourceVB
ResourceSavedP = reference ps-t21
ResourceSavedN = reference ps-t22
if ps->cb_size(0) == 27 && ps-t0->Format == 99
    ps-t0 = Resource1
elif ps->cb_size(6) == 17 && ps-t20->Format == 99 && ps-t21->Format == 98 && ps-t22->Format == 83
    ps-t20 = MAIN_DIFFUSE
    ps-t21 = Resource2
    ps-t22 = Resource3
endif
drawindexed = 30, 0, 0
ps-t21 = reference ResourceSavedP
ps-t22 = reference ResourceSavedN
drawindexed = 30, 30, 0

[ResourceIB]
filename = ib.buf
[ResourceVB]
filename = vb.buf
[Resource1]
filename = 1.dds
[Resource2]
filename = 2.dds
[Resource3]
filename = 3.dds
[Resource4]
filename = 4.dds
"""
            for main_diffuse in ('Resource1', 'Resource4'):
                with self.subTest(main_diffuse=main_diffuse):
                    (root / 'mod.ini').write_text(
                        ini.replace('MAIN_DIFFUSE', main_diffuse), encoding='utf-8'
                    )
                    draws = parse_mod(root).components[0].draws
                    self.assertEqual([d.first for d in draws], [0, 30])
                    first = {'Diffuse': 'Resource1'}
                    if main_diffuse == 'Resource1':
                        first.update(LightMap='Resource2', NormalMap='Resource3')
                    self.assertEqual(draws[0].texture_refs, first)
                    self.assertEqual(draws[1].texture_refs, {'Diffuse': 'Resource1'})

    def test_texture_helper_branch_env_routes_per_caller_variables(self) -> None:
        """Pure texture helpers must evaluate if-arms with the caller-point variable env."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for fn in ('alt_d.dds','alt_l.dds','alt_n.dds','base_d.dds','base_l.dds','base_n.dds'):
                _write_dummy_dds(root / 'Textures' / fn)
            ini_text = (
                '[TextureOverride_EntryPoint_Component0]\n'
                'hash = 12345678\n'
                'match_index_count = 30\n'
                'CommandList\\\\EFMIv1\\\\Callback_Component_DrawCustom = ref CommandList_Draw_Component0\n'
                '\n'
                '[CommandList_Draw_Component0]\n'
                'ib = ref Resource_IB\n'
                'vb0 = ref Resource_VB0\n'
                'vb1 = ref Resource_VB1\n'
                'vb2 = ref Resource_VB2\n'
                '$v076 = 2\n'
                'run = CommandList_TexHelper\n'
                'drawindexed = 300, 0, 0\n'
                '$v076 = 0\n'
                'run = CommandList_TexHelper\n'
                'drawindexed = 300, 300, 0\n'
                '\n'
                '[CommandList_TexHelper]\n'
                'if $v076 == 0\n'
                '    ps-t17 = ResourceBaseD\n'
                '    ps-t18 = ResourceBaseL\n'
                '    ps-t19 = ResourceBaseN\n'
                'else\n'
                '    ps-t17 = ResourceAltD\n'
                '    ps-t18 = ResourceAltL\n'
                '    ps-t19 = ResourceAltN\n'
                'endif\n'
                '\n'
                '[ResourceBaseD]\n'
                'filename = Textures/base_d.dds\n'
                '[ResourceBaseL]\n'
                'filename = Textures/base_l.dds\n'
                '[ResourceBaseN]\n'
                'filename = Textures/base_n.dds\n'
                '[ResourceAltD]\n'
                'filename = Textures/alt_d.dds\n'
                '[ResourceAltL]\n'
                'filename = Textures/alt_l.dds\n'
                '[ResourceAltN]\n'
                'filename = Textures/alt_n.dds\n'
                '[Resource_IB]\n'
                'filename = ib.buf\n'
                '[Resource_VB0]\n'
                'filename = vb0.buf\n'
                '[Resource_VB1]\n'
                'filename = vb1.buf\n'
                '[Resource_VB2]\n'
                'filename = vb2.buf\n'
            )
            (root / 'mod.ini').write_text(ini_text, encoding='utf-8')
            parsed = parse_mod(root)

        comp = parsed.components[0]
        self.assertEqual(len(comp.draws), 2)
        first, second = comp.draws
        self.assertEqual(first.first, 0)
        self.assertEqual(first.texture_refs.get('Diffuse'), 'ResourceAltD')
        self.assertEqual(first.texture_refs.get('LightMap'), 'ResourceAltL')
        self.assertEqual(first.texture_refs.get('NormalMap'), 'ResourceAltN')
        self.assertEqual(second.first, 300)
        self.assertEqual(second.texture_refs.get('Diffuse'), 'ResourceBaseD')
        self.assertEqual(second.texture_refs.get('LightMap'), 'ResourceBaseL')
        self.assertEqual(second.texture_refs.get('NormalMap'), 'ResourceBaseN')

    def test_sparse_draw_indices_may_use_shorter_secondary_vertex_stream(self) -> None:
        positions = np.arange(30, dtype=np.float32).reshape(10, 3)
        uv = np.arange(12, dtype=np.float32).reshape(6, 2)
        normals = np.tile(np.array([[0.0, 0.0, 1.0]], dtype=np.float32), (10, 1))
        weights = np.tile(np.array([[1.0, 0.0, 0.0, 0.0]], dtype=np.float32), (10, 1))
        blend_indices = np.zeros((10, 4), dtype=np.uint16)
        ib = np.array([0, 1, 2, 3, 4, 5], dtype=np.uint32)
        compact = compact_range(
            positions, uv, normals, weights, blend_indices, ib, 0, 6
        )
        self.assertEqual(len(compact['positions']), 6)
        with self.assertRaisesRegex(ValueError, 'outside shortest vertex stream'):
            compact_range(
                positions,
                uv,
                normals,
                weights,
                blend_indices,
                np.array([0, 1, 6], dtype=np.uint32),
                0,
                3,
            )

    def test_raw_crossib_resource_references_are_case_insensitive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ini = r"""[TextureOverride_12345678_12_0]
hash = 12345678
match_index_count = 12
handling = skip
ib = Resource_Index
vb0 = Resource_Position
vb1 = Resource_Texcoord
vb2 = Resource_Blend
ps-t16 = Resource-body_d
; [mesh:body] [vertex_count:4]
drawindexed = 12, 0, 0

[Resource_Index]
filename = ib.buf
[Resource_Position]
filename = vb0.buf
[Resource_Texcoord]
filename = vb1.buf
[Resource_Blend]
filename = vb2.buf
[Resource-Body_D]
filename = texture/body_d.dds
"""
            (root / 'mod.ini').write_text(ini, encoding='utf-8')
            draw = parse_mod(root).components[0].draws[0]
        self.assertEqual(draw.texture_refs.get('Diffuse'), 'Resource-Body_D')

    def test_raw_crossib_prefers_explicit_match_index_count_over_section_suffix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ini = r"""[TextureOverride_586b4574_123174_0]
hash = d160fb72
match_index_count = 123678
handling = skip
ib = Resource_Index
vb0 = Resource_Position
vb1 = Resource_Texcoord
vb2 = Resource_Blend
; [mesh:586b4574-123174-0.body_copy] [vertex_count:4]
drawindexedinstanced = 12,1,0,0,0

[Resource_Index]
filename = ib.buf
[Resource_Position]
filename = vb0.buf
[Resource_Texcoord]
filename = vb1.buf
[Resource_Blend]
filename = vb2.buf
"""
            (root / 'mod.ini').write_text(ini, encoding='utf-8')
            comp = parse_mod(root).components[0]
        self.assertEqual(comp.hash, 'd160fb72')
        self.assertEqual(comp.match_index_count, 123678)

    def test_raw_crossib_chain_duplicates_and_identity_markers_dropped(self) -> None:
        """RabbitFX chain-skeleton copies of the same range are dropped statically."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ini = r"""[TextureOverride_aaaaaaaa_100_0]
hash = aaaaaaaa
match_index_count = 100
handling = skip
ib = Resource_IndexA
vb0 = Resource_PositionA
vb1 = Resource_TexcoordA
vb2 = Resource_BlendA
ps-t14 = Resource-skin_d
; [mesh:aaaaaaaa-100-0.skin_copy] [vertex_count:1974]
drawindexedinstanced = 9462,1,576459,0,0

[TextureOverride_bbbbbbbb_100_0]
hash = bbbbbbbb
match_index_count = 100
handling = skip
ib = Resource_IndexB
vb0 = Resource_PositionB
vb1 = Resource_TexcoordB
vb2 = Resource_BlendB
; [mesh:bbbbbbbb-100-0.SKIN_LOD1_RES_copy] [vertex_count:6]
drawindexedinstanced = 6,1,0,0,0
ps-t14 = Resource-skin_d
; [mesh:bbbbbbbb-100-0.skin_chain1_copy] [vertex_count:1974]
drawindexedinstanced = 9462,1,576459,0,0

[Resource_IndexA]
filename = iba.buf
[Resource_PositionA]
filename = vb0a.buf
[Resource_TexcoordA]
filename = vb1a.buf
[Resource_BlendA]
filename = vb2a.buf
[Resource_IndexB]
filename = ibb.buf
[Resource_PositionB]
filename = vb0b.buf
[Resource_TexcoordB]
filename = vb1b.buf
[Resource_BlendB]
filename = vb2b.buf
[Resource-skin_d]
filename = Textures/skin.dds
"""
            (root / 'mod.ini').write_text(ini, encoding='utf-8')
            parsed = parse_mod(root)

        body = parsed.components[0]
        chain = parsed.components[1]
        self.assertEqual(len(body.draws), 1)
        self.assertEqual(body.draws[0].mesh_name, 'aaaaaaaa-100-0.skin_copy')
        self.assertEqual(chain.draws, [])

    def test_geometry_binding_alias_commandlist_is_component_draw_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ini = r"""[TextureOverride388]
hash = 6dc25c11
match_index_count = 12
post run = CommandListD388

[CommandListD388]
if $v940 == 388
    $\EFMIv1\component_id = 3
    CommandList450 = ref CommandList010
    CommandList\EFMIv1\Callback_Component_DrawCustom = ref CommandList451
    run = CommandList001
endif

[CommandList451]
run = CommandList450

[CommandList010]
ib = ref Resource143
vb0 = ref Resource144
vb1 = ref Resource145
vb2 = ref Resource147
run = CommandList452

[CommandList452]
drawindexed = 12, 0, 0

[Resource143]
filename = Component3_IB.buf
[Resource144]
filename = Component3_VB0.buf
[Resource145]
filename = Component3_VB1.buf
[Resource147]
filename = Component3_VB2.buf
"""
            (root / 'mod.ini').write_text(ini, encoding='utf-8')
            comp = parse_mod(root).components[3]
        self.assertEqual(comp.resources.get('ib'), 'Resource143')
        self.assertEqual(len(comp.draws), 1)
        self.assertEqual(comp.draws[0].resources.get('ib'), 'Resource143')

    def test_raw_crossib_mesh_name_preserves_explicit_tag_over_prose(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_dummy_dds(root / 'Textures' / 'd.dds')
            (root / 'mod.ini').write_text(
                '[TextureOverride_38faea2c_1200]\n'
                'hash = 38faea2c\n'
                'match_index_count = 1200\n'
                'ib = ref Resource_IB\n'
                'vb0 = ref Resource_VB0\n'
                'ps-t0 = ref Resource_D\n'
                '; [mesh:LOD0.38faea2c-Glove] [vertex_count:80]\n'
                '; trim = 1. Mask G = 0 on the gauze: alpha stays zero.\n'
                '; Full opacity only; below it the body renders.\n'
                '; ps-t1 = Resource_ModC_RightSleeve_Ef\n'
                'drawindexed = 36, 0, 0\n'
                '; the glove appearance.\n'
                '; CleanPartName\n'
                'drawindexed = 36, 36, 0\n'
                '[Resource_D]\n'
                'filename = Textures/d.dds\n'
                '[Resource_IB]\n'
                'filename = ib.buf\n'
                '[Resource_VB0]\n'
                'filename = vb0.buf\n',
                encoding='utf-8',
            )
            parsed = parse_mod(root)

        draws = parsed.components[0].draws
        self.assertEqual(len(draws), 2)
        self.assertEqual(draws[0].mesh_name, 'LOD0.38faea2c-Glove')
        self.assertEqual(draws[1].mesh_name, 'CleanPartName')

    def test_missing_named_texture_binding_recorded_for_audit_unless_fallback_exists(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_dummy_dds(
                root / 'Textures' / 'Components-1 t=aabbccdd BC7-sRGB.dds'
            )
            (root / 'mod.ini').write_text(
                '[TextureOverride_EntryPoint_Component0]\n'
                'hash = 11111111\n'
                'match_index_count = 30\n'
                '$\\EFMIv1\\component_id = 0\n'
                'CommandList\\EFMIv1\\Callback_Component_DrawCustom = ref CommandList_Draw_Component0\n'
                '[TextureOverride_EntryPoint_Component1]\n'
                'hash = 22222222\n'
                'match_index_count = 30\n'
                '$\\EFMIv1\\component_id = 1\n'
                'CommandList\\EFMIv1\\Callback_Component_DrawCustom = ref CommandList_Draw_Component1\n'
                '[CommandList_Draw_Component0]\n'
                'ib = ref Resource_IB\n'
                'vb0 = ref Resource_VB0\n'
                'vb1 = ref Resource_VB1\n'
                'vb2 = ref Resource_VB2\n'
                'Resource\\RabbitFX\\Diffuse = ref Resource_MissingTex\n'
                'drawindexed = 30, 0, 0\n'
                '[CommandList_Draw_Component1]\n'
                'ib = ref Resource_IB\n'
                'vb0 = ref Resource_VB0\n'
                'vb1 = ref Resource_VB1\n'
                'vb2 = ref Resource_VB2\n'
                'Resource\\RabbitFX\\Diffuse = ref Resource_MissingTex2\n'
                'drawindexed = 30, 0, 0\n'
                '[TextureOverride_TextureFallback]\n'
                'hash = aabbccdd\n'
                'this = Resource_ValidFallback\n'
                '[Resource_ValidFallback]\n'
                'filename = Textures/Components-1 t=aabbccdd BC7-sRGB.dds\n'
                '[Resource_IB]\n'
                'filename = ib.buf\n'
                '[Resource_VB0]\n'
                'filename = vb0.buf\n'
                '[Resource_VB1]\n'
                'filename = vb1.buf\n'
                '[Resource_VB2]\n'
                'filename = vb2.buf\n',
                encoding='utf-8',
            )
            parsed = parse_mod(root)

        self.assertEqual(
            parsed.components[0].draws[0].texture_refs.get('Diffuse'),
            'Resource_MissingTex',
        )
        self.assertEqual(
            parsed.components[1].draws[0].texture_refs.get('Diffuse'),
            'Resource_ValidFallback',
        )

    def test_official_hash_shader_roles_bootstraps_fresh_pkg_without_cache_file(
        self,
    ) -> None:
        from studio.pipeline.efmi.postprocess import _official_hash_shader_roles

        mip = bytes(range(16))
        digest = texture2d_hash(mip, 4, 4, 1, 99)
        with tempfile.TemporaryDirectory() as tmp:
            sources_dir = Path(tmp) / 'eff-character-sources'
            pkg = sources_dir / 'chr_test_postmodel.eff'
            (pkg / 'source' / 'streams').mkdir(parents=True)
            (pkg / 'materials').mkdir(parents=True)
            (pkg / 'source' / 'streams' / 'tex.bytes').write_bytes(mip)
            manifest = {
                'resources': [
                    {
                        'type': 'Texture2D',
                        'authorSection': 'TextureT_fx_parallax_0',
                        'details': {
                            'format': 'BC7',
                            'colorSpace': 1,
                            'width': 4,
                            'height': 4,
                            'mipCount': 1,
                            'stream': {'path': 'tex', 'offset': 0, 'size': 16},
                        },
                    }
                ]
            }
            (pkg / 'source' / 'manifest.json').write_text(
                json.dumps(manifest), encoding='utf-8'
            )
            (pkg / 'materials' / 'M_test.mat').write_text(
                'format=EFFMAT\ntexture._ParallaxTex=TextureT_fx_parallax_0\n',
                encoding='utf-8',
            )
            self.assertFalse((pkg / 'source' / '.texture-hashes.json').exists())
            roles = _official_hash_shader_roles(sources_dir)
            self.assertEqual(roles.get(digest), {'_ParallaxTex'})
            self.assertTrue((pkg / 'source' / '.texture-hashes.json').is_file())

    def test_additive_procedural_custom_shader_overlay_is_dropped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_dummy_dds(root / 'dds' / 'base.dds')
            (root / 'mod.ini').write_text(
                '[Constants]\n'
                'global $draw_tou = 1\n'
                'global persist $fx_enable = 1\n'
                '[TextureOverride_EntryPoint_Component15]\n'
                'hash = a91db65e\n'
                'match_index_count = 876\n'
                '$\\EFMIv1\\component_id = 15\n'
                'CommandList\\EFMIv1\\Callback_Component_DrawCustom = ref CommandList_Draw_Component15\n'
                '[CommandList_Draw_Component15]\n'
                'Resource\\RabbitFx\\Diffuse = ref Resource_Base\n'
                'ib = ref Resource_Component15_IB\n'
                'vb0 = ref Resource_Component15_VB0\n'
                'vb1 = ref Resource_Component15_VB1\n'
                'vb2 = ref Resource_Component15_VB2\n'
                'if $draw_tou\n'
                '    drawindexed = 2841, 13608, 0\n'
                '    if $fx_enable\n'
                '        run = CustomShader_Zenkashiki_Tou\n'
                '        run = CustomShader_Independent_VFX\n'
                '    endif\n'
                'endif\n'
                '[CustomShader_Zenkashiki_Tou]\n'
                'blend = ADD SRC_ALPHA ONE\n'
                'cull = none\n'
                'ps = .\\res\\zenkashiki_overlay.hlsl\n'
                'drawindexed = 2841, 13608, 0\n'
                '[CustomShader_Independent_VFX]\n'
                'blend = ADD SRC_ALPHA ONE\n'
                'ps = .\\res\\independent.hlsl\n'
                'drawindexed = 120, 20000, 0\n'
                '[Resource_Base]\n'
                'filename = dds/base.dds\n'
                '[Resource_Component15_IB]\n'
                'filename = Meshes/c15_ib.buf\n'
                '[Resource_Component15_VB0]\n'
                'filename = Meshes/c15_vb0.buf\n'
                '[Resource_Component15_VB1]\n'
                'filename = Meshes/c15_vb1.buf\n'
                '[Resource_Component15_VB2]\n'
                'filename = Meshes/c15_vb2.buf\n',
                encoding='utf-8',
            )
            parsed = parse_mod(root)

        draws = parsed.components[15].draws
        ranges = [(d.first, d.count, d.mesh_name) for d in draws]
        self.assertEqual(len(draws), 2)
        self.assertEqual(ranges[0], (13608, 2841, 'Component15'))
        self.assertEqual(ranges[1], (20000, 120, 'CustomShader_Independent_VFX'))

    def test_fallback_harvest_skips_unmodified_vanilla_dump(self) -> None:
        mip = bytes((i * 13 + 5) & 0xFF for i in range(16))
        digest = texture2d_hash(mip, 4, 4, 3, 99)
        hdr = bytearray(128)
        hdr[0:4] = b'DDS '
        struct.pack_into('<I', hdr, 4, 124)
        struct.pack_into('<I', hdr, 8, 0x1007)
        struct.pack_into('<I', hdr, 12, 4)
        struct.pack_into('<I', hdr, 16, 4)
        struct.pack_into('<I', hdr, 28, 1)
        struct.pack_into('<I', hdr, 76, 32)
        struct.pack_into('<I', hdr, 80, 0x4)
        hdr[84:88] = b'DX10'
        dds_bytes = bytes(hdr) + struct.pack('<5I', 99, 3, 0, 1, 0) + mip

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tex_path = root / 'Textures' / f'Components-6-9 t={digest} BC7-sRGB.dds'
            tex_path.parent.mkdir(parents=True, exist_ok=True)
            tex_path.write_bytes(dds_bytes)
            (root / 'mod.ini').write_text(
                '[TextureOverride_EntryPoint_Component6]\n'
                'hash = 7a378ed4\n'
                'match_index_count = 10638\n'
                '$\\EFMIv1\\component_id = 6\n'
                'CommandList\\EFMIv1\\Callback_Component_DrawCustom = ref CommandList_Draw_Component6\n'
                '[TextureOverride_EntryPoint_Component9]\n'
                'hash = 759d7d67\n'
                'match_index_count = 1146\n'
                '$\\EFMIv1\\component_id = 9\n'
                'CommandList\\EFMIv1\\Callback_Component_DrawCustom = ref CommandList_Draw_Component9\n'
                '[CommandList_Draw_Component6]\n'
                'ib = ref Resource_IB\n'
                'vb0 = ref Resource_VB0\n'
                'drawindexed = 30, 0, 0\n'
                '[CommandList_Draw_Component9]\n'
                'ib = ref Resource_IB\n'
                'vb0 = ref Resource_VB0\n'
                'drawindexed = 30, 0, 0\n'
                '[Resource_Texture14]\n'
                f'filename = Textures/Components-6-9 t={digest} BC7-sRGB.dds\n'
                '[TextureOverride_Texture14]\n'
                f'hash = {digest}\n'
                'if $object_detected\n'
                '    this = Resource_Texture14\n'
                'endif\n'
                '[Resource_IB]\n'
                'filename = ib.buf\n'
                '[Resource_VB0]\n'
                'filename = vb0.buf\n',
                encoding='utf-8',
            )
            parsed = parse_mod(root)

        self.assertEqual(parsed.components[6].texture_refs, {})
        self.assertEqual(parsed.components[6].draws[0].texture_refs, {})
        self.assertEqual(parsed.components[9].texture_refs, {})
        self.assertEqual(parsed.components[9].draws[0].texture_refs, {})

    def test_classify_srgb_dds_distinguishes_emotion_decal_and_single_comp_iris(
        self,
    ) -> None:
        from unittest import mock

        from studio.pipeline.efmi.texture_heuristics import TextureKindInference

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            decal = root / 'Components-6-9 t=2a79e0a2 BC7-sRGB.dds'
            iris = root / 'Components-9 t=deadbeef BC7-sRGB.dds'
            _write_dummy_dds(decal)
            _write_dummy_dds(iris)
            ti = TextureKindInference(root, {})
            transparent_stats = (0.5, 0.9, 0.12, 0.84)

            with (
                mock.patch.object(
                    ti, 'sample_dds_rgb_stats', return_value=transparent_stats
                ),
                mock.patch.object(
                    ti, '_matches_emotion_atlas', return_value=True
                ),
            ):
                self.assertEqual(ti._classify_srgb_dds(decal), 'EmotionMap')

            with (
                mock.patch.object(
                    ti, 'sample_dds_rgb_stats', return_value=transparent_stats
                ),
                mock.patch.object(
                    ti, '_matches_emotion_atlas', return_value=False
                ),
            ):
                self.assertEqual(ti._classify_srgb_dds(decal), 'DecalOverlay')
                self.assertEqual(ti._classify_srgb_dds(iris), 'Diffuse')



    def test_in_branch_int_assignment_feeds_drawindexed_vars(self) -> None:
        """Integer assignments inside default-active `if` arms feed `drawindexed = $var` substitution."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ini_lines = [
                '[Constants]',
                'global $v063 = 1',
                '',
                '[TextureOverride_EntryPoint_Component0]',
                'hash = 12345678',
                'match_index_count = 300',
                'handling = skip',
                r'CommandList\EFMIv1\Callback_Component_DrawCustom = ref CommandListDraw',
                '',
                '[CommandListDraw]',
                'ib = ref Resource001',
                'vb0 = ref Resource002',
                'vb1 = ref Resource003',
                'vb2 = ref Resource004',
                'if $v063',
                '    $v034 = 300',
                '    $v037 = 0',
                '    run = CommandListEmit',
                'endif',
                '',
                '[CommandListEmit]',
                'drawindexed = $v034, $v037, 0',
                '',
                '[Resource001]',
                'type = Buffer',
                'filename = ib.buf',
                '[Resource002]',
                'type = Buffer',
                'filename = vb0.buf',
                '[Resource003]',
                'type = Buffer',
                'filename = vb1.buf',
                '[Resource004]',
                'type = Buffer',
                'filename = vb2.buf',
            ]
            (root / 'mod.ini').write_text(chr(10).join(ini_lines))
            for name in ('ib.buf', 'vb0.buf', 'vb1.buf', 'vb2.buf'):
                (root / name).write_bytes(bytes(4096))
            from studio.pipeline.efmi.parser import parse_mod
            parsed = parse_mod(root)
            comp = parsed.components.get(0)
            self.assertIsNotNone(comp)
            counts = [(d.count, d.first) for d in comp.draws]
            self.assertIn((300, 0), counts)

    def test_runtime_pass_classifiers_keep_color_pass_and_drop_shadow_pass(
        self,
    ) -> None:
        """Runtime pass variables ($slot_pass, $efmi_guard_*_pass) must not fold to 0."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'mod.ini').write_text(
                '[Constants]\n'
                'global $slot_pass = 0\n'
                'global $efmi_guard_245997_pass = 0\n'
                'global $jet_mode_active = 0\n'
                'global persist $mode = 0\n\n'
                '[KeyMode]\n'
                'key = k\n'
                'type = cycle\n'
                '$mode = 0,1\n\n'
                '[CommandListResolvePass]\n'
                '$slot_pass = 0\n'
                'if vs == 200\n'
                '    $slot_pass = 200\n'
                'elif vs == 202\n'
                '    $slot_pass = 202\n'
                'endif\n\n'
                '[CommandListJetTrigger]\n'
                '$jet_mode_active = 1\n\n'
                '[TextureOverride_Component0]\n'
                'hash = 0f9e1087\n'
                'match_index_count = 300\n'
                'handling = skip\n'
                '$\\EFMIv1\\component_id = 0\n'
                'CommandList\\EFMIv1\\Callback_Component_DrawCustom = ref CommandList_Draw_Component0\n\n'
                '[CommandList_Draw_Component0]\n'
                'run = CommandListResolvePass\n'
                '$efmi_guard_245997_pass = $slot_pass\n'
                'ib = ref Resource_IB\n'
                'vb0 = ref Resource_VB0\n'
                'if $efmi_guard_245997_pass == 200 || $efmi_guard_245997_pass == 201\n'
                '    drawindexed = 60, 0, 0\n'
                'endif\n'
                'if $efmi_guard_245997_pass == 202 || $efmi_guard_245997_pass == 203\n'
                '    if $mode == 0\n'
                '        drawindexed = 120, 60, 0\n'
                '    endif\n'
                'endif\n'
                'if $jet_mode_active == 1\n'
                '    drawindexed = 90, 180, 0\n'
                'endif\n\n'
                '[Resource_IB]\n'
                'type = Buffer\n'
                'filename = ib.buf\n'
                '[Resource_VB0]\n'
                'type = Buffer\n'
                'filename = vb0.buf\n',
                encoding='utf-8',
            )
            (root / 'ib.buf').write_bytes(bytes(4096))
            (root / 'vb0.buf').write_bytes(bytes(4096))
            parsed = parse_mod(root)
            counts = [(d.count, d.first) for d in parsed.components[0].draws]
            # Color pass (202/203) kept; shadow pass (200/201) and transient $jet_mode_active == 1 dropped.
            self.assertEqual(counts, [(120, 60)])

    def test_standalone_component_override_does_not_collide_with_explicit_component_id(
        self,
    ) -> None:
        """Standalone [TextureOverride_Component6] must not merge into [TextureOverride_Component7] owning component_id=6."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'mod.ini').write_text(
                '[TextureOverride_Component6]\n'
                'hash = 0d2ddddc\n'
                'match_index_count = 1032\n'
                'handling = skip\n'
                'run = CommandList_Draw_Component6\n\n'
                '[TextureOverride_Component7]\n'
                'hash = a8b9073c\n'
                'match_index_count = 13452\n'
                'handling = skip\n'
                '$\\EFMIv1\\component_id = 6\n'
                'CommandList\\EFMIv1\\Callback_Component_DrawCustom = ref CommandList_Draw_Component7\n\n'
                '[CommandList_Draw_Component6]\n'
                'ib = ref Resource_C6_IB\n'
                'vb0 = ref Resource_C6_VB0\n'
                'drawindexedinstanced = 1032, INSTANCE_COUNT, 0, 0, FIRST_INSTANCE\n\n'
                '[CommandList_Draw_Component7]\n'
                'ib = ref Resource_C7_IB\n'
                'vb0 = ref Resource_C7_VB0\n'
                'drawindexed = 11394, 0, 0\n\n'
                '[Resource_C6_IB]\ntype = Buffer\nfilename = c6_ib.buf\n'
                '[Resource_C6_VB0]\ntype = Buffer\nfilename = c6_vb0.buf\n'
                '[Resource_C7_IB]\ntype = Buffer\nfilename = c7_ib.buf\n'
                '[Resource_C7_VB0]\ntype = Buffer\nfilename = c7_vb0.buf\n',
                encoding='utf-8',
            )
            for name in ('c6_ib.buf', 'c6_vb0.buf', 'c7_ib.buf', 'c7_vb0.buf'):
                (root / name).write_bytes(bytes(4096))
            parsed = parse_mod(root)
            self.assertEqual(parsed.components[6].hash, 'a8b9073c')
            self.assertEqual(
                [(d.count, d.resources.get('ib')) for d in parsed.components[6].draws],
                [(11394, 'Resource_C7_IB')],
            )
            other = [
                c for cid, c in parsed.components.items()
                if cid != 6 and c.hash == '0d2ddddc'
            ]
            self.assertEqual(len(other), 1)
            self.assertEqual(
                [(d.count, d.resources.get('ib')) for d in other[0].draws],
                [(1032, 'Resource_C6_IB')],
            )

    def test_sample_dds_rgb_stats_pillow_fallback_classifies_dark_emissive(
        self,
    ) -> None:
        from unittest import mock
        from PIL import Image
        from studio.pipeline.efmi.texture_heuristics import TextureKindInference

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dark_path = root / 'sn.png'
            Image.new('RGBA', (64, 64), (1, 1, 1, 255)).save(dark_path)
            ti = TextureKindInference(root, {})
            with mock.patch.object(ti, '_get_texconv', return_value=None):
                stats = ti.sample_dds_rgb_stats(dark_path)
            self.assertIsNotNone(stats)
            rgb_mean_max, nonzero_ratio, alpha_mean, _ = stats
            self.assertLess(rgb_mean_max, 0.03)
            self.assertLess(nonzero_ratio, 0.12)
            self.assertGreater(alpha_mean, 0.9)

    def test_outline_only_pass_203_cutout_mask_does_not_override_color_cutout(
        self,
    ) -> None:
        """Outline-only ($efmi_guard_*_pass == 203) cutout masks must never punch holes in colour geometry."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'mod.ini').write_text(
                '[Constants]\n'
                'global $slot_pass = 0\n'
                'global $efmi_guard_245997_pass = 0\n'
                'global persist $cheongsam_mode = -1\n'
                'global persist $stockings_mode = 2\n'
                'global persist $swapvar_toggle_breast = 0\n\n'
                '[KeyCheongsam]\nkey = 1\ntype = cycle\n$cheongsam_mode = -1,0\n'
                '[KeyStockings]\nkey = 2\ntype = cycle\n$stockings_mode = -1,0,1,2\n\n'
                '[TextureOverride_Component4]\n'
                'hash = fe47dc61\n'
                'match_index_count = 300\n'
                'handling = skip\n'
                '$\\EFMIv1\\component_id = 4\n'
                'CommandList\\EFMIv1\\Callback_Component_DrawCustom = ref CommandList_Draw_Component4\n\n'
                '[CommandList_Draw_Component4]\n'
                '$efmi_guard_245997_pass = $slot_pass\n'
                'ib = ref Resource_IB\n'
                'vb0 = ref Resource_VB0\n'
                'if $cheongsam_mode == -1 && $stockings_mode == 2\n'
                '    ps-t116 = ResourceFXMap_body8\n'
                '    ResourceCutoutSelected = ref ResourceCutout_FXMap_body8\n'
                'endif\n'
                'if $efmi_guard_245997_pass == 203 && $cheongsam_mode == -1 && $swapvar_toggle_breast < 1\n'
                '    ps-t116 = ResourceZfOutlineMask_body8\n'
                '    ResourceCutoutSelected = ref ResourceCutout_ZfOutlineMask_body8\n'
                'endif\n'
                'drawindexed = 300, 0, 0\n\n'
                '[ResourceCutoutSelected]\n'
                '[ResourceFXMap_body8]\nfilename = body8.dds\n'
                '[ResourceCutout_FXMap_body8]\nfilename = cutout_body8.dds\n'
                '[ResourceZfOutlineMask_body8]\nfilename = outline_body8.dds\n'
                '[ResourceCutout_ZfOutlineMask_body8]\nfilename = cutout_outline_body8.dds\n'
                '[Resource_IB]\ntype = Buffer\nfilename = ib.buf\n'
                '[Resource_VB0]\ntype = Buffer\nfilename = vb0.buf\n',
                encoding='utf-8',
            )
            for name in ('ib.buf', 'vb0.buf', 'body8.dds', 'cutout_body8.dds', 'outline_body8.dds', 'cutout_outline_body8.dds'):
                (root / name).write_bytes(bytes(512))
            parsed = parse_mod(root)
            cutouts = [res for _, res in parsed.components[4].draws[0].cutout_refs]
            self.assertIn('ResourceCutout_FXMap_body8', cutouts)
            self.assertNotIn('ResourceCutout_ZfOutlineMask_body8', cutouts)
            self.assertNotIn('ResourceZfOutlineMask_body8', cutouts)

if __name__ == '__main__':
    unittest.main()
