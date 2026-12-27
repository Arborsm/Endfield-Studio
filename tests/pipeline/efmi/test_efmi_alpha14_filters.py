"""M24 Module F: EFMI ALPHA-14 (EFMI-Tools v0.7.1) dHash [FilterTexture*]
and filename format-clue parsing tests."""
from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import _bootstrap  # noqa: F401

from studio.pipeline.efmi.model import FilterDef, ResourceDef
from studio.pipeline.efmi.parser import parse_mod
from studio.pipeline.efmi.texture_heuristics import (
    TextureKindInference,
    parse_efmi_v07_texture_name,
)


def _write_dx10_dds(path: Path, dxgi_format: int, w: int = 16, h: int = 16) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    hdr = bytearray(148)
    hdr[0:4] = b'DDS '
    struct.pack_into('<I', hdr, 4, 124)
    struct.pack_into('<I', hdr, 8, 0x1007)
    struct.pack_into('<II', hdr, 12, h, w)
    struct.pack_into('<I', hdr, 28, 1)
    struct.pack_into('<I', hdr, 76, 32)
    struct.pack_into('<I', hdr, 80, 4)
    hdr[84:88] = b'DX10'
    struct.pack_into('<I', hdr, 108, 0x1000)
    struct.pack_into('<IIIII', hdr, 128, dxgi_format, 3, 0, 1, 0)
    path.write_bytes(bytes(hdr) + b'\x00' * 64)


class EfmiV07TextureFilenameTests(unittest.TestCase):
    def test_parse_efmi_v07_texture_name_variants(self):
        single = parse_efmi_v07_texture_name(
            'Textures/c=0 f=BC7_UNORM_SRGB t=a1b2c3d4 d=0123456789abcdef.dds'
        )
        self.assertEqual(
            single,
            {
                'components': [0],
                'format': 'BC7_UNORM_SRGB',
                'hash': 'a1b2c3d4',
                'dhash': '0123456789abcdef',
                'prefix': '',
                'suffix': '',
            },
        )
        multi = parse_efmi_v07_texture_name(
            'Textures\\body c=0-2-5 f=BC5_UNORM t=DEADBEEF d=FEDCBA9876543210_alt.dds'
        )
        self.assertEqual(multi['components'], [0, 2, 5])
        self.assertEqual(multi['format'], 'BC5_UNORM')
        self.assertEqual(multi['hash'], 'deadbeef')
        self.assertEqual(multi['dhash'], 'fedcba9876543210')
        self.assertEqual(multi['prefix'], 'body')
        self.assertEqual(multi['suffix'], '_alt')
        self.assertIsNone(
            parse_efmi_v07_texture_name('Textures/components-0-1_t=a1b2c3d4.dds')
        )

    def test_v07_filename_format_clues_classify_without_disk_files(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            resources = {
                'ResourceTexture0': ResourceDef(
                    name='ResourceTexture0',
                    filename='Textures/c=0 f=BC7_UNORM_SRGB t=11111111 d=0000000000000001.dds',
                ),
                'ResourceTexture1': ResourceDef(
                    name='ResourceTexture1',
                    filename='Textures/c=0-1 f=BC5_UNORM t=22222222 d=0000000000000002.dds',
                ),
                'ResourceTexture2': ResourceDef(
                    name='ResourceTexture2',
                    filename='Textures/c=0 f=BC7_UNORM t=33333333 d=0000000000000003.dds',
                ),
                'ResourceTexture3': ResourceDef(
                    name='ResourceTexture3',
                    filename='Textures/c=0 f=BC7_UNORM_SRGB t=44444444 d=0000000000000004_emission.dds',
                ),
            }
            infer = TextureKindInference(root, resources)
            self.assertEqual(infer.infer_texture_kind('ResourceTexture0'), 'Diffuse')
            self.assertEqual(infer.infer_texture_kind('ResourceTexture1'), 'NormalMap')
            self.assertEqual(infer.infer_texture_kind('ResourceTexture2'), 'LightMap')
            self.assertEqual(infer.infer_texture_kind('ResourceTexture3'), 'Emissive')

    def test_v07_filename_clue_never_overrides_actual_dds_header_truth(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Filename claims BC7_UNORM_SRGB, actual DDS header is BC5_UNORM (83) -> NormalMap!
            fn_normal = 'Textures/c=0 f=BC7_UNORM_SRGB t=11111111 d=0000000000000001.dds'
            _write_dx10_dds(root / fn_normal, dxgi_format=83)
            # Filename claims BC5_UNORM, actual DDS header is BC7_UNORM (98) -> LightMap!
            fn_light = 'Textures/c=0 f=BC5_UNORM t=22222222 d=0000000000000002.dds'
            _write_dx10_dds(root / fn_light, dxgi_format=98)
            resources = {
                'ResourceTexture0': ResourceDef(name='ResourceTexture0', filename=fn_normal),
                'ResourceTexture1': ResourceDef(name='ResourceTexture1', filename=fn_light),
            }
            infer = TextureKindInference(root, resources)
            with mock.patch.object(infer, 'sample_dds_pixels', return_value=None):
                self.assertEqual(infer.infer_texture_kind('ResourceTexture0'), 'NormalMap')
                self.assertEqual(infer.infer_texture_kind('ResourceTexture1'), 'LightMap')


class EfmiAlpha14FilterParsingTests(unittest.TestCase):
    def test_alpha14_dhash_filters_and_ps_t_bindings_resolve(self):
        ini = (
            '; EFMI ALPHA-14 INI\n'
            '[Constants]\n'
            'global $object_guid = 1000\n'
            'global $mod_enabled = 1\n'
            'global $object_detected = 0\n'
            'global $lod_level = 0\n\n'
            '[TextureOverride_EntryPoint_Component0]\n'
            'hash = deadbeef\n'
            'match_index_count = 300\n'
            'if $mod_enabled && DRAW_TYPE == 4\n'
            '    $\\EFMIv1\\component_id = 0\n'
            '    CommandList\\EFMIv1\\Callback_Component_DrawCustom = ref CommandList_Draw_Component0\n'
            '    run = CommandList_Component_DrawInstances\n'
            'endif\n\n'
            '[CommandList_Component_DrawInstances]\n'
            'handling = skip\n\n'
            '[CommandList_Draw_Component0]\n'
            'ib = ref Resource_Component0_IB\n'
            'vb0 = ref Resource_Component0_VB0\n'
            'ps-t[FilterTexture0] = ref ResourceTexture0\n'
            'ps-t[FilterTexture1] = ref ResourceTexture1\n'
            'ps-t[FilterTexture2] = ref ResourceTexture2\n'
            'ps-t[FilterTexture3] = ref ResourceTexture3\n'
            'ps-t[FilterTexture_C0_MaxPot] = ref ResourceTextureMaxPot\n'
            '; Draw object "Component 0 Body":\n'
            'drawindexed = 300, 0, 0\n\n'
            '[Resource_Component0_IB]\n'
            'type = Buffer\nformat = DXGI_FORMAT_R32_UINT\nstride = 4\n'
            'filename = Meshes/Component0_IB.buf\n'
            '[Resource_Component0_VB0]\n'
            'type = Buffer\nstride = 24\nfilename = Meshes/Component0_VB0.buf\n\n'
            '[ResourceTexture0]\n'
            'filename = Textures/c=0 f=BC7_UNORM_SRGB t=a1b2c3d4 d=0123456789abcdef.dds\n'
            '[FilterTexture0]\n'
            'match_format = BC7_UNORM_SRGB\n'
            'match_dhash = 0123456789abcdef\n\n'
            '[ResourceTexture1]\n'
            'filename = Textures/c=0 f=BC5_UNORM t=11223344 d=fedcba9876543210.dds\n'
            '[FilterTexture1]\n'
            'match_format = BC5_UNORM\n'
            'match_dhash = fedcba9876543210\n\n'
            '[ResourceTexture2]\n'
            'filename = Textures/opaque_light.dds\n'
            '[FilterTexture2]\n'
            'match_format = BC7_UNORM\n'
            'match_dhash = 1122334455667788\n\n'
            '[ResourceTexture3]\n'
            'filename = Textures/c=0 f=BC7_UNORM_SRGB t=55667788 d=99aabbccddeeff00_emission.dds\n'
            '[FilterTexture3]\n'
            'match_format = BC7_UNORM_SRGB\n'
            'match_hash = 55667788\n\n'
            '[ResourceTextureMaxPot]\n'
            'filename = Textures/c=0 f=BC7_UNORM_SRGB t=99999999 d=aaaaaaaaaaaaaaaa.dds\n'
            '[FilterTexture_C0_MaxPot]\n'
            'match_format = BC7_UNORM_SRGB\n'
            'match_dhash = aaaaaaaaaaaaaaaa\n'
        )
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'mod.ini').write_text(ini, encoding='utf-8')
            parsed = parse_mod(root)

        # ParsedMod.filters populated cleanly
        self.assertIn('FilterTexture0', parsed.filters)
        self.assertIsInstance(parsed.filters['FilterTexture0'], FilterDef)
        self.assertEqual(parsed.filters['FilterTexture0'].match_dhash, '0123456789abcdef')
        self.assertEqual(parsed.filters['FilterTexture0'].match_format, 'BC7_UNORM_SRGB')
        self.assertEqual(parsed.filters['FilterTexture3'].match_hash, '55667788')

        # Draw texture bindings resolved + MaxPot guard preserved (ResourceTexture0 not clobbered)
        comp = parsed.components[0]
        self.assertEqual(len(comp.draws), 1)
        refs = comp.draws[0].texture_refs
        self.assertEqual(refs.get('Diffuse'), 'ResourceTexture0')
        self.assertEqual(refs.get('NormalMap'), 'ResourceTexture1')
        self.assertEqual(refs.get('LightMap'), 'ResourceTexture2')
        self.assertEqual(refs.get('Emissive'), 'ResourceTexture3')

    def test_alpha14_conditional_filter_texture_branches(self):
        ini = (
            '; EFMI ALPHA-14 INI\n'
            '[Constants]\n'
            'global $object_guid = 1000\n'
            'global $mod_enabled = 1\n'
            'global persist $color = 0\n\n'
            '[KeySwapColor]\n'
            'key = VK_F5\n'
            'type = cycle\n'
            '$color = 0, 1\n\n'
            '[TextureOverride_EntryPoint_Component0]\n'
            'hash = deadbeef\n'
            'match_index_count = 300\n'
            'if $mod_enabled && DRAW_TYPE == 4\n'
            '    $\\EFMIv1\\component_id = 0\n'
            '    CommandList\\EFMIv1\\Callback_Component_DrawCustom = ref CommandList_Draw_Component0\n'
            '    run = CommandList_Component_DrawInstances\n'
            'endif\n\n'
            '[CommandList_Component_DrawInstances]\n'
            'handling = skip\n\n'
            '[CommandList_Draw_Component0]\n'
            'ib = ref Resource_Component0_IB\n'
            'vb0 = ref Resource_Component0_VB0\n'
            'if $color == 0\n'
            '    ps-t[FilterTexture0] = ref ResourceTextureA\n'
            'elif $color == 1\n'
            '    ps-t[FilterTexture0] = ref ResourceTextureB\n'
            'endif\n'
            'drawindexed = 300, 0, 0\n\n'
            '[Resource_Component0_IB]\n'
            'type = Buffer\nformat = DXGI_FORMAT_R32_UINT\nstride = 4\n'
            'filename = Meshes/Component0_IB.buf\n'
            '[Resource_Component0_VB0]\n'
            'type = Buffer\nstride = 24\nfilename = Meshes/Component0_VB0.buf\n\n'
            '[ResourceTextureA]\n'
            'filename = Textures/c=0 f=BC7_UNORM_SRGB t=11111111 d=000000000000000a.dds\n'
            '[ResourceTextureB]\n'
            'filename = Textures/c=0 f=BC7_UNORM_SRGB t=22222222 d=000000000000000b.dds\n'
            '[FilterTexture0]\n'
            'match_format = BC7_UNORM_SRGB\n'
            'match_dhash = 000000000000000a\n'
        )
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'mod.ini').write_text(ini, encoding='utf-8')
            parsed = parse_mod(root)

        draw = parsed.components[0].draws[0]
        self.assertEqual(draw.texture_refs.get('Diffuse'), 'ResourceTextureA')
        self.assertEqual(draw.color_bindings.get('$color == 0', {}).get('Diffuse'), 'ResourceTextureA')
        self.assertEqual(draw.color_bindings.get('$color == 1', {}).get('Diffuse'), 'ResourceTextureB')

    def test_filter_match_format_does_not_override_on_disk_dds_header(self):
        ini = (
            '; EFMI ALPHA-14 INI\n'
            '[Constants]\n'
            'global $object_guid = 1000\n'
            'global $mod_enabled = 1\n\n'
            '[TextureOverride_EntryPoint_Component0]\n'
            'hash = deadbeef\n'
            'match_index_count = 300\n'
            'if $mod_enabled && DRAW_TYPE == 4\n'
            '    $\\EFMIv1\\component_id = 0\n'
            '    CommandList\\EFMIv1\\Callback_Component_DrawCustom = ref CommandList_Draw_Component0\n'
            '    run = CommandList_Component_DrawInstances\n'
            'endif\n\n'
            '[CommandList_Component_DrawInstances]\n'
            'handling = skip\n\n'
            '[CommandList_Draw_Component0]\n'
            'ib = ref Resource_Component0_IB\n'
            'vb0 = ref Resource_Component0_VB0\n'
            'ps-t[FilterTexture0] = ref ResourceTexOpaque\n'
            'drawindexed = 300, 0, 0\n\n'
            '[Resource_Component0_IB]\n'
            'type = Buffer\nformat = DXGI_FORMAT_R32_UINT\nstride = 4\n'
            'filename = Meshes/Component0_IB.buf\n'
            '[Resource_Component0_VB0]\n'
            'type = Buffer\nstride = 24\nfilename = Meshes/Component0_VB0.buf\n\n'
            '[ResourceTexOpaque]\n'
            'filename = Textures/opaque.dds\n'
            '[FilterTexture0]\n'
            'match_format = BC7_UNORM_SRGB\n'
            'match_dhash = 0123456789abcdef\n'
        )
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'mod.ini').write_text(ini, encoding='utf-8')
            # Real DDS file on disk is BC5_UNORM (83) -> NormalMap despite filter saying BC7_UNORM_SRGB
            _write_dx10_dds(root / 'Textures' / 'opaque.dds', dxgi_format=83)
            parsed = parse_mod(root)

        draw = parsed.components[0].draws[0]
        self.assertEqual(draw.texture_refs.get('NormalMap'), 'ResourceTexOpaque')
        self.assertNotIn('Diffuse', draw.texture_refs)


if __name__ == '__main__':
    unittest.main()
