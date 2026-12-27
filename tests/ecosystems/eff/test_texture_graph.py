"""Focused tests for conservative Format-3 texture-graph analysis."""
from __future__ import annotations

import concurrent.futures
import struct
import tempfile
import unittest
from pathlib import Path

from studio.ecosystems.eff.texture_graph import analyze_graph
from studio.pipeline.efmi.vanilla_base import _read_ini, _Section
from tests.ecosystems.eff.test_texture_symmetry import _dds, _rgba


def _header_dds(path: Path, width: int = 512, height: int = 512) -> Path:
    """A header-only DDS row: enough for read_dds_info, never pixel-decoded."""
    path.parent.mkdir(parents=True, exist_ok=True)
    header = bytearray(148)
    header[:4] = b'DDS '
    struct.pack_into('<I', header, 4, 124)
    struct.pack_into('<I', header, 8, 0x1007)
    struct.pack_into('<IIIII', header, 12, height, width, 0, 0, 1)
    struct.pack_into('<I', header, 76, 32)
    struct.pack_into('<I4sI', header, 80, 4, b'DX10', 0)
    struct.pack_into('<I', header, 108, 0x1000)
    struct.pack_into('<5I', header, 128, 98, 3, 0, 1, 1)  # BC7_UNORM
    path.write_bytes(bytes(header) + b'\0' * 64)
    return path


def _mesh(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'not parsed by graph analysis')


def _material(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def _texture(section: str, rel: str, *extra: str) -> _Section:
    return _Section(section, [f'dds={rel}', *extra])


def _material_section(name: str, slot: str, texture: str, *extra: str) -> _Section:
    return _Section(name, [f'texture.{slot}={texture}', *extra])


def _minimal_format3_package(root: Path) -> None:
    (root / 'textures').mkdir(parents=True)
    (root / 'meshes').mkdir(parents=True)
    # Valid BC5 payload; the point is the graph, not the image.
    _dds(root / 'textures/a.dds', 256, 256, bytes(16) * 4096, fmt=83)
    (root / 'meshes/m.effres').write_bytes(b'not-parsed-by-graph-analysis')
    (root / 'mod.ini').write_text(
        '\n'.join([
            '[Mod]', 'format=3', 'id=test',
            '[TextureT]', 'dds=textures/a.dds',
            '[MaterialM]', 'texture._BaseMap=TextureT',
            '[MeshM]', 'path=meshes/m.effres',
            '[PartP]', 'mesh=MeshM', 'material=MaterialM',
            '[ReplaceR]', 'parts=PartP', 'target.path=res://x',
            'target.asset=body_lod0', 'lod.0.asset=body_lod0', '',
        ]),
        encoding='utf-8',
    )


class TextureGraphTests(unittest.TestCase):
    def test_visibility_budget_and_active_meshes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'textures').mkdir()
            a = _dds(root / 'textures/a.dds', 256, 256, _rgba([[11] * 256] * 256))
            b = _dds(root / 'textures/b.dds', 256, 256, _rgba([[22] * 256] * 256))
            c = _dds(root / 'textures/c.dds', 512, 512, _rgba([[33] * 512] * 512))
            d = _dds(root / 'textures/d.dds', 256, 256, _rgba([[44] * 256] * 256))
            for name in ('a', 'b', 'c', 'd'):
                _mesh(root / f'meshes/{name}.effres')
            (root / 'state.ini').write_text('[Values]\n$sw=1\n', encoding='utf-8')
            sections = [
                _Section('Mod', ['format=3', 'id=test']),
                _texture('TextureA', 'textures/a.dds'),
                _texture('TextureB', 'textures/b.dds'),
                _texture('TextureC', 'textures/c.dds'),
                _texture('TextureD', 'textures/d.dds'),
                _material_section('MaterialA', '_BaseMap', 'TextureA'),
                _material_section('MaterialB', '_BaseMap', 'TextureB'),
                _material_section('MaterialC', '_BaseMap', 'TextureC'),
                _material_section('MaterialD', '_BaseMap', 'TextureD'),
                _Section('MeshA', ['path=meshes/a.effres']),
                _Section('MeshB', ['path=meshes/b.effres']),
                _Section('MeshC', ['path=meshes/c.effres']),
                _Section('MeshD', ['path=meshes/d.effres']),
                _Section('PartA', ['mesh=MeshA', 'material=MaterialA', 'visible=1']),
                _Section('PartB', ['mesh=MeshB', 'material=MaterialB', 'visible=($sw == 0)']),
                _Section('PartC', ['mesh=MeshC', 'material=MaterialC', 'visible=($sw == 1)']),
                _Section('PartD', ['mesh=MeshD', 'material=MaterialD', 'visible=($sw == 0)']),
                _Section('KeySwitch1', ['$sw=0,1']),
            ]
            result = analyze_graph(root, sections)

            self.assertEqual(result['blocked'], {})
            self.assertEqual(result['atlasBlocked'], {})
            self.assertEqual(result['visibility']['meshes/a.effres'], 'always')
            self.assertEqual(
                result['visibility']['meshes/b.effres'],
                result['visibility']['meshes/d.effres'],
            )
            self.assertNotEqual(
                result['visibility']['meshes/b.effres'],
                result['visibility']['meshes/c.effres'],
            )
            self.assertEqual(
                result['activeMeshes'],
                {'meshes/a.effres', 'meshes/b.effres', 'meshes/d.effres'},
            )
            self.assertTrue(all(value == 'opaque' for value in result['family'].values()))
            self.assertFalse(result['budget']['conservative'])

            size_a, size_b, size_c, size_d = (
                path.stat().st_size for path in (a, b, c, d)
            )
            self.assertEqual(
                result['budget']['declaredBytes'], size_a + size_b + size_c + size_d
            )
            self.assertEqual(result['budget']['defaultBytes'], size_a + size_b + size_d)
            self.assertEqual(result['budget']['currentBytes'], size_a + size_c)
            self.assertEqual(result['budget']['worstBytes'], size_a + size_c)

    def test_guards_have_stable_reasons_and_atlas_is_superset(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for name in (
                'lut', 'transform', 'aniso', 'rule', 'alias', 'shared',
                'source', 'gapbase', 'closure', 'meshgap', 'native', 'mixedbase',
            ):
                _header_dds(root / f'textures/{name}.dds')
            _header_dds(root / 'textures/small.dds', 32, 32)
            _header_dds(root / 'textures/mixedbump.dds', 256, 256)
            for name in ('a', 'b'):
                _mesh(root / f'meshes/{name}.effres')
            # meshes/missing.effres stays absent on purpose.
            sections = [
                _Section('Mod', ['format=3', 'id=test']),
                _texture('TextureLut', 'textures/lut.dds'),
                _texture('TextureTransform', 'textures/transform.dds'),
                _texture('TextureAniso', 'textures/aniso.dds', 'aniso=8'),
                _texture('TextureRule', 'textures/rule.dds'),
                _texture('TextureMissing', 'textures/missing.dds'),
                _texture('TextureGapBase', 'textures/gapbase.dds'),
                _texture('TextureClosure', 'textures/closure.dds'),
                _texture('TextureAliasA', 'textures/alias.dds', 'linear=true'),
                _texture('TextureAliasB', 'textures/alias.dds', 'linear=false'),
                _texture('TextureShared', 'textures/shared.dds'),
                _texture('TextureSource', 'textures/source.dds', 'source.path=assets/source.tga'),
                _texture('TextureMeshGap', 'textures/meshgap.dds'),
                _texture('TextureSmall', 'textures/small.dds'),
                _texture('TextureNative', 'textures/native.dds', 'path=native/body.png'),
                _texture('TextureMixedBase', 'textures/mixedbase.dds'),
                _texture('TextureMixedBump', 'textures/mixedbump.dds'),
                _material_section('MaterialLut', '_ShadowLutTex', 'TextureLut'),
                _material_section(
                    'MaterialTransform', '_BaseMap', 'TextureTransform',
                    'texture_scale._BaseMap=1,1',
                ),
                _material_section('MaterialAniso', '_BaseMap', 'TextureAniso'),
                _material_section('MaterialRule', '_BaseMap', 'TextureRule'),
                _Section('MaterialMissing', [
                    'texture._BaseMap=TextureMissing',
                    'texture._BumpMap=TextureGapBase',
                    'texture._EmissionMap=TextureGone',
                ]),
                _Section('MaterialClosed', [
                    'texture._BaseMap=TextureMissing',
                    'texture._BumpMap=TextureClosure',
                ]),
                _material_section('MaterialAliasA', '_BaseMap', 'TextureAliasA'),
                _material_section('MaterialAliasB', '_BaseMap', 'TextureAliasB'),
                _material_section('MaterialSharedA', '_BaseMap', 'TextureShared'),
                _material_section('MaterialSharedB', '_BaseMap', 'TextureShared'),
                _material_section('MaterialSource', '_BaseMap', 'TextureSource'),
                _material_section('MaterialMeshGap', '_BaseMap', 'TextureMeshGap'),
                _material_section('MaterialSmall', '_BaseMap', 'TextureSmall'),
                _material_section('MaterialNative', '_BaseMap', 'TextureNative'),
                _Section('MaterialMixed', [
                    'texture._BaseMap=TextureMixedBase',
                    'texture._BumpMap=TextureMixedBump',
                ]),
                _Section('MeshA', ['path=meshes/a.effres']),
                _Section('MeshB', ['path=meshes/b.effres']),
                _Section('MeshMissing', ['path=meshes/missing.effres']),
                _Section('PartLut', ['mesh=MeshA', 'material=MaterialLut']),
                _Section('PartTransform', ['mesh=MeshA', 'material=MaterialTransform']),
                _Section('PartAniso', ['mesh=MeshA', 'material=MaterialAniso']),
                _Section('PartRule', ['mesh=MeshA', 'material=MaterialRule']),
                _Section('PartMissing', ['mesh=MeshA', 'material=MaterialMissing']),
                _Section('PartClosed', ['mesh=MeshA', 'material=MaterialClosed']),
                _Section('PartAliasA', ['mesh=MeshA', 'material=MaterialAliasA']),
                _Section('PartAliasB', ['mesh=MeshA', 'material=MaterialAliasB']),
                _Section('PartSharedA', ['mesh=MeshA', 'material=MaterialSharedA']),
                _Section('PartSharedB', ['mesh=MeshB', 'material=MaterialSharedB']),
                _Section('PartSource', ['mesh=MeshA', 'material=MaterialSource']),
                _Section('PartMeshGap', ['mesh=MeshMissing', 'material=MaterialMeshGap']),
                _Section('PartSmall', ['mesh=MeshA', 'material=MaterialSmall']),
                _Section('PartNative', ['mesh=MeshA', 'material=MaterialNative']),
                _Section('PartMixed', ['mesh=MeshA', 'material=MaterialMixed']),
                _Section('RuleTexture', ['target=MaterialRule',
                                         'do=target.texture._BaseMap = TextureRule']),
            ]
            result = analyze_graph(root, sections)

            self.assertEqual(result['blocked']['textures/lut.dds'], 'lut_slot')
            self.assertEqual(result['blocked']['textures/transform.dds'], 'texture_transform')
            self.assertEqual(result['blocked']['textures/aniso.dds'], 'custom_sampler')
            self.assertEqual(result['blocked']['textures/rule.dds'], 'unknown_consumer')
            self.assertEqual(result['blocked']['textures/missing.dds'], 'missing_texture')
            self.assertEqual(
                result['blocked']['textures/gapbase.dds'], 'unknown_texture_reference'
            )
            self.assertEqual(result['blocked']['textures/alias.dds'], 'mixed_linear_contexts')
            self.assertEqual(result['blocked']['textures/small.dds'], 'small_texture')
            self.assertEqual(result['blocked']['textures/native.dds'], 'native_texture_path')
            # source.path is provenance on normal exports; it is not a blocker.
            self.assertNotIn('textures/source.dds', result['blocked'])
            self.assertNotIn('textures/source.dds', result['atlasBlocked'])
            # Mixed dimensions are supported; they are not an atlas blocker.
            self.assertNotIn('textures/mixedbase.dds', result['blocked'])
            self.assertNotIn('textures/mixedbump.dds', result['blocked'])
            self.assertNotIn('textures/mixedbase.dds', result['atlasBlocked'])
            self.assertNotIn('textures/mixedbump.dds', result['atlasBlocked'])
            # Multiple mesh consumers are handled by joint layout/material
            # cloning, so a shared DDS is not blocked by itself.
            self.assertNotIn('textures/shared.dds', result['blocked'])
            self.assertNotIn('textures/shared.dds', result['atlasBlocked'])
            self.assertEqual(
                result['atlasBlocked']['textures/gapbase.dds'],
                'unknown_texture_reference',
            )
            self.assertEqual(
                result['atlasBlocked']['textures/closure.dds'], 'incomplete_uv_closure'
            )
            self.assertEqual(
                result['atlasBlocked']['textures/meshgap.dds'], 'incomplete_uv_closure'
            )
            # Atlas callers may use atlasBlocked alone: it is a superset.
            self.assertTrue(set(result['blocked']) <= set(result['atlasBlocked']))
            for rel in result['blocked']:
                self.assertIn(rel, result['atlasBlocked'])

    def test_uniform_textures_need_detailed_pixels_and_accept_exact_rows(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'textures').mkdir()
            constant = _dds(
                root / 'textures/constant.dds', 256, 256,
                _rgba([[7] * 256] * 256),
            )
            varying = _header_dds(root / 'textures/varying.dds', 256, 256)
            _mesh(root / 'meshes/a.effres')
            sections = [
                _Section('Mod', ['format=3']),
                _texture('TextureConstant', 'textures/constant.dds'),
                _texture('TextureVarying', 'textures/varying.dds'),
                _Section('MaterialM', [
                    'texture._BaseMap=TextureConstant',
                    'texture._BumpMap=TextureVarying',
                ]),
                _Section('MeshA', ['path=meshes/a.effres']),
                _Section('PartA', ['mesh=MeshA', 'material=MaterialM']),
            ]
            self.assertEqual(analyze_graph(root, sections)['constant'], set())
            detailed = analyze_graph(root, sections, detailed=True)
            self.assertEqual(detailed['constant'], {'textures/constant.dds'})
            precomputed = analyze_graph(
                root, sections, detailed=True,
                exact_rows=[
                    {'path': 'textures/varying.dds', 'constant': True},
                    {'path': 'textures/constant.dds', 'constant': False},
                ],
            )
            self.assertEqual(precomputed['constant'], {'textures/varying.dds'})
            self.assertGreater(constant.stat().st_size, varying.stat().st_size)

    def test_visibility_rules_family_and_face_protection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _header_dds(root / 'textures/cut.dds')
            _header_dds(root / 'textures/sheer.dds')
            _header_dds(root / 'textures/face_eye.dds')
            _material(root / 'materials/cut.effres',
                      'format=EFFMAT\n'
                      'float._EnableAlphaTest=1\n'
                      'float._AlphaClipThreshold=0.5\n')
            _material(root / 'materials/sheer.effres',
                      'format=EFFMAT\n'
                      'float._SurfaceType=1\n'
                      'float._DstBlend=10\n')
            for name in ('cut', 'sheer', 'rule', 'same1', 'same2'):
                _mesh(root / f'meshes/{name}.effres')
            sections = [
                _Section('Mod', ['format=3']),
                _texture('TextureCut', 'textures/cut.dds'),
                _texture('TextureSheer', 'textures/sheer.dds'),
                _texture('TextureFace', 'textures/face_eye.dds'),
                _Section('MaterialCut', [
                    'path=materials/cut.effres',
                    'texture._BaseMap=TextureCut',
                ]),
                _Section('MaterialSheer', [
                    'path=materials/sheer.effres',
                    'texture._BaseMap=TextureSheer',
                ]),
                _Section('MaterialFace', [
                    'path=materials/cut.effres',
                    'texture._BaseMap=TextureFace',
                ]),
                _Section('MeshCut', ['path=meshes/cut.effres']),
                _Section('MeshSheer', ['path=meshes/sheer.effres']),
                _Section('MeshRule', ['path=meshes/rule.effres']),
                _Section('MeshSame1', ['path=meshes/same1.effres']),
                _Section('MeshSame2', ['path=meshes/same2.effres']),
                _Section('PartCut', ['mesh=MeshCut', 'material=MaterialCut']),
                _Section('PartSheer', ['mesh=MeshSheer', 'material=MaterialSheer']),
                _Section('PartFace', ['mesh=MeshCut', 'material=MaterialFace']),
                _Section('PartRule', [
                    'mesh=MeshRule', 'material=MaterialCut',
                    'visible=($toggle == 1)',
                ]),
                _Section('PartSame1', [
                    'mesh=MeshSame1', 'material=MaterialCut',
                    'visible=($sw == 0)',
                ]),
                _Section('PartSame2', [
                    'mesh=MeshSame2', 'material=MaterialCut',
                    'visible=($sw == 0)',
                ]),
                _Section('KeySwitch1', ['$sw=0,1']),
                _Section('RuleVisible', [
                    'target=PartRule',
                    'when=game.in_world',
                    'do=target.visible = $toggle == 1',
                ]),
            ]
            result = analyze_graph(root, sections)

            self.assertEqual(result['family']['meshes/cut.effres'], 'cutout')
            self.assertEqual(result['family']['meshes/sheer.effres'], 'transparent')
            self.assertIn('textures/face_eye.dds', result['protected'])
            self.assertEqual(
                result['visibility']['meshes/same1.effres'],
                result['visibility']['meshes/same2.effres'],
            )
            self.assertTrue(result['visibility']['meshes/rule.effres'].startswith('unknown:'))
            self.assertIn('meshes/rule.effres', result['activeMeshes'])
            self.assertTrue(result['budget']['conservative'])

    def test_v3_rule_visibility_partitions_mutually_exclusive_outfits(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sections = [_Section('Mod', ['format=3', 'script_version=3']),
                        _Section('KeySwitch1', ['$suit=0,1'])]
            for n in range(2):
                path = _header_dds(root / f'textures/{n}.dds')
                _mesh(root / f'meshes/{n}.effres')
                sections.extend([_texture(f'Texture{n}', f'textures/{n}.dds'),
                                 _material_section(f'Material{n}', '_BaseMap', f'Texture{n}'),
                                 _Section(f'Mesh{n}', [f'path=meshes/{n}.effres']),
                                 _Section(f'Part{n}', [f'mesh=Mesh{n}', f'material=Material{n}']),
                                 _Section(f'Rule_Vis_{n}', [f'target=Part{n}', f'do=target.visible = $suit == {n}'])])
            result = analyze_graph(root, sections)
            self.assertEqual(result['activeMeshes'], {'meshes/0.effres'})
            self.assertEqual(result['budget']['worstBytes'], path.stat().st_size)
            self.assertNotEqual(result['visibility']['meshes/0.effres'], result['visibility']['meshes/1.effres'])

    def test_static_part_visible_binding_conjoins_existing_visible(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            flow = _header_dds(root / 'textures/flow.dds')
            other = _header_dds(root / 'textures/other.dds')
            _mesh(root / 'meshes/flow.effres')
            _mesh(root / 'meshes/other.effres')
            (root / 'state.ini').write_text(
                '[Values]\n$sw=1\n$enabled=1\n', encoding='utf-8'
            )
            sections = [
                _Section('Mod', ['format=3']),
                _Section('ParameterFlow', [
                    'variable=$enabled',
                    'type=bool',
                    'default=false',
                ]),
                _texture('TextureFlow', 'textures/flow.dds'),
                _texture('TextureOther', 'textures/other.dds'),
                _material_section('MaterialFlow', '_BaseMap', 'TextureFlow'),
                _material_section('MaterialOther', '_BaseMap', 'TextureOther'),
                _Section('MeshFlow', ['path=meshes/flow.effres']),
                _Section('MeshOther', ['path=meshes/other.effres']),
                _Section('PartFlow', [
                    'mesh=MeshFlow',
                    'material=MaterialFlow',
                    'visible=($sw == 1)',
                ]),
                _Section('PartOther', ['mesh=MeshOther', 'material=MaterialOther']),
                _Section('KeySwitch1', ['$sw=0,1']),
                _Section('BindingFlowVisibility', [
                    'target=part.visible',
                    'part=PartFlow',
                    'value=$enabled',
                ]),
            ]
            result = analyze_graph(root, sections)

            key = result['visibility']['meshes/flow.effres']
            self.assertTrue(key.startswith('cond:'), key)
            self.assertIn('$sw == 1', key)
            self.assertIn('$enabled', key)
            self.assertFalse(key.startswith('unknown:'))
            self.assertEqual(
                result['activeMeshes'], {'meshes/other.effres'}
            )
            size_flow, size_other = flow.stat().st_size, other.stat().st_size
            self.assertEqual(
                result['budget']['defaultBytes'], size_other
            )
            self.assertEqual(
                result['budget']['currentBytes'], size_other + size_flow
            )
            self.assertEqual(
                result['budget']['worstBytes'], size_other + size_flow
            )
            self.assertFalse(result['budget']['conservative'])

    def test_minimal_atlas_fixture_is_analyzable(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _minimal_format3_package(root)
            _, sections, _ = _read_ini(root / 'mod.ini')
            result = analyze_graph(root, sections, detailed=True)
            self.assertEqual(result['blocked'], {})
            self.assertEqual(result['atlasBlocked'], {})
            self.assertEqual(result['visibility'], {'meshes/m.effres': 'always'})
            self.assertEqual(result['family'], {'meshes/m.effres': 'opaque'})
            self.assertEqual(result['activeMeshes'], {'meshes/m.effres'})
            self.assertGreater(result['budget']['declaredBytes'], 0)
            self.assertEqual(
                result['budget']['declaredBytes'],
                result['budget']['defaultBytes'],
            )
            self.assertEqual(
                result['budget']['declaredBytes'],
                result['budget']['worstBytes'],
            )

    def test_mesh_keys_preserve_original_case(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _header_dds(root / 'textures/a.dds')
            _mesh(root / 'Meshes/MixedCase.effres')
            sections = [
                _Section('Mod', ['format=3']),
                _texture('TextureA', 'textures/a.dds'),
                _material_section('MaterialA', '_BaseMap', 'TextureA'),
                _Section('MeshA', ['path=Meshes/MixedCase.effres']),
                _Section('PartA', ['mesh=MeshA', 'material=MaterialA']),
            ]
            result = analyze_graph(root, sections)
            self.assertEqual(
                set(result['visibility']), {'Meshes/MixedCase.effres'}
            )
            self.assertEqual(
                result['visibility'], {'Meshes/MixedCase.effres': 'always'}
            )
            self.assertEqual(
                result['family'], {'Meshes/MixedCase.effres': 'opaque'}
            )
            self.assertEqual(
                result['activeMeshes'], {'Meshes/MixedCase.effres'}
            )

    def test_analysis_is_reentrant(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _header_dds(root / 'textures/a.dds')
            _mesh(root / 'meshes/a.effres')
            sections = [
                _Section('Mod', ['format=3']),
                _texture('TextureA', 'textures/a.dds'),
                _material_section('MaterialA', '_BaseMap', 'TextureA'),
                _Section('MeshA', ['path=meshes/a.effres']),
                _Section('PartA', ['mesh=MeshA', 'material=MaterialA']),
            ]
            expected = analyze_graph(root, sections)
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(
                    lambda _index: analyze_graph(root, sections),
                    range(8),
                ))
            self.assertTrue(all(result == expected for result in results))


if __name__ == '__main__':
    unittest.main()
