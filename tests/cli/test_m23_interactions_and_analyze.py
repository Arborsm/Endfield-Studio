"""M23 B6/diagnostics: 3D interaction detection and INI rule checks."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from studio.cli import analyze
from studio.pipeline.efmi.interactions import scan_interactions


class InteractionDetectionTests(unittest.TestCase):
    def _write(self, root: Path, name: str, text: str) -> None:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')

    def test_3d_mouse_drag_compute_shader_is_reported_as_downgrade(self):
        drag = (
            '[KeyDrag]\nkey = VK_LBUTTON\nkey = VK_RBUTTON\ntype = hold\n'
            '$drag = 1\n\n'
            '[CommandListPhysics]\n'
            'if $drag == 1\n'
            'x1 = cursor_window_x\n'
            'y1 = cursor_window_y\n'
            'run = CustomShaderChestDeform\n'
            'vb0 = ResourceBody\n'
            'endif\n\n'
            '[CustomShaderChestDeform]\ncs = res\\chest_deform_cs.hlsl\n'
            'cs-u0 = ResourceVertices\n\n'
            '[ResourceBody]\ntype = RWBuffer\nformat = R32G32B32_FLOAT\narray = 8\n\n'
            '[ResourceVertices]\ntype = StructuredBuffer\nfilename = Interaction\\ChestLeft.ib\n\n'
            '[Constants]\nspring_strength = 1.0\n'
        )
        menu = (
            '[Present]\n'
            'if cursor_x > 0.1 && cursor_x < 0.9\n'
            '    if $lbutton == 1\n'
            '        drawindexed = 6, 0, 0\n'
            '    endif\n'
            'endif\n\n'
            '[CustomShader_2D]\nvs = res\\draw_2d.hlsl\nps = res\\draw_2d.hlsl\n\n'
            '[KeyMenu]\nkey = VK_LBUTTON\ntype = press\n$lbutton = 1\n'
        )
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._write(root, 'Typhoeus_Interaction.ini', drag)
            self._write(root, 'menu/GUI.ini', menu)
            result = scan_interactions(root)
        self.assertEqual(len(result['interactions']), 1)
        item = result['interactions'][0]
        self.assertEqual(item['kind'], '3d_mouse_drag_compute')
        self.assertEqual(item['file'], 'Typhoeus_Interaction.ini')
        self.assertIn('MOUSE1', item['buttons'])
        self.assertIn('MOUSE2', item['buttons'])
        self.assertTrue(any('chest_deform_cs.hlsl' in s for s in item['scripts']))
        self.assertTrue(any('ChestLeft.ib' in b for b in item['buffers']))
        self.assertFalse(item['mappable'])
        self.assertIn('downgrade', item)
        self.assertEqual(result['two_d_gui'], ['menu/GUI.ini'])
        self.assertTrue(result['downgrade'])

    def test_cursor_xy_3d_drag_and_bone_pull_emission_passes_ini_check(self):
        from studio.pipeline.efmi.ini_rules import emit_interaction_pull_rules, upgrade_script_version

        chest = (
            '[KeyArm]\nkey = VK_MENU\ntype = hold\n$arm = 1\n'
            '[KeyGrab]\nkey = VK_LBUTTON\ntype = hold\n$mouse = 1\n'
            '[ResourceState]\ntype = RWBuffer\nformat = R32G32B32A32_FLOAT\narray = 226\n'
            '[CustomShaderChestVertices]\ncs = Shaders/ChestVertices.hlsl\n'
            '[Present]\nx93 = cursor_x\ny93 = cursor_y\n'
            'run = CustomShaderChestVertices\n'
        )
        hip = (
            '[KeyGrab]\nkey = VK_LBUTTON\ntype = hold\n$mouse = 1\n'
            '[ResourceState]\ntype = RWBuffer\nformat = R32G32B32A32_FLOAT\narray = 226\n'
            '[CustomShaderHipVertices]\ncs = Shaders/HipVertices.hlsl\n'
            '[Present]\nx93 = cursor_x\ny93 = cursor_y\n'
            'run = CustomShaderHipVertices\n'
        )
        gain = (
            '[CustomShaderBustGain]\ncs = Shaders/BustGain.hlsl\n'
            '[ResourceOut]\ntype = RWStructuredBuffer\n'
            '[CommandListRun]\nvs-t0 = ref ResourceOut\n'
        )
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mod_root = root / 'efmi'
            self._write(mod_root, 'ChestDrag.ini', chest)
            self._write(mod_root, 'HipDrag.ini', hip)
            self._write(mod_root, 'Export_Workspace.ini', gain)
            report = scan_interactions(mod_root)
            by_file = {i['file']: i for i in report['interactions']}
            self.assertEqual(by_file['ChestDrag.ini']['region'], 'chest')
            self.assertEqual(by_file['HipDrag.ini']['region'], 'hip')
            self.assertEqual(by_file['Export_Workspace.ini']['kind'], 'bone_motion_gain_compute')

            pkg = root / 'eff_pkg'
            pkg.mkdir()
            (pkg / 'mod.ini').write_text(
                '[Mod]\nformat=3\nid=TestGilberta\ncontrols=ini\nscript_version=2\n',
                encoding='utf-8',
            )
            bones = [
                'Root/Bip001/Bip001_Pelvis',
                'Root/Bip001/Bip001_Pelvis/Bip001_Spine/Bip001_Spine1/Bip001_Spine2/xiong_L_0_skin_jnt',
                'Root/Bip001/Bip001_Pelvis/Bip001_Spine/Bip001_Spine1/Bip001_Spine2/xiong_R_0_skin_jnt',
            ]
            emitted = emit_interaction_pull_rules(pkg, report, bones)
            upgrade_script_version(pkg, 3)
            self.assertEqual(
                emitted['interacts'],
                ['InteractEfmiChestL', 'InteractEfmiChestR'],
            )
            self.assertEqual(
                emitted['rules'],
                ['RuleEfmiPullChestL', 'RuleEfmiPullChestR'],
            )
            self.assertTrue(by_file['ChestDrag.ini']['mapped'])
            self.assertFalse(by_file['HipDrag.ini']['mapped'])
            chk = analyze.check_ini_rules(pkg)
            self.assertEqual(chk['status'], 'ok', chk)
            self.assertEqual(chk['script_version'], 3)

    def test_collect_native_ib_overrides_extracts_conditional_subset_ib(self):
        from studio.pipeline.efmi.model import IniSection, ResourceDef
        from studio.pipeline.efmi.postprocess import collect_native_ib_overrides

        sec = IniSection(
            name='TextureOverrideV19aTailLOD0',
            kv={'hash': '959671a1', 'match_first_index': '0', 'match_index_count': '7080'},
            lines=[
                'hash = 959671a1',
                'match_first_index = 0',
                'match_index_count = 7080',
                'if $\\Menu\\tail_visible == 0',
                '    this = ResourceV19aTailLOD0Keep',
                'endif',
            ],
        )
        resources = {
            'ResourceV19aTailLOD0Keep': ResourceDef(
                name='ResourceV19aTailLOD0Keep',
                type='Buffer',
                format='R32_UINT',
                filename='TailToggle/959671a1-KeepNativeParts.buf',
            )
        }
        ov = collect_native_ib_overrides([sec], resources, {})
        self.assertEqual(len(ov), 1)
        self.assertEqual(ov[0].match_index_count, 7080)
        self.assertEqual(ov[0].conditions, ('$\\Menu\\tail_visible == 0',))
        self.assertEqual(ov[0].ib_filename, 'TailToggle/959671a1-KeepNativeParts.buf')

    def test_panel_slider_and_unrelated_vertex_compute_are_not_bone_drag(self):
        menu = (
            '[KeyHold]\nkey=VK_LBUTTON\ntype=hold\n$hold=1\n'
            '[CustomShaderMenu]\nvs=draw_2d.hlsl\nps=draw_2d.hlsl\n'
            '[Present]\n$cx = cursor_window_x / $width\n$cy = cursor_window_y / $height\n'
            'if $hold && $cy > 0\n$slider = ($cx - $left) / $width\nendif\n'
            'run = CustomShaderBreastMorph\n'
            '[CustomShaderBreastMorph]\ncs = res/shape.hlsl\n'
            'x88=$slider\ncs-u0=ResourcePosition\ndispatch=10,1,1\n'
            '[ResourcePosition]\ntype=RWStructuredBuffer\n'
            '[TextureOverrideBody]\nvb0=ResourcePosition\n'
        )
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._write(root, 'combined.ini', menu)
            report = scan_interactions(root)
            self.assertEqual(report['two_d_gui'], ['combined.ini'])
            self.assertFalse(report['interactions'])
            self.assertFalse(report['downgrade'])
            # A real cursor-driven pass in the very same menu file must survive.
            self._write(root, 'combined.ini', menu.replace(
                'run = CustomShaderBreastMorph', 'x15=$cx\ny15=$cy\nrun = CommandListPick',
            ) + '[CommandListPick]\nrun=CustomShaderBreastMorph\n')
            [interaction] = scan_interactions(root)['interactions']
            self.assertEqual(interaction['region'], 'chest')

    def test_2d_cursor_menu_is_not_a_3d_interaction(self):
        menu = (
            '[KeyMenu]\nkey = VK_LBUTTON\ntype = press\n$down = 1\n\n'
            '[CommandListMenu]\n'
            'if cursor_x > $bx && cursor_x < $bx + $bw\n'
            '    $drag_x = cursor_x\n'
            'endif\n\n'
            '[Present]\nvs = draw_2d.hlsl\nps = draw_2d.hlsl\n'
        )
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._write(root, 'menu.ini', menu)
            result = scan_interactions(root)
        self.assertEqual(result['interactions'], [])
        self.assertEqual(result['two_d_gui'], ['menu.ini'])


def _pkg(td: str, text: str) -> Path:
    root = Path(td)
    root.mkdir(parents=True, exist_ok=True)
    if 'materials/m.effres' in text:
        (root / 'materials').mkdir(exist_ok=True)
        (root / 'materials' / 'm.effres').write_bytes(b'not-a-real-effres')
    if 'meshes/m.effres' in text:
        (root / 'meshes').mkdir(exist_ok=True)
        (root / 'meshes' / 'm.effres').write_bytes(b'not-a-real-effres')
    (root / 'mod.ini').write_text(text, encoding='utf-8')
    return root


class IniRuleCheckTests(unittest.TestCase):
    def test_no_rule_sections_is_skipped(self):
        with tempfile.TemporaryDirectory() as td:
            pkg = _pkg(td, '[Mod]\nformat=3\nid=Pkg\nscript_version=2\n\n'
                           '[PartP]\nmesh=M\n')
            result = analyze.check_ini_rules(pkg)
        self.assertEqual(result['status'], 'skip')

    def test_global_rule_and_dissolve_require_type_logic(self):
        bad = (
            '[Mod]\nformat=3\nid=Pkg\nscript_version=2\n\n'
            '[RuleX]\nscope=global\ntarget=game.character.renderers\n'
            'do=target.per_draw.character_wetness = 1\n\n'
            '[DissolveX]\nseconds=0.5\n'
        )
        with tempfile.TemporaryDirectory() as td:
            result = analyze.check_ini_rules(_pkg(td, bad))
        self.assertEqual(result['status'], 'fail')
        joined = '\n'.join(result['failures'])
        self.assertIn('global render rules require type=logic', joined)
        self.assertIn('global Rules require type=logic', joined)
        self.assertIn('script_version >= 3', joined)

    def test_v3_syntax_and_spring_need_script_version_3(self):
        bad = (
            '[Mod]\nformat=3\nid=Pkg\nscript_version=2\n\n'
            '[PartP]\nmesh=M\n\n'
            '[RuleWet]\ntarget=PartP\ndo=target.per_draw.character_wetness = 1\n\n'
            '[SpringS]\nvariable=$spring\ninput=1\n'
        )
        with tempfile.TemporaryDirectory() as td:
            result = analyze.check_ini_rules(_pkg(td, bad))
        joined = '\n'.join(result['failures'])
        self.assertEqual(result['status'], 'fail')
        self.assertIn('RuleWet: v3 Rule syntax requires script_version >= 3', joined)
        self.assertIn('SpringS: requires script_version >= 3', joined)

    def test_material_target_needs_script_version_2(self):
        bad = (
            '[Mod]\nformat=3\nid=Pkg\nscript_version=1\n\n'
            '[MaterialM]\npath=materials/m.effres\n\n'
            '[RuleMat]\ntarget=MaterialM\ndo=target.float._EmissionBrightness = 5\n'
        )
        with tempfile.TemporaryDirectory() as td:
            result = analyze.check_ini_rules(_pkg(td, bad))
        joined = '\n'.join(result['failures'])
        self.assertEqual(result['status'], 'fail')
        self.assertIn('Material Rule target requires script_version >= 2', joined)

    def test_dangling_references_and_undeclared_variables_fail(self):
        bad = (
            '[Mod]\nformat=3\nid=Pkg\nscript_version=2\n\n'
            '[PartP]\nmesh=M\n\n'
            '[RuleBad]\ntarget=PartMissing\ndo=target.visible = $missing > 0\n\n'
            '[UIGroup]\ntype=group\nparent=UIMissing\n\n'
            '[UIChild]\ntype=slider\nparent=UIGroup\nvariable=$also_missing\n'
        )
        with tempfile.TemporaryDirectory() as td:
            result = analyze.check_ini_rules(_pkg(td, bad))
        joined = '\n'.join(result['failures'])
        self.assertEqual(result['status'], 'fail')
        self.assertIn('target Part absent: PartMissing', joined)
        self.assertIn('undeclared variable $missing', joined)
        self.assertIn('UI parent absent: UIMissing', joined)
        self.assertIn('UI variable absent: $also_missing', joined)

    def test_ui_cycle_and_duplicate_writer_fail(self):
        bad = (
            '[Mod]\nformat=3\nid=Pkg\nscript_version=2\n\n'
            '[MaterialM]\npath=materials/m.effres\n\n'
            '[RuleA]\ntarget=MaterialM\ndo=target.float._EmissionBrightness = 1\n\n'
            '[RuleB]\ntarget=MaterialM\ndo=target.float._EmissionBrightness = 2\n\n'
            '[UIA]\ntype=group\nparent=UIB\n\n'
            '[UIB]\ntype=group\nparent=UIA\n'
        )
        with tempfile.TemporaryDirectory() as td:
            result = analyze.check_ini_rules(_pkg(td, bad))
        joined = '\n'.join(result['failures'])
        self.assertEqual(result['status'], 'fail')
        self.assertIn('duplicate writer', joined)
        self.assertIn('UI parent cycle', joined)

    def test_ui_non_public_parameter_and_non_bool_checkbox_fail(self):
        bad = (
            '[Mod]\nformat=3\nid=Pkg\nscript_version=2\n\n'
            '[Parameter_switch_abc]\nvariable=$switch_abc\n'
            'type=int\ndefault=0\nmin=0\nmax=1\npersist=true\n\n'
            '[Parameter_pub_int]\nvariable=$pub_int\n'
            'type=int\ndefault=0\nmin=0\nmax=1\npublic=true\n\n'
            '[UIMat]\ntype=group\nlabel=Material Controls\n\n'
            '[UISlider]\ntype=slider\nparent=UIMat\nvariable=$switch_abc\n\n'
            '[UICheck]\ntype=checkbox\nparent=UIMat\nvariable=$pub_int\n'
        )
        with tempfile.TemporaryDirectory() as td:
            result = analyze.check_ini_rules(_pkg(td, bad))
        self.assertEqual(result['status'], 'fail')
        joined = '\n'.join(result['failures'])
        self.assertIn('must be public', joined)
        self.assertIn('checkbox requires bool', joined)

    def test_generated_material_rule_package_passes_check(self):
        good = (
            '[Mod]\nformat=3\nid=Pkg\nscript_version=2\n\n'
            '[MaterialM]\npath=materials/m.effres\n'
            'texture._EmissionMap=TextureG\n\n'
            '[ParameterEfmiGlow]\nvariable=$efmi_glow\n'
            'type=int\ndefault=0\nmin=0\nmax=1\npersist=true\npublic=true\n\n'
            '[UIMaterial]\ntype=group\nlabel=Material Controls\n\n'
            '[UIGlow]\ntype=slider\nparent=UIMaterial\nvariable=$efmi_glow\n'
        )
        good += (
            '\n[RuleGlow]\ntarget=MaterialM\n'
            'do=target.float._EmissionBrightness = max(0, $efmi_glow)\n'
        )
        with tempfile.TemporaryDirectory() as td:
            result = analyze.check_ini_rules(_pkg(td, good))
        self.assertEqual(result['status'], 'ok', result)

    def test_hair_brow_and_dissolve_slots_are_not_cross_kind(self):
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td)
            (pkg / 'textures').mkdir()
            (pkg / 'textures' / 'mask.dds').write_bytes(b'DDS ' + b'\x00' * 124)
            sections = {
                'TextureMask': {'dds': 'textures/mask.dds', 'linear': 'false'},
                'MaterialM': {
                    'texture._BaseMap': 'TextureMask',
                    'texture._HairBrowMask': 'TextureMask',
                    'texture._DissolveTex': 'TextureMask',
                },
            }
            export = {
                'textures': [{'section': 'TextureMask', 'dds': 'textures/mask.dds',
                              'source_asset': ''}],
                'ini': {'sections': sections},
            }
            with mock.patch(
                'studio.pipeline.efmi.texture_heuristics.'
                'TextureKindInference.sample_dds_rgb_stats',
                return_value=None,
            ):
                result = analyze.check_textures(
                    pkg, export, {'parsed': None, 'mod_dir': None}
                )
        self.assertEqual(result['cross_kind_bindings'], [])


if __name__ == '__main__':
    unittest.main()
