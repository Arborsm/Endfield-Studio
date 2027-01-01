"""Exported Material and generated-texture names that follow content, not export order."""
import itertools
import json
import os
import re
import tempfile
import unittest
from pathlib import Path

import numpy as np

from studio.pipeline.blender.export.resource_ids import (
    _preload_texture_template_is_valid,
    least_texture_template_patch,
    local_path_identity,
    material_content_items,
    preload_texture_template_patch,
    stable_material_ids,
)
from studio.pipeline.blender.export.textures import bake_cutout_diffuse
from studio.pipeline.efmi.linear_dds import rgba8_unorm_dds

#: What the EFF public-INI pass strips from a section name before numbering it.
_PUBLIC_STRIPPED = re.compile(r'[0-9a-fA-F]{12,}')


def _no_files(_value: str) -> None:
    return None


class StableMaterialIdTests(unittest.TestCase):
    """Clones of one official material get ids from their content."""

    SECTION = 'MaterialM_actor_zhuangfy_cloth_01_1'

    def _rows(self) -> dict[str, tuple]:
        def row(base_map: str, users: list[str], section: str = self.SECTION):
            props = {'eiem_section': section, 'eiem_texture._BaseMap': base_map, 'efmi_note': 'x'}
            return (section, material_content_items(props, _no_files), users, False)

        return {
            # Blender names of the official material and its clones: the
            # `.001` repeats are in creation order.
            'MaterialM_actor_zhuangfy_cloth_01_1': row('body.dds', ['C0_a#0']),
            'MaterialM_actor_zhuangfy_cloth_01_1_CUTOUT': row('Cutout_1a2b3c4d5e.dds', ['C0_b#0']),
            'MaterialM_actor_zhuangfy_cloth_01_1_CUTOUT.001': row('Cutout_99ab3c4d5e.dds', ['C0_c#0']),
            'MaterialM_actor_zhuangfy_hair_01_7': row('hair.dds', ['C1_a#0'], 'MaterialM_actor_zhuangfy_hair_01_7'),
        }

    def test_shared_ids_follow_content_whatever_the_order(self):
        rows = self._rows()
        expected = stable_material_ids(rows)
        self.assertEqual(sorted(expected), sorted(rows)[:3])
        for export_id in expected.values():
            self.assertTrue(export_id.startswith(self.SECTION + '_'))
            self.assertIsNone(_PUBLIC_STRIPPED.search(export_id))
        self.assertEqual(len(set(expected.values())), 3)
        for order in itertools.permutations(rows):
            self.assertEqual(stable_material_ids({key: rows[key] for key in order}), expected)

    def test_an_id_no_other_material_shares_is_kept(self):
        self.assertNotIn('MaterialM_actor_zhuangfy_hair_01_7', stable_material_ids(self._rows()))

    def test_equal_content_is_told_apart_by_its_users(self):
        rows = self._rows()
        twin = rows['MaterialM_actor_zhuangfy_cloth_01_1_CUTOUT']
        rows['MaterialM_actor_zhuangfy_cloth_01_1_CUTOUT.002'] = (twin[0], twin[1], ['C0_z#0'], False)
        ids = stable_material_ids(rows)
        self.assertEqual(len(set(ids.values())), 4)

    def test_file_values_are_compared_by_their_bytes(self):
        digests = {'/work/a/body.dds': 'file:aa', '/other/b/body.dds': 'file:aa'}
        first = material_content_items({'eiem_texture._BaseMap': '/work/a/body.dds'}, digests.get)
        second = material_content_items({'eiem_texture._BaseMap': '/other/b/body.dds'}, digests.get)
        self.assertEqual(first, second)

    def test_where_the_official_package_lies_is_not_content(self):
        # The importer stores the official package's absolute directory in
        # `eiem_author_package` and each texture's absolute file path; two
        # caches of one package in different places give one set of ids.
        ids = []
        with tempfile.TemporaryDirectory() as tmp:
            for cache in ('repo/work/archive/milestones/m13-coord/official-cache', 'home/.cache/official'):
                package = Path(tmp) / cache / 'chr_0034_typhoea_postmodel.eff_1796151593971450400_v2'
                (package / 'textures').mkdir(parents=True)
                (package / 'textures' / 'body.png').write_bytes(b'pixels')
                rows = {}
                for suffix in ('', '_CUTOUT'):
                    props = {
                        'eiem_section': self.SECTION, 'eiem_author_package': str(package),
                        'eiem_texture._BaseMap': str(package / 'textures' / 'body.png'),
                        'eiem_float._AlphaClip': 0.5 if suffix else 0.0,
                        'eff_material_import': json.dumps({
                            'bindings': [{'previewSource': str(package)}],
                            'textures': {'_BaseMap': {'importedFile': str(package / 'textures' / 'body.png')}},
                        }),
                    }
                    items = material_content_items(
                        props, lambda value: local_path_identity(value, lambda path: path.read_bytes().hex()))
                    rows[self.SECTION + suffix] = (self.SECTION, items, [f'C0{suffix}#0'], False)
                ids.append(stable_material_ids(rows))
        self.assertEqual(ids[0], ids[1])
        self.assertEqual(len(set(ids[0].values())), 2)

    def test_only_absolute_paths_on_this_machine_are_replaced(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(local_path_identity(tmp, str), 'dir:' + Path(tmp).name)
            self.assertIsNone(local_path_identity(str(Path(tmp) / 'missing.dds'), str))
            self.assertIsNone(local_path_identity('MaterialM_actor_x_1', str))

    def test_a_relative_path_is_kept_as_written_even_when_it_exists(self):
        # Where a relative path points depends on the working directory the
        # export runs from; it is not a property of the material.
        with tempfile.TemporaryDirectory() as tmp:
            saved = os.getcwd()
            os.chdir(tmp)
            try:
                Path('body.dds').write_bytes(b'pixels')
                Path('textures').mkdir()
                self.assertIsNone(local_path_identity('body.dds', str))
                self.assertIsNone(local_path_identity('textures', str))
            finally:
                os.chdir(saved)
            # the same two names, absolute, are replaced
            self.assertEqual(local_path_identity(str(Path(tmp) / 'body.dds'), lambda path: 'aa'), 'file:aa')
            self.assertEqual(local_path_identity(str(Path(tmp) / 'textures'), str), 'dir:textures')

    def test_an_id_coming_from_a_blender_name_is_made_stable(self):
        # A material without ``eiem_section`` is named by the EFF exporter
        # after its Blender name, which may carry a creation-order ``.001``.
        lone = (self.SECTION + '_CV1', [], ['C0_x#0'], True)
        ids = stable_material_ids({'MaterialM_actor_zhuangfy_cloth_01_1_CV1': lone})
        export_id, = ids.values()
        self.assertTrue(export_id.startswith(self.SECTION + '_CV1_'))
        self.assertNotEqual(export_id, lone[0])

    def test_ids_differing_only_in_case_share_a_group(self):
        # The exporter compares ids case-folded: ``..._1`` and ``..._1_A`` are
        # two materials only when their content says so.
        upper = self.SECTION.upper()
        rows = {
            'MaterialM_actor_zhuangfy_cloth_01_1': (self.SECTION, material_content_items(
                {'eiem_section': self.SECTION, 'eiem_texture._BaseMap': 'body.dds'}, _no_files), ['C0_a#0'], False),
            'MaterialM_Actor_Zhuangfy_Cloth_01_1': (upper, material_content_items(
                {'eiem_section': upper, 'eiem_texture._BaseMap': 'other.dds'}, _no_files), ['C0_b#0'], False),
        }
        ids = stable_material_ids(rows)
        # one group, two materials of different content: both get an id of their own
        self.assertEqual(len(ids), 2)
        self.assertNotEqual(ids['MaterialM_actor_zhuangfy_cloth_01_1'].casefold(),
                            ids['MaterialM_Actor_Zhuangfy_Cloth_01_1'].casefold())

    def test_export_bookkeeping_is_not_content(self):
        # ``eiem_native_id`` is where this module stores its result; reading it
        # back would make a material's id depend on the id it already has.
        props = {'eiem_section': self.SECTION, 'eiem_native_id': self.SECTION + '_old', 'eiem_float._Cutoff': 0.5}
        with_id = material_content_items(props, _no_files)
        without_id = material_content_items({key: value for key, value in props.items() if key != 'eiem_native_id'}, _no_files)
        self.assertEqual(with_id, without_id)
        props['eff_tag'] = 'cutout'
        self.assertNotEqual(material_content_items(props, _no_files), with_id)


class _NativeExport:
    """The part of ``eiem_native_export`` the template patch wraps."""

    @staticmethod
    def collect_material(addon, source, mat, images, textures, temporary, encode, **kwargs):
        for tid, path, asset in mat:
            textures[tid] = {'id': tid, 'sourcePath': path, 'sourceAsset': asset}
        return {'id': 'm'}


class LeastTextureTemplateTests(unittest.TestCase):
    """An author image bound to several official materials keeps one template whatever the order."""

    #: Typhoeus Nya Tech C5/C6: one author DDS bound to `cloth_06` and to the
    #: `toppotential_01` effect material, whose native slots name different
    #: game textures.
    MATERIALS = (
        (('TextureCaf3edde_DiffuseMap', 'assets/fx/color/t_fx_color_601_c_d.png', 'T_fx_color_601_C_D'),),
        (('TextureCaf3edde_DiffuseMap', 'assets/fx/mask/t_fx_flow_332_m.png', 'T_fx_flow_332_M'),
         ('TextureOther', 'assets/fx/mask/t_fx_flow_1103_m.png', 'T_fx_flow_1103_M')),
        (('TextureCaf3edde_DiffuseMap', 'assets/actor/t_actor_typhoea_cloth_06_d.png', 'T_actor_typhoea_cloth_06_D'),),
    )

    def _collect(self, order) -> dict:
        native = _NativeExport()
        textures: dict = {}
        with least_texture_template_patch(native):
            for mat in order:
                native.collect_material(None, None, mat, {}, textures, 'tmp', None, mid='m')
        self.assertIs(native.collect_material, _NativeExport.collect_material)
        return textures

    def test_the_template_does_not_depend_on_the_material_order(self):
        expected = self._collect(self.MATERIALS)
        self.assertEqual(
            (expected['TextureCaf3edde_DiffuseMap']['sourcePath'],
             expected['TextureCaf3edde_DiffuseMap']['sourceAsset']),
            ('assets/actor/t_actor_typhoea_cloth_06_d.png', 'T_actor_typhoea_cloth_06_D'),
        )
        for order in itertools.permutations(self.MATERIALS):
            self.assertEqual(self._collect(order), expected)


class BakedTextureNameTests(unittest.TestCase):
    """A baked cutout texture is named after its inputs' bytes, not their path or time."""

    def test_cutout_bake_name_follows_the_pixels(self):
        pixels = np.zeros((4, 4, 4), dtype=np.uint8)
        pixels[..., 0] = 200
        pixels[..., 3] = 255
        mask = np.full((4, 4), 255, dtype=np.uint8)
        mask[:2] = 0
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            names = []
            for index, when in enumerate((1_000_000_000, 2_000_000_000)):
                base = root / f'copy{index}' / 'body.dds'
                base.parent.mkdir()
                base.write_bytes(rgba8_unorm_dds(pixels))
                os.utime(base, ns=(when, when))
                baked = bake_cutout_diffuse(base, mask, root / f'cache{index}', compress_bc7=False)
                names.append(baked.name)
            self.assertEqual(names[0], names[1])
            stem = Path(names[0]).stem
            self.assertRegex(stem, r'^Cutout_[0-9a-f]{10}$')
            # The EFF exporter keeps the stem: no run of 12 hex digits to strip.
            self.assertIsNone(_PUBLIC_STRIPPED.search(stem))


class PreloadTextureTemplateTests(unittest.TestCase):
    """Weapon EFFSOURCE packages embed Texture2Ds in the prefab's m_PreloadTable."""

    @staticmethod
    def _node(val):
        return type('_Node', (), {'data': val})()

    def _make_source(
        self,
        *,
        container_path: str = 'assets/beyond/dynamicassets/gameplay/prefabs/weapons/wpn_lance_0006.prefab',
        prefab_id: int = 100,
        tex_id: int = 200,
        tex_name: str = 'T_wpn_lance_0006_01_D',
        preload_ids: tuple[int, ...] = (100, 200),
        tex_dim: int = 2,
    ):
        node = self._node
        bundle_tree = node({
            'm_Container': node({
                'Array': node([
                    node({
                        'first': node(container_path),
                        'second': node({
                            'preloadIndex': node(0),
                            'preloadSize': node(len(preload_ids)),
                            'asset': node({'m_FileID': node(0), 'm_PathID': node(prefab_id)}),
                        }),
                    }),
                ]),
            }),
            'm_PreloadTable': node({
                'Array': node([
                    node({'m_FileID': node(0), 'm_PathID': node(pid)}) for pid in preload_ids
                ]),
            }),
        })
        tex_tree = node({
            'm_Name': node(tex_name),
            'm_PlatformBlob': node({'Array': node([])}),
            'm_ImageCount': node(1),
            'm_TextureDimension': node(tex_dim),
        })

        class _Serialized:
            objects = {1: {'classId': 142}, tex_id: {'classId': 28}}

            def tree(self, pid):
                return bundle_tree if pid == 1 else tex_tree

        class _Source:
            def file(self, _res):
                return _Serialized()

        resource = {
            'logicalPath': container_path,
            'name': tex_name,
            'native': {'classId': 28, 'pathId': tex_id},
        }
        return _Source(), resource

    def test_preload_validator_accepts_prefab_owned_texture2d(self):
        src, res = self._make_source()
        self.assertTrue(_preload_texture_template_is_valid(src, res))

    def test_preload_validator_rejects_unowned_or_non_2d_texture(self):
        src_unowned, res_unowned = self._make_source(preload_ids=(100, 999))
        self.assertFalse(_preload_texture_template_is_valid(src_unowned, res_unowned))
        src_cube, res_cube = self._make_source(tex_dim=4)
        self.assertFalse(_preload_texture_template_is_valid(src_cube, res_cube))

    def test_patch_falls_back_only_when_direct_template_is_absent(self):
        src, res = self._make_source()

        class _FakeFormat3:
            def _texture_template_identity_is_valid(self, _source, _resource):
                return False

            def resolve_templates(self, sources, rules, *, include_texture=False, additional=()):
                if include_texture:
                    if not self._texture_template_identity_is_valid(src, res):
                        raise ValueError('Texture2D author template is absent from EFFSOURCE')
                    return [{'kind': 'Texture2D', 'path': res['logicalPath'], 'asset': res['name']}]
                return []

        fake_f3 = _FakeFormat3()
        original_resolve = fake_f3.resolve_templates
        original_valid = fake_f3._texture_template_identity_is_valid

        class _FakeNative:
            def pack_modules(self):
                return {'author_format3': fake_f3}, 'eff_author_core.dll'

        with preload_texture_template_patch(_FakeNative()):
            rows = fake_f3.resolve_templates([src], [], include_texture=True)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]['asset'], 'T_wpn_lance_0006_01_D')

        self.assertEqual(fake_f3.resolve_templates, original_resolve)
        self.assertEqual(fake_f3._texture_template_identity_is_valid, original_valid)


if __name__ == '__main__':
    unittest.main()
