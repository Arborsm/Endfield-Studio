"""M24 Module C: EFF v2.0.32–v2.0.37 INI/Format-3 rule validation, DDS warnings,
and EFF_Blender v0.50.44 compatibility tests."""
from __future__ import annotations

import json
import struct
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from tests import _bootstrap  # noqa: F401

from studio.cli import analyze
from studio.pipeline.blender.export.entry import (
    _MATERIAL_SCOPE_IDPROPS,
    _sync_material_scope,
)


def _pkg(td: str, text: str) -> Path:
    root = Path(td)
    root.mkdir(parents=True, exist_ok=True)
    if 'materials/m.effres' in text:
        (root / 'materials').mkdir(exist_ok=True)
        (root / 'materials' / 'm.effres').write_bytes(b'stub-mat')
    if 'meshes/m.effres' in text:
        (root / 'meshes').mkdir(exist_ok=True)
        (root / 'meshes' / 'm.effres').write_bytes(b'stub-mesh')
    if 'skeletons/s.effres' in text:
        (root / 'skeletons').mkdir(exist_ok=True)
        (root / 'skeletons' / 's.effres').write_bytes(b'stub-skel')
    (root / 'mod.ini').write_text(text, encoding='utf-8')
    return root


def _write_dds(
    path: Path,
    *,
    width: int,
    height: int,
    mips: int = 1,
    dxgi: int = 99,
    payload_bytes: int = 0,
) -> None:
    """Write a DX10 DDS header and sparse-extend to ``148 + payload_bytes``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    hdr = bytearray(148)
    hdr[0:4] = b'DDS '
    struct.pack_into('<I', hdr, 4, 124)
    struct.pack_into('<I', hdr, 8, 0x1007 | (0x20000 if mips > 1 else 0))
    struct.pack_into('<II', hdr, 12, height, width)
    struct.pack_into('<I', hdr, 28, mips)
    struct.pack_into('<I', hdr, 76, 32)
    struct.pack_into('<I', hdr, 80, 4)  # DDPF_FOURCC
    hdr[84:88] = b'DX10'
    struct.pack_into('<I', hdr, 108, 0x1000)
    struct.pack_into('<IIIII', hdr, 128, dxgi, 3, 0, 1, 0)
    with path.open('wb') as stream:
        stream.write(hdr)
        if payload_bytes > 0:
            stream.truncate(148 + payload_bytes)


class AnimationParentBoneRuleTests(unittest.TestCase):
    def test_valid_parent_bone_schedule_passes_in_v3(self):
        ini = (
            '[Mod]\nformat=3\nid=PropAnim\nscript_version=3\n\n'
            '[AnimationSwap]\n'
            'duration=2.5\nspeed=1\nsamples=SampleAnim\n'
            'parent_bone.0=0.0:Root/Bip001/Bip001_R_Hand\n'
            'parent_bone.1=1.25:Root/Bip001/Bip001_L_Hand\n'
        )
        with tempfile.TemporaryDirectory() as td:
            result = analyze.check_ini_rules(_pkg(td, ini))
        self.assertEqual(result['status'], 'ok', result)

    def test_parent_bone_requires_script_version_3(self):
        ini = (
            '[Mod]\nformat=3\nid=PropAnim\nscript_version=2\n\n'
            '[AnimationSwap]\n'
            'duration=2.0\nsamples=SampleAnim\n'
            'parent_bone.0=0.0:Bip001_R_Hand\n'
        )
        with tempfile.TemporaryDirectory() as td:
            result = analyze.check_ini_rules(_pkg(td, ini))
        self.assertEqual(result['status'], 'fail')
        self.assertIn('script_version >= 3', '\n'.join(result['failures']))

    def test_parent_bone_non_contiguous_indices_fail(self):
        ini = (
            '[Mod]\nformat=3\nid=PropAnim\nscript_version=3\n\n'
            '[AnimationSwap]\n'
            'duration=2.0\nsamples=SampleAnim\n'
            'parent_bone.0=0.0:HandR\n'
            'parent_bone.2=1.0:HandL\n'
        )
        with tempfile.TemporaryDirectory() as td:
            result = analyze.check_ini_rules(_pkg(td, ini))
        self.assertEqual(result['status'], 'fail')
        self.assertIn('contiguous', '\n'.join(result['failures']))

    def test_parent_bone_non_increasing_timestamps_and_bad_bone_fail(self):
        long_bone = 'B' * 257
        ini = (
            '[Mod]\nformat=3\nid=PropAnim\nscript_version=3\n\n'
            '[AnimationOrder]\n'
            'duration=2.0\nsamples=SampleAnim\n'
            'parent_bone.0=1.0:HandR\n'
            'parent_bone.1=1.0:HandL\n\n'
            '[AnimationBadBone]\n'
            'duration=2.0\nsamples=SampleAnim\n'
            'parent_bone.0=0.0:\n'
            f'parent_bone.1=0.5:{long_bone}\n'
            'parent_bone.2=3.0:PastEnd\n'
            'parent_bone.3=nan:NanTime\n'
        )
        with tempfile.TemporaryDirectory() as td:
            result = analyze.check_ini_rules(_pkg(td, ini))
        self.assertEqual(result['status'], 'fail')
        joined = '\n'.join(result['failures'])
        self.assertIn('strictly increasing', joined)
        self.assertIn('AnimationBadBone: invalid Animation parent_bone.0', joined)
        self.assertIn('AnimationBadBone: invalid Animation parent_bone.1', joined)
        self.assertIn('AnimationBadBone: invalid Animation parent_bone.2', joined)
        self.assertIn('AnimationBadBone: invalid Animation parent_bone.3', joined)


class ExpressionFunctionRuleTests(unittest.TestCase):
    def test_abs_and_sqrt_pass_in_v2_and_v3(self):
        ini = (
            '[Mod]\nformat=3\nid=MathOk\nscript_version=2\n\n'
            '[MaterialM]\npath=materials/m.effres\n\n'
            '[ParameterX]\nvariable=$x\ntype=float\ndefault=0.5\npublic=true\n\n'
            '[RuleGlow]\ntarget=MaterialM\n'
            'do=target.float._EmissionBrightness = sqrt(abs($x))\n'
        )
        with tempfile.TemporaryDirectory() as td:
            result = analyze.check_ini_rules(_pkg(td, ini))
        self.assertEqual(result['status'], 'ok', result)

    def test_abs_and_sqrt_require_script_version_2_and_are_reserved_locals(self):
        ini = (
            '[Mod]\nformat=3\nid=MathBad\nscript_version=1\n\n'
            '[PartP]\nmesh=meshes/m.effres\n\n'
            '[ParameterX]\nvariable=$x\ntype=float\ndefault=0.5\n\n'
            '[RuleBad]\ntarget=PartP\n'
            'do=\n'
            '    let abs = 1\n'
            '    target.visible = sqrt(abs($x)) > 0\n'
        )
        with tempfile.TemporaryDirectory() as td:
            result = analyze.check_ini_rules(_pkg(td, ini))
        self.assertEqual(result['status'], 'fail')
        joined = '\n'.join(result['failures'])
        self.assertIn('sqrt() requires script_version >= 2', joined)
        self.assertIn('abs() requires script_version >= 2', joined)
        self.assertIn('reserved local variable name: abs', joined)


class SkeletonMountBoneRuleTests(unittest.TestCase):
    def test_valid_mount_bone_with_additive_part_passes(self):
        ini = (
            '[Mod]\nformat=3\nid=PropMount\nscript_version=2\n\n'
            '[SkeletonProp]\ntype=skeleton\npath=skeletons/s.effres\n'
            'mount_bone=Root/Bip001/Bip001_R_Hand\n\n'
            '[MeshProp]\npath=meshes/m.effres\nskeleton=Prop\n\n'
            '[PartProp]\nmesh=MeshProp\nadditive=true\n'
        )
        with tempfile.TemporaryDirectory() as td:
            result = analyze.check_ini_rules(_pkg(td, ini))
        self.assertEqual(result['status'], 'ok', result)

    def test_invalid_mount_bone_retarget_conflict_and_non_additive_part_fail(self):
        ini = (
            '[Mod]\nformat=3\nid=PropMountBad\nscript_version=2\n\n'
            '[SkeletonBadPath]\ntype=skeleton\npath=skeletons/s.effres\n'
            'mount_bone=/Root/../Bad\\\\Path\n\n'
            '[SkeletonRetarget]\ntype=skeleton\npath=skeletons/s.effres\n'
            'mount_bone=Root/Bip001_Hand\n'
            'retarget.hips=Root/Pelvis\n\n'
            '[MeshProp]\npath=meshes/m.effres\nskeleton=Retarget\n\n'
            '[PartProp]\nmesh=MeshProp\nadditive=false\n'
        )
        with tempfile.TemporaryDirectory() as td:
            result = analyze.check_ini_rules(_pkg(td, ini))
        self.assertEqual(result['status'], 'fail')
        joined = '\n'.join(result['failures'])
        self.assertIn('invalid Skeleton mount_bone path', joined)
        self.assertIn('mutually exclusive with retarget.*', joined)
        self.assertIn('requires additive=true', joined)


class ClothProfileAndBonePosePhaseTests(unittest.TestCase):
    def test_cloth_profile_chain_and_depth_valid_in_logic_mod(self):
        ini = (
            '[Mod]\nformat=3\nid=ClothLogic\ntype=logic\nscript_version=3\n\n'
            '[ClothProfileChest]\n'
            'gravity=0\ndamping=0.2\nchain=true\nchain_depth=6\n'
            'collider_mode=edge\n'
        )
        with tempfile.TemporaryDirectory() as td:
            result = analyze.check_ini_rules(_pkg(td, ini))
        self.assertEqual(result['status'], 'ok', result)

    def test_cloth_profile_rejects_non_logic_bad_chain_and_bad_depth(self):
        ini = (
            '[Mod]\nformat=3\nid=ClothBad\nscript_version=3\n\n'
            '[ClothProfileA]\nchain=maybe\nchain_depth=40\n\n'
            '[ClothProfileB]\nchain=false\nchain_depth=2\n'
        )
        with tempfile.TemporaryDirectory() as td:
            result = analyze.check_ini_rules(_pkg(td, ini))
        self.assertEqual(result['status'], 'fail')
        joined = '\n'.join(result['failures'])
        self.assertIn('ClothProfile requires type=logic', joined)
        self.assertIn('ClothProfile chain must be a boolean', joined)
        self.assertIn('chain_depth must be an integer between 0 and 32', joined)
        self.assertIn('cannot set chain=false with chain_depth > 0', joined)

    def test_bone_pose_phases_valid_in_v3(self):
        for phase in ('auto', 'pre_cloth', 'pre', 'post_cloth', 'post', 'both'):
            ini = (
                '[Mod]\nformat=3\nid=PoseOk\ntype=logic\nscript_version=3\n\n'
                '[RulePose]\nscope=global\ntarget=game.character.bone_pose\n'
                f'match.target=*skirt*\nphase={phase}\n'
                'do=solve chain_pose\n'
            )
            with tempfile.TemporaryDirectory() as td:
                result = analyze.check_ini_rules(_pkg(td, ini))
            self.assertEqual(result['status'], 'ok', (phase, result))

    def test_bone_pose_phase_invalid_version_value_and_conflict_fail(self):
        ini_v2 = (
            '[Mod]\nformat=3\nid=PoseV2\nscript_version=2\n\n'
            '[RulePose]\ntarget=game.character.bone_pose\n'
            'match.target=Bip001_Head\nphase=post_cloth\n'
            'do=look_at mouse\n'
        )
        with tempfile.TemporaryDirectory() as td:
            res_v2 = analyze.check_ini_rules(_pkg(td, ini_v2))
        self.assertEqual(res_v2['status'], 'fail')
        self.assertIn('script_version >= 3', '\n'.join(res_v2['failures']))

        ini_bad = (
            '[Mod]\nformat=3\nid=PoseBad\ntype=logic\nscript_version=3\n\n'
            '[RuleBadPhase]\nscope=global\ntarget=game.character.bone_pose\n'
            'match.target=*skirt*\nphase=mid_cloth\ndo=solve chain_pose\n\n'
            '[RuleConflict]\nscope=global\ntarget=game.character.bone_pose\n'
            'match.target=*hair*\nphase=pre\nchain.post_cloth_clamp=true\n'
            'do=solve chain_pose\n'
        )
        with tempfile.TemporaryDirectory() as td:
            res_bad = analyze.check_ini_rules(_pkg(td, ini_bad))
        self.assertEqual(res_bad['status'], 'fail')
        joined = '\n'.join(res_bad['failures'])
        self.assertIn('invalid bone pose phase', joined)
        self.assertIn('conflicts with chain.post_cloth_clamp=true', joined)


class LargeSingleMipDdsWarningTests(unittest.TestCase):
    def _run_check_textures(self, pkg: Path, sections: dict, textures: list[dict]) -> dict:
        export = {'textures': textures, 'ini': {'sections': sections}}
        with mock.patch(
            'studio.pipeline.efmi.texture_heuristics.'
            'TextureKindInference.sample_dds_rgb_stats',
            return_value=None,
        ):
            return analyze.check_textures(pkg, export, {'parsed': None, 'mod_dir': None})

    def test_single_mip_dds_at_32_mib_warns_never_fails(self):
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td)
            dds = pkg / 'textures' / 'huge.dds'
            _write_dds(
                dds, width=4096, height=2048, mips=1, dxgi=29,
                payload_bytes=32 * 1024 * 1024,
            )
            sections = {'TextureHuge': {'dds': 'textures/huge.dds', 'linear': 'false'}}
            res = self._run_check_textures(
                pkg, sections,
                [{'section': 'TextureHuge', 'dds': 'textures/huge.dds', 'source_asset': ''}],
            )
        self.assertEqual(res['status'], 'warn')
        self.assertEqual(len(res['large_single_mip_dds']), 1)
        entry = res['large_single_mip_dds'][0]
        self.assertEqual(entry['texture'], 'TextureHuge')
        self.assertEqual(entry['mips'], 1)
        self.assertEqual(entry['encoded_bytes'], 32 * 1024 * 1024)
        self.assertEqual(entry['reason'], 'largeSingleMip')

    def test_multi_mip_or_under_32_mib_dds_is_ok(self):
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td)
            _write_dds(
                pkg / 'textures' / 'ok_small.dds',
                width=4096, height=4096, mips=1, dxgi=99,
                payload_bytes=16 * 1024 * 1024,
            )
            _write_dds(
                pkg / 'textures' / 'ok_mipped.dds',
                width=8192, height=8192, mips=14, dxgi=99,
                payload_bytes=64 * 1024 * 1024,
            )
            sections = {
                'TextureSmall': {'dds': 'textures/ok_small.dds', 'linear': 'false'},
                'TextureMipped': {'dds': 'textures/ok_mipped.dds', 'linear': 'false'},
            }
            res = self._run_check_textures(
                pkg, sections,
                [
                    {'section': 'TextureSmall', 'dds': 'textures/ok_small.dds', 'source_asset': ''},
                    {'section': 'TextureMipped', 'dds': 'textures/ok_mipped.dds', 'source_asset': ''},
                ],
            )
        self.assertEqual(res['status'], 'ok')
        self.assertEqual(res['large_single_mip_dds'], [])

    def test_library_texture_diagnostics_flags_large_single_mip(self):
        from studio.server.methods.library import register

        with tempfile.TemporaryDirectory() as td:
            plugin = Path(td) / 'plugin'
            mod_dir = plugin / 'mods' / 'BigTexMod'
            _write_dds(
                mod_dir / 'textures' / 'big_single_mip.dds',
                width=4096, height=4096, mips=1, dxgi=29,
                payload_bytes=64 * 1024 * 1024,
            )
            (mod_dir / 'mod.ini').write_text('[Mod]\nformat=3\nid=BigTexMod\n', encoding='utf-8')
            registry = {}
            register(registry)
            ctx = types.SimpleNamespace(
                resource_root=Path(td),
                data_root=Path(td),
                settings=lambda: {'game_dir': str(Path(td))},
            )
            fake_scan = {
                'entries': [{
                    'folder_name': 'BigTexMod',
                    'path': str(mod_dir),
                    'in_mods': True,
                    'active': True,
                    'char_id': 'chr_test',
                    'char_display': 'Test',
                    'size_mb': 64.0,
                }],
            }
            with mock.patch(
                'studio.server.methods.library.scan_raw_eff_library',
                return_value=fake_scan,
            ), mock.patch(
                'studio.server.methods.library.inspect_package_optimization',
                side_effect=RuntimeError('skip-mesh'),
            ):
                diag = registry['library.textureDiagnostics'](ctx, {'force': True})
        self.assertEqual(diag['summary']['largeSingleMipCount'], 1)
        self.assertEqual(diag['summary']['activeLargeSingleMipCount'], 1)
        self.assertEqual(diag['entries'][0]['largeSingleMipCount'], 1)
        self.assertEqual(diag['entries'][0]['riskLevel'], 'warn')


class EffBlenderV05044CompatTests(unittest.TestCase):
    def test_sync_material_scope_copies_valid_enum_and_defaults_legacy(self):
        class FakeObj:
            def __init__(self, scope='visible', allowed=('legacy', 'visible', 'shadows', 'all')):
                self._scope = scope
                self._allowed = set(allowed)

            @property
            def eiem_material_scope(self):
                return self._scope

            @eiem_material_scope.setter
            def eiem_material_scope(self, value):
                if value not in self._allowed:
                    raise TypeError(f'enum {value!r} not in {self._allowed}')
                self._scope = value

        # v0.50.44 default legacy sync
        dst = FakeObj(scope='visible')
        src = FakeObj(scope='legacy')
        _sync_material_scope(dst, src)
        self.assertEqual(dst.eiem_material_scope, 'legacy')

        # Pre-v0.50.44 addon without 'legacy' degrades cleanly without raising
        old_dst = FakeObj(scope='visible', allowed=('visible', 'shadows', 'all'))
        _sync_material_scope(old_dst, src)
        self.assertEqual(old_dst.eiem_material_scope, 'visible')

        # Raw enum IDProp keys stay excluded from blind raw IDProp copying
        self.assertIn('eiem_material_scope', _MATERIAL_SCOPE_IDPROPS)
        self.assertIn('eiem_legacy_material_scope', _MATERIAL_SCOPE_IDPROPS)

    def test_verify_import_records_eiem_material_scope_and_slot(self):
        from studio.pipeline.blender.audits import verify_import

        class FakeMeshData(dict):
            def __init__(self):
                super().__init__(eiem_section='MeshBody', eiem_target_asset='body.mesh')
                self.vertices = [0, 1, 2]
                self.loop_triangles = [0]

            def calc_loop_triangles(self):
                pass

        class FakeMeshObj(dict):
            def __init__(self):
                super().__init__(eiem_material_slot=2)
                self.name = 'Body'
                self.type = 'MESH'
                self.data = FakeMeshData()
                self.dimensions = (1.0, 2.0, 0.5)
                self.vertex_groups = []
                self.material_slots = []
                self.hide_render = False
                self.eiem_material_scope = 'legacy'

            def evaluated_get(self, _depsgraph):
                return self

        fake_obj = FakeMeshObj()
        fake_bpy = types.SimpleNamespace(
            ops=types.SimpleNamespace(
                eiem=types.SimpleNamespace(
                    import_package=lambda **_kw: {'FINISHED'},
                )
            ),
            context=types.SimpleNamespace(
                evaluated_depsgraph_get=lambda: object(),
            ),
            data=types.SimpleNamespace(
                objects=[fake_obj],
                materials=[],
                images=[],
            ),
        )
        with tempfile.TemporaryDirectory() as td:
            out_json = Path(td) / 'report.json'
            with mock.patch.dict(sys.modules, {'bpy': fake_bpy}), mock.patch.object(
                verify_import, 'ensure_eff_addon'
            ):
                rc = verify_import.main([td, str(out_json)])
            self.assertEqual(rc, 0)
            report = json.loads(out_json.read_text(encoding='utf-8'))
        self.assertEqual(report['objects'][0]['eiem_material_scope'], 'legacy')
        self.assertEqual(report['objects'][0]['eiem_material_slot'], 2)


if __name__ == '__main__':
    unittest.main()
