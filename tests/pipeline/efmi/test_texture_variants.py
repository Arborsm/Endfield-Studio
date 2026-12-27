import re
import tempfile
from pathlib import Path
import unittest

from studio.pipeline.efmi.texture_variants import (
    _build_material_envelope,
    _read_material_envelope,
    apply_texture_variants,
    repair_hair_materials,
    repair_material_clone_files,
)


def _write_material(path: Path, section: str, source_path: str, source_asset: str) -> None:
    payload = (b'format=EFFMAT\nversion=1\noverrides=true\n'
               + f'source={source_path}\nname={source_asset}\nrender_queue=2000\n'.encode())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_build_material_envelope(
        ['EFF_AUTHOR_MATERIAL_EDITS/1', section, f'materials/{path.name}',
         source_path, source_asset], payload))


class TextureVariantTests(unittest.TestCase):
    def test_materials_and_parts_are_cloned_per_value(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mod_root = root / 'mod'
            (mod_root / 'Textures').mkdir(parents=True)
            (mod_root / 'Textures' / 'a.dds').write_bytes(b'A')
            (mod_root / 'Textures' / 'b.dds').write_bytes(b'B')
            official = root / 'official'
            (official / 'materials').mkdir(parents=True)
            (official / 'materials' / 'M_test.mat').write_text(
                'format=EFFMAT\nname=M_test\ntexture._BaseMap=TextureT_test_D_0\n', encoding='utf-8')
            (official / 'mod.ini').write_text(
                '[TextureT_test_D_0]\npath=textures/T_test_D.png\n'
                'source=assets/test/t_test_d.tga\nname=T_test_D\nlinear=false\n', encoding='utf-8')
            package = root / 'package'
            (package / 'textures').mkdir(parents=True)
            (package / 'mod.ini').write_text(
                '[Mod]\nformat=3\nid=Test\n\n[Constants]\npersist $switch=0\n\n'
                '[ReplaceT]target.asset=T\nparts=PartA\n\n'
                '[MaterialM_test]\npath=materials/M_test.effres\nsource.asset=M_test\n\n'
                '[PartPartA]\nmesh=MeshA\nvisible=1\nmaterial=MaterialM_test\nmaterial_slot=0\n\n'
                '[MeshA]\npath=meshes/A.effres\n', encoding='utf-8')
            variants = [{
                'section': 'TextureT_test_D_0', 'variable': '$tint', 'key': 'ctrl 1',
                'values': [0, 1], 'default': 0,
                'choices': {'0': 'Textures/a.dds', '1': 'Textures/b.dds'},
            }]
            reports = apply_texture_variants(package, variants, official, mod_root)
            self.assertEqual(len(reports), 1)
            text = (package / 'mod.ini').read_text(encoding='utf-8')
            self.assertIn('texture._BaseMap=Texturea', text)
            self.assertIn('source.path=assets/test/t_test_d.tga', text)
            self.assertIn('source.asset=T_test_D', text)
            self.assertIn('texture._BaseMap=Textureb', text)
            self.assertIn('$switch_2 == 1', text)
            self.assertIn('$switch_2 == 0', text)
            self.assertIn('label=tint', text)
            self.assertTrue((package / 'textures' / 'a.dds').is_file())
            self.assertTrue((package / 'textures' / 'b.dds').is_file())



    def test_clone_names_stay_unique_for_long_part_names(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mod_root = root / 'mod'
            (mod_root / 'Textures').mkdir(parents=True)
            (mod_root / 'Textures' / 'a.dds').write_bytes(b'A')
            (mod_root / 'Textures' / 'b.dds').write_bytes(b'B')
            official = root / 'official'
            (official / 'materials').mkdir(parents=True)
            (official / 'materials' / 'M_test.mat').write_text(
                'format=EFFMAT\nname=M_test\ntexture._BaseMap=TextureT_test_D_0\n', encoding='utf-8')
            (official / 'mod.ini').write_text(
                '[TextureT_test_D_0]\npath=textures/T_test_D.png\n'
                'source=assets/test/t_test_d.tga\nname=T_test_D\nlinear=false\n', encoding='utf-8')
            package = root / 'package'
            (package / 'textures').mkdir(parents=True)
            prefix = 'Part' + 'A' * 58
            names = [prefix + 'x', prefix + 'y']
            sections = ['[Mod]\nformat=3\nid=Test\n', '[Constants]\npersist $switch=0\n',
                        f'[ReplaceT]\ntarget.asset=T\nparts={names[0]},{names[1]}\n',
                        '[MaterialM_test]\npath=materials/M_test.effres\nsource.asset=M_test\n']
            for name in names:
                sections.append(f'[{name}]\nmesh=MeshA\nvisible=1\n'
                                f'material=MaterialM_test\nmaterial_slot=0\n')
            sections.append('[MeshA]\npath=meshes/A.effres\n')
            (package / 'mod.ini').write_text('\n'.join(sections), encoding='utf-8')
            variants = [{
                'section': 'TextureT_test_D_0', 'variable': '$tint', 'key': 'ctrl 1',
                'values': [0, 1], 'default': 0,
                'choices': {'0': 'Textures/a.dds', '1': 'Textures/b.dds'},
            }]
            apply_texture_variants(package, variants, official, mod_root)
            text = (package / 'mod.ini').read_text(encoding='utf-8')
            section_names = __import__('re').findall(r'(?m)^\[([^\]]+)\]$', text)
            self.assertEqual(len(section_names), len(set(section_names)), 'duplicate section names')
            parts_line = next(line for line in text.splitlines()
                              if line.startswith('parts='))
            for part in parts_line.split('=', 1)[1].split(','):
                self.assertIn(f'[{part}]', text)

    def test_material_clones_get_their_own_author_resource(self):
        """EFF requires each Material section's file to embed that section id."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mod_root = root / 'mod'
            (mod_root / 'Textures').mkdir(parents=True)
            (mod_root / 'Textures' / 'a.dds').write_bytes(b'A')
            (mod_root / 'Textures' / 'b.dds').write_bytes(b'B')
            official = root / 'official'
            (official / 'materials').mkdir(parents=True)
            (official / 'materials' / 'M_test.mat').write_text(
                'format=EFFMAT\nname=M_test\ntexture._BaseMap=TextureT_test_D_0\n', encoding='utf-8')
            (official / 'mod.ini').write_text(
                '[TextureT_test_D_0]\npath=textures/T_test_D.png\n'
                'source=assets/test/t_test_d.tga\nname=T_test_D\nlinear=false\n', encoding='utf-8')
            package = root / 'package'
            (package / 'textures').mkdir(parents=True)
            (package / 'materials').mkdir(parents=True)
            _write_material(package / 'materials' / 'M_test.effres', 'MaterialM_test',
                            'assets/test/m.mat', 'M_test')
            (package / 'mod.ini').write_text(
                '[Mod]\nformat=3\nid=Test\n\n[Constants]\npersist $switch=0\n\n'
                '[ReplaceT]target.asset=T\nparts=PartA\n\n'
                '[MaterialM_test]\npath=materials/M_test.effres\n'
                'source.path=assets/test/m.mat\nsource.asset=M_test\n\n'
                '[PartPartA]\nmesh=MeshA\nvisible=1\nmaterial=MaterialM_test\nmaterial_slot=0\n\n'
                '[MeshA]\npath=meshes/A.effres\n', encoding='utf-8')
            variants = [{
                'section': 'TextureT_test_D_0', 'variable': '$tint', 'key': 'ctrl 1',
                'values': [0, 1], 'default': 0,
                'choices': {'0': 'Textures/a.dds', '1': 'Textures/b.dds'},
            }]
            apply_texture_variants(package, variants, official, mod_root)
            text = (package / 'mod.ini').read_text(encoding='utf-8')
            for clone in ('MaterialM_test__tint0', 'MaterialM_test__tint1'):
                self.assertIn(f'[{clone}]', text)
                match = re.search(r'^\[' + re.escape(clone) + r'\]\n(.*?)(?=^\[|\Z)',
                                  text, re.M | re.S)
                self.assertIsNotNone(match)
                rel = next(line.split('=', 1)[1] for line in match.group(1).splitlines()
                           if line.startswith('path='))
                decoded = _read_material_envelope((package / rel).read_bytes())
                self.assertIsNotNone(decoded)
                self.assertEqual(decoded[0][1], clone)
                self.assertEqual(decoded[0][3], 'assets/test/m.mat')

    def test_repair_hair_materials_clamps_brow_mask_and_drops_line_map(self):
        with tempfile.TemporaryDirectory() as td:
            package = Path(td) / 'package'
            (package / 'materials').mkdir(parents=True)
            _write_material(package / 'materials' / 'M_hair.effres', 'MaterialM_hair',
                            'assets/test/hair.mat', 'M_hair')
            _write_material(package / 'materials' / 'M_cloth.effres', 'MaterialM_cloth',
                            'assets/test/cloth.mat', 'M_cloth')
            (package / 'mod.ini').write_text(
                '[Mod]\nformat=3\nid=Test\n'
                '[MaterialM_hair]\npath=materials/M_hair.effres\n'
                'source.path=assets/test/hair.mat\nsource.asset=M_hair\n'
                'texture._HairBrowMask=TextureBrow\n'
                'texture._LineMap=TextureLine\n'
                '[MaterialM_cloth]\npath=materials/M_cloth.effres\n'
                'source.path=assets/test/cloth.mat\nsource.asset=M_cloth\n'
                'texture._LineMap=TextureLine\n', encoding='utf-8')
            result = repair_hair_materials(package)
            self.assertEqual(result, {'sections': 1, 'materials': 1})
            text = (package / 'mod.ini').read_text(encoding='utf-8')
            hair_section = text.split('[MaterialM_hair]', 1)[1].split('[MaterialM_cloth]', 1)[0]
            cloth_section = text.split('[MaterialM_cloth]', 1)[1]
            self.assertIn('texture._HairBrowMask=TextureBrow', hair_section)
            self.assertNotIn('texture._LineMap=', hair_section)
            self.assertIn('texture._LineMap=TextureLine', cloth_section)
            decoded = _read_material_envelope(
                (package / 'materials' / 'M_hair.effres').read_bytes())
            self.assertIsNotNone(decoded)
            self.assertIn('float._HairBrowMaskThreshold=0.0', decoded[1].decode('utf-8'))
            self.assertEqual(repair_hair_materials(package), {'sections': 0, 'materials': 0})

    def test_repair_hair_materials_clamps_inherited_brow_mask(self):
        with tempfile.TemporaryDirectory() as td:
            package = Path(td) / 'package'
            (package / 'materials').mkdir(parents=True)
            payload = (
                b'format=EFFMAT\nversion=1\noverrides=true\n'
                b'source=assets/test/hair.mat\nname=M_hair\nrender_queue=2000\n'
                b'float._HairBrowMaskThreshold=0.5\n'
                b';EFF_MATERIAL_IMPORT={"texture._HairBrowMask":"mask"}\n'
            )
            (package / 'materials' / 'M_hair_base.effres').write_bytes(
                _build_material_envelope(
                    ['EFF_AUTHOR_MATERIAL_EDITS/1', 'MaterialM_hair_base',
                     'materials/M_hair_base.effres', 'assets/test/hair.mat', 'M_hair'],
                    payload,
                )
            )
            (package / 'materials' / 'M_cloth.effres').write_bytes(
                _build_material_envelope(
                    ['EFF_AUTHOR_MATERIAL_EDITS/1', 'MaterialM_cloth',
                     'materials/M_cloth.effres', 'assets/test/cloth.mat', 'M_cloth'],
                    b'format=EFFMAT\nversion=1\nsource=assets/test/cloth.mat\nname=M_cloth\n',
                )
            )
            (package / 'mod.ini').write_text(
                '[Mod]\nformat=3\nid=Test\n'
                '[MaterialM_hair_base]\npath=materials/M_hair_base.effres\n'
                'source.path=assets/test/hair.mat\nsource.asset=M_hair\n'
                'texture._BaseMap=TextureHair\n'
                '[MaterialM_cloth]\npath=materials/M_cloth.effres\n'
                'source.path=assets/test/cloth.mat\nsource.asset=M_cloth\n'
                'texture._BaseMap=TextureCloth\n', encoding='utf-8')
            result = repair_hair_materials(package)
            self.assertEqual(result, {'sections': 0, 'materials': 1})
            decoded = _read_material_envelope(
                (package / 'materials' / 'M_hair_base.effres').read_bytes())
            self.assertIsNotNone(decoded)
            self.assertIn('float._HairBrowMaskThreshold=0.0',
                          decoded[1].decode('utf-8'))
            cloth = _read_material_envelope(
                (package / 'materials' / 'M_cloth.effres').read_bytes())
            self.assertIsNotNone(cloth)
            self.assertNotIn('_HairBrowMaskThreshold', cloth[1].decode('utf-8'))

    def test_repair_material_clone_files_for_existing_package(self):
        with tempfile.TemporaryDirectory() as td:
            package = Path(td) / 'package'
            (package / 'materials').mkdir(parents=True)
            _write_material(package / 'materials' / 'M_test.effres', 'MaterialM_test',
                            'assets/test/m.mat', 'M_test')
            (package / 'mod.ini').write_text(
                '[Mod]\nformat=3\nid=Test\n'
                '[MaterialM_test]\npath=materials/M_test.effres\n'
                'source.path=assets/test/m.mat\nsource.asset=M_test\n'
                '[MaterialM_test__tint1]\npath=materials/M_test.effres\n'
                'source.path=assets/test/m.mat\nsource.asset=M_test\n', encoding='utf-8')
            self.assertEqual(repair_material_clone_files(package), 1)
            text = (package / 'mod.ini').read_text(encoding='utf-8')
            self.assertIn('materials/MaterialM_test__tint1.effres', text)
            decoded = _read_material_envelope(
                (package / 'materials' / 'MaterialM_test__tint1.effres').read_bytes())
            self.assertIsNotNone(decoded)
            self.assertEqual(decoded[0][1], 'MaterialM_test__tint1')

    def test_repair_material_clone_files_works_on_disabled_package(self):
        with tempfile.TemporaryDirectory() as td:
            package = Path(td) / 'package'
            (package / 'materials').mkdir(parents=True)
            _write_material(package / 'materials' / 'M_test.effres', 'MaterialM_test',
                            'assets/test/m.mat', 'M_test')
            (package / 'mod.ini.off').write_text(
                '[Mod]\nformat=3\nid=Test\n'
                '[MaterialM_test]\npath=materials/M_test.effres\n'
                'source.path=assets/test/m.mat\nsource.asset=M_test\n'
                '[MaterialM_test__tint1]\npath=materials/M_test.effres\n'
                'source.path=assets/test/m.mat\nsource.asset=M_test\n', encoding='utf-8')
            self.assertEqual(repair_material_clone_files(package), 1)
            text = (package / 'mod.ini.off').read_text(encoding='utf-8')
            self.assertIn('materials/MaterialM_test__tint1.effres', text)
            decoded = _read_material_envelope(
                (package / 'materials' / 'MaterialM_test__tint1.effres').read_bytes())
            self.assertIsNotNone(decoded)
            self.assertEqual(decoded[0][1], 'MaterialM_test__tint1')

if __name__ == '__main__':
    unittest.main()


class TextureVariantFallbackTests(unittest.TestCase):
    """A selector whose only non-vanilla branch is the default still switches."""

    def test_fallback_value_participates_in_the_switch(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mod_root = root / 'mod'
            (mod_root / 'Textures').mkdir(parents=True)
            (mod_root / 'Textures' / 'ink.dds').write_bytes(b'INK')
            (mod_root / 'Textures' / 'vanilla.dds').write_bytes(b'VAN')
            official = root / 'official'
            (official / 'materials').mkdir(parents=True)
            (official / 'materials' / 'M_test.mat').write_text(
                'format=EFFMAT\nname=M_test\ntexture._BaseMap=TextureT_test_D_0\n', encoding='utf-8')
            (official / 'mod.ini').write_text(
                '[TextureT_test_D_0]\npath=textures/T_test_D.png\n'
                'source=assets/test/t_test_d.tga\nname=T_test_D\nlinear=false\n', encoding='utf-8')
            package = root / 'package'
            (package / 'textures').mkdir(parents=True)
            (package / 'mod.ini').write_text(
                '[Mod]\nformat=3\nid=Test\n\n[Constants]\npersist $switch=0\n\n'
                '[ReplaceT]\ntarget.asset=T\nparts=PartA\n\n'
                '[MaterialM_test]\npath=materials/M_test.effres\nsource.asset=M_test\n\n'
                '[PartPartA]\nmesh=MeshA\nvisible=1\nmaterial=MaterialM_test\nmaterial_slot=0\n\n'
                '[MeshA]\npath=meshes/A.effres\n', encoding='utf-8')
            variants = [{
                'section': 'TextureT_test_D_0', 'variable': '$gb_head_hair',
                'key': 'NO_MODIFIERS 0', 'values': [0, 1], 'default': 1,
                'choices': {'1': 'Textures/ink.dds'},
                'fallback': 'Textures/vanilla.dds',
            }]
            reports = apply_texture_variants(package, variants, official, mod_root)
            self.assertEqual(len(reports), 1)
            text = (package / 'mod.ini').read_text(encoding='utf-8')
            self.assertIn('texture._BaseMap=Textureink', text)
            self.assertIn('texture._BaseMap=Texturevanilla', text)
            self.assertIn('$switch_2=1,0', text)  # cycle order keeps default first
            self.assertIn('visible=($switch_2 == 1)', text)
            self.assertIn('visible=($switch_2 == 0)', text)
            self.assertIn('persist $switch_2=1', text)

    def _parameter_mode(self, mod_header: str) -> tuple[str, str]:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mod_root = root / 'mod'
            (mod_root / 'Textures').mkdir(parents=True)
            (mod_root / 'Textures' / 'a.dds').write_bytes(b'A')
            (mod_root / 'Textures' / 'b.dds').write_bytes(b'B')
            official = root / 'official'
            (official / 'materials').mkdir(parents=True)
            (official / 'materials' / 'M_test.mat').write_text(
                'format=EFFMAT\nname=M_test\ntexture._BaseMap=TextureT_test_D_0\n', encoding='utf-8')
            (official / 'mod.ini').write_text(
                '[TextureT_test_D_0]\npath=textures/T_test_D.png\n'
                'source=assets/test/t_test_d.tga\nname=T_test_D\nlinear=false\n', encoding='utf-8')
            package = root / 'package'
            package.mkdir()
            (package / 'mod.ini').write_text(
                mod_header
                + '[Constants]\npersist $switch_2=0\n\n'
                + '[ReplaceT]target.asset=T\nparts=PartA\n\n'
                + '[MaterialM_test]\npath=materials/M_test.effres\nsource.asset=M_test\n\n'
                + '[PartPartA]\nmesh=MeshA\nvisible=1\nmaterial=MaterialM_test\nmaterial_slot=0\n\n'
                + '[MeshA]\npath=meshes/A.effres\n',
                encoding='utf-8')
            variants = [{
                'section': 'TextureT_test_D_0', 'variable': '$tint', 'key': 'F2',
                'values': [0, 1], 'default': 0,
                'choices': {'0': 'Textures/a.dds', '1': 'Textures/b.dds'},
            }]
            reports = apply_texture_variants(package, variants, official, mod_root)
            self.assertEqual(len(reports), 1, reports)
            text = (package / 'mod.ini').read_text(encoding='utf-8')
            return text, reports[0]['switch']

    def test_parameter_sections_follow_numeric_script_version(self):
        # Any script version >= 1 reads [Parameter_*]; older/absent/garbage uses Constants.
        for header, expects_parameter in (
            ('[Mod]\nformat=3\nid=Test\ncontrols=ini\nscript_version=1\n\n', True),
            ('[Mod]\nformat=3\nid=Test\ncontrols=ini\nscript_version=4\n\n', True),
            ('[Mod]\nformat=3\nid=Test\ncontrols=ini\nscript_version=0\n\n', False),
            ('[Mod]\nformat=3\nid=Test\ncontrols=ini\n', False),
            ('[Mod]\nformat=3\nid=Test\ncontrols=ini\nscript_version=yes\n\n', False),
        ):
            with self.subTest(header=header.replace('\n', '|')):
                text, switch = self._parameter_mode(header)
                # The new switch is declared either as a [Parameter_*] section or
                # as a Constants persist line, never both and never neither.
                in_parameter = f'[Parameter_{switch.lstrip("$")}]' in text
                in_constants = f'persist {switch}=0' in text
                self.assertEqual(in_parameter, expects_parameter)
                self.assertEqual(in_constants, not expects_parameter)

    def test_ini_v2_export_gets_persisted_parameter_not_constants(self):
        # mod.ini as EFF_Blender 0.50.43 exports it: script_version=2 + assembly_version=1.
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mod_root = root / 'mod'
            (mod_root / 'Textures').mkdir(parents=True)
            (mod_root / 'Textures' / 'a.dds').write_bytes(b'A')
            (mod_root / 'Textures' / 'b.dds').write_bytes(b'B')
            official = root / 'official'
            (official / 'materials').mkdir(parents=True)
            (official / 'materials' / 'M_test.mat').write_text(
                'format=EFFMAT\nname=M_test\ntexture._BaseMap=TextureT_test_D_0\n', encoding='utf-8')
            (official / 'mod.ini').write_text(
                '[TextureT_test_D_0]\npath=textures/T_test_D.png\n'
                'source=assets/test/t_test_d.tga\nname=T_test_D\nlinear=false\n', encoding='utf-8')
            package = root / 'package'
            (package / 'textures').mkdir(parents=True)
            (package / 'mod.ini').write_text(
                '[Mod]\nformat=3\nid=Test\ncontrols=ini\nassembly_version=1\nscript_version=2\n\n'
                '[Constants]\npersist $color=1\n\n'
                '[Parameter_color]\nvariable=$color\ntype=int\ndefault=1\nmin=0\nmax=1\npersist=true\n\n'
                '[KeySwitch1]\nkey=F1\ntype=cycle\n$color=1,0\nlabel=Color\n\n'
                '[ReplaceT]target.asset=T\nparts=PartA\n\n'
                '[MaterialM_test]\npath=materials/M_test.effres\nsource.asset=M_test\n\n'
                '[PartPartA]\nmesh=MeshA\nvisible=1\nmaterial=MaterialM_test\nmaterial_slot=0\n\n'
                '[MeshA]\npath=meshes/A.effres\n', encoding='utf-8')
            variants = [{
                'section': 'TextureT_test_D_0', 'variable': '$tint', 'key': 'F2',
                'values': [0, 1], 'default': 0,
                'choices': {'0': 'Textures/a.dds', '1': 'Textures/b.dds'},
            }]
            self.assertEqual(len(apply_texture_variants(package, variants, official, mod_root)), 1)
            text = (package / 'mod.ini').read_text(encoding='utf-8')
            self.assertIn('[Parameter_switch_2]\nvariable=$switch_2\ntype=int\ndefault=0\nmin=0\nmax=1\npersist=true\n', text)
            self.assertNotIn('persist $switch_2', text)
            # The pre-existing declaration the plugin wrote is left untouched.
            self.assertIn('[Constants]\npersist $color=1\n', text)
            self.assertIn('[Parameter_color]\nvariable=$color\ntype=int\ndefault=1\nmin=0\nmax=1\npersist=true\n', text)
            self.assertIn('assembly_version=1\nscript_version=2', text)
