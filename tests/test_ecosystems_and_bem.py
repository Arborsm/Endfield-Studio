"""Comprehensive tests for Endfield Studio multi-ecosystem layer (EFMI / EFF / BEM),
BEM reader/writer/runtime.ini/converter/audits, and GameBanana multi-mode deploy routing.
"""
from __future__ import annotations

import io
import json
import struct
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from studio.core.effmesh_io import write_effmesh
from studio.ecosystems.bem.audits import audit_bem_package
from studio.ecosystems.bem.converter import sanitize_package_id, write_bem_binary
from studio.ecosystems.bem.library import import_bem_source, scan_bem_library, set_bem_mod_enabled
from studio.ecosystems.bem.reader import (
    classify_bem_file,
    read_bem_manifest,
    read_bem_payload,
    read_bem_summary,
)
from studio.ecosystems.bem.runtime import (
    inspect_xinput_proxy,
    patch_runtime_ini,
    read_runtime_ini,
)
from studio.ecosystems.eff.runtime import probe_eff_runtime, toggle_eff_runtime
from studio.ecosystems.efmi.launcher import build_launch_command
from studio.ecosystems.efmi.library import scan_efmi_library, set_efmi_mod_enabled
from studio.ecosystems.registry import all_adapters, get_adapter, probe_all_runtimes
from studio.server.context import ServerContext


def _make_ctx(tmp: Path, settings_override: dict | None = None) -> ServerContext:
    ctx = ServerContext(REPO, tmp, io.BytesIO())
    data = dict(settings_override or {})
    ctx.settings = lambda: dict(data)  # type: ignore[method-assign]
    return ctx


def _make_minimal_bem(path: Path, package_id: str = 'chr_0035_liino-demo', char_id: str = 'chr_0035_liino') -> Path:
    """Create a valid minimal BEM 1.0 binary package with 1 triangle & 1 bone."""
    v_pos = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype='<f4')
    v_tbn = np.zeros((3, 1), dtype='<u4')
    s0 = np.hstack([v_pos.view(np.uint8).reshape(3, 12), v_tbn.view(np.uint8).reshape(3, 4)]).tobytes()
    s1 = np.zeros((3, 12), dtype=np.uint8).tobytes()
    # stride 12 skin: weight0=65535, others 0; bone indices 0
    s2 = bytearray()
    for _ in range(3):
        s2.extend((65535).to_bytes(2, 'little') + b'\x00' * 6 + b'\x00\x00\x00\x00')
    ib = np.array([0, 1, 2], dtype='<u2').tobytes()
    payloads = [ib, s0, s1, bytes(s2)]
    manifest = {
        'schema': 1,
        'package_id': package_id,
        'name': f'Demo {package_id}',
        'author': 'Test',
        'version': '1.0',
        'required_capabilities': ['fixed-appearances', 'native-materials', 'palette-u8', 'indices-u32'],
        'target': {
            'character_id': char_id,
            'platform': 'windows-x64',
            'profile_id': f'{char_id}-pc',
            'revision': '20260920',
            'snapshot': '',
            'world_resource': f'{char_id}_postmodel',
            'ui_resource': f'{char_id}_uimodel',
            'components': [{
                'id': 0,
                'mesh_name': 'S_actor_demo_body_01_lod0',
                'original_index_count': 3,
                'bone_names': ['Bip001_Pelvis'],
                'materials': ['M_actor_demo_body_01'],
            }],
        },
        'meshes': [{
            'vertex_count': 3,
            'index_count': 3,
            'index_size': 2,
            'indices': 0,
            'streams': [
                {'stride': 16, 'payload': 1},
                {'stride': 12, 'payload': 2},
                {'stride': 12, 'payload': 3},
            ],
            'attributes': [
                [0, 0, 3, 0, 0], [1, 0, 1, 0, 12],
                [4, 0, 2, 1, 0], [5, 3, 4, 1, 8],
                [12, 4, 4, 2, 0], [13, 6, 4, 2, 8],
            ],
            'bones': [{'component': 0, 'index': 0, 'name': 'Bip001_Pelvis'}],
            'draws': [{
                'start': 0,
                'count': 3,
                'material_component': 0,
                'material_slot': 0,
                'material_name': 'M_actor_demo_body_01',
                'textures': [],
            }],
        }],
        'textures': [],
        'default_appearance_id': 'default',
        'appearances': [{
            'id': 'default',
            'name': 'Default',
            'description': 'Test appearance',
            'components': [{'target': 0, 'operation': 'replace', 'mesh': 0}],
        }],
    }
    return write_bem_binary(path, manifest, payloads, minor=0)


class EcosystemRegistryTests(unittest.TestCase):
    def test_adapters_and_asymmetry(self):
        ids = [a.id for a in all_adapters()]
        self.assertEqual(ids, ['efmi', 'eff', 'bem'])
        self.assertFalse(get_adapter('efmi').capabilities().can_convert)
        self.assertTrue(get_adapter('eff').capabilities().requires_blender)
        self.assertTrue(get_adapter('bem').capabilities().can_convert)
        self.assertFalse(get_adapter('bem').capabilities().requires_blender)

    def test_eff_toggle_preserves_shared_proxy_dlls(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            game_dir = base / 'game'
            (game_dir / 'plugin').mkdir(parents=True)
            eff_dll = game_dir / 'plugin' / 'eff.dll'
            vk_proxy = game_dir / 'vulkan-1.dll'
            eff_dll.write_bytes(b'EFF')
            vk_proxy.write_bytes(b'SHARED_PROXY')
            ctx = _make_ctx(base, {'game_dir': str(game_dir)})

            st1 = toggle_eff_runtime(ctx, False)
            self.assertFalse(st1.enabled)
            self.assertTrue((game_dir / 'plugin' / 'eff.dll.disabled').is_file())
            self.assertTrue(vk_proxy.is_file(), 'shared proxy must never be touched')

            st2 = toggle_eff_runtime(ctx, True)
            self.assertTrue(st2.enabled)
            self.assertTrue(eff_dll.is_file())
            self.assertEqual(probe_eff_runtime(ctx).enabled, True)


class EfmiLifecycleTests(unittest.TestCase):
    def test_efmi_disabled_prefix_toggle_and_launcher_cmd(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            mods = base / 'EFMI' / 'Mods'
            mod_a = mods / 'MyLiinoMod'
            mod_a.mkdir(parents=True)
            (mod_a / 'mod.ini').write_text(
                '[TextureOverride_Component0]\nhash = deadbeef\n[CommandList_Draw_0]\ndrawindexed = 3, 0, 0\nvb0 = ResourceVB0\nib = ResourceIB\n',
                encoding='utf-8',
            )
            xxmi_exe = base / 'XXMI Launcher.exe'
            xxmi_exe.write_bytes(b'MZ')
            ctx = _make_ctx(base, {'efmi_mods_dir': str(mods), 'xxmi_launcher_path': str(xxmi_exe)})

            scan1 = scan_efmi_library(ctx)
            self.assertEqual(scan1['active_count'], 1)
            self.assertEqual(len(scan1['entries']), 1)

            res = set_efmi_mod_enabled(ctx, scan1['entries'][0]['id'], False)
            self.assertFalse(res['enabled'])
            self.assertTrue(Path(res['path']).name.startswith('DISABLED '))

            scan2 = scan_efmi_library(ctx)
            self.assertEqual(scan2['active_count'], 0)
            self.assertEqual(scan2['library_count'], 1)

            cmd, _cwd = build_launch_command(ctx, 'efmi')
            self.assertEqual(cmd[1:], ['--nogui', '--xxmi', 'EFMI'])

    def test_vanilla_launch_prefers_official_launcher_and_falls_back_to_game_exe(self):
        from studio.ecosystems.efmi.launcher import detect_official_launcher, launch_game

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            launcher_root = base / 'Hypergryph Launcher'
            game_dir = launcher_root / 'games' / 'EndField Game'
            (game_dir / 'Endfield_Data').mkdir(parents=True)
            (game_dir / 'Endfield.exe').write_bytes(b'MZ')
            launcher_exe = launcher_root / 'Launcher.exe'
            launcher_exe.write_bytes(b'MZ')

            ctx = _make_ctx(base, {'game_dir': str(game_dir)})
            self.assertEqual(detect_official_launcher(ctx, game_dir=game_dir), launcher_exe.resolve())
            res = launch_game(ctx, mode='vanilla', dry_run=True)
            self.assertEqual(res['via'], 'official_launcher')
            self.assertEqual(res['command'], [str(launcher_exe.resolve())])
            self.assertEqual(res['cwd'], str(launcher_root.resolve()))

            # Without Launcher.exe, fall back cleanly to Endfield.exe
            launcher_exe.unlink()
            res_fallback = launch_game(ctx, mode='vanilla', dry_run=True)
            self.assertEqual(res_fallback['via'], 'direct_exe')
            self.assertEqual(res_fallback['command'], [str(game_dir / 'Endfield.exe')])


class BemContainerAndLibraryTests(unittest.TestCase):
    def test_bem_binary_and_bundle_and_runtime_ini_exclusivity(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            bem1 = _make_minimal_bem(base / 'a.bem', package_id='pkg-a', char_id='chr_0035_liino')
            bem2 = _make_minimal_bem(base / 'b.bem', package_id='pkg-b', char_id='chr_0035_liino')

            self.assertEqual(classify_bem_file(bem1), 'bem')
            ver, manifest, _entries = read_bem_manifest(bem1)
            self.assertEqual(ver, '1.0')
            self.assertEqual(manifest['package_id'], 'pkg-a')
            self.assertEqual(len(read_bem_payload(bem1, 0)), 6)
            self.assertEqual(read_bem_summary(bem1)['character_id'], 'chr_0035_liino')

            # Audit passes with 0 errors
            audit = audit_bem_package(bem1)
            self.assertTrue(audit['ok'], audit['errors'])

            # Bundle ZIP classification
            bundle = base / 'bundle.zip'
            with zipfile.ZipFile(bundle, 'w') as zf:
                zf.write(bem1, 'pkg-a.bem')
            self.assertEqual(classify_bem_file(bundle), 'bem_bundle')

            # Comment-preserving runtime.ini + per-character exclusivity
            be_root = base / 'be-root'
            (be_root / 'packages').mkdir(parents=True)
            ini_path = be_root / 'runtime.ini'
            ini_path.write_text('; User comment\n[CustomModel]\nenabled=true\n', encoding='utf-8')
            ctx = _make_ctx(base, {'bem_dir': str(be_root)})

            import_bem_source(ctx, bem1, overwrite=True)
            import_bem_source(ctx, bem2, overwrite=True)

            set_bem_mod_enabled(ctx, 'pkg-a', True)
            res_b = set_bem_mod_enabled(ctx, 'pkg-b', True)
            self.assertEqual(res_b['disabledPeers'], ['pkg-a'])
            self.assertIn('; User comment', ini_path.read_text(encoding='utf-8'))
            parsed_ini = read_runtime_ini(ini_path)
            self.assertEqual(parsed_ini['Mod.pkg-a']['enabled'], 'false')
            self.assertEqual(parsed_ini['Mod.pkg-b']['enabled'], 'true')

            scan = scan_bem_library(ctx)
            self.assertEqual(scan['active_count'], 1)
            self.assertEqual(scan['conflict_chars'], [])

    def test_foreign_xinput_proxy_is_flagged_not_owned(self):
        with tempfile.TemporaryDirectory() as td:
            gdir = Path(td)
            (gdir / 'xinput1_4.dll').write_bytes(b'SOME_OTHER_MOD_PROXY')
            info = inspect_xinput_proxy(gdir)
            self.assertTrue(info['present'])
            self.assertEqual(info['owner'], 'unknown')

    def test_effmesh_writer_and_redeploy_routing(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            mesh_out = write_effmesh(
                base / 'test.mesh',
                name='demo',
                vertices=np.zeros((3, 3), dtype=np.float32),
                indices=np.array([0, 1, 2], dtype=np.uint32),
            )
            self.assertTrue(mesh_out.read_bytes().startswith(b'EFFMESH\x00'))

            # Test DownloadManager deploy mismatch + redeploy to BEM
            bem_file = _make_minimal_bem(base / 'dl.bem', package_id='dl-bem', char_id='chr_0035_liino')
            be_root = base / 'be-deploy'
            (be_root / 'packages').mkdir(parents=True)
            ctx = _make_ctx(base, {'bem_dir': str(be_root)})
            from studio.server.downloads import DownloadManager
            dm = DownloadManager(ctx)
            kind, outcome, state, _job, fb = dm._deploy_payload(bem_file, 'efmi')
            self.assertEqual(kind, 'bem')
            self.assertEqual(state, 'failed_fallback_ready')
            self.assertIn('mismatch', outcome)
            self.assertTrue(Path(fb).is_file())

            # Redeploy same BEM file to BEM succeeds
            kind2, outcome2, state2, _job2, _fb2 = dm._deploy_payload(bem_file, 'bem')
            self.assertEqual(kind2, 'bem')
            self.assertEqual(state2, 'deployed')
            self.assertEqual(outcome2['ecosystem'], 'bem')
            self.assertEqual(len(outcome2['imported']), 1)

    def test_sanitize_package_id(self):
        self.assertEqual(sanitize_package_id('Liino Moonlit (v2)!'), 'Liino-Moonlit-v2')
        self.assertTrue(sanitize_package_id('中文模组').startswith('mod-'))

    def test_probe_all_runtimes_coexistence_warning(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            gdir = base / 'game'
            (gdir / 'plugin').mkdir(parents=True)
            (gdir / 'plugin' / 'eff.dll').write_bytes(b'EFF')
            be_root = base / 'be'
            (be_root / 'packages').mkdir(parents=True)
            patch_runtime_ini(be_root / 'runtime.ini', {'CustomModel': {'enabled': 'true'}})
            ctx = _make_ctx(base, {'game_dir': str(gdir), 'bem_dir': str(be_root)})
            snap = probe_all_runtimes(ctx)
            self.assertIn('eff_and_bem_both_active', snap['coexistenceWarnings'])

    def test_effmesh_skin_and_morph_roundtrip(self):
        from studio.core.effmesh_io import read_effmesh_skin_metadata
        with tempfile.TemporaryDirectory() as td:
            mesh_path = Path(td) / 'skinned.mesh'
            verts = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype=np.float32)
            idx = np.array([0, 1, 2], dtype=np.uint32)
            sw = np.array([[1, 0, 0, 0], [0.5, 0.5, 0, 0], [0, 1, 0, 0]], dtype=np.float32)
            sb = np.array([[0, 0, 0, 0], [0, 1, 0, 0], [1, 0, 0, 0]], dtype=np.uint32)
            bps = np.stack([np.eye(4, dtype=np.float32).ravel(), np.eye(4, dtype=np.float32).ravel()])
            bpaths = ['Root/Bip001/Bip001_Pelvis', 'Root/Bip001/Bip001_Spine']
            frames = [('morph_a', [(0, 0.1, 0.2, 0.3), (2, -0.5, 0.0, 0.25)])]
            write_effmesh(
                mesh_path,
                name='S_actor_test_body_lod0',
                vertices=verts,
                indices=idx,
                skin_weights=sw,
                skin_bones=sb,
                bindposes=bps,
                bone_paths=bpaths,
                blend_frames=frames,
            )
            meta = read_effmesh_skin_metadata(mesh_path)
            self.assertEqual(meta['name'], 'S_actor_test_body_lod0')
            self.assertEqual(meta['vertex_count'], 3)
            self.assertEqual(meta['index_count'], 3)
            self.assertEqual(meta['bone_paths'], bpaths)
            self.assertEqual(meta['bindposes'].shape, (2, 16))
            # Verify raw bytes include the <9fI morph record and end cleanly at additionalCount=0
            raw = mesh_path.read_bytes()
            self.assertTrue(raw.endswith(struct.pack('<fi', 100.0, 0)))

    def test_bem_v13_sparse_deltas_roundtrip(self):
        from studio.ecosystems.bem.converter import encode_sparse_position_deltas
        from studio.ecosystems.bem.viewer import _decode_sparse_position_deltas

        deltas = np.zeros((16, 3), dtype=np.float32)
        deltas[3] = [0.25, -0.5, 1.0]
        deltas[11] = [-0.1, 0.2, 0.3]
        raw, cnt = encode_sparse_position_deltas(deltas)
        self.assertEqual(cnt, 2)
        decoded = _decode_sparse_position_deltas(raw, 16)
        self.assertEqual(len(decoded), 2)
        self.assertEqual(decoded[0][0], 3)
        self.assertAlmostEqual(decoded[0][1], 0.25, places=5)
        self.assertEqual(decoded[1][0], 11)
        self.assertAlmostEqual(decoded[1][3], 0.3, places=5)

    def test_bem_v11_v13_viewer_animation_options_morphs_and_v15_drivers(self):
        from studio.ecosystems.bem.converter import encode_sparse_position_deltas
        from studio.ecosystems.bem.viewer import describe_bem_for_viewer

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            # 1. Create a mock official chr_0099_demo_postmodel.eff with .skel + skinned .mesh
            off_dir = base / 'inputs' / 'eff-character-sources' / 'chr_0099_demo_postmodel.eff'
            (off_dir / 'meshes').mkdir(parents=True)
            (off_dir / 'skeletons').mkdir(parents=True)
            (off_dir / 'skeletons' / 'chr_0099_demo.skeleton').write_bytes(b'EFFSKEL\x00')
            bp = np.eye(4, dtype=np.float32).ravel()[None, :]
            write_effmesh(
                off_dir / 'meshes' / 'S_actor_demo_body_lod0.mesh',
                name='S_actor_demo_body_lod0',
                vertices=np.zeros((3, 3), dtype=np.float32),
                indices=np.array([0, 1, 2], dtype=np.uint32),
                skin_weights=np.array([[1, 0, 0, 0]] * 3, dtype=np.float32),
                skin_bones=np.zeros((3, 4), dtype=np.uint32),
                bindposes=bp,
                bone_paths=['Root/Bip001/Bip001_Pelvis'],
            )
            (off_dir / 'mod.ini').write_text(
                '[Mod]\nid=chr_0099_demo_postmodel\nformat=EFF_MOD_1\n'
                '[Skeleton0]\npath=skeletons/chr_0099_demo.skeleton\n'
                '[MeshS_actor_demo_body_lod0]\npath=meshes/S_actor_demo_body_lod0.mesh\n'
                '[RenderS_actor_demo_body_lod0]\nasset=S_actor_demo_body_lod0\nmesh=MeshS_actor_demo_body_lod0\n',
                encoding='utf-8',
            )

            # 2. Create a synthetic BEM 1.3+1.5 package with option_groups, per-draw when, morphs, and drivers
            pos_raw = np.zeros((3, 4), dtype='<f4').tobytes()
            uv_raw = np.zeros((3, 3), dtype='<f4').tobytes()
            skin_raw = b''.join(struct.pack('<4H4B', 65535, 0, 0, 0, 0, 0, 0, 0) for _ in range(3))
            ib0_raw = np.array([0, 1, 2], dtype='<u4').tobytes()
            ib1_raw = np.array([0, 2, 1], dtype='<u4').tobytes()
            morph_deltas = np.zeros((3, 3), dtype=np.float32)
            morph_deltas[1] = [0.0, 0.5, 0.0]
            delta_raw, delta_cnt = encode_sparse_position_deltas(morph_deltas)

            manifest = {
                'package_id': 'demo-v13',
                'name': 'Demo BEM 1.3',
                'author': 'StudioTest',
                'version': '1.0',
                'target': {
                    'kind': 'character',
                    'id': 'chr_0099_demo',
                    'character_id': 'chr_0099_demo',
                    'components': [{'id': 0, 'mesh_name': 'S_actor_demo_body_lod0', 'bone_names': ['Bip001_Pelvis']}],
                },
                'option_groups': [
                    {
                        'id': 'jacket',
                        'name': 'Jacket',
                        'default': 'on',
                        'choices': [{'id': 'on', 'name': 'On'}, {'id': 'off', 'name': 'Off'}],
                    }
                ],
                'component_rules': [
                    {
                        'target': 0,
                        'candidates': [{'when': True, 'operation': 'replace', 'mesh': 0}],
                    }
                ],
                'parameters': [
                    {'id': 'height', 'name': 'Height', 'min': 0.0, 'max': 1.0, 'default': 0.0},
                ],
                'mesh_deformations': [
                    {
                        'mesh': 0,
                        'channels': [
                            {
                                'parameter': 'height',
                                'frames': [
                                    {'value': 0.0, 'neutral': True},
                                    {'value': 1.0, 'payload': 5, 'count': delta_cnt, 'encoding': 'sparse-position-f32'},
                                ],
                            }
                        ],
                    }
                ],
                'drivers': [
                    {'id': 'drv_coat', 'name': 'Toggle Coat', 'hotkey': 'F8'},
                ],
                'meshes': [
                    {
                        'vertex_count': 3,
                        'index_size': 4,
                        'streams': [
                            {'payload': 0, 'stride': 16},
                            {'payload': 1, 'stride': 12},
                            {'payload': 2, 'stride': 12},
                        ],
                        'bones': [{'component': 0, 'index': 0, 'name': 'Bip001_Pelvis'}],
                        'draws': [
                            {'indices': 3, 'count': 3, 'material_component': 0, 'material_name': 'M_body', 'when': {'eq': ['jacket', 'on']}},
                            {'indices': 4, 'count': 3, 'material_component': 0, 'material_name': 'M_body', 'when': {'eq': ['jacket', 'off']}},
                        ],
                    }
                ],
                'textures': [],
            }
            bem_file = base / 'demo-v13.bem'
            write_bem_binary(bem_file, manifest, [pos_raw, uv_raw, skin_raw, ib0_raw, ib1_raw, delta_raw], minor=3)

            # Verify reader exposes drivers for BEM 1.5 UI editor
            summary = read_bem_summary(bem_file)
            self.assertEqual(summary['driver_count'], 1)
            self.assertEqual(summary['drivers'][0]['id'], 'drv_coat')
            self.assertEqual(summary['drivers'][0]['default_hotkey'], 'F8')

            # Verify viewer bridge wires animation, option_groups & morph sliders!
            ctx = _make_ctx(base, {})
            model = describe_bem_for_viewer(ctx, bem_file)
            self.assertEqual(model['capabilities'], {'animation': True, 'expressions': True, 'saveState': False})
            self.assertTrue(bool(model['skeletons']))
            self.assertEqual(len(model['switchGroups']), 1)
            self.assertEqual(model['switchGroups'][0]['variable'], '$opt_jacket')
            self.assertEqual(len(model['parts']), 2)
            vis_exprs = sorted(p['visible'] for p in model['parts'].values())
            self.assertEqual(vis_exprs, ['$opt_jacket == 0', '$opt_jacket == 1'])
            self.assertEqual(len(model['shapeControls']), 1)
            self.assertEqual(model['shapeControls'][0]['variable'], '$param_height')
            for p in model['parts'].values():
                self.assertEqual(p.get('shapeBindings'), {'height': '$param_height'})

    def test_compact_indexed_mesh_and_prune_viewer_cache(self):
        from studio.core.effmesh_io import compact_indexed_mesh, prune_viewer_cache

        verts = np.arange(3000, dtype=np.float32).reshape((1000, 3))
        idx = np.array([10, 500, 999], dtype=np.uint32)
        compacted = compact_indexed_mesh(idx, vertices=verts)
        self.assertEqual(compacted['vertex_count'], 3)
        self.assertEqual(compacted['vertices'].shape, (3, 3))
        self.assertEqual(compacted['indices'].tolist(), [0, 1, 2])

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            old_dir = root / 'old'
            new_dir = root / 'new'
            old_dir.mkdir()
            new_dir.mkdir()
            (old_dir / 'a.bin').write_bytes(b'x' * 2048)
            (new_dir / 'b.bin').write_bytes(b'y' * 2048)
            prune_viewer_cache(root, new_dir, max_bytes=3000)
            self.assertFalse(old_dir.exists())
            self.assertTrue(new_dir.exists())

    def test_eff_runtime_disabled_still_detected_as_installed(self):
        from studio.deps.resolver import DependencyResolver

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            gdir = base / 'game'
            pdir = gdir / 'plugin'
            pdir.mkdir(parents=True)
            (gdir / 'Endfield_Data').mkdir(parents=True)
            (gdir / 'Endfield.exe').write_bytes(b'MZ')
            (pdir / 'eff.dll.disabled').write_bytes(b'EFF')
            (pdir / '.eff-runtime-version.json').write_text(
                json.dumps({'tag': 'v2.0.22'}),
                encoding='utf-8',
            )
            resolver = DependencyResolver(base, allow_download=False)
            env = resolver.probe_all(explicit_game=str(gdir))
            eff_rt = env['eff_runtime']
            self.assertTrue(eff_rt['installed'])
            self.assertTrue(eff_rt['ok'])
            self.assertTrue(eff_rt['disabled'])
            self.assertEqual(eff_rt['version'], 'v2.0.22')

    def test_xxmi_portable_install_preserves_mods_and_be_runtime_detection(self):
        from studio.deps.resolver import DependencyResolver

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            # Build a fake XXMI-Launcher-Portable zip
            zip_path = base / 'XXMI-Launcher-Portable-v2.5.0.zip'
            with zipfile.ZipFile(zip_path, 'w') as zf:
                zf.writestr('XXMI Launcher/XXMI Launcher.exe', b'MZ-NEW')
                zf.writestr('XXMI Launcher/XXMI Launcher Config.json', '{"version":"2.5.0"}')
                zf.writestr('XXMI Launcher/EFMI/Mods/keep.txt', 'from-zip')

            resolver = DependencyResolver(base, interactive=False, assume_yes=True, allow_download=True)
            # Pre-seed user's existing EFMI mod and config to verify update preserves them
            xxmi_dir = resolver.xxmi_launcher_dir()
            (xxmi_dir / 'EFMI' / 'Mods').mkdir(parents=True)
            (xxmi_dir / 'EFMI' / 'Mods' / 'keep.txt').write_text('user-mod', encoding='utf-8')
            (xxmi_dir / 'XXMI Launcher Config.json').write_text('{"custom":true}', encoding='utf-8')

            resolver.fetch_latest_xxmi_release = lambda: ('v2.5.0', zip_path.name, 'https://example.invalid/xxmi.zip')
            resolver.download = lambda label, url, sha256=None: zip_path

            exe, tag = resolver.install_xxmi_launcher()
            self.assertEqual(tag, 'v2.5.0')
            self.assertEqual(exe.name, 'XXMI Launcher.exe')
            self.assertEqual((xxmi_dir / 'EFMI' / 'Mods' / 'keep.txt').read_text(encoding='utf-8'), 'user-mod')
            self.assertEqual((xxmi_dir / 'XXMI Launcher Config.json').read_text(encoding='utf-8'), '{"custom":true}')

            found_exe, found_ver, managed = resolver.find_xxmi_launcher(str(exe))
            self.assertEqual(found_exe, exe)
            self.assertEqual(found_ver, 'v2.5.0')
            self.assertTrue(managed)

            # Verify probe_all includes both xxmi_launcher and be_runtime
            be_dir = base / 'be' / 'custom-model'
            (be_dir / 'packages').mkdir(parents=True)
            env = resolver.probe_all(explicit_xxmi=str(exe), explicit_bem_dir=str(be_dir))
            self.assertTrue(env['xxmi_launcher']['ok'])
            self.assertTrue(env['xxmi_launcher']['managed'])
            self.assertTrue(env['be_runtime']['ok'])

            # Uninstall only removes Studio-managed dir
            self.assertTrue(resolver.uninstall_xxmi_launcher())
            self.assertFalse(xxmi_dir.exists())


class BemBoneDonorInferenceTests(unittest.TestCase):
    def _parsed_split_fixture(self, include_prefix=True):
        from studio.pipeline.efmi.model import ComponentDef, IniSection, ParsedMod

        lines = []
        for cid, offset, count in ((1, 0, 1), (2, 1, 2), (3, 3, 2)):
            lines.extend([
                f'$component_id = {cid}',
                f'$Pool_MergedSkeleton_Component_VertexGroupOffsets[$component_id] = {offset}',
                f'$Pool_MergedSkeleton_Component_VertexGroupCounts[$component_id] = {count}',
            ])
        components = {
            1: ComponentDef(1, hash='knownhash', match_first_index=0, match_index_count=10),
            2: ComponentDef(2, hash='splitsuffix', match_first_index=30, match_index_count=70),
        }
        if include_prefix:
            components[3] = ComponentDef(3, hash='splitprefix', match_first_index=0, match_index_count=30)
        return ParsedMod(
            root=Path('.'),
            ini_path=Path('mod.ini'),
            pre_kv={},
            sections=[IniSection('CommandListInitializeMergedSkeleton', lines=lines)],
            resources={},
            components=components,
            defaults={},
            key_swaps={},
            has_merged_skeleton=True,
        )

    def test_split_interval_cover_infers_bone_donor_without_geometry_match(self):
        from studio.pipeline.shared.bone_slots import resolve_slot_map_from_catalog

        catalog_components = {
            '0': {
                'mesh_name': 'S_actor_demo_fur',
                'original_index_count': 100,
                'bone_names': ['Bip001_LThighTwist', 'Bip001_RThighTwist'],
            },
            '5': {
                'mesh_name': 'S_actor_demo_other',
                'original_index_count': 10,
                'bone_names': ['Bip001_Pelvis'],
            },
        }
        matched = {
            1: {'id': 5, 'mesh_name': 'S_actor_demo_other', 'bone_names': ['Bip001_Pelvis']},
        }
        slot_map = resolve_slot_map_from_catalog(self._parsed_split_fixture(), matched, catalog_components)

        self.assertEqual(set(slot_map['inferred_bone_donors']), {2, 3})
        self.assertEqual(slot_map['global_slots'][1]['component'], 0)
        self.assertEqual(slot_map['global_slots'][1]['index'], 0)
        self.assertEqual(slot_map['global_slots'][3]['component'], 0)
        self.assertEqual(slot_map['global_slots'][4]['index'], 1)

    def test_partial_split_interval_is_not_inferred(self):
        from studio.pipeline.shared.bone_slots import resolve_slot_map_from_catalog

        catalog_components = {
            '0': {
                'mesh_name': 'S_actor_demo_fur',
                'original_index_count': 100,
                'bone_names': ['Bip001_LThighTwist', 'Bip001_RThighTwist'],
            },
        }
        slot_map = resolve_slot_map_from_catalog(
            self._parsed_split_fixture(include_prefix=False), {}, catalog_components,
        )
        self.assertEqual(slot_map['inferred_bone_donors'], {})
        self.assertNotIn(1, slot_map['global_slots'])

    def test_split_donor_hide_requires_degenerate_draw_evidence(self):
        from studio.ecosystems.bem.converter import _split_donor_hide_targets

        parsed = self._parsed_split_fixture()
        inferred = {
            2: {'catalog_component': 0, 'mesh_name': 'fur'},
            3: {'catalog_component': 0, 'mesh_name': 'fur'},
        }
        self.assertEqual(_split_donor_hide_targets(parsed, inferred, set()), {})
        parsed.components[2].degenerate_draw_count = 1
        parsed.components[3].degenerate_draw_count = 1
        self.assertEqual(_split_donor_hide_targets(parsed, inferred, set()), {0: [2, 3]})
        self.assertEqual(_split_donor_hide_targets(parsed, inferred, {0}), {})

    def test_material_variants_retain_geometry_conditions_and_collapse(self):
        from studio.ecosystems.bem.converter import _collapse_candidate_draws
        from studio.pipeline.efmi.material_setters import MaterialSelection
        from studio.pipeline.efmi.model import ComponentDef, DrawRange

        base = DrawRange(
            component_id=0,
            count=6,
            first=0,
            conditions=['$swapkey1 == 0'],
            mesh_name='demo',
            commented_vertex_count=3,
            resources={'vb0': 'VB0', 'vb1': 'VB1', 'vb2': 'VB2', 'ib': 'IB'},
        )
        selection = MaterialSelection('', {}, variants=[
            ('$color == 0', {'Diffuse': 'ResourceA'}),
            ('$color == 1', {'Diffuse': 'ResourceB'}),
        ])
        variants = selection.draws(base)
        self.assertEqual(len(variants), 2)
        self.assertTrue(all(draw.material_variant for draw in variants))
        self.assertTrue(all(draw.geometry_conditions == ['$swapkey1 == 0'] for draw in variants))

        comp = ComponentDef(0)
        collapsed = _collapse_candidate_draws(
            [(variants[0], {'eq': ['color', 'v0']}), (variants[1], {'eq': ['color', 'v1']})],
            comp,
        )
        self.assertEqual(len(collapsed), 1)
        self.assertEqual(collapsed[0][1], {'any': [{'eq': ['color', 'v0']}, {'eq': ['color', 'v1']}]})


if __name__ == '__main__':
    unittest.main()
