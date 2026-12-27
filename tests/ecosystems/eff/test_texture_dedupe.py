"""Exact DDS storage sharing in a post-conversion Format 3 package."""
from __future__ import annotations

import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio.ecosystems.eff.texture_dedupe import dedupe_texture_files


def _bc1_dds(first_block: int = 0) -> bytes:
    header = [124, 0x81007, 4, 4, 8, 0, 0] + [0] * 11
    pixel_format = [32, 4, int.from_bytes(b'DXT1', 'little'), 0, 0, 0, 0, 0]
    caps = [0x1000, 0, 0, 0, 0]
    return (
        b'DDS ' + struct.pack('<31I', *header, *pixel_format, *caps)
        + bytes(7) + bytes([first_block])
    )


class TextureDedupeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'export'
        self.root.mkdir()
        self.ini = self.root / 'mod.ini'

    def _file(self, relative, content):
        path = self.root / relative
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(content)
        return path

    def _manifest(self, *textures, extra='', mod='', bom=False):
        text = f'[Mod]\nformat=3\nid=fixture\n{mod}\n'
        for name, relative, fields in textures:
            text += (
                f'[Texture{name}]\n  dds = {relative}  \n'
                f'source.path=assets/textures/{name}.png\nsource.asset={name}\n{fields}\n'
            )
        text += extra
        raw = text.encode('utf-8') if not bom else text.replace('\n', '\r\n').encode('utf-8-sig')
        self.ini.write_bytes(raw)
        return raw

    def _pair(self, *, extra='', mod=''):
        self._file('textures/a.dds', _bc1_dds())
        self._file('textures/b.dds', _bc1_dds())
        return self._manifest(('A', 'textures/a.dds', ''), ('B', 'textures/b.dds', ''),
                              extra=extra, mod=mod)

    def test_dry_run_and_apply_keep_all_ids_samplers_and_material_overrides(self):
        data = _bc1_dds()
        first = self._file('textures/a.dds', data)
        second = self._file('variants/z.dds', data)
        different = self._file('textures/different.dds', _bc1_dds(1))
        mat = self._file('materials/body.mat', b'format=EFFMAT\ntexture._BaseMap=TextureB\n')
        raw = self._manifest(
            ('A', 'textures/a.dds', 'linear=true\nwrap=1\nfilter=2\naniso=5\nmip_bias=-0.5'),
            ('B', 'variants/z.dds', 'linear=false\nwrap=0\nfilter=0\nmip_bias=0.25'),
            ('AliasOfB', 'variants/z.dds', 'linear=true'),
            ('Distinct', 'textures/different.dds', ''),
            extra=('[MaterialBody]\ntexture._BaseMap=TextureB\n'
                   'texture._BumpMap=TextureAliasOfB\ntexture._MaskMap=TextureA\n'
                   'texture_scale._BaseMap=2,2\n; ピクセル\n'), bom=True,
        )
        plan = dedupe_texture_files(self.root)
        self.assertFalse(plan['applied'])
        self.assertEqual(plan['files'], 0)
        self.assertEqual(plan['candidateFiles'], 1)
        self.assertEqual(plan['savedBytes'], len(data))
        self.assertEqual(self.ini.read_bytes(), raw)
        self.assertEqual(second.read_bytes(), data)
        applied = dedupe_texture_files(self.root, apply=True)
        self.assertTrue(applied['applied'])
        self.assertEqual(applied['files'], 1)
        self.assertEqual(applied['savedBytes'], len(data))
        self.assertEqual(applied['rewrittenReferences'], 2)
        self.assertEqual(applied['replacements'], {'variants/z.dds': 'textures/a.dds'})
        self.assertEqual(
            self.ini.read_bytes(), raw.replace(b' = variants/z.dds ', b' = textures/a.dds '),
        )
        self.assertFalse(second.exists())
        self.assertEqual(first.read_bytes(), data)
        self.assertEqual(different.read_bytes(), _bc1_dds(1))
        self.assertEqual(mat.read_bytes(), b'format=EFFMAT\ntexture._BaseMap=TextureB\n')
        self.assertEqual(dedupe_texture_files(self.root, apply=True)['savedBytes'], 0)

    def test_explicit_consumers_pin_files_but_do_not_prevent_other_savings(self):
        data = _bc1_dds()
        self._file('textures/a.dds', data)
        self._file('textures/b.dds', data)
        self._file('textures/c.dds', data)
        raw = self._manifest(
            ('A', 'textures/a.dds', ''), ('B', 'textures/b.dds', ''), ('C', 'textures/c.dds', ''),
            extra='[MaterialFileOverride]\ntexture._BaseMap=../textures/c.dds\n',
        )
        panel = r'{"icon":"textures\\\u0042%2eDDS"}'.encode('utf-16')
        sidecar = self._file('studio_panel.json', panel)
        report = dedupe_texture_files(self.root, apply=True)
        self.assertEqual(report['replacements'], {'textures/a.dds': 'textures/b.dds'})
        self.assertEqual(
            self.ini.read_bytes(), raw.replace(b' = textures/a.dds ', b' = textures/b.dds '),
        )
        self.assertEqual(sidecar.read_bytes(), panel)
        self.assertEqual((self.root / 'textures/b.dds').read_bytes(), data)
        self.assertEqual((self.root / 'textures/c.dds').read_bytes(), data)

    def test_binary_resource_reference_across_read_boundary_is_not_deleted(self):
        raw = self._pair(extra='[MaterialBody]\ntexture._BaseMap=textures/a.dds\n')
        sidecar = self._file('materials/body.effres', b'\x00' * (1024 * 1024 - 3) + b'B.dds')
        self.assertEqual(dedupe_texture_files(self.root, apply=True)['files'], 0)
        self.assertEqual(self.ini.read_bytes(), raw)
        self.assertTrue(sidecar.is_file())
        self.assertTrue((self.root / 'textures/b.dds').is_file())

    def test_packages_with_restore_or_integrity_data_are_untouched(self):
        raw = self._pair()
        for marker in (
            '.studio-tex-backup/textures/b.dds', '.orig_textures_backup/textures/b.dds',
            '.auto-lod-backup.ini', '.studio-workshop-backup/snapshot/mod.ini', 'mod.ini.sig',
            'manifest.json',
        ):
            with self.subTest(marker=marker):
                sidecar = self._file(marker, json.dumps({'signature': 'signed'}).encode())
                report = dedupe_texture_files(self.root, apply=True)
                self.assertTrue(report['skippedReason'])
                self.assertEqual(self.ini.read_bytes(), raw)
                self.assertTrue((self.root / 'textures/b.dds').is_file())
                sidecar.unlink()
                parent = sidecar.parent
                while parent != self.root:
                    parent.rmdir()
                    parent = parent.parent
        self._pair(mod='package.signed=true\n')
        self.assertFalse(dedupe_texture_files(self.root, apply=True)['applied'])

    def test_disabled_package_is_not_rewritten(self):
        raw = self._pair()
        disabled = self.ini.with_name('mod.ini.off')
        self.ini.rename(disabled)
        self.assertFalse(dedupe_texture_files(self.root, apply=True)['applied'])
        self.assertEqual(disabled.read_bytes(), raw)
        self.assertFalse(self.ini.exists())
        self.assertTrue((self.root / 'textures/b.dds').is_file())

    def test_ambiguous_texture_declaration_is_not_rewritten(self):
        invalid = self._pair() + b'dds=textures/a.dds\n'
        self.ini.write_bytes(invalid)
        self.assertFalse(dedupe_texture_files(self.root, apply=True)['applied'])
        self.assertEqual(self.ini.read_bytes(), invalid)
        self.assertTrue((self.root / 'textures/b.dds').is_file())

    def test_installed_and_library_packages_are_not_rewritten(self):
        raw = self._pair()
        origin = self.root
        for folder in ('mod_library', 'plugin/mods', '_studio_backups'):
            with self.subTest(folder=folder):
                dest = origin.parent / folder / origin.name
                dest.parent.mkdir(parents=True)
                origin.rename(dest)
                self.assertFalse(dedupe_texture_files(dest, apply=True)['applied'])
                self.assertEqual((dest / 'mod.ini').read_bytes(), raw)
                self.assertTrue((dest / 'textures/b.dds').is_file())
                dest.rename(origin)

    def test_dds_outside_package_causes_no_writes(self):
        self._pair()
        external = self.root.parent / 'outside.dds'
        external.write_bytes(_bc1_dds())
        for path in ('../outside.dds', external.as_posix()):
            with self.subTest(path=path):
                raw = self._manifest(
                    ('A', 'textures/a.dds', ''), ('B', 'textures/b.dds', ''), ('C', path, ''),
                )
                self.assertFalse(dedupe_texture_files(self.root, apply=True)['applied'])
                self.assertEqual(self.ini.read_bytes(), raw)
                self.assertTrue((self.root / 'textures/b.dds').is_file())
        self.assertEqual(external.read_bytes(), _bc1_dds())

    def test_unreadable_or_unrecognized_consumers_fail_closed(self):
        raw = self._pair()
        for path, content in [('metadata.json', b'\xffinvalid'), ('script.lua', b'return "b.dds"')]:
            with self.subTest(path=path):
                sidecar = self._file(path, content)
                self.assertFalse(dedupe_texture_files(self.root, apply=True)['applied'])
                self.assertEqual(self.ini.read_bytes(), raw)
                self.assertTrue((self.root / 'textures/b.dds').is_file())
                sidecar.unlink()

    def test_linked_texture_is_not_followed(self):
        raw = self._pair()
        external = self.root.parent / 'outside.dds'
        external.write_bytes(_bc1_dds())
        duplicate = self.root / 'textures/b.dds'
        duplicate.unlink()
        try:
            duplicate.symlink_to(external)
        except OSError as exc:
            self.skipTest(f'Symlinks unavailable: {exc}')
        self.assertFalse(dedupe_texture_files(self.root, apply=True)['applied'])
        self.assertEqual(self.ini.read_bytes(), raw)
        self.assertTrue(duplicate.is_symlink())
        self.assertEqual(external.read_bytes(), _bc1_dds())

    def test_native_texture_scaffolds_keep_independent_dds_paths(self):
        self._pair()
        raw = self._manifest(
            ('A', 'textures/a.dds', 'path=textures/a.effres'),
            ('B', 'textures/b.dds', 'path=textures/b.effres'),
        )
        self.assertFalse(dedupe_texture_files(self.root, apply=True)['applied'])
        self.assertEqual(self.ini.read_bytes(), raw)
        self.assertTrue((self.root / 'textures/b.dds').is_file())

    def test_manifest_install_error_rolls_back_every_rename(self):
        self._pair()
        self._file('textures/c.dds', _bc1_dds())
        raw = self._manifest(
            ('A', 'textures/a.dds', ''), ('B', 'textures/b.dds', ''), ('C', 'textures/c.dds', ''),
        )
        real_replace = Path.replace

        def fail_manifest(source, target):
            if target == self.ini:
                raise PermissionError('cannot replace manifest')
            return real_replace(source, target)

        with patch.object(Path, 'replace', fail_manifest), self.assertRaises(PermissionError):
            dedupe_texture_files(self.root, apply=True)
        self.assertEqual(self.ini.read_bytes(), raw)
        self.assertEqual(set(self.root.iterdir()), {self.ini, self.root / 'textures'})
        for name in ('a.dds', 'b.dds', 'c.dds'):
            self.assertEqual((self.root / 'textures' / name).read_bytes(), _bc1_dds())
