"""M23 A1: DiscardMap/RainMap/FXMap hand-offs, hair-brow mask, DDS narrow guard."""
from __future__ import annotations

import contextlib
import io
import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from studio.cli import analyze
from studio.pipeline.adapters import AdapterContext, decide_materials
from studio.pipeline.adapters.rabbitfx_textures import (
    MATERIAL_TARGET_SLOTS,
    MATERIAL_TARGETS,
)
from studio.pipeline.blender.export.materials import (
    should_neutralize_inherited_hair_brow_mask,
)
from studio.pipeline.blender.export import textures as tex_export
from studio.pipeline.blender.export.textures import (
    _dds_is_eff_supported,
    _eff_transcode_target,
    resolve_material_slot_for_kind,
)
from studio.pipeline.efmi.ini_rules import (
    SurfaceRuleSpec,
    apply_ini_rules,
    detect_surface_rules,
    emit_logic_character_surface_sections,
)
from studio.pipeline.efmi.material_decisions import (
    MaterialDecision,
    serialize_material_decision,
)
from studio.pipeline.efmi.parser import parse_mod


def _dds(width: int, height: int, *, fourcc: bytes = b'DX10', dxgi: int | None = 99,
         rgb_bits: int = 32) -> bytes:
    hdr = bytearray(148 if fourcc == b'DX10' else 128)
    hdr[:4] = b'DDS '
    struct.pack_into('<II', hdr, 12, height, width)
    struct.pack_into('<I4sIIIII', hdr, 80, 0x41, fourcc, rgb_bits, 0xFF, 0xFF00, 0xFF0000, 0xFF000000)
    if fourcc == b'DX10' and dxgi is not None:
        struct.pack_into('<I', hdr, 128, dxgi)
    return bytes(hdr)


def _write_surface_mod(root: Path, extra: str = '') -> Path:
    root.mkdir(parents=True)
    (root / 'Textures').mkdir()
    for name in ('discard.dds', 'rain.dds', 'fx.dds', 'glow.dds'):
        (root / 'Textures' / name).write_bytes(b'DDS ' + b'\x00' * 124)
    (root / 'mod.ini').write_text(
        '[Constants]\n'
        'global $object_guid = 1\n'
        'global persist $wetness = 0\n'
        'global persist $snow = 0\n'
        'global $rain = 0\n'
        '\n'
        '[TextureOverride_EntryPoint_Component0]\n'
        'hash = 00000001\n'
        'match_index_count = 6\n'
        'handling = skip\n'
        'run = CommandList_Draw_Component0\n'
        '\n'
        '[CommandList_Draw_Component0]\n'
        'ib = ref Resource_IB\n'
        'vb0 = ref Resource_VB0\n'
        'Resource\\RabbitFX\\Diffuse = ref Resource_Diffuse\n'
        'Resource\\RabbitFX\\DiscardMap = ref Resource_Discard\n'
        'Resource\\RabbitFX\\RainMap = ref Resource_Rain\n'
        'Resource\\RabbitFX\\FXMap = ref Resource_FX\n'
        'Resource\\RabbitFX\\GlowMap = ref Resource_Glow\n'
        'run = CommandList\\RabbitFX\\Run\n'
        'drawindexed = 6, 0, 0\n'
        '\n'
        '[Resource_IB]\nformat = DXGI_FORMAT_R16_UINT\nstride = 6\nfilename = Meshes/ib.buf\n\n'
        '[Resource_VB0]\nstride = 40\nfilename = Meshes/vb0.buf\n\n'
        '[Resource_Diffuse]\nfilename = Textures/diffuse.dds\n\n'
        '[Resource_Discard]\nfilename = Textures/discard.dds\n\n'
        '[Resource_Rain]\nfilename = Textures/rain.dds\n\n'
        '[Resource_FX]\nfilename = Textures/fx.dds\n\n'
        '[Resource_Glow]\nfilename = Textures/glow.dds\n'
        + extra,
        encoding='utf-8',
    )
    return root


class SurfaceHandoffTests(unittest.TestCase):
    def test_parser_records_effect_handoffs_without_polluting_texture_refs(self):
        with tempfile.TemporaryDirectory() as td:
            root = _write_surface_mod(Path(td) / 'mod')
            with contextlib.redirect_stdout(io.StringIO()):
                parsed = parse_mod(root)
        draw = parsed.components[0].draws[0]
        kinds = {item[3] for item in draw.handoffs}
        self.assertTrue({'DiscardMap', 'RainMap', 'FXMap', 'Emissive'} <= kinds)
        self.assertNotIn('DiscardMap', draw.texture_refs)
        self.assertNotIn('RainMap', draw.texture_refs)
        # FXMap keeps its existing cutout texture_refs binding.
        self.assertEqual(draw.texture_refs.get('FXMap'), 'Resource_FX')

    def test_discardmap_decides_hair_brow_mask_and_keeps_threshold(self):
        with tempfile.TemporaryDirectory() as td:
            root = _write_surface_mod(Path(td) / 'mod')
            with contextlib.redirect_stdout(io.StringIO()):
                parsed = parse_mod(root)
                decisions = decide_materials(AdapterContext(
                    mod_root=root, package=None, official_package=None, parsed=parsed,
                ))
        decision = decisions[(0, 0)]
        self.assertEqual(decision.textures.get('HairBrowMask'), 'Resource_Discard')
        source_mat = {
            'eiem_texture._HairBrowMask': 'discard.dds',
            'eiem_float._HairBrowMaskThreshold': '0.5',
            'eiem_texture._BaseMap': 'base.dds',
        }
        prop, warn = resolve_material_slot_for_kind(
            'HairBrowMask', source_mat, Path('discard.dds')
        )
        self.assertEqual((prop, warn), ('_HairBrowMask', None))
        self.assertFalse(
            should_neutralize_inherited_hair_brow_mask(
                source_mat, {'_HairBrowMask': 'discard.dds'}, False
            )
        )
        self.assertTrue(
            should_neutralize_inherited_hair_brow_mask(source_mat, {}, False)
        )
        self.assertEqual(MATERIAL_TARGET_SLOTS['DiscardMap'], '_HairBrowMask')
        self.assertIn('_HairBrowMask', MATERIAL_TARGETS['DiscardMap'])

    def test_missing_discard_file_is_a_downgrade_and_bad_slot_is_skipped(self):
        prop, warn = resolve_material_slot_for_kind(
            'DiscardMap', {'eiem_texture._BaseMap': 'b.dds'}, Path('discard.dds')
        )
        self.assertIsNone(prop)
        self.assertIn('no _HairBrowMask', warn)

    def test_fxmap_is_marked_cutout_pipeline_not_weather(self):
        with tempfile.TemporaryDirectory() as td:
            root = _write_surface_mod(Path(td) / 'mod')
            with contextlib.redirect_stdout(io.StringIO()):
                parsed = parse_mod(root)
                decisions = decide_materials(AdapterContext(
                    mod_root=root, package=None, official_package=None, parsed=parsed,
                ))
        downgrade = '\n'.join(decisions[(0, 0)].downgrade)
        self.assertIn('FXMap', downgrade)
        self.assertIn('cutout pipeline', downgrade)
        self.assertIn('RainMap', downgrade)

    def test_detect_surface_rules_and_mod_local_per_draw_emission(self):
        with tempfile.TemporaryDirectory() as td:
            root = _write_surface_mod(Path(td) / 'mod')
            with contextlib.redirect_stdout(io.StringIO()):
                parsed = parse_mod(root)
            rules = detect_surface_rules(parsed)
            channels = {r.channel: r for r in rules}
            self.assertEqual(set(channels), {'wetness', 'snow', 'rain'})
            self.assertEqual(channels['wetness'].variable, '$wetness')
            package = Path(td) / 'pkg'
            package.mkdir()
            (package / 'mod.ini').write_text(
                '[Mod]\nformat=3\nid=Pkg\ncontrols=ini\nscript_version=2\n\n'
                '[PartCoat]\nmesh=MeshCoat\nvisible=1\nmaterial=MaterialM\n\n'
                '[MaterialM]\npath=materials/m.effres\n',
                encoding='utf-8',
            )
            report = apply_ini_rules(
                package, mod_root=root, material_reports=[], material_ids={},
                parsed=parsed,
                surface_rules=[SurfaceRuleSpec(
                    channel='rain', variable='$rain', default=0.0,
                )],
            )
            text = (package / 'mod.ini').read_text(encoding='utf-8')
        self.assertIn('script_version=3', text)
        self.assertIn('target.per_draw.character_rain = $efmi_rain', text)
        self.assertNotIn('scope=global', text)
        self.assertIn('variable=$efmi_rain', text)
        self.assertEqual(report['script_version'], 3)

    def test_logic_surface_pack_is_standalone_and_global(self):
        wet = emit_logic_character_surface_sections('wetness')
        self.assertIn('type=logic', wet)
        self.assertIn('[CharacterSurfaceWetness]', wet)
        self.assertIn('scope=global', wet)
        rain = emit_logic_character_surface_sections('rain')
        self.assertIn('target=game.character.renderers', rain)
        self.assertNotIn('[CharacterSurfaceRain]', rain)


class NarrowDdsTests(unittest.TestCase):
    def test_narrow_bc5_bc7_is_rejected_and_targets_rgba8(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'narrow.dds'
            path.write_bytes(_dds(2, 2))
            self.assertEqual(
                _dds_is_eff_supported(path), (False, 'narrow-bc-format')
            )
            path.write_bytes(_dds(4, 4))
            self.assertEqual(_dds_is_eff_supported(path), (True, 'DXGI_99'))
            path.write_bytes(_dds(2, 2, fourcc=b'ATI2'))
            self.assertEqual(
                _dds_is_eff_supported(path), (False, 'narrow-bc-format')
            )
        self.assertEqual(
            _eff_transcode_target('_BaseMap', 'narrow-bc-format'),
            'R8G8B8A8_UNORM_SRGB',
        )
        self.assertEqual(
            _eff_transcode_target('_BumpMap', 'narrow-bc-format'),
            'R8G8B8A8_UNORM',
        )
        self.assertEqual(
            _eff_transcode_target('_BaseMap', 'BC7_UNORM'), 'BC7_UNORM_SRGB'
        )

    def test_analyze_textures_fails_narrow_bc_and_accepts_rgba8(self):
        def run(files: dict[str, bytes]):
            with tempfile.TemporaryDirectory() as td:
                pkg = Path(td)
                (pkg / 'textures').mkdir()
                for name, data in files.items():
                    (pkg / 'textures' / name).write_bytes(data)
                sections = {
                    f'Texture{Path(name).stem}': {
                        'dds': f'textures/{name}',
                        'linear': 'true' if dxgi == 28 else 'false',
                    }
                    for name, dxgi in (
                        ('narrow.dds', 99), ('wide.dds', 99), ('rgba.dds', 28)
                    )
                    if name in files
                }
                export = {
                    'textures': [
                        {'section': k, 'dds': v['dds'], 'source_asset': ''}
                        for k, v in sections.items()
                    ],
                    'ini': {'sections': sections},
                }
                with mock.patch(
                    'studio.pipeline.efmi.texture_heuristics.'
                    'TextureKindInference.sample_dds_rgb_stats',
                    return_value=None,
                ):
                    return analyze.check_textures(
                        pkg, export, {'parsed': None, 'mod_dir': None}
                    )

        narrow = run({'narrow.dds': _dds(2, 2, dxgi=99)})['narrow_bc_textures']
        self.assertEqual(len(narrow), 1)
        result = run({'narrow.dds': _dds(2, 2, dxgi=99)})
        self.assertEqual(result['status'], 'fail')
        rgba = run({'rgba.dds': _dds(2, 2, dxgi=28)})
        self.assertEqual((rgba['status'], rgba['narrow_bc_textures']), ('ok', []))
        wide = run({'wide.dds': _dds(128, 128, dxgi=99)})
        self.assertEqual((wide['status'], wide['narrow_bc_textures']), ('ok', []))


if __name__ == '__main__':
    unittest.main()
