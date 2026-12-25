"""Unit tests for CRC32C texture hashing and official Texture2D matching."""
import hashlib
import json
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest

from studio.pipeline.blender.bone_slots import _resolve_conditional_texture_sections
from studio.pipeline.efmi.model import IniSection, ResourceDef
from studio.pipeline.efmi.parser import parse_mod
from studio.pipeline.efmi.postprocess import collect_native_ib_overrides
from studio.pipeline.efmi.texture_hash import (
    _is_pure_runtime_guard,
    crc32c_append,
    extract_conditional_texture_overrides,
    is_unmodified_texture_dump,
    official_texture_hashes,
    resolve_texture_sections,
    resolve_texture_variants,
    texture2d_hash,
)


def _make_dx10_dds(
    width: int, height: int, dxgi_format: int, payload: bytes, mip_count: int = 1
) -> bytes:
    hdr = bytearray(128)
    hdr[0:4] = b'DDS '
    struct.pack_into('<I', hdr, 4, 124)
    struct.pack_into('<I', hdr, 8, 0x1007)
    struct.pack_into('<I', hdr, 12, height)
    struct.pack_into('<I', hdr, 16, width)
    struct.pack_into('<I', hdr, 28, mip_count)
    struct.pack_into('<I', hdr, 76, 32)
    struct.pack_into('<I', hdr, 80, 0x4)
    hdr[84:88] = b'DX10'
    dx10 = struct.pack('<5I', dxgi_format, 3, 0, 1, 0)
    return bytes(hdr) + dx10 + payload


class TextureHashTests(unittest.TestCase):
    def test_managed_slot_guard_is_a_runtime_guard(self):
        self.assertTrue(_is_pure_runtime_guard(
            r'$managed_slot_id == $\modmanageragl\group_12\active_slot',
            set(),
        ))
        self.assertFalse(_is_pure_runtime_guard('$swapkey0 == 1', set()))

    def test_static_and_conflicting_replacements(self):
        mip = bytes(range(16))
        digest = texture2d_hash(mip, 4, 4, 1, 99)
        resource = lambda name: SimpleNamespace(normalized_filename=name)
        resources = {'ResourceA': resource('a.dds'), 'ResourceB': resource('b.dds')}

        def section(*commands):
            return SimpleNamespace(name='TextureOverrideFace', kv={'hash': digest},
                                   lines=[f'hash = {digest}', *commands])

        direct = section('this = ResourceA')
        guarded = section('if $object_detected', 'this = ref ResourceA', 'endif')
        conditional = section('if $outfit', 'this = ResourceA', 'endif')
        conflict = section('this = ResourceB')
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp)
            source = package / 'source'
            (source / 'streams').mkdir(parents=True)
            (source / 'streams' / 'bundle.bytes').write_bytes(b'prefix' + mip)
            details = dict(format='BC7', colorSpace=1, width=4, height=4, mipCount=1,
                           stream=dict(path='bundle', offset=6, size=16))
            item = dict(type='Texture2D', authorSection='TextureFace', details=details)
            (source / 'manifest.json').write_text(json.dumps({'resources': [item]}), encoding='utf-8')
            for sections, accepted in [([direct, guarded], True), ([direct, conflict], False),
                                       ([conflict, direct], False), ([direct, conditional], False)]:
                with self.subTest(sections=sections):
                    parsed = SimpleNamespace(sections=sections, resources=resources)
                    result, warnings = resolve_texture_sections(parsed, package)
                    _, variants, variant_warnings = resolve_texture_variants(parsed, package)
                    self.assertEqual(variants, [])
                    self.assertEqual(result, {'TextureFace': 'a.dds'} if accepted else {})
                    self.assertEqual(warnings, [] if accepted else [
                        f'TextureOverride {digest}: conditional or conflicting replacements'])

    def test_crc32c_can_resume_after_first_mip(self):
        self.assertEqual(crc32c_append(crc32c_append(0, b'1234'), b'56789'),
                         0xE3069283)

    def test_hash_includes_shader_resource_descriptor(self):
        mip = bytes(range(16))
        descriptor = struct.pack('<11I', 4, 4, 1, 1, 99, 1, 0, 0, 8, 0, 0)
        expected = crc32c_append(0, mip + descriptor)
        self.assertEqual(texture2d_hash(mip, 4, 4, 1, 99), f'{expected:08x}')
        self.assertNotEqual(texture2d_hash(mip, 4, 4, 1, 98), f'{expected:08x}')

    def test_unmodified_texture_dump_detected_and_skipped_in_resolve(self):
        mip_orig = bytes((i * 7) & 0xFF for i in range(16))
        mip_edit = bytes((i * 7 + 1) & 0xFF for i in range(16))
        # Runtime texture had full mip chain (4x4 -> 3 mips), dumped as 1-mip DDS.
        digest_full = texture2d_hash(mip_orig, 4, 4, 3, 99)
        digest_one = texture2d_hash(mip_orig, 4, 4, 1, 99)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'mod'
            root.mkdir()
            unmod_dds = root / 'unmod.dds'
            edit_dds = root / 'edit.dds'
            unmod_dds.write_bytes(_make_dx10_dds(4, 4, 99, mip_orig, mip_count=1))
            edit_dds.write_bytes(_make_dx10_dds(4, 4, 99, mip_edit, mip_count=1))

            self.assertTrue(is_unmodified_texture_dump(unmod_dds, digest_full))
            self.assertTrue(is_unmodified_texture_dump(unmod_dds, digest_one))
            self.assertFalse(is_unmodified_texture_dump(edit_dds, digest_full))
            self.assertFalse(is_unmodified_texture_dump(edit_dds, digest_one))

            pkg = Path(tmp) / 'pkg'
            source = pkg / 'source'
            (source / 'streams').mkdir(parents=True)
            (source / 'streams' / 'bundle.bytes').write_bytes(mip_orig)
            item = dict(
                type='Texture2D',
                authorSection='TextureFace',
                details=dict(
                    format='BC7',
                    colorSpace=1,
                    width=4,
                    height=4,
                    mipCount=3,
                    stream=dict(path='bundle', offset=0, size=16),
                ),
            )
            (source / 'manifest.json').write_text(
                json.dumps({'resources': [item]}), encoding='utf-8'
            )

            sec_unmod = SimpleNamespace(
                name='TextureOverride_Texture0',
                kv={'hash': digest_full},
                lines=[f'hash = {digest_full}', 'this = Resource_Unmod'],
            )
            parsed_unmod = SimpleNamespace(
                root=root,
                sections=[sec_unmod],
                resources={
                    'Resource_Unmod': SimpleNamespace(
                        normalized_filename='unmod.dds'
                    )
                },
            )
            res_unmod, warn_unmod = resolve_texture_sections(parsed_unmod, pkg)
            self.assertEqual(res_unmod, {})
            self.assertEqual(warn_unmod, [])

            sec_edit = SimpleNamespace(
                name='TextureOverride_Texture1',
                kv={'hash': digest_full},
                lines=[f'hash = {digest_full}', 'this = Resource_Edit'],
            )
            parsed_edit = SimpleNamespace(
                root=root,
                sections=[sec_edit],
                resources={
                    'Resource_Edit': SimpleNamespace(
                        normalized_filename='edit.dds'
                    )
                },
            )
            res_edit, warn_edit = resolve_texture_sections(parsed_edit, pkg)
            self.assertEqual(res_edit, {'TextureFace': 'edit.dds'})
            self.assertEqual(warn_edit, [])

    def test_no_character_match_requires_self_hash_not_a_filename(self):
        mip = bytes(range(16))
        digest = texture2d_hash(mip, 4, 4, 3, 98)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'source').mkdir()
            (root / 'source' / 'manifest.json').write_text('{"resources": []}', encoding='utf-8')
            section = IniSection('TextureOverrideShared', {'hash': digest}, [
                f'hash = {digest}', 'if $object_detected', 'this = ResourceShared', 'endif',
            ])
            for folder, data in [('original', mip), ('edited', mip[::-1]), ('truncated', mip[:8])]:
                with self.subTest(folder=folder):
                    rel = f'{folder}/t={digest}.dds'
                    (root / folder).mkdir()
                    (root / rel).write_bytes(_make_dx10_dds(4, 4, 98, data))
                    parsed = SimpleNamespace(root=root, sections=[section], resources={
                        'ResourceShared': ResourceDef('ResourceShared', filename=rel),
                    })
                    expected = [] if folder == 'original' else [
                        f'TextureOverride {digest}: no verified official texture ({rel})'
                    ]
                    self.assertEqual(resolve_texture_sections(parsed, root), ({}, expected))
                    self.assertEqual(resolve_texture_variants(parsed, root), ({}, [], expected))

    def test_native_ib_is_not_a_texture_but_keep_ambiguous_resource_warning(self):
        digest = 'f00d1234'
        section = IniSection('TextureOverrideSubset', {'hash': digest, 'match_index_count': '6'}, [
            f'hash = {digest}', 'match_index_count = 6', 'if $visible == 0',
            'this = ResourceSubset', 'endif',
        ])
        resource = ResourceDef('ResourceSubset', filename='subset.buf', type='Buffer', format='R32_UINT')
        resources = {resource.name: resource}
        parsed = SimpleNamespace(sections=[section], resources=resources)
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp)
            (package / 'source').mkdir()
            (package / 'source' / 'manifest.json').write_text('{"resources": []}', encoding='utf-8')
            native = collect_native_ib_overrides([section], resources, {})
            self.assertEqual([(i.ib_filename, i.conditions) for i in native], [('subset.buf', ('$visible == 0',))])
            self.assertEqual(extract_conditional_texture_overrides([section], resources), [])
            self.assertEqual(resolve_texture_sections(parsed, package), ({}, []))
            self.assertEqual(resolve_texture_variants(parsed, package), ({}, [], []))
            resource.type = 'Texture2D'
            self.assertEqual(extract_conditional_texture_overrides([section], resources)[0]['hash'], digest)
            self.assertIn('conditional or conflicting', resolve_texture_sections(parsed, package)[1][0])

    def test_official_texture_hashes_indexes_reduced_mip_levels(self):
        # 256x256 BC7 sRGB with mipCount=9 -> mip0 (64KB), mip1 (16KB, 128x128), mip2 (4KB, 64x64)
        mip0 = bytes((i * 3) & 0xFF for i in range((256 // 4) * (256 // 4) * 16))
        mip1 = bytes((i * 5 + 1) & 0xFF for i in range((128 // 4) * (128 // 4) * 16))
        mip2 = bytes((i * 11 + 2) & 0xFF for i in range((64 // 4) * (64 // 4) * 16))
        d0 = texture2d_hash(mip0, 256, 256, 9, 99)
        d1 = texture2d_hash(mip1, 128, 128, 8, 99)
        d2 = texture2d_hash(mip2, 64, 64, 7, 99)
        with tempfile.TemporaryDirectory() as tmp:
            pkg = Path(tmp) / 'pkg'
            source = pkg / 'source'
            (source / 'streams').mkdir(parents=True)
            blob = mip0 + mip1 + mip2
            (source / 'streams' / 's.bytes').write_bytes(blob)
            item = dict(
                type='Texture2D',
                authorSection='TextureT_actor_hair_01_D',
                details=dict(
                    format='BC7',
                    colorSpace=1,
                    width=256,
                    height=256,
                    mipCount=9,
                    stream=dict(path='s', offset=0, size=len(blob)),
                ),
            )
            (source / 'manifest.json').write_text(
                json.dumps({'resources': [item]}), encoding='utf-8'
            )
            hashes = official_texture_hashes(pkg)
            self.assertEqual(hashes.get(d0), 'TextureT_actor_hair_01_D')
            self.assertEqual(hashes.get(d1), 'TextureT_actor_hair_01_D')
            self.assertEqual(hashes.get(d2), 'TextureT_actor_hair_01_D')

            # The primary-INI pass must not reintroduce low-quality vanilla dumps,
            # but full-size explicit bindings are needed on replacement meshes.
            def resolve(digest, width, payload):
                rel = f'{digest}-{width}-{payload[0]}.dds'
                (pkg / rel).write_bytes(_make_dx10_dds(width, width, 99, payload))
                section = IniSection('TextureOverrideHair', {'hash': digest}, [
                    f'hash = {digest}', 'this = ResourceHair',
                ])
                parsed = SimpleNamespace(root=pkg, sections=[section], resources={
                    'ResourceHair': ResourceDef('ResourceHair', filename=rel),
                })
                return rel, resolve_texture_variants(parsed, pkg)

            self.assertEqual(resolve(d2, 64, mip2)[1], ({}, [], []))
            rel, result = resolve(d0, 256, mip0)
            self.assertEqual(result, ({'TextureT_actor_hair_01_D': rel}, [], []))
            rel, result = resolve(d2, 64, mip2[::-1])
            self.assertEqual(result, ({'TextureT_actor_hair_01_D': rel}, [], []))

            # Different quality aliases of the same selector are one variant.
            sections = [IniSection('TextureOverrideHair', {'hash': d}, [
                f'hash = {d}', 'if $dye == 1', 'this = ResourceA', 'else',
                'this = ResourceB', 'endif',
            ]) for d in (d1, d2)]
            parsed = SimpleNamespace(root=pkg, sections=sections, resources={
                'ResourceA': ResourceDef('ResourceA', 'red.dds'),
                'ResourceB': ResourceDef('ResourceB', 'blue.dds'),
            })
            static, variants, warnings = resolve_texture_variants(parsed, pkg)
            self.assertEqual((static, warnings), ({}, []))
            self.assertEqual([(v['section'], v['choices'], v['fallback']) for v in variants], [
                ('TextureT_actor_hair_01_D', {1: 'red.dds'}, 'blue.dds'),
            ])


class GlobalTextureTests(unittest.TestCase):
    def test_global_override_tracks_changed_mip_not_filename_or_character(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'source').mkdir()
            (root / 'source' / 'manifest.json').write_text('{"resources": []}', encoding='utf-8')
            mip = bytes(range(16))
            rel = 'unrelated.dds'
            (root / rel).write_bytes(_make_dx10_dds(4, 4, 98, mip))
            section = IniSection('TextureOverrideWet', {'hash': '7D330DBD'}, [
                'hash = 7D330DBD', 'if $object_detected', 'this = ResourceWet', 'endif',
            ])
            parsed = SimpleNamespace(root=root, sections=[section], resources={
                'ResourceWet': ResourceDef('ResourceWet', filename=rel),
            })
            skipped = []
            static, warnings = resolve_texture_sections(parsed, root, skipped_globals=skipped)
            self.assertEqual(static, {})
            self.assertEqual(resolve_texture_variants(parsed, root), ({}, [], warnings))
            self.assertEqual(len(skipped), 1)
            row = skipped[0]
            self.assertEqual(row['path'], rel)
            self.assertEqual(row['property'], '_CharacterRainEffectTex')
            self.assertEqual(row['name'], 'T_actor_common_rain_01_M')
            self.assertEqual(row['mip0_sha256'], hashlib.sha256(mip).hexdigest())
            self.assertEqual(warnings, [row['warning']])
            self.assertIn('mip 0 differs from native', warnings[0])
            self.assertIn('7d330dbd', warnings[0])

    def test_conditional_global_branches_report_each_file_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'source').mkdir()
            (root / 'source' / 'manifest.json').write_text('{"resources": []}', encoding='utf-8')
            section = IniSection('TextureOverrideSnow', {'hash': '908140d5'}, [
                'hash = 908140d5', 'if $tint == 1', 'this = ResourceSnowA', 'else',
                'this = ResourceSnowB', 'endif',
            ])
            resources = {
                'ResourceSnowA': ResourceDef('ResourceSnowA', filename='a.dds'),
                'ResourceSnowB': ResourceDef('ResourceSnowB', filename='b.dds'),
            }
            parsed = SimpleNamespace(
                root=root, sections=[section], resources=resources,
                conditional_texture_overrides=extract_conditional_texture_overrides([section], resources),
            )
            skipped = []
            static, warnings = resolve_texture_sections(parsed, root, skipped_globals=skipped)
            self.assertEqual(static, {})
            self.assertEqual(resolve_texture_variants(parsed, root), ({}, [], warnings))
            self.assertEqual(_resolve_conditional_texture_sections(parsed, root, warnings, skipped), [])
            self.assertEqual([row['path'] for row in skipped], ['a.dds', 'b.dds'])
            self.assertEqual(warnings, [row['warning'] for row in skipped])
            for warning in warnings:
                self.assertIn('_CharacterSnowEffectTex', warning)
                self.assertIn('native dump not verified', warning)

    def test_global_target_is_not_a_material_hint_but_explicit_draw_remains(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'Components-0 t=7d330dbd.dds').write_bytes(
                _make_dx10_dds(4, 4, 98, bytes(range(16)))
            )
            (root / 'mod.ini').write_text(r'''
[TextureOverride_EntryPoint_Component0]
hash = 11111111
match_index_count = 12
$\EFMIv1\component_id = 0
CommandList\EFMIv1\Callback_Component_DrawCustom = ref CommandList_Draw_Component0
[CommandList_Draw_Component0]
Resource\RabbitFX\NormalMap = ref ResourceDiffuse
drawindexed = 12, 0, 0
[ResourceDiffuse]
filename = Components-0 t=7d330dbd.dds
[TextureOverride_TextureShared]
hash = 7d330dbd
if $\EFMIv1\component_id == 0
    this = ResourceDiffuse
endif
''', encoding='utf-8')
            parsed = parse_mod(root)
            component = parsed.components[0]
            self.assertNotIn('Diffuse', component.texture_refs)
            self.assertNotIn('Diffuse', component.draws[0].texture_refs)
            self.assertEqual(component.draws[0].texture_refs['NormalMap'], 'ResourceDiffuse')


class RuntimeWrappedVariantTests(unittest.TestCase):
    """EFMI wraps hash selectors in ``if $slot_active``; variants must survive."""

    def _package(self, root: Path, mip: bytes) -> tuple[Path, str]:
        pkg = root / 'pkg'
        source = pkg / 'source'
        (source / 'streams').mkdir(parents=True)
        (source / 'streams' / 'bundle.bytes').write_bytes(mip)
        digest = texture2d_hash(mip, 4, 4, 1, 99)
        item = dict(
            type='Texture2D',
            authorSection='TextureFace',
            details=dict(
                format='BC7', colorSpace=1, width=4, height=4, mipCount=1,
                stream=dict(path='bundle', offset=0, size=16),
            ),
        )
        (source / 'manifest.json').write_text(
            json.dumps({'resources': [item]}), encoding='utf-8'
        )
        return pkg, digest

    def test_single_choice_variant_inside_runtime_wrapper(self):
        mip = bytes(range(16))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg, digest = self._package(root, mip)
            resource = lambda name: SimpleNamespace(normalized_filename=name)
            section = SimpleNamespace(
                name='TextureOverride_Texture5',
                kv={'hash': digest},
                lines=[
                    f'hash = {digest}',
                    'if $slot_active',
                    '    if $tint == 1',
                    '        this = ResourceInk',
                    '    else',
                    '        this = ResourceVanilla',
                    '    endif',
                    'endif',
                ],
            )
            parsed = SimpleNamespace(
                sections=[section],
                resources={
                    'ResourceInk': resource('ink.dds'),
                    'ResourceVanilla': resource('vanilla.dds'),
                },
                key_swaps={'$tint': {'key': 'NO_MODIFIERS 0', 'values': [0, 1]}},
                defaults={'$tint': 1},
            )
            sections, variants, warnings = resolve_texture_variants(parsed, pkg)
            self.assertEqual(sections, {})
            self.assertEqual(warnings, [])
            self.assertEqual(len(variants), 1)
            variant = variants[0]
            self.assertEqual(variant['variable'], '$tint')
            self.assertEqual(variant['values'], [0, 1])
            self.assertEqual(variant['choices'], {1: 'ink.dds'})
            self.assertEqual(variant['fallback'], 'vanilla.dds')
            self.assertEqual(variant['default'], 1)

            # The static resolver must not claim the variant as a replacement.
            static, static_warnings = resolve_texture_sections(parsed, pkg)
            self.assertEqual(static, {})
            self.assertEqual(
                static_warnings,
                [f'TextureOverride {digest}: conditional or conflicting replacements'],
            )
