"""End-to-end tests for studio.workshop backend (effanim, EFFMAT patcher, mask extractor,
glow flow engines, composer diff/validation, backup/restore, logic mod export, RPC registry).
"""
from __future__ import annotations

import hashlib
import struct
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from studio.core.effanim import decode_animation_samples_v1, encode_animation_samples_v1
from studio.core.effres import HEADER_STRUCT, KIND_MATERIAL, MAGIC_ENVELOPE, read_material_resource
from studio.server.methods import build_registry
from studio.workshop import (
    apply_workshop_spec,
    build_gradient_rgb_curves,
    detect_character_bones,
    estimate_glow_vram,
    extract_mask_preview,
    inspect_workshop_package,
    list_backup_snapshots,
    list_workshop_presets,
    preview_workshop_diff,
    restore_backup_snapshot,
)
from studio.workshop.package_io import patch_effmat_bytes


def _make_effmat_effres(effmat_text: str) -> bytes:
    meta = b'dummy_meta_for_test'
    payload = effmat_text.encode('utf-8')
    hdr = HEADER_STRUCT.pack(
        MAGIC_ENVELOPE, 3, KIND_MATERIAL, len(meta), len(payload), hashlib.sha256(meta).digest()
    )
    return hdr + meta + payload


def _make_sample_pkg(root: Path) -> None:
    (root / 'materials').mkdir(parents=True, exist_ok=True)
    (root / 'textures').mkdir(parents=True, exist_ok=True)
    (root / 'meshes').mkdir(parents=True, exist_ok=True)

    # Create a PNG texture (mask extractor loads PNG directly without texconv)
    arr = np.zeros((64, 64, 4), dtype=np.uint8)
    arr[:, :, 3] = 255
    arr[16:48, 16:48] = [0, 200, 255, 255]  # bright cyan tattoo square
    Image.fromarray(arr, mode='RGBA').save(root / 'textures' / 'body_d.png')

    mat_bytes = _make_effmat_effres(
        'format=EFFMAT\n'
        'float._Metallic=0.1\n'
        'float._Smoothness=0.4\n'
        'color._BaseColor=1, 1, 1, 1\n'
        'texture._BaseMap=TextureBodyD\n'
    )
    (root / 'materials' / 'MatBody.effres').write_bytes(mat_bytes)
    (root / 'meshes' / 'MeshBody.effres').write_bytes(b'EFFMESH\x00' + b'\x00' * 32)
    (root / 'mod.ini').write_text(
        '[Mod]\n'
        'format=3\n'
        'id=SampleWorkshopMod\n'
        'name=Sample Workshop Mod\n'
        'controls=ini\n'
        'script_version=1\n\n'
        '[TextureBodyD]\n'
        'dds=textures/body_d.png\n'
        'linear=false\n\n'
        '[MaterialBody]\n'
        'path=materials/MatBody.effres\n\n'
        '[MeshBody]\n'
        'path=meshes/MeshBody.effres\n\n'
        '[PartBody]\n'
        'mesh=MeshBody\n'
        'material=MaterialBody\n'
        'visible=($switch_top == 0)\n\n'
        '[ReplaceBody]\n'
        'target_asset=S_actor_test_body_01_lod0\n'
        'parts=PartBody\n\n'
        '[Constants]\n'
        '$switch_top=0\n\n'
        '[KeyTop]\n'
        'key=CTRL+SHIFT+1\n'
        'type=cycle\n'
        'variable=$switch_top\n'
        'values=0,1\n'
        'label=Top\n',
        encoding='utf-8',
    )


class WorkshopBackendTests(unittest.TestCase):
    def test_effanim_roundtrip_and_gradient_curves(self) -> None:
        rs, gs, bs, brs = build_gradient_rgb_curves(
            [{'pos': 0.0, 'color': '#ff0000'}, {'pos': 0.5, 'color': '#0000ff'}],
            sample_count=16,
            brightness_min=0.5,
            brightness_max=2.5,
        )
        blob = encode_animation_samples_v1([rs, gs, bs, brs])
        decoded = decode_animation_samples_v1(blob)
        self.assertEqual(decoded['magic'], 'EFF_ANIMATION_SAMPLES/1')
        self.assertEqual(len(decoded['scalars']), 4)
        self.assertEqual(len(decoded['scalars'][0]), 16)
        self.assertAlmostEqual(decoded['scalars'][0][0], 1.0, places=4)
        self.assertAlmostEqual(decoded['scalars'][2][8], 1.0, places=4)
        self.assertAlmostEqual(decoded['scalars'][3][0], 0.5, places=4)
        self.assertAlmostEqual(decoded['scalars'][3][8], 2.5, places=4)

    def test_patch_effmat_preserves_envelope_and_validates_whitelist(self) -> None:
        raw = _make_effmat_effres('format=EFFMAT\nfloat._Metallic=0.2\n')
        patched = patch_effmat_bytes(raw, {'float._Metallic': '0.85', 'float._UseEmission': '1'})
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'm.effres'
            p.write_bytes(patched)
            meta = read_material_resource(p, include_payload=True)
            self.assertIn('float._Metallic=0.85', meta.effmat_text)
            self.assertIn('float._UseEmission=1', meta.effmat_text)

        with self.assertRaises(ValueError):
            patch_effmat_bytes(raw, {'linear._BaseMap': 'true'})

    def test_mask_extractor_luma_and_color_key(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _make_sample_pkg(root)
            res = extract_mask_preview(
                root,
                'textures/body_d.png',
                mode='color_key',
                key_rgb=(0, 200, 255),
                tolerance=0.15,
            )
            self.assertEqual(res['width'], 64)
            self.assertAlmostEqual(res['coveragePct'], 25.0, delta=2.0)
            self.assertTrue(res['maskDataUrl'].startswith('data:image/png;base64,'))

    def test_bone_landmark_detection_and_presets(self) -> None:
        bones = [
            'Root/Bip001_Pelvis/Bip001_Spine2/Bip001_Neck/Bip001_Head',
            'Root/Bip001_Pelvis/Bip001_Spine2/xiong_L_0_skin_jnt',
            'Root/Bip001_Pelvis/Bip001_Spine2/xiong_R_0_skin_jnt',
            'Root/Bip001_Pelvis/Bip001_L_Thigh/Bip001_L_Calf',
            'Root/Bip001_Pelvis/Bip001_R_Thigh/Bip001_R_Calf',
        ]
        lm = detect_character_bones(bones)
        self.assertTrue(lm['head'].endswith('Bip001_Head'))
        self.assertTrue(lm['chestL'].endswith('xiong_L_0_skin_jnt'))
        presets = list_workshop_presets(bones, selected_part='PartBody')
        self.assertGreaterEqual(len(presets), 8)
        self.assertEqual(estimate_glow_vram('v3_track')['vramMb'], 0.0)
        self.assertGreater(estimate_glow_vram('flipbook_a', steps=16, resolution=1024)['vramMb'], 15.0)

    def test_full_spec_preview_apply_backup_restore_and_logic_export(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            pkg = base / 'pkg'
            _make_sample_pkg(pkg)

            # Create a dummy wav file for audio link test
            wav = base / 'pat.wav'
            wav.write_bytes(b'RIFF\x24\x00\x00\x00WAVEfmt ')

            spec = {
                'materialOverrides': [{
                    'partId': 'PartBody',
                    'materialId': 'MaterialBody',
                    'staticEdits': {'float._Smoothness': '0.85', 'float._UseEmission': '1'},
                    'liveControls': [
                        {'id': 'BodySmooth', 'property': '_Smoothness', 'kind': 'float', 'label': '光滑度', 'min': 0, 'max': 1, 'default': 0.75},
                        {'id': 'BodyTint', 'property': '_BaseColor', 'kind': 'color', 'label': '主色调', 'default': '#ff88aa'},
                    ],
                }],
                'glowFlows': [
                    {
                        'id': 'Neon',
                        'label': '霓虹流光',
                        'mode': 'v3_track',
                        'partId': 'PartBody',
                        'duration': 3.0,
                        'sampleRate': 30,
                        'stops': [{'pos': 0.0, 'color': '#ff0088'}, {'pos': 0.5, 'color': '#00e5ff'}],
                    },
                    {
                        'id': 'Sweep',
                        'label': '方向流光',
                        'mode': 'flipbook_a',
                        'partId': 'PartBody',
                        'duration': 2.0,
                        'steps': 4,
                        'resolution': 256,
                        'direction': 'horizontal',
                        'maskTexturePath': 'textures/body_d.png',
                        'stops': [{'pos': 0.0, 'color': '#0044ff'}, {'pos': 0.8, 'color': '#ffffff'}],
                    },
                ],
                'interacts': [{
                    'id': 'HeadPat',
                    'label': '摸头',
                    'bone': 'Bip001_Head',
                    'offset': [0, 0.08, 0],
                    'radius': 0.14,
                    'pullEnabled': True,
                    'pullTargetBone': 'Bip001_Head',
                    'pullMode': 'rotate',
                    'pullMaxAngle': 20,
                }],
                'lookAts': [{
                    'id': 'CursorLook',
                    'targetBone': 'Bip001_Head',
                    'source': 'mouse',
                    'weight': 0.65,
                    'maxAngle': 25,
                }],
                'springs': [{
                    'id': 'Blush',
                    'variable': '$ws_blush',
                    'input': 'smoothstep(0.05, 0.5, interact.HeadPat.stroke)',
                    'stiffness': 90,
                    'damping': 14,
                }],
                'faceRules': [{
                    'id': 'PatSmile',
                    'channel': 'eye_happy_m_ctrl',
                    'mode': 'override',
                    'weightExpr': '$ws_blush',
                    'when': '$ws_blush > 0.01',
                }],
                'dissolve': {'enabled': True, 'seconds': 0.88, 'edgeColor': '#00aaff'},
                'weather': {'enabled': True, 'wetness': 0.7, 'rain': 0.8, 'snow': 0.0},
                'colliders': [{'id': 'ThighL', 'group': 'legs', 'shape': 'capsule', 'boneA': 'Bip001_L_Thigh', 'boneB': 'Bip001_L_Calf'}],
                'physicsProfiles': [{'id': 'Chest', 'label': '胸部物理', 'matchBones': ['**/xiong_L_0_skin_jnt']}],
                'audioLinks': [{'id': 'PatSfx', 'sourcePath': str(wav), 'trigger': 'interact.press', 'triggerTarget': 'HeadPat'}],
                'switchEdits': [{'id': 'KeyTop', 'key': 'CTRL+SHIFT+5', 'label': 'Top Renamed'}],
            }

            preview = preview_workshop_diff(pkg, spec, mode='inplace')
            self.assertTrue(preview['valid'], f"Validation errors: {preview['errors']}")
            self.assertIn('+script_version=3', preview['diff'])
            self.assertIn('[InteractHeadPat]', preview['diff'])
            self.assertIn('[TransitionWsOutfit]', preview['diff'])
            self.assertIn('PartWsGlowSweep_00', preview['diff'])

            applied = apply_workshop_spec(
                pkg, spec, mode='inplace', backup_label='Initial test', data_root=base / 'empty_data'
            )
            self.assertTrue(applied['ok'], f"Apply failed: {applied}")
            self.assertTrue((pkg / 'animations' / 'ws_glow_neon.effanim').is_file())
            self.assertTrue((pkg / 'animations' / 'ws_glow_sweep.effanim').is_file())
            self.assertTrue((pkg / 'assets' / 'workshop_audio' / 'patsfx.wav').is_file())
            self.assertEqual(len(list_backup_snapshots(pkg)), 1)

            # Verify material edit persisted & key renamed
            mat_meta = read_material_resource(pkg / 'materials' / 'MatBody.effres', include_payload=True)
            self.assertIn('float._Smoothness=0.85', mat_meta.effmat_text)
            ini_text = (pkg / 'mod.ini').read_text(encoding='utf-8')
            self.assertIn('key=CTRL+SHIFT+5', ini_text)
            self.assertIn('label=Top Renamed', ini_text)

            # Restore backup snapshot -> restores original mod.ini and MatBody.effres
            snap_id = applied['backup']['id']
            restored = restore_backup_snapshot(pkg, snap_id)
            self.assertGreaterEqual(restored['restoredFiles'], 2)
            self.assertIn('key=CTRL+SHIFT+1', (pkg / 'mod.ini').read_text(encoding='utf-8'))

            # Standalone type=logic export
            logic_dir = base / 'logic_out'
            logic_res = apply_workshop_spec(pkg, spec, mode='logic', target_dir=logic_dir)
            self.assertTrue(logic_res['ok'], f"Logic export failed: {logic_res}")
            logic_ini = (logic_dir / 'mod.ini').read_text(encoding='utf-8')
            self.assertIn('type=logic', logic_ini)
            self.assertIn('scope=global', logic_ini)
            self.assertNotIn('PartWsGlow', logic_ini)

    def test_official_base_part_rules_for_hair_material_and_glow(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td) / 'demo_mod'
            _make_sample_pkg(pkg)
            spec = {
                'materialOverrides': [{
                    'partId': 'base_hair_01',
                    'staticEdits': {'float._Smoothness': '0.9', 'color._BaseColor': '1, 0.8, 0.9, 1'},
                    'liveControls': [{'id': 'HairMetal', 'property': '_Metallic', 'kind': 'float', 'label': '发丝金属度', 'min': 0, 'max': 1, 'default': 0.25}],
                }],
                'glowFlows': [{
                    'id': 'HairNeon',
                    'label': '发丝霓虹',
                    'mode': 'v3_track',
                    'partId': 'base_hair_01',
                    'duration': 3.0,
                    'stops': [{'pos': 0.0, 'color': '#ff2a85'}, {'pos': 0.5, 'color': '#00e5ff'}],
                }],
            }
            preview = preview_workshop_diff(pkg, spec, mode='inplace')
            self.assertTrue(preview['valid'], f"Validation errors: {preview['errors']}")
            self.assertIn('target=game.character.renderers', preview['diff'])
            self.assertIn('where=target.name ~= "*hair_01*"', preview['diff'])
            self.assertIn('target.material.float._Smoothness = 0.9', preview['diff'])

    def test_reverse_import_existing_ini_effects_and_dedupe_on_save(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td) / 'author_mod'
            _make_sample_pkg(pkg)
            # Append author-written (non-Workshop) effects directly into mod.ini
            ini_p = pkg / 'mod.ini'
            ini_p.write_text(
                ini_p.read_text(encoding='utf-8')
                + '\n'
                + '[InteractAuthorHead]\n'
                + 'bone=Bip001_Head\n'
                + 'shape=sphere\n'
                + 'offset=0,0,0\n'
                + 'radius=0.15\n'
                + 'max_distance=0.20\n'
                + 'spring_stiffness=135\n'
                + 'spring_damping=15\n'
                + '\n'
                + '[RuleAuthorPull]\n'
                + 'target=game.character.bones\n'
                + 'match=**/Bip001_Head\n'
                + 'do=pull(interact=AuthorHead, mode=rotate, max_angle=22)\n'
                + '\n'
                + '[ColliderAuthorLeg]\n'
                + 'shape=capsule\n'
                + 'bone_a=Bip001_L_Thigh\n'
                + 'bone_b=Bip001_L_Calf\n'
                + 'radius_a=0.11\n'
                + 'radius_b=0.08\n'
                + '\n'
                + '[TransitionAuthorDissolve]\n'
                + 'seconds=0.65\n'
                + 'edge_color=0.1,0.8,1.0,1.0\n'
                + 'edge_width=0.09\n'
                + 'edge_intensity=4.0\n',
                encoding='utf-8',
            )

            inspected = inspect_workshop_package(pkg)
            self.assertTrue(inspected['importedFromIni'])
            spec = inspected['savedSpec']
            self.assertIsNotNone(spec)
            self.assertEqual(len(spec['interacts']), 1)
            self.assertEqual(spec['interacts'][0]['id'], 'AuthorHead')
            self.assertTrue(spec['interacts'][0]['pullEnabled'])
            self.assertAlmostEqual(spec['interacts'][0]['radius'], 0.15, places=3)
            self.assertEqual(len(spec['colliders']), 1)
            self.assertTrue(spec['dissolve']['enabled'])
            self.assertAlmostEqual(spec['dissolve']['seconds'], 0.65, places=2)
            self.assertIn('InteractAuthorHead', spec['replacedOriginalSections'])

            # Edit radius and save -> original sections should be replaced cleanly without duplication
            spec['interacts'][0]['radius'] = 0.18
            preview = preview_workshop_diff(pkg, spec, mode='inplace')
            self.assertTrue(preview['valid'], f"Validation errors: {preview['errors']}")
            self.assertIn('-radius=0.15', preview['diff'])
            self.assertIn('+radius=0.180', preview['diff'])
            self.assertIn('-[RuleAuthorPull]', preview['diff'])
            self.assertIn('-[ColliderAuthorLeg]', preview['diff'])
            self.assertIn('-[TransitionAuthorDissolve]', preview['diff'])

            applied = apply_workshop_spec(pkg, spec, mode='inplace', data_root=Path(td) / 'empty_data')
            self.assertTrue(applied['ok'], f"Apply failed: {applied}")
            final_ini = ini_p.read_text(encoding='utf-8')
            self.assertEqual(final_ini.count('[InteractAuthorHead]'), 1)
            self.assertEqual(final_ini.count('[RuleAuthorPull]'), 0)

    def test_conditional_when_expr_on_material_glow_and_interact(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td) / 'cond_mod'
            _make_sample_pkg(pkg)
            spec = {
                'materialOverrides': [{
                    'partId': 'PartBody',
                    'whenExpr': '$switch_top == 1',
                    'staticEdits': {'float._EnableDither': '1', 'float._DitherTransparentAlpha': '0.45'},
                    'liveControls': [],
                }],
                'glowFlows': [{
                    'id': 'CondGlow',
                    'label': '状态流光',
                    'mode': 'v3_track',
                    'partId': 'PartBody',
                    'whenExpr': '$switch_top == 1',
                    'duration': 3.0,
                    'stops': [{'pos': 0.0, 'color': '#ff2a85'}, {'pos': 0.5, 'color': '#00e5ff'}],
                }],
                'interacts': [{
                    'id': 'CondHead',
                    'label': '状态摸头',
                    'whenExpr': '$switch_top == 1',
                    'shape': 'sphere',
                    'bone': 'Bip001_Head',
                    'offset': [0.03, 0.0, 0.0],
                    'radius': 0.13,
                }],
            }
            preview = preview_workshop_diff(pkg, spec, mode='inplace')
            self.assertTrue(preview['valid'], f"Validation errors: {preview['errors']}")
            self.assertIn('when=$switch_top == 1', preview['diff'])
            self.assertIn('($switch_top == 1) && animation.sampled(', preview['diff'])
            self.assertIn('enabled=$ws_interact_condhead_en && ($switch_top == 1)', preview['diff'])

    def test_3d_brush_paint_baker_and_whole_look_presets(self) -> None:
        import base64
        import io
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td) / 'paint_mod'
            _make_sample_pkg(pkg)

            # Build a tiny 16x16 painted PNG DataURL
            im = Image.new('RGBA', (16, 16), (255, 128, 64, 200))
            buf = io.BytesIO()
            im.save(buf, format='PNG')
            data_url = 'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode('ascii')

            spec = {
                'paintedTextures': [
                    {'id': 'PartBody:glow_mask', 'partId': 'PartBody', 'channel': 'glow_mask', 'dataUrl': data_url},
                    {'id': 'PartBody:color', 'partId': 'PartBody', 'channel': 'color', 'dataUrl': data_url, 'blendMode': 'multiply'},
                    {'id': 'PartBody:opacity', 'partId': 'PartBody', 'channel': 'opacity', 'dataUrl': data_url, 'opacityMode': 'blend'},
                    {'id': 'PartBody:pbr_gloss', 'partId': 'PartBody', 'channel': 'pbr_gloss', 'dataUrl': data_url},
                ],
                'lookPresets': [
                    {'id': 'Look1', 'name': 'Default', 'switchValues': {'switch_top': 0}},
                    {'id': 'Look2', 'name': 'Alt', 'switchValues': {'switch_top': 1}},
                ],
                'lookPresetHotkey': 'ALT+Q',
            }
            preview = preview_workshop_diff(pkg, spec, mode='inplace')
            self.assertTrue(preview['valid'], f"Validation errors: {preview['errors']}")
            self.assertIn('[TextureWsPaintEm_PartBody]', preview['diff'])
            self.assertIn('[TextureWsPaintBase_PartBody]', preview['diff'])
            self.assertIn('[TextureWsPaintPbr_PartBody]', preview['diff'])
            self.assertIn('[KeyWsLookPreset]', preview['diff'])
            self.assertIn('key=ALT+Q', preview['diff'])
            self.assertIn('[RuleWsLookPreset1]', preview['diff'])

            applied = apply_workshop_spec(pkg, spec, mode='inplace', data_root=Path(td) / 'empty_data')
            self.assertTrue(applied['ok'], f"Apply failed: {applied}")
            self.assertTrue((pkg / 'textures' / 'ws_paint_em_partbody.dds').is_file())
            self.assertTrue((pkg / 'textures' / 'ws_paint_base_partbody.dds').is_file())
            self.assertTrue((pkg / 'textures' / 'ws_paint_pbr_partbody.dds').is_file())

    def test_rpc_registry_exposes_workshop_methods(self) -> None:
        reg = build_registry()
        for name in (
            'workshop.inspect',
            'workshop.listPresets',
            'workshop.estimateGlow',
            'workshop.extractMask',
            'workshop.previewDiff',
            'workshop.apply',
            'workshop.listBackups',
            'workshop.restoreBackup',
        ):
            self.assertIn(name, reg)


if __name__ == '__main__':
    unittest.main()
