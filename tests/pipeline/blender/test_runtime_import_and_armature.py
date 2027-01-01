"""Unit tests for EFF_Blender runtime import wrapper and face-picker armature filtering."""
from __future__ import annotations

import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

from studio.pipeline.blender.runtime import (
    _cleanup_import_aliases,
    import_eff_package,
    is_rig_armature,
    scene_rig_armatures,
)


class _FakeObj:
    def __init__(self, name: str, obj_type: str, props: dict | None = None) -> None:
        self.name = name
        self.type = obj_type
        self._props = dict(props or {})

    def get(self, key: str, default=None):
        return self._props.get(key, default)


class _FakeOp:
    def __init__(self, prop_names: set[str]) -> None:
        self._prop_names = set(prop_names)
        self.calls: list[dict] = []

    def get_rna_type(self):
        return types.SimpleNamespace(properties=self._prop_names)

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        return {'FINISHED'}


class BlenderRuntimeHelpersTests(unittest.TestCase):
    def test_scene_rig_armatures_skips_face_picker_and_meshes(self) -> None:
        body_rig = _FakeObj('S_actor_body_rig', 'ARMATURE')
        face_picker = _FakeObj(
            'EFF_FacePicker', 'ARMATURE', {'eiem_face_picker': 1}
        )
        mesh = _FakeObj('S_actor_body_lod0', 'MESH')
        fake_bpy = types.SimpleNamespace(
            data=types.SimpleNamespace(objects=[face_picker, mesh, body_rig])
        )
        self.assertFalse(is_rig_armature(face_picker))
        self.assertFalse(is_rig_armature(mesh))
        self.assertTrue(is_rig_armature(body_rig))
        self.assertEqual(scene_rig_armatures(fake_bpy), [body_rig])

    def test_import_eff_package_passes_include_face_only_when_supported(self) -> None:
        prev = sys.modules.get('bpy')
        try:
            op_new = _FakeOp({'directory', 'clean', 'include_physics', 'include_face'})
            sys.modules['bpy'] = types.SimpleNamespace(
                ops=types.SimpleNamespace(
                    eiem=types.SimpleNamespace(import_package=op_new)
                )
            )
            res = import_eff_package('C:/pkg', clean=True, include_physics=False)
            self.assertEqual(res, {'FINISHED'})
            self.assertEqual(
                op_new.calls,
                [{
                    'directory': 'C:/pkg',
                    'clean': True,
                    'include_physics': False,
                    'include_face': False,
                }],
            )

            op_old = _FakeOp({'directory', 'clean', 'include_physics'})
            sys.modules['bpy'] = types.SimpleNamespace(
                ops=types.SimpleNamespace(
                    eiem=types.SimpleNamespace(import_package=op_old)
                )
            )
            import_eff_package('C:/pkg', clean=False, include_physics=True)
            self.assertEqual(
                op_old.calls,
                [{
                    'directory': 'C:/pkg',
                    'clean': False,
                    'include_physics': True,
                }],
            )
        finally:
            if prev is None:
                sys.modules.pop('bpy', None)
            else:
                sys.modules['bpy'] = prev

    def test_import_eff_package_supports_disabled_mod_ini_off_without_mutating_source(self) -> None:
        prev = sys.modules.get('bpy')
        prev_view_root = os.environ.get('EFF_STUDIO_IMPORT_VIEW_ROOT')
        try:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_root = Path(tmp)
                pkg = tmp_root / 'disabled_mod'
                (pkg / 'meshes').mkdir(parents=True)
                (pkg / 'mod.ini.off').write_text('[Mod]\nformat=3\n', encoding='utf-8')
                (pkg / 'meshes' / 'part.effres').write_bytes(b'EFFRES_TEST')
                (pkg / '.studio-workshop-backup').mkdir()
                (pkg / '.studio-workshop-backup' / 'snap.txt').write_text('skip', encoding='utf-8')

                view_root = tmp_root / 'views'
                os.environ['EFF_STUDIO_IMPORT_VIEW_ROOT'] = str(view_root)

                op = _FakeOp({'directory', 'clean', 'include_physics', 'include_face'})
                sys.modules['bpy'] = types.SimpleNamespace(
                    ops=types.SimpleNamespace(
                        eiem=types.SimpleNamespace(import_package=op)
                    )
                )
                import_eff_package(pkg, clean=True, include_physics=True)
                import_eff_package(pkg, clean=False, include_physics=True)

                self.assertEqual(len(op.calls), 2)
                alias_dir = Path(op.calls[0]['directory'])
                self.assertEqual(alias_dir, Path(op.calls[1]['directory']))
                self.assertNotEqual(alias_dir.resolve(), pkg.resolve())
                # Source directory was never mutated
                self.assertFalse((pkg / 'mod.ini').exists())
                self.assertTrue((pkg / 'mod.ini.off').is_file())
                # Alias directory exposes mod.ini + meshes and skips workshop backups
                self.assertEqual((alias_dir / 'mod.ini').read_text(encoding='utf-8'), '[Mod]\nformat=3\n')
                self.assertEqual((alias_dir / 'meshes' / 'part.effres').read_bytes(), b'EFFRES_TEST')
                self.assertFalse((alias_dir / '.studio-workshop-backup').exists())
                _cleanup_import_aliases()
                self.assertFalse(alias_dir.exists())
        finally:
            _cleanup_import_aliases()
            if prev_view_root is None:
                os.environ.pop('EFF_STUDIO_IMPORT_VIEW_ROOT', None)
            else:
                os.environ['EFF_STUDIO_IMPORT_VIEW_ROOT'] = prev_view_root
            if prev is None:
                sys.modules.pop('bpy', None)
            else:
                sys.modules['bpy'] = prev


if __name__ == '__main__':
    unittest.main()
