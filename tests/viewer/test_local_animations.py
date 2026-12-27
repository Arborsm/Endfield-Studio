"""Unit tests for the offline local Endfield animation & facial rig pipeline."""
from __future__ import annotations

import io
import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from studio.core.local_anim_glb import _build_glb, clip_file_id
from studio.core.local_anim_index import _extract_preceding_name
from studio.core.local_face_rig import _lz4_decompress, _sample_hermite_curve
from studio.core.official_sources import find_official_companions, is_companion_ability_stem
from studio.server.context import ServerContext
from studio.server.methods import viewer as viewer_mod
from studio.viewer.local_companions import (
    is_hidden_deco_clip,
    resolve_local_companion_and_decor,
)


class TestLocalAnimIndexHelpers(unittest.TestCase):
    def test_extract_preceding_name_handles_printable_length_bytes(self):
        # Reproduce exact case where path_len == 99 ('c') and name_len == 35 ('#')
        name = b'A_actor_ardelia_ui_overview_loop_01'
        assert len(name) == 35  # 0x23 == '#'
        path = b'assets/' + b'a' * 92
        assert len(path) == 99  # 0x63 == 'c'
        blob = b'\x00\x00\x01' + bytes([len(name)]) + name + bytes([len(path)]) + path
        path_start = blob.index(b'assets/')
        self.assertEqual(_extract_preceding_name(blob, path_start, len(path)), name.decode('ascii'))

    def test_extract_preceding_name_handles_two_byte_varint_path_len(self):
        name = b'A_actor_test_clip'
        path = b'assets/' + b'b' * 140  # len = 147 >= 128
        plen = len(path)
        varint = bytes([(plen & 0x7F) | 0x80, plen >> 7])
        blob = b'\x00\x01' + bytes([len(name)]) + name + varint + path
        path_start = blob.index(b'assets/')
        self.assertEqual(_extract_preceding_name(blob, path_start, plen), name.decode('ascii'))


class TestLocalGlbBuilder(unittest.TestCase):
    def test_build_glb_writes_valid_gltf2_binary(self):
        nodes = [
            {'name': 'chr_root', 'translation': [0.0, 0.0, 0.0], 'rotation': [0.0, 0.0, 0.0, 1.0], 'scale': [1.0, 1.0, 1.0], 'children': [1]},
            {'name': 'Bip001', 'translation': [0.0, 1.0, 0.0], 'rotation': [0.0, 0.0, 0.0, 1.0], 'scale': [1.0, 1.0, 1.0]},
        ]
        times = np.array([0.0, 0.5, 1.0], dtype=np.float32)
        pos_dyn = np.array([[0.0, 1.0, 0.0], [0.1, 1.2, 0.0], [0.0, 1.0, 0.0]], dtype=np.float32)
        rot_static = np.array([[0.0, 0.0, 0.0, 1.0], [0.0, 0.0, 0.0, 1.0]], dtype=np.float32)
        glb = _build_glb(nodes, 'TestClip', times, [
            (1, 'translation', pos_dyn, False),
            (1, 'rotation', rot_static, True),
        ])
        magic, version, total_len = struct.unpack_from('<4sII', glb, 0)
        self.assertEqual(magic, b'glTF')
        self.assertEqual(version, 2)
        self.assertEqual(total_len, len(glb))

        jlen, jtype = struct.unpack_from('<I4s', glb, 12)
        self.assertEqual(jtype, b'JSON')
        self.assertEqual(jlen % 4, 0)
        doc = json.loads(glb[20:20 + jlen].decode('utf-8'))
        self.assertEqual(len(doc['nodes']), 2)
        self.assertEqual(doc['animations'][0]['name'], 'TestClip')
        self.assertEqual(len(doc['animations'][0]['channels']), 2)

        blen, btype = struct.unpack_from('<I4s', glb, 20 + jlen)
        self.assertEqual(btype, b'BIN\x00')
        self.assertEqual(blen, doc['buffers'][0]['byteLength'])

    def test_clip_file_id_is_deterministic_and_safe(self):
        f1 = clip_file_id('A_actor_ardelia_battle_skill_ult (1)', 123456)
        f2 = clip_file_id('A_actor_ardelia_battle_skill_ult (1)', 123456)
        self.assertEqual(f1, f2)
        self.assertTrue(f1.endswith('.glb'))
        self.assertNotIn(' ', f1)


class TestLocalFaceRigHelpers(unittest.TestCase):
    def test_lz4_block_decompress_literal_and_match(self):
        # Token 0x41: 4 literal bytes ('ABCD'), offset=2, matchlen=1+4=5 -> 'ABCDCDCDC'
        comp = bytes([0x41]) + b'ABCD' + struct.pack('<H', 2)
        self.assertEqual(_lz4_decompress(comp), b'ABCDCDCDC')

    def test_sample_hermite_curve_endpoints_and_midpoint(self):
        # Linear ramp from 0.0 at t=0 to 1.0 at t=0.5 (slope = 2.0)
        keys = [(0.0, 0.0, 2.0, 2.0), (0.5, 1.0, 2.0, 2.0)]
        samples = _sample_hermite_curve(keys, duration=0.5, rate=10)
        self.assertEqual(len(samples), 6)
        self.assertAlmostEqual(samples[0], 0.0, places=4)
        self.assertAlmostEqual(samples[3], 0.6, places=4)
        self.assertAlmostEqual(samples[-1], 1.0, places=4)


class TestViewerOfflineFirstRouting(unittest.TestCase):
    def test_viewer_clips_fetch_and_face_prefer_local_without_warfarin(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            clips_dir = root / 'work' / 'cache' / 'animations' / 'local-clips' / 'chr_0025_ardelia' / 'clips'
            clips_dir.mkdir(parents=True)
            glb_path = clips_dir / 'A_actor_ardelia_ui_overview_loop_01_abc.glb'
            glb_path.write_bytes(b'glTF' + b'\x00' * 80)

            ctx = ServerContext(stdout=io.BytesIO(), data_root=root, resource_root=root)
            reg = {}
            viewer_mod.register(reg)

            fake_clips = {
                'sounds': {}, 'tracks': {}, 'assets': {}, 'assetClips': {},
                'programs': {}, 'camera': {}, 'deco': {}, 'potential': False,
                'characters': ['chr_0025_ardelia'],
                'matched': 'chr_0025_ardelia',
                'clips': [{'file': glb_path.name, 'name': 'A_actor_ardelia_ui_overview_loop_01', 'source': 'ui', 'duration': 2.5, 'loop': True, 'bytes': 84, 'downloaded': True, 'local': True}],
                'defaultClip': glb_path.name,
                'featured': [],
                'clipsDir': clips_dir,
                'offline': True,
            }
            fake_face = {'matched': 'chr_0025_ardelia', 'face': {'bones': ['eyeRtJoint'], 'base': [[0]*9], 'ctrls': {}, 'emotions': {'normala': {'parts': {}}}}, 'offline': True}

            with (
                mock.patch('studio.core.local_animations.list_local_character_clips', return_value=fake_clips),
                mock.patch('studio.core.local_animations.ensure_local_character_clip', return_value=(glb_path, 'chr_0025_ardelia')),
                mock.patch('studio.core.local_animations.get_local_character_face_rig', return_value=fake_face),
                mock.patch('studio.server.methods.viewer.list_character_clips', side_effect=AssertionError('should not call Warfarin')),
                mock.patch('studio.server.methods.viewer.ensure_clip_downloaded', side_effect=AssertionError('should not call Warfarin')),
                mock.patch('studio.server.methods.viewer.get_character_face_rig', side_effect=AssertionError('should not call Warfarin')),
            ):
                res_clips = reg['viewer.clips'](ctx, {'character': 'ardelia'})
                self.assertTrue(res_clips['offline'])
                self.assertEqual(res_clips['matched'], 'chr_0025_ardelia')
                self.assertIsNotNone(res_clips['rootId'])

                res_fetch = reg['viewer.fetchClip'](ctx, {'character': 'ardelia', 'file': glb_path.name})
                self.assertTrue(res_fetch['offline'])
                self.assertEqual(res_fetch['relativePath'], glb_path.name)

                res_face = reg['viewer.faceRig'](ctx, {'character': 'ardelia'})
                self.assertTrue(res_face['offline'])
                self.assertEqual(res_face['matched'], 'chr_0025_ardelia')


class TestLocalCompanionSheepResolution(unittest.TestCase):
    def test_companion_stem_and_hidden_deco_clip_filters(self):
        self.assertTrue(
            is_companion_ability_stem('abilityentity_chr_0025_ardelia_sheep_postmodel')
        )
        self.assertTrue(
            is_companion_ability_stem('abilityentity_chr_014_aurora_bear_postmodel')
        )
        self.assertFalse(
            is_companion_ability_stem('abilityentity_chr_0025_ardelia_sheep_low_postmodel')
        )
        self.assertFalse(
            is_companion_ability_stem('abilityentity_chr_0025_ardelia_ult_sheep_postmodel')
        )
        self.assertFalse(
            is_companion_ability_stem('abilityentity_chr_0030_zhuangfy_ult_mirror_postmodel')
        )
        # Enemy ability entities share the character actor token but are not
        # companions (Si resolves kirin/lion under the jsspsi token).
        self.assertFalse(
            is_companion_ability_stem('abilityentity_eny_0134_jsspsi_kirin_postmodel')
        )
        self.assertFalse(
            is_companion_ability_stem('abilityentity_eny_0134_jsspsi_lion_postmodel')
        )
        # Interactive map-machine props are not companions either.
        self.assertFalse(
            is_companion_ability_stem('abilityentity_chr_0036_jsspsi_wpn_misc_0092_postmodel')
        )
        self.assertTrue(
            is_companion_ability_stem('abilityentity_chr_0036_jsspsi_ayao_postmodel')
        )

        self.assertTrue(is_hidden_deco_clip('A_item_widget_zhuangfy_09_ui_disappear_01'))
        self.assertTrue(is_hidden_deco_clip('A_item_widget_mimino_01_ui_dispappear_01'))
        self.assertTrue(is_hidden_deco_clip('A_wpn_misc_0032_ui_display_off_01'))
        self.assertTrue(is_hidden_deco_clip('A_wpn_misc_0029_ui_displayoff_01'))
        self.assertFalse(is_hidden_deco_clip('A_wpn_misc_0032_ui_overview_loop_01'))

    def test_effect_only_ability_entities_are_not_companions(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sources = root / 'inputs' / 'eff-character-sources'
            pkg = sources / 'abilityentity_chr_0036_jsspsi_ayao_postmodel.eff'
            pkg.mkdir(parents=True)
            (pkg / 'mod.ini').write_text(
                '[RenderS_item_effect_inkbiter_01_lod0_0]\n'
                'asset=S_item_effect_inkbiter_01_lod0\n',
                encoding='utf-8',
            )
            self.assertEqual(find_official_companions(root, 'jsspsi'), [])

    def test_viewer_describe_attaches_sheep_companion_and_skips_low_and_ult(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sources = root / 'inputs' / 'eff-character-sources'
            char_pkg = sources / 'chr_0025_ardelia_postmodel.eff'
            sheep_pkg = sources / 'abilityentity_chr_0025_ardelia_sheep_postmodel.eff'
            low_pkg = sources / 'abilityentity_chr_0025_ardelia_sheep_low_postmodel.eff'
            ult_pkg = sources / 'abilityentity_chr_0025_ardelia_ult_sheep_postmodel.eff'
            for pkg_dir, asset_name in (
                (char_pkg, 'S_actor_ardelia_body_01_lod0'),
                (sheep_pkg, 'S_wpn_misc_0032_01_lod0'),
                (low_pkg, 'S_wpn_misc_0032_01_lod2'),
                (ult_pkg, 'S_wpn_misc_0032_ult_lod0'),
            ):
                (pkg_dir / 'meshes').mkdir(parents=True)
                (pkg_dir / 'meshes' / 'm.mesh').write_bytes(b'EFFMESH\x00' + b'\x00' * 16)
                (pkg_dir / 'mod.ini').write_text(
                    f'[MeshM]\npath=meshes/m.mesh\n'
                    f'[Render0]\nasset={asset_name}\nmesh=MeshM\n',
                    encoding='utf-8',
                )

            found = find_official_companions(root, 'ardelia')
            self.assertEqual(found, [sheep_pkg.resolve()])

            ctx = ServerContext(stdout=io.BytesIO(), data_root=root, resource_root=root)
            reg = {}
            viewer_mod.register(reg)
            desc = reg['viewer.describe'](ctx, {'path': str(char_pkg)})
            self.assertEqual(desc['actor'], 'ardelia')
            self.assertEqual(len(desc.get('companions') or []), 1)
            self.assertEqual(desc['companions'][0]['id'], sheep_pkg.name)
            self.assertIn('S_wpn_misc_0032_01', desc['companions'][0]['parts'])

    def test_offline_ardelia_sheep_deco_pairing_and_cached_decor_remap(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            char_start = clip_file_id('A_actor_ardelia_ui_overview_start_01', 101)
            char_loop = clip_file_id('A_actor_ardelia_ui_overview_loop_01', 102)
            char_skill = clip_file_id('A_actor_ardelia_battle_normal_skill', 103)
            sheep_start = clip_file_id('A_wpn_misc_0032_ui_overview_start_01', 201)
            sheep_loop = clip_file_id('A_wpn_misc_0032_ui_overview_loop_01', 202)
            sheep_skill = clip_file_id('A_wpn_misc_0032_battle_normal_skill', 203)

            deco_menu_dir = root / 'work' / 'cache' / 'animations' / 'local-clips' / 'chr_0025_ardelia'
            deco_menu_dir.mkdir(parents=True)
            (deco_menu_dir / 'deco-menu-chr_0025_ardelia_deco_1.json').write_text(
                json.dumps(
                    {
                        'version': 2,
                        'bundle': 'Bundles/Windows/main/deco_ctrl.ab',
                        'states': {
                            'Overview.FromOveview': {
                                'clip': sheep_start,
                                'length': 11.5333,
                                'loop': False,
                            },
                            'Overview.OverviewIdle': {
                                'clip': sheep_loop,
                                'length': 2.5,
                                'loop': True,
                            },
                        },
                        'clipRecords': {
                            sheep_start: {
                                'name': 'A_wpn_misc_0032_ui_overview_start_01',
                                'bundle': 'Bundles/Windows/main/sheep_ui.ab',
                                'pathId': 201,
                                'duration': 11.5333,
                                'loop': False,
                            },
                            sheep_loop: {
                                'name': 'A_wpn_misc_0032_ui_overview_loop_01',
                                'bundle': 'Bundles/Windows/main/sheep_ui.ab',
                                'pathId': 202,
                                'duration': 2.5,
                                'loop': True,
                            },
                        },
                    }
                ),
                encoding='utf-8',
            )

            wfc = root / 'work' / 'cache' / 'animations' / 'warfarin'
            (wfc / 'chr_0025_ardelia').mkdir(parents=True)
            (wfc / 'catalog-v8.json').write_text(
                json.dumps(
                    {
                        'models': {
                            'chr_0025_ardelia': {'potential': '029e69ca28bab9c2.json'},
                            'wpn_funnel_0010': {'model': {'glb': 'ee9874e05408f822.bin'}},
                        }
                    }
                ),
                encoding='utf-8',
            )
            (wfc / 'chr_0025_ardelia' / 'menu.json').write_text(
                json.dumps(
                    {
                        'states': {
                            'Overview.FromOveview': {'clip': '8b7f16d4f9858ecd.bin'},
                            'Overview.OverviewIdle': {'clip': '67566774e10895d7.bin'},
                        }
                    }
                ),
                encoding='utf-8',
            )
            (wfc / 'chr_0025_ardelia' / 'camera.json').write_text(
                json.dumps({'pages': {'poses': {'overview': [0.0, 1.0, 3.0]}}}),
                encoding='utf-8',
            )
            (wfc / 'chr_0025_ardelia' / 'moves.json').write_text(
                json.dumps(
                    {
                        'weapons': [{'index': 0, 'weapon': 'wpn_funnel_0010', 'fight': 'wep_R'}],
                        'rows': [],
                    }
                ),
                encoding='utf-8',
            )
            (wfc / 'chr_0025_ardelia' / 'deco.json').write_text(
                json.dumps(
                    {
                        'items': [
                            {
                                'n': 1,
                                'file': 'fbd9ca84010e5508.bin',
                                'mount': None,
                                'kind': 'deco',
                            },
                            {
                                'n': 10,
                                'file': 'eca9124695c39f42.bin',
                                'mount': 'wep_R',
                                'kind': 'static',
                            },
                        ],
                        'clips': {
                            '8b7f16d4f9858ecd.bin': {
                                '1': {'file': 'bb07cde631bbd86f.bin', 'loop': False, 'shows': True}
                            },
                            '67566774e10895d7.bin': {
                                '1': {'file': 'f22477848a6ed34e.bin', 'loop': True, 'shows': True},
                                '10': {'file': None, 'loop': False, 'shows': True},
                            },
                        },
                    }
                ),
                encoding='utf-8',
            )

            fake_index = {
                'postmodels': {'chr_0025_ardelia': 'Bundles/Windows/main/ardelia.ab'},
                'abilityEntities': {
                    'abilityentity_chr_0025_ardelia_sheep_postmodel': {
                        'prefab': 'assets/beyond/dynamicassets/gameplay/actors/postmodels/abilityentities/abilityentity_chr_0025_ardelia_sheep_postmodel.prefab',
                        'bundle': 'Bundles/Windows/main/sheep_ability.ab',
                    }
                },
                'decoControllers': {
                    'chr_0025_ardelia': [
                        {
                            'id': 'chr_0025_ardelia_deco_1',
                            'bundle': 'Bundles/Windows/main/deco_ctrl.ab',
                        }
                    ]
                },
                'decoPrefabs': {
                    'chr_0025_ardelia_deco_1': {
                        'prefab': 'assets/beyond/dynamicassets/gameplay/prefabs/uimodels/decoitems/chr_0025_ardelia_deco_1.prefab',
                        'bundle': 'Bundles/Windows/main/deco_prefab.ab',
                    }
                },
                'propClips': {
                    'wpn_misc_0032': [
                        {
                            'name': 'A_wpn_misc_0032_battle_normal_skill',
                            'path': 'battle/a_wpn_misc_0032_battle_normal_skill.fbx',
                            'bundle': 'Bundles/Windows/main/sheep_battle.ab',
                            'pathId': 203,
                            'source': 'battle',
                            'loop': False,
                        }
                    ]
                },
            }
            local_clips = [
                {'file': char_start, 'name': 'A_actor_ardelia_ui_overview_start_01'},
                {'file': char_loop, 'name': 'A_actor_ardelia_ui_overview_loop_01'},
                {'file': char_skill, 'name': 'A_actor_ardelia_battle_normal_skill'},
            ]
            local_menu = {
                'states': {
                    'Overview.FromOveview': {'clip': char_start, 'length': 11.5333, 'loop': False},
                    'Overview.OverviewIdle': {'clip': char_loop, 'length': 2.5, 'loop': True},
                    'Weapon.WeaponIdle': {'clip': char_loop, 'length': 2.5, 'loop': True},
                }
            }

            bundle = resolve_local_companion_and_decor(
                root,
                root,
                fake_index,
                'chr_0025_ardelia',
                'ardelia',
                local_clips,
                local_menu,
                lambda: None,
                allow_network=False,
            )
            self.assertEqual(bundle['deco'][char_start], sheep_start)
            self.assertEqual(bundle['deco'][char_loop], sheep_loop)
            self.assertEqual(bundle['deco'][char_skill], sheep_skill)
            self.assertTrue(bundle['potential'])
            self.assertIn('overview', bundle['camera']['poses'])
            self.assertIn('menu-weapon', bundle['assets'])
            self.assertEqual(bundle['assetClips'][char_loop]['1']['file'], sheep_loop)
            self.assertTrue(bundle['assetClips'][char_loop]['10']['shows'])
            self.assertTrue((deco_menu_dir / 'deco-clips.json').is_file())

            synthesized = deco_menu_dir / 'clips' / sheep_loop
            synthesized.parent.mkdir(parents=True, exist_ok=True)
            synthesized.write_bytes(b'glTF' + b'\x00' * 80)

            ctx = ServerContext(stdout=io.BytesIO(), data_root=root, resource_root=root)
            reg = {}
            viewer_mod.register(reg)
            with (
                mock.patch(
                    'studio.viewer.local_companions.load_local_anim_index',
                    return_value=fake_index,
                ),
                mock.patch(
                    'studio.server.methods.viewer.get_character_deco_clip',
                    side_effect=AssertionError('should not call Warfarin'),
                ),
            ):
                deco_res = reg['viewer.decoClip'](ctx, {'character': 'ardelia', 'file': char_loop})
                self.assertTrue(deco_res['offline'])
                self.assertEqual(deco_res['matched'], 'chr_0025_ardelia')
                self.assertEqual(deco_res['clip']['file'], sheep_loop)
                self.assertTrue(deco_res['clip']['downloaded'])
                self.assertIsNotNone(deco_res['clip']['rootId'])


class TestLocalRuntimeGatingAndFallback(unittest.TestCase):
    def test_is_local_clip_filename(self):
        from studio.viewer.local_anim_glb import is_local_clip_filename

        self.assertTrue(is_local_clip_filename('A_actor_whiten_ui_overview_loop_01_8b2bb296887d.glb'))
        self.assertTrue(is_local_clip_filename(clip_file_id('A_actor_whiten_ui_overview_loop_01', 42)))
        self.assertFalse(is_local_clip_filename('A_actor_whiten_ui_overview_loop_01.glb'))
        self.assertFalse(is_local_clip_filename('deadbeefcafebabe.bin'))

    def test_viewer_fetch_clip_never_sends_local_id_to_warfarin(self):
        from studio.server.rpc import JsonRpcError

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ctx = ServerContext(stdout=io.BytesIO(), data_root=root, resource_root=root)
            reg = {}
            viewer_mod.register(reg)
            local_clip = 'A_actor_whiten_ui_overview_loop_01_8b2bb296887d.glb'

            with (
                mock.patch(
                    'studio.viewer.local_animations.ensure_local_character_clip',
                    side_effect=RuntimeError('host .NET 10 runtime not found'),
                ),
                mock.patch(
                    'studio.server.methods.viewer.ensure_clip_downloaded',
                    side_effect=AssertionError('must not fall back local clip id to Warfarin'),
                ),
            ):
                with self.assertRaises(JsonRpcError) as exc_ctx:
                    reg['viewer.fetchClip'](ctx, {'character': 'chr_0021_whiten', 'file': local_clip})
                self.assertIn('host .NET 10 runtime not found', str(exc_ctx.exception))

            with (
                mock.patch(
                    'studio.viewer.local_animations.ensure_local_character_clip',
                    return_value=None,
                ),
                mock.patch(
                    'studio.server.methods.viewer.ensure_clip_downloaded',
                    side_effect=AssertionError('must not fall back local clip id to Warfarin'),
                ),
            ):
                with self.assertRaises(JsonRpcError) as exc_ctx:
                    reg['viewer.fetchClip'](ctx, {'character': 'chr_0021_whiten', 'file': local_clip})
                self.assertIn('local clip unavailable', str(exc_ctx.exception))

    def test_host_dotnet_discovery_and_runtime_readiness(self):
        from studio.core import animestudio_runtime as rt_mod

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            deps = root / 'dependencies'
            tool_dir = deps / 'animestudio'
            (tool_dir / 'bin').mkdir(parents=True)
            (tool_dir / 'bin' / 'AnimeStudio.CLI.runtimeconfig.json').write_text('{}', encoding='utf-8')

            managed_dotnet = deps / 'dotnet'
            fxr_dir = managed_dotnet / 'host' / 'fxr' / '10.0.9'
            fxr_dir.mkdir(parents=True)
            (fxr_dir / rt_mod._hostfxr_name()).write_bytes(b'\x7fELF')
            netcore_dir = managed_dotnet / 'shared' / 'Microsoft.NETCore.App' / '10.0.9'
            netcore_dir.mkdir(parents=True)
            (netcore_dir / 'Microsoft.NETCore.App.deps.json').write_text('{}', encoding='utf-8')

            with (
                mock.patch.dict('os.environ', {'DOTNET_ROOT': ''}, clear=False),
                mock.patch('studio.core.animestudio_runtime.shutil.which', return_value=None),
            ):
                status = rt_mod.host_dotnet_status(deps_dir=deps)
                self.assertTrue(status['available'])
                self.assertEqual(status['version'], '10.0.9')
                self.assertEqual(status['source'], 'managed')
                self.assertEqual(Path(status['root']), managed_dotnet.resolve())

            with mock.patch('studio.core.animestudio_runtime.find_native_acl_library', return_value=None):
                ready, reason = rt_mod.is_animestudio_runtime_ready(tool_dir, deps_dir=deps)
                self.assertFalse(ready)
                self.assertIn('ACL', reason)


if __name__ == '__main__':
    unittest.main()
