"""Regression tests for zlib hair brow-mask repair and conditional passthrough multi-pass expansion."""
from __future__ import annotations

import base64
import json
import tempfile
import unittest
import zlib
from pathlib import Path
from typing import Any

from tests import _bootstrap  # noqa: F401

from studio.pipeline.blender.export.entry import expand_conditional_passthrough_passes
from studio.pipeline.efmi.texture_variants import (
    _build_material_envelope,
    _read_material_envelope,
    repair_hair_materials,
)


def _zlib_record(doc: dict[str, Any]) -> bytes:
    encoded = base64.b64encode(zlib.compress(json.dumps(doc).encode('utf-8')))
    return b';EFF_MATERIAL_IMPORT_ZLIB=' + encoded + b'\n'


def _write_mat_effres(
    path: Path,
    mat_id: str,
    rel_path: str,
    source_path: str,
    source_asset: str,
    payload: bytes,
) -> None:
    path.write_bytes(
        _build_material_envelope(
            ['EFF_AUTHOR_MATERIAL_EDITS/1', mat_id, rel_path, source_path, source_asset],
            payload,
        )
    )


class _FakePoly:
    def __init__(self, material_index: int) -> None:
        self.material_index = material_index


class _FakePolyCollection(list):
    def foreach_set(self, attr: str, values: Any) -> None:
        assert attr == 'material_index'
        for poly, value in zip(self, values):
            poly.material_index = int(value)


class _FakeMaterial:
    def __init__(self, name: str) -> None:
        self.name = name
        self.overrides: dict[str, str] = {}

    def copy(self) -> '_FakeMaterial':
        cloned = _FakeMaterial(self.name)
        cloned.overrides = dict(self.overrides)
        return cloned


class _FakeMeshData:
    def __init__(self, materials: list[_FakeMaterial | None], poly_indices: list[int]) -> None:
        self.materials = list(materials)
        self.polygons = _FakePolyCollection(_FakePoly(i) for i in poly_indices)

    def copy(self) -> '_FakeMeshData':
        return _FakeMeshData(
            [m.copy() if m is not None else None for m in self.materials],
            [p.material_index for p in self.polygons],
        )


class _FakeObject(dict):
    def __init__(self, name: str, data: _FakeMeshData) -> None:
        super().__init__()
        self.name = name
        self.data = data
        self.hide_render = True
        self.hidden = True

    def copy(self) -> '_FakeObject':
        dup = _FakeObject(self.name, self.data)
        dup.update(self)
        dup.hide_render = self.hide_render
        dup.hidden = self.hidden
        return dup

    def hide_set(self, value: bool) -> None:
        self.hidden = value


class _FakeObjectsCol:
    def __init__(self) -> None:
        self.items: list[_FakeObject] = []

    def link(self, obj: _FakeObject) -> None:
        self.items.append(obj)


class _FakeCollection:
    def __init__(self) -> None:
        self.objects = _FakeObjectsCol()


def _fake_apply(mat: _FakeMaterial, overrides: dict[str, str]) -> None:
    mat.overrides.update(overrides)


def _fake_report(
    obj: Any,
    slot: int,
    src_mat: Any,
    *,
    texture_overrides: dict[str, str],
    warnings: list[str],
    passthrough: bool,
    conditional_passthrough: bool,
) -> dict[str, Any]:
    return {
        'object': obj.name,
        'material_slot': slot,
        'source_material': src_mat.name,
        'texture_overrides': dict(texture_overrides),
        'warnings': list(warnings),
        'passthrough': passthrough,
        'conditional_passthrough': conditional_passthrough,
    }


def _fake_box_assign(box: dict[str, tuple[int, ...]]) -> list[tuple[str, list[int]]]:
    return [(k, list(v)) for k, v in sorted(box.items())]


class HairZlibRepairTests(unittest.TestCase):
    def test_repairs_basemap_and_emission_only_hair_materials_with_zlib_record(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td)
            (pkg / 'materials').mkdir()
            hair_zlib = _zlib_record({'textures': {'texture._HairBrowMask': 'brow_mask'}})
            non_hair_zlib = _zlib_record({'textures': {'texture._BaseMap': 'cloth_base'}})
            corrupt_zlib = b';EFF_MATERIAL_IMPORT_ZLIB=not_valid_base64!!!\n'

            hair_base_payload = (
                b'format=EFFMAT\nversion=1\noverrides=true\n'
                b'source=assets/hair.mat\nname=M_hair\nrender_queue=2000\n'
                b'float._HairBrowMaskThreshold=0.5\n' + hair_zlib
            )
            hair_emit_payload = (
                b'format=EFFMAT\nversion=1\noverrides=true\n'
                b'source=assets/hairt.mat\nname=M_hairt\nrender_queue=2985\n'
                b'float._HairBrowMaskThreshold=0.5\n' + hair_zlib
            )
            cloth_payload = (
                b'format=EFFMAT\nversion=1\noverrides=true\n'
                b'source=assets/cloth.mat\nname=M_cloth\nrender_queue=2000\n' + non_hair_zlib
            )
            corrupt_payload = (
                b'format=EFFMAT\nversion=1\noverrides=true\n'
                b'source=assets/misc.mat\nname=M_misc\nrender_queue=2000\n' + corrupt_zlib
            )
            _write_mat_effres(
                pkg / 'materials/M_hair_base.effres', 'MaterialM_hair_base',
                'materials/M_hair_base.effres', 'assets/hair.mat', 'M_hair', hair_base_payload,
            )
            _write_mat_effres(
                pkg / 'materials/M_hair_emit.effres', 'MaterialM_hair_emit',
                'materials/M_hair_emit.effres', 'assets/hairt.mat', 'M_hairt', hair_emit_payload,
            )
            _write_mat_effres(
                pkg / 'materials/M_cloth.effres', 'MaterialM_cloth',
                'materials/M_cloth.effres', 'assets/cloth.mat', 'M_cloth', cloth_payload,
            )
            _write_mat_effres(
                pkg / 'materials/M_corrupt.effres', 'MaterialM_corrupt',
                'materials/M_corrupt.effres', 'assets/misc.mat', 'M_misc', corrupt_payload,
            )
            cloth_before = (pkg / 'materials/M_cloth.effres').read_bytes()
            corrupt_before = (pkg / 'materials/M_corrupt.effres').read_bytes()

            (pkg / 'mod.ini').write_text(
                '[Mod]\nformat=3\nid=Test\n'
                '[MaterialM_hair_base]\npath=materials/M_hair_base.effres\n'
                'source.path=assets/hair.mat\nsource.asset=M_hair\ntexture._BaseMap=TexHair\n'
                '[MaterialM_hair_emit]\npath=materials/M_hair_emit.effres\n'
                'source.path=assets/hairt.mat\nsource.asset=M_hairt\ntexture._EmissionMap=TexGlow\n'
                '[MaterialM_cloth]\npath=materials/M_cloth.effres\n'
                'source.path=assets/cloth.mat\nsource.asset=M_cloth\ntexture._BaseMap=TexCloth\n'
                '[MaterialM_corrupt]\npath=materials/M_corrupt.effres\n'
                'source.path=assets/misc.mat\nsource.asset=M_misc\ntexture._BaseMap=TexMisc\n',
                encoding='utf-8',
            )

            result = repair_hair_materials(pkg)
            self.assertEqual(result, {'sections': 0, 'materials': 2})

            for fname in ('M_hair_base.effres', 'M_hair_emit.effres'):
                decoded = _read_material_envelope((pkg / 'materials' / fname).read_bytes())
                self.assertIsNotNone(decoded)
                self.assertIn('float._HairBrowMaskThreshold=0.0', decoded[1].decode('utf-8'))

            self.assertEqual((pkg / 'materials/M_cloth.effres').read_bytes(), cloth_before)
            self.assertEqual((pkg / 'materials/M_corrupt.effres').read_bytes(), corrupt_before)
            self.assertEqual(repair_hair_materials(pkg), {'sections': 0, 'materials': 0})


class ConditionalPassthroughMultiPassTests(unittest.TestCase):
    def test_expands_hairt_second_pass_when_both_slots_are_overridden(self) -> None:
        m0 = _FakeMaterial('M_actor_karin_hair_01')
        m1 = _FakeMaterial('M_actor_karin_hairt_01')
        dup = _FakeObject('S_actor_karin_hair_01_lod0__ctex_0', _FakeMeshData([m0, m1], [0, 0, 0]))
        col = _FakeCollection()
        derived: list[dict[str, Any]] = []
        switchable: dict[str, Any] = {}
        reports: list[dict[str, Any]] = []
        out_objs: list[Any] = []
        box = {'$HairColor': (1,)}

        emitted = expand_conditional_passthrough_passes(
            dup,
            box,
            {0: {'_BaseMap': 'red.dds'}, 1: {'_BaseMap': 'red.dds'}},
            [],
            col,
            derived,
            switchable,
            reports,
            out_objs,
            0,
            apply_overrides_fn=_fake_apply,
            material_assignment_fn=_fake_report,
            box_to_assignment_fn=_fake_box_assign,
        )

        self.assertEqual(len(emitted), 2)
        self.assertEqual(len(out_objs), 2)
        primary, mpass = emitted
        self.assertEqual(mpass.name, f'{dup.name}__mpass1')
        self.assertTrue(mpass['efmi_conditional_passthrough'])
        self.assertEqual(mpass['efmi_effective_material_slot'], 1)
        self.assertEqual([p.material_index for p in primary.data.polygons], [0, 0, 0])
        self.assertEqual([p.material_index for p in mpass.data.polygons], [1, 1, 1])
        self.assertEqual(primary.data.materials[0].name, 'M_actor_karin_hair_01_CT0')
        self.assertEqual(mpass.data.materials[1].name, 'M_actor_karin_hairt_01_CT0')
        self.assertEqual(switchable[primary.name], [('$HairColor', [1])])
        self.assertEqual(switchable[mpass.name], [('$HairColor', [1])])
        self.assertEqual(derived, [{'kind': 'mpass', 'source': dup.name, 'index': 1, 'object': mpass.name}])
        self.assertEqual([(r['object'], r['material_slot']) for r in reports], [
            (primary.name, 0),
            (mpass.name, 1),
        ])
        self.assertEqual(col.objects.items, [mpass])

    def test_slot_zero_only_override_still_emits_second_pass(self) -> None:
        m0 = _FakeMaterial('M_actor_karin_hair_01')
        m1 = _FakeMaterial('M_actor_karin_hairt_01')
        dup = _FakeObject('S_actor_karin_hair_01_lod0__ctex_0', _FakeMeshData([m0, m1], [0, 0]))
        col = _FakeCollection()
        derived: list[dict[str, Any]] = []
        switchable: dict[str, Any] = {}
        reports: list[dict[str, Any]] = []
        out_objs: list[Any] = []

        emitted = expand_conditional_passthrough_passes(
            dup,
            {'$HairColor': (1,)},
            {0: {'_BaseMap': 'silver.dds'}},
            [],
            col,
            derived,
            switchable,
            reports,
            out_objs,
            0,
            apply_overrides_fn=_fake_apply,
            material_assignment_fn=_fake_report,
            box_to_assignment_fn=_fake_box_assign,
        )

        self.assertEqual(len(emitted), 2)
        self.assertEqual(emitted[1].name, f'{dup.name}__mpass1')
        self.assertEqual([p.material_index for p in emitted[1].data.polygons], [1, 1])
        self.assertEqual([(r['object'], r['material_slot']) for r in reports], [(dup.name, 0)])

    def test_single_slot_and_multi_submesh_do_not_spawn_mpass(self) -> None:
        for label, mats, poly_idx in (
            ('single_slot', [_FakeMaterial('M_cloth')], [0, 0]),
            ('multi_submesh', [_FakeMaterial('M_a'), _FakeMaterial('M_b')], [0, 1]),
        ):
            with self.subTest(case=label):
                dup = _FakeObject(f'Obj_{label}', _FakeMeshData(mats, poly_idx))
                col = _FakeCollection()
                derived: list[dict[str, Any]] = []
                switchable: dict[str, Any] = {}
                reports: list[dict[str, Any]] = []
                out_objs: list[Any] = []

                emitted = expand_conditional_passthrough_passes(
                    dup,
                    {'$Switch': (1,)},
                    {0: {'_BaseMap': 'alt.dds'}},
                    [],
                    col,
                    derived,
                    switchable,
                    reports,
                    out_objs,
                    0,
                    apply_overrides_fn=_fake_apply,
                    material_assignment_fn=_fake_report,
                    box_to_assignment_fn=_fake_box_assign,
                )
                self.assertEqual(len(emitted), 1)
                self.assertEqual(derived, [])
                self.assertEqual(col.objects.items, [])


if __name__ == '__main__':
    unittest.main()
