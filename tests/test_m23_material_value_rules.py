"""M23 A3: RabbitFX brightness/HSV, EFMITTL slider and generated v2 rules."""
from __future__ import annotations

import contextlib
import hashlib
import io
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from studio.cli.analyze import check_ini_rules
from studio.pipeline.adapters import AdapterContext, decide_materials
from studio.pipeline.efmi.ini_rules import apply_ini_rules
from studio.pipeline.efmi.material_decisions import (
    EmissionDecision,
    MaterialDecision,
    MaterialParamRule,
    serialize_material_decision,
)
from studio.pipeline.efmi.parser import parse_mod


def _write_emission_mod(root: Path, body: str, *, defaults: str = '') -> Path:
    root.mkdir(parents=True)
    (root / 'Textures').mkdir()
    for name in ('base.dds', 'glow.dds', 'mask.dds'):
        (root / 'Textures' / name).write_bytes(b'DDS ' + b'\x00' * 124)
    (root / 'mod.ini').write_text(
        '[Constants]\n'
        'global $object_guid = 1\n'
        + defaults +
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
        'Resource\\RabbitFX\\Diffuse = ref Resource_Base\n'
        + body +
        '\n'
        'drawindexed = 6, 0, 0\n'
        '\n'
        '[Resource_IB]\nformat = DXGI_FORMAT_R16_UINT\nstride = 6\nfilename = Meshes/ib.buf\n\n'
        '[Resource_VB0]\nstride = 40\nfilename = Meshes/vb0.buf\n\n'
        '[Resource_Base]\nfilename = Textures/base.dds\n\n'
        '[Resource_Glow]\nfilename = Textures/glow.dds\n',
        encoding='utf-8',
    )
    return root


def _decisions(root: Path) -> dict:
    with contextlib.redirect_stdout(io.StringIO()):
        parsed = parse_mod(root)
        return decide_materials(AdapterContext(
            mod_root=root, package=None, official_package=None, parsed=parsed,
        ))


ARCANE_TOGGLE = (
    'if $glowkey == 0\n'
    '$\\RabbitFX\\brightness = 10\n'
    'Resource\\RabbitFX\\Glowmap = ref Resource_Glow\n'
    'else\n'
    '$\\RabbitFX\\brightness = 0\n'
    'Resource\\RabbitFX\\Glowmap = ref null\n'
    'endif\n'
    'run = CommandList\\RabbitFX\\Run\n'
)

SERENA_TOGGLE = (
    'if $glowToggle == 0\n'
    'Resource\\RabbitFX\\GlowMap = ref Resource_Glow\n'
    'endif\n'
    '$\\RabbitFX\\brightness = 50\n'
    'run = CommandList\\RabbitFX\\Run\n'
)

SLIDER = (
    'if $SiMD1_Val_A > 0\n'
    'Resource\\RabbitFX\\GlowMap = ref Resource_Glow\n'
    '$\\RabbitFX\\brightness = $SiMD1_Val_A\n'
    'endif\n'
    'run = CommandList\\RabbitFX\\Run\n'
)

STATIC = (
    'Resource\\RabbitFX\\GlowMap = ref Resource_Glow\n'
    '$\\RabbitFX\\brightness = 50\n'
    'run = CommandList\\RabbitFX\\Run\n'
)


class RabbitFxEmissionTests(unittest.TestCase):
    def test_arcane_if_else_toggle(self):
        with tempfile.TemporaryDirectory() as td:
            root = _write_emission_mod(
                Path(td) / 'mod', ARCANE_TOGGLE,
                defaults='global persist $glowkey = 0\n',
            )
            decision = _decisions(root)[(0, 0)]
        emission = decision.emission
        self.assertIsNotNone(emission)
        self.assertEqual(emission.kind, 'toggle')
        self.assertEqual(emission.variable, '$glowkey')
        self.assertEqual((emission.on_value, emission.brightness), (0.0, 10.0))
        self.assertEqual(emission.off_brightness, 0.0)
        self.assertEqual(decision.textures.get('Emissive'), 'Resource_Glow')

    def test_serena_single_branch_with_static_50(self):
        with tempfile.TemporaryDirectory() as td:
            root = _write_emission_mod(
                Path(td) / 'mod', SERENA_TOGGLE,
                defaults='global persist $glowToggle = 0\n',
            )
            decision = _decisions(root)[(0, 0)]
        emission = decision.emission
        self.assertEqual(
            (emission.kind, emission.variable, emission.on_value,
             emission.brightness, emission.off_brightness),
            ('toggle', '$glowToggle', 0.0, 50.0, 0.0),
        )

    def test_nom_slider_follows_the_variable(self):
        with tempfile.TemporaryDirectory() as td:
            root = _write_emission_mod(
                Path(td) / 'mod', SLIDER,
                defaults='global persist $SiMD1_Val_A = 0\n',
            )
            decision = _decisions(root)[(0, 0)]
        emission = decision.emission
        self.assertEqual(emission.kind, 'slider')
        self.assertEqual(emission.variable, '$SiMD1_Val_A')
        self.assertEqual(emission.min_value, 0.0)
        self.assertEqual(emission.max_value, 100.0)

    def test_neurolink_static_brightness(self):
        with tempfile.TemporaryDirectory() as td:
            root = _write_emission_mod(Path(td) / 'mod', STATIC)
            decision = _decisions(root)[(0, 0)]
        self.assertEqual(decision.emission.kind, 'static')
        self.assertEqual(decision.emission.brightness, 50.0)

    def test_static_hsv_is_scanned(self):
        with tempfile.TemporaryDirectory() as td:
            root = _write_emission_mod(
                Path(td) / 'mod',
                STATIC + '$\\RabbitFX\\h = 120\n$\\RabbitFX\\s = 100\n$\\RabbitFX\\v = 100\n',
            )
            decision = _decisions(root)[(0, 0)]
        self.assertTrue(decision.emission.has_hsv)
        self.assertEqual(
            (decision.emission.hue, decision.emission.saturation,
             decision.emission.value),
            (120.0, 100.0, 100.0),
        )


def _package(td: str, extra_sections: str = '') -> tuple[Path, Path]:
    root = Path(td) / 'modname'
    root.mkdir(parents=True, exist_ok=True)
    pkg = Path(td) / 'pkg'
    pkg.mkdir()
    (pkg / 'materials').mkdir()
    (pkg / 'meshes').mkdir()
    for rel in ('materials/m1.effres', 'materials/m2.effres', 'meshes/m1.effres'):
        (pkg / rel).write_bytes(b'not-a-real-effres')
    (pkg / 'mod.ini').write_text(
        '[Mod]\nformat=3\nid=Pkg\ncontrols=ini\nscript_version=2\n\n'
        '[TextureG]\ndds=textures/g.dds\n\n'
        '[TextureB]\ndds=textures/b.dds\n\n'
        '[MaterialM1]\npath=materials/m1.effres\ntexture._EmissionMap=TextureG\n'
        'texture._BaseMap=TextureB\n\n'
        '[MaterialM2]\npath=materials/m2.effres\ntexture._BaseMap=TextureB\n\n'
        '[PartP1]\nmesh=Mesh1\nmaterial=MaterialM1\n\n'
        '[Mesh1]\npath=meshes/m1.effres\n'
        + extra_sections,
        encoding='utf-8',
    )
    return pkg, root


def _report(decision: MaterialDecision, exported: str = 'DM1') -> dict:
    return {
        'exported_material': exported,
        'material_decision': serialize_material_decision(decision),
    }


class InlineRuleWriterTests(unittest.TestCase):
    def test_toggle_rule_parameter_ui_and_script_version_2(self):
        with tempfile.TemporaryDirectory() as td:
            pkg, root = _package(td)
            decision = MaterialDecision(
                0, 0, 'rabbitfx_textures', {},
                emission=EmissionDecision(
                    kind='toggle', variable='$glowkey', on_value=0.0,
                    brightness=10.0, off_brightness=0.0,
                ),
            )
            report = apply_ini_rules(
                pkg, mod_root=root,
                material_reports=[
                    _report(decision, 'DM1'),
                    _report(decision, 'DM1_dup'),  # same target/prop: one writer
                ],
                material_ids={
                    'DM1': 'MaterialM1', 'DM1_dup': 'MaterialM1',
                },
            )
            text = (pkg / 'mod.ini').read_text(encoding='utf-8')
            checked = check_ini_rules(pkg)
        self.assertEqual(report['script_version'], 2)
        self.assertIn('script_version=2', text)
        self.assertEqual(text.count('target.float._EmissionBrightness'), 2)
        self.assertIn('if $efmi_glowkey == 0', text)
        self.assertIn('target.float._EmissionBrightness = 10', text)
        self.assertIn('target.float._EmissionBrightness = 0', text)
        self.assertIn('target=MaterialM1', text)
        self.assertIn('ui.type=slider', text)
        self.assertIn('[UIEfmiMaterialControls]', text)
        self.assertIn('parent=UIEfmiMaterialControls', text)
        self.assertEqual(checked['status'], 'ok', checked)

    def test_slider_rule_uses_max(self):
        with tempfile.TemporaryDirectory() as td:
            pkg, root = _package(td)
            decision = MaterialDecision(
                0, 0, 'rabbitfx_textures', {},
                emission=EmissionDecision(
                    kind='slider', variable='$SiMD1_Val_A', min_value=0.0,
                    max_value=100.0,
                ),
            )
            apply_ini_rules(
                pkg, mod_root=root,
                material_reports=[_report(decision, 'DM1')],
                material_ids={'DM1': 'MaterialM1'},
            )
            text = (pkg / 'mod.ini').read_text(encoding='utf-8')
        self.assertIn('do=target.float._EmissionBrightness = max(0, $efmi_simd1_val_a)', text)
        self.assertIn('max=100', text)

    def test_efmittl_alpha_slider_rule_and_variable_rename(self):
        with tempfile.TemporaryDirectory() as td:
            pkg, root = _package(td)
            decision = MaterialDecision(
                0, 0, 'efmittl_translucency', {},
                param_rules=(MaterialParamRule(
                    target_prop='_BaseColor', prop_kind='color', component='a',
                    variable='$gauze_op',
                    expr='clamp($gauze_op / 0.8, 0, 1)',
                    default=0.8, min_val=0.0, max_val=1.0,
                    ui_label='Opacity',
                ),),
            )
            report = apply_ini_rules(
                pkg, mod_root=root,
                material_reports=[_report(decision, 'DM1')],
                material_ids={'DM1': 'MaterialM1'},
            )
            text = (pkg / 'mod.ini').read_text(encoding='utf-8')
            checked = check_ini_rules(pkg)
        self.assertEqual(report['script_version'], 2)
        self.assertIn(
            'do=target.color._BaseColor.a = clamp($efmi_gauze_op / 0.8, 0, 1)',
            text,
        )
        self.assertIn('variable=$efmi_gauze_op', text)
        self.assertIn('default=0.8', text)
        self.assertIn('min=0', text)
        self.assertIn('max=1', text)
        self.assertEqual(checked['status'], 'ok', checked)

    def test_switch_variable_is_reused_when_exported(self):
        source = '$glowkey'
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / 'modname'
            root.mkdir()
            digest = hashlib.sha256(
                f'{root.name}\0{source}'.encode('utf-8')
            ).hexdigest()[:16]
            switch_var = f'$switch_{digest}'
            extra = (
                f'\n[Parameter_switch_{digest}]\nvariable={switch_var}\n'
                'type=int\ndefault=0\nmin=0\nmax=1\npersist=true\n'
            )
            pkg, _ = _package(td, extra)
            decision = MaterialDecision(
                0, 0, 'rabbitfx_textures', {},
                emission=EmissionDecision(
                    kind='toggle', variable=source, on_value=0.0,
                    brightness=10.0, off_brightness=0.0,
                ),
            )
            report = apply_ini_rules(
                pkg, mod_root=root,
                material_reports=[_report(decision, 'DM1')],
                material_ids={'DM1': 'MaterialM1'},
            )
            text = (pkg / 'mod.ini').read_text(encoding='utf-8')
        self.assertIn(f'if {switch_var} == 0', text)
        self.assertNotIn('$efmi_glowkey', text)
        self.assertNotIn('ParameterEfmi_glowkey', text)
        self.assertEqual(report['parameters'], [])

    def test_float_switch_index_is_not_reused_as_the_slider_value(self):
        source = '$gauze_op'
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / 'modname'
            root.mkdir()
            digest = hashlib.sha256(
                f'{root.name}\0{source}'.encode('utf-8')
            ).hexdigest()[:16]
            switch_var = f'$switch_{digest}'
            extra = (
                f'\n[Parameter_switch_{digest}]\nvariable={switch_var}\n'
                'type=int\ndefault=8\nmin=0\nmax=10\npersist=true\n'
            )
            pkg, _ = _package(td, extra)
            decision = MaterialDecision(
                0, 0, 'efmittl_translucency', {},
                param_rules=(MaterialParamRule(
                    target_prop='_BaseColor', prop_kind='color', component='a',
                    variable=source, expr=f'clamp({source} / 0.8, 0, 1)',
                    default=0.8, min_val=0.0, max_val=1.0,
                ),),
            )
            parsed = mock.Mock()
            parsed.defaults = {source: 0.8}
            parsed.key_swaps = {}
            report = apply_ini_rules(
                pkg, mod_root=root,
                material_reports=[_report(decision, 'DM1')],
                material_ids={'DM1': 'MaterialM1'},
                parsed=parsed,
            )
            text = (pkg / 'mod.ini').read_text(encoding='utf-8')
        self.assertIn('variable=$efmi_gauze_op', text)
        self.assertIn('clamp($efmi_gauze_op / 0.8, 0, 1)', text)
        self.assertNotIn(f'clamp({switch_var}', text)
        self.assertIn('ParameterEfmi_gauze_op', report['parameters'])

    def test_efmittl_decision_exposes_slider_fields_and_rule(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / 'mod'
            root.mkdir()
            (root / 'Textures').mkdir()
            (root / 'Textures' / 'mask.dds').write_bytes(b'DDS ' + b'\x00' * 124)
            (root / 'mod.ini').write_text(
                '[Constants]\n'
                'global $object_guid = 1\n'
                'global persist $gauze_op = 0.8\n'
                'global $gpos = 0\n'
                '\n'
                '[CommandListPanel]\n'
                'if $gpos < 0.3\n'
                '$gauze_op = 0.2\n'
                'elif $gpos < 0.6\n'
                '$gauze_op = 0.5\n'
                'else\n'
                '$gauze_op = 0.8\n'
                'endif\n'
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
                'ps-t0 = Resource_Base\n'
                'Resource\\EFMITTL\\Mask = ref Resource_Mask\n'
                '$\\EFMITTL\\alpha = $gauze_op * 10.2\n'
                '$\\EFMITTL\\count = 6\n'
                '$\\EFMITTL\\first = 0\n'
                'run = CommandList\\EFMITTL\\Draw\n'
                '\n'
                '[Resource_IB]\nformat = DXGI_FORMAT_R16_UINT\nstride = 6\nfilename = Meshes/ib.buf\n\n'
                '[Resource_VB0]\nstride = 40\nfilename = Meshes/vb0.buf\n\n'
                '[Resource_Base]\nfilename = Textures/mask.dds\n\n'
                '[Resource_Mask]\nfilename = Textures/mask.dds\n',
                encoding='utf-8',
            )
            decisions = _decisions(root)
        ttl = [d for d in decisions.values() if d.opacity is not None]
        self.assertTrue(ttl)
        opacity = ttl[0].opacity
        self.assertEqual(opacity.slider_var, '$gauze_op')
        self.assertEqual(
            (opacity.slider_min, opacity.slider_max, opacity.slider_default),
            (0.2, 0.8, 0.8),
        )
        self.assertTrue(ttl[0].param_rules)
        rule = ttl[0].param_rules[0]
        self.assertEqual(rule.variable, '$gauze_op')
        self.assertIn('clamp($gauze_op / 0.8, 0, 1)', rule.expr)

    def test_reused_switch_parameter_becomes_public_and_bool_key_uses_numeric_cycle(self):
        from studio.cli.analyze import check_ini_rules
        from studio.pipeline.efmi.ini_rules import apply_ini_rules
        from studio.pipeline.efmi.material_decisions import (
            EmissionDecision,
            MaterialDecision,
            MaterialParamRule,
        )

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / 'mod'
            root.mkdir()
            digest = hashlib.sha256(
                f'{root.name}\0$glowToggle'.encode('utf-8')
            ).hexdigest()[:16]
            switch_var = f'$switch_{digest}'
            pkg = Path(td) / 'pkg'
            (pkg / 'materials').mkdir(parents=True)
            (pkg / 'materials' / 'm.effres').write_bytes(b'effmat')
            (pkg / 'mod.ini').write_text(
                '[Mod]\nformat=3\nid=Pkg\ncontrols=ini\nscript_version=2\n\n'
                '[MaterialM]\npath=materials/m.effres\n\n'
                f'[KeySwitch1]\nkey=9\ntype=cycle\n{switch_var}=0,1\nlabel=glowToggle\n\n'
                f'[Parameter_switch_{digest}]\nvariable={switch_var}\n'
                'type=int\ndefault=0\nmin=0\nmax=1\npersist=true\n',
                encoding='utf-8',
            )
            decision = MaterialDecision(
                component_id=0,
                source_index=0,
                source='rabbitfx_textures',
                emission=EmissionDecision(
                    kind='toggle',
                    brightness=50.0,
                    off_brightness=0.0,
                    variable='$glowToggle',
                    on_value=0.0,
                ),
                param_rules=(
                    MaterialParamRule(
                        target_prop='_UseEmission',
                        prop_kind='float',
                        variable='$bool_flag',
                        expr='$bool_flag',
                        default=0.0,
                        min_val=0.0,
                        max_val=1.0,
                        is_bool=True,
                        ui_label='Bool Flag',
                        key_raw='F6',
                    ),
                ),
            )
            apply_ini_rules(
                pkg,
                mod_root=root,
                material_reports=[{
                    'exported_material': 'MatM',
                    'material_decision': decision.to_json(),
                }],
                material_ids={'MatM': 'MaterialM'},
            )
            text = (pkg / 'mod.ini').read_text(encoding='utf-8')
            checked = check_ini_rules(pkg)
        self.assertEqual(checked['status'], 'ok', checked)
        self.assertIn(
            f'[Parameter_switch_{digest}]\nvariable={switch_var}\n'
            'type=int\ndefault=0\nmin=0\nmax=1\npersist=true\npublic=true',
            text,
        )
        self.assertIn('$efmi_bool_flag=0,1', text)
        self.assertNotIn('false,true', text)


if __name__ == '__main__':
    unittest.main()
