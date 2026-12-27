"""The un-drawn body band: decided from the source mod, added to the package."""
import contextlib
import hashlib
import io
import struct
import tempfile
import unittest
from pathlib import Path

import numpy as np

from studio.pipeline.adapters import AdapterContext, apply_adapters
from studio.pipeline.adapters.body_base import lower_body_coverage
from studio.pipeline.efmi.parser import parse_mod
from studio.pipeline.efmi.vanilla_base import add_body_base_part

_ENVELOPE = struct.Struct('<16sIIQQ32s')
#: Lowest vertex of the fake official body mesh written by ``_raw_effmesh``.
_OFFICIAL_BODY_BOTTOM = 0.73


def _raw_effmesh(path: Path, *, z_low: float, z_high: float) -> None:
    body = bytearray(b'EFFMESH\x00')
    body.extend(struct.pack('<i', 1))
    for text in ('unity', 'test', 'mesh'):
        raw = text.encode()
        body.extend(struct.pack('<B', len(raw)))
        body.extend(raw)
    body.extend(struct.pack('<i', 2))
    positions = (0.0, 0.0, z_low, 0.0, 0.0, z_high)
    body.extend(struct.pack('<i', len(positions)))
    body.extend(struct.pack(f'<{len(positions)}f', *positions))
    for _ in range(11):
        body.extend(struct.pack('<i', 0))
    body.extend(struct.pack('<i', 0))
    path.write_bytes(bytes(body))


def _pack(value) -> bytes:
    if isinstance(value, int):
        return struct.pack('<Q', value)
    raw = str(value).encode('utf-8')
    return struct.pack('<Q', len(raw)) + raw


def _write_authored_mesh(path: Path, *, part: str) -> None:
    file_rel = f'meshes/{path.name}'
    native = b'NATIVE'
    author = b'AUTHOR'
    meta = bytearray()
    meta.extend(_pack('EFF_AUTHOR_RESOURCE_METADATA/3'))
    meta.extend(_pack(1))
    for value in (part, file_rel, 'assets/test/body.asset', 'marker',
                  'deadbeef', 'MaterialM_body'):
        meta.extend(_pack(value))
    meta.extend(_pack(3))
    meta.extend(_pack(9))
    for _ in range(2):
        meta.extend(_pack(0))  # bone paths / shape names
    meta.extend(_pack(0))  # binding hashes
    meta.extend(_pack(0))  # bone bounds
    meta.extend(_pack(0))  # selected native fields
    meta.extend(_pack(len(native)))
    meta.extend(_pack(len(author)))
    meta.extend(_pack(hashlib.sha256(author).hexdigest()))
    payload = native + author
    header = _ENVELOPE.pack(b'EFF_AUTHOR_FILE3', 3, 1, len(meta), len(payload),
                            hashlib.sha256(bytes(meta)).digest())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + bytes(meta) + payload)


def _write_source_mod(root: Path, *, leg_z_low: float, leg_switch: str) -> None:
    """Write a source EFMI mod whose body component draws one lower-body range.

    The component is taken over (``handling = skip``) and draws two ranges:
    an upper-body range that never reaches the body's lower edge, and a
    lower-body range that does.  ``leg_switch`` gates the lower-body range:
    ``''`` leaves it unconditional, any other text is its ``if`` condition.
    """
    meshes = root / 'Meshes'
    meshes.mkdir(parents=True)
    # Two triangles high on the body (0-2) and two past its lower edge (3-5).
    # Each range needs more than one triangle: the parser drops a draw of
    # three or fewer indices as a degenerate placeholder.
    z = (1.40, 1.30, 1.20, leg_z_low + 0.10, leg_z_low, leg_z_low + 0.05)
    vb0 = np.zeros((6, 10), dtype='<f4')
    vb0[:, 2] = z
    (meshes / 'vb0.buf').write_bytes(vb0.tobytes())
    (meshes / 'vb1.buf').write_bytes(np.zeros((6, 2), dtype='<f4').tobytes())
    (meshes / 'ib.buf').write_bytes(
        np.array([0, 1, 2, 0, 2, 1, 3, 4, 5, 3, 5, 4], dtype='<u2').tobytes()
    )
    lower = ['    drawindexed = 6, 6, 0']
    if leg_switch:
        lower = [f'if {leg_switch}'] + lower + ['endif']
    (root / 'mod.ini').write_text(
        '[Constants]\n'
        'global $object_guid = 1\n'
        'global persist $leg = 1\n'
        '\n'
        '[TextureOverride_EntryPoint_Component0]\n'
        'hash = 00000001\n'
        'match_index_count = 12\n'
        'handling = skip\n'
        'run = CommandList_Draw_Component0\n'
        '\n'
        '[CommandList_Draw_Component0]\n'
        'ib = ref Resource_IB\n'
        'vb0 = ref Resource_VB0\n'
        'vb2 = ref Resource_VB0\n'
        'vb1 = ref Resource_VB1\n'
        'drawindexed = 6, 0, 0\n'
        + '\n'.join(lower) + '\n'
        '\n'
        '[Resource_IB]\n'
        'format = DXGI_FORMAT_R16_UINT\n'
        'stride = 6\n'
        'filename = Meshes/ib.buf\n'
        '\n'
        '[Resource_VB0]\n'
        'stride = 40\n'
        'filename = Meshes/vb0.buf\n'
        '\n'
        '[Resource_VB1]\n'
        'stride = 8\n'
        'filename = Meshes/vb1.buf\n',
        encoding='utf-8',
    )


class BodyBaseTests(unittest.TestCase):
    def _packages(self, root: Path, *, thigh_material: str = 'MaterialM_body',
                  extra_sections: str = '') -> tuple[Path, Path]:
        official = root / 'official'
        (official / 'meshes').mkdir(parents=True)
        _raw_effmesh(official / 'meshes' / 'S_actor_test_body_01_lod0.mesh',
                     z_low=_OFFICIAL_BODY_BOTTOM, z_high=1.49)
        package = root / 'package'
        _write_authored_mesh(package / 'meshes' / 'mask.effres', part='PartMask')
        _write_authored_mesh(package / 'meshes' / 'thigh.effres', part='PartThigh')
        _write_authored_mesh(package / 'meshes' / 'cap.effres', part='PartCap')
        (package / 'mod.ini').write_text(
            '[Mod]\nformat=3\nid=Test\n\n'
            '[ReplaceS_actor_test_body_01_lod0]\n'
            'target.asset=S_actor_test_body_01_lod0\n'
            'parts=PartMask,PartThigh,PartCap\n\n'
            '[MaterialM_body]\npath=materials/M.effres\nsource.asset=M_body\n'
            'texture._BaseMap=TextureSkin\n\n'
            '[KeySwitch1]\nkey=0\ntype=cycle\n$switch_1=0,1,2,3\nlabel=leg\n\n'
            '[PartMask]\nmesh=MeshMask\nvisible=($switch_1 == 1)\nmaterial_slot=0\n'
            'material=MaterialM_body\n\n'
            '[PartThigh]\nmesh=MeshThigh\nvisible=($switch_1 == 0)\nmaterial_slot=0\n'
            f'material={thigh_material}\n\n'
            '[PartCap]\nmesh=MeshCap\nvisible=($switch_2 == 1)\nmaterial_slot=0\n'
            'material=MaterialM_body\n\n'
            '[MeshMask]\npath=meshes/mask.effres\n\n'
            '[MeshThigh]\npath=meshes/thigh.effres\n\n'
            '[MeshCap]\npath=meshes/cap.effres\n' + extra_sections, encoding='utf-8')
        return package, official

    def _reader(self):
        shapes = {
            'mask.effres': (0.62, 1.25, 100),
            'thigh.effres': (0.68, 1.14, 1000),
            'cap.effres': (1.30, 1.49, 5000),
            'PartBodyBase_0.effres': (0.68, 1.14, 1000),
        }

        def read(path):
            low, high, triangles = shapes[path.name]
            return {'vertices': [0.0, 0.0, low, 0.0, 0.0, high],
                    'indices': [0] * (triangles * 3)}

        return read

    def _source(self, root: Path, **kwargs) -> Path:
        mod = root / 'mod'
        mod.mkdir()
        _write_source_mod(mod, **kwargs)
        return mod

    def _run_adapter(self, package: Path, official: Path, mod: Path) -> dict:
        reports = apply_adapters(AdapterContext(
            mod_root=mod, package=package, official_package=official,
            extras={'mesh_reader': self._reader()},
        ))
        self.assertEqual(
            [report['name'] for report in reports],
            [
                'body_base', 'cs_material_controls', 'effect_diagnostics',
                'efmittl_translucency', 'profile_supplement',
                'rabbitfx_textures', 'zenkashiki_overlay',
            ],
        )
        return reports[0]

    # --- the geometric rule, with no source-mod decision supplied ----------

    def test_biggest_part_spanning_the_official_edge_is_reused(self):
        with tempfile.TemporaryDirectory() as td:
            package, official = self._packages(Path(td))
            reports = add_body_base_part(package, official, mesh_reader=self._reader())
            self.assertEqual(len(reports), 1)
            self.assertEqual(reports[0]['source_part'], 'PartThigh')
            self.assertEqual(reports[0]['part'], 'PartBodyBase_0')
            self.assertEqual(reports[0]['official_body_bottom'], 0.73)
            text = (package / 'mod.ini').read_text(encoding='utf-8')
            self.assertIn('parts=PartBodyBase_0,PartMask,PartThigh,PartCap', text)
            self.assertIn('[MeshPartBodyBase_0]\npath=meshes/PartBodyBase_0.effres', text)
            self.assertIn('visible=($switch_1 == 1 || $switch_1 == 2 || $switch_1 == 3)', text)

    def test_complex_variant_condition_is_not_approximated(self):
        with tempfile.TemporaryDirectory() as td:
            package, official = self._packages(Path(td))
            ini = package / 'mod.ini'
            text = ini.read_text(encoding='utf-8')
            text = text.replace(
                'visible=($switch_1 == 0)\nmaterial_slot=0',
                'visible=(($switch_1 == 0) && ($switch_2 == 1))\nmaterial_slot=0',
                1,
            )
            text = text.replace(
                'visible=($switch_1 == 1)\nmaterial_slot=0',
                'visible=1\nmaterial_slot=0',
                1,
            )
            text = text.replace(
                'visible=($switch_2 == 1)\nmaterial_slot=0',
                'visible=1\nmaterial_slot=0',
                1,
            )
            ini.write_text(text, encoding='utf-8')
            self.assertEqual(
                add_body_base_part(package, official, mesh_reader=self._reader()), []
            )
            self.assertNotIn('PartBodyBase_0', ini.read_text(encoding='utf-8'))
            self.assertFalse((package / 'meshes' / 'PartBodyBase_0.effres').exists())

    def test_cloned_mesh_declares_the_new_part_in_its_envelope(self):
        with tempfile.TemporaryDirectory() as td:
            package, official = self._packages(Path(td))
            add_body_base_part(package, official, mesh_reader=self._reader())
            clone = package / 'meshes' / 'PartBodyBase_0.effres'
            self.assertTrue(clone.is_file())
            raw = clone.read_bytes()
            _magic, _version, _kind, meta_len, _payload, digest = _ENVELOPE.unpack_from(raw, 0)
            meta = raw[_ENVELOPE.size:_ENVELOPE.size + meta_len]
            self.assertEqual(digest, hashlib.sha256(meta).digest())
            self.assertIn(b'PartBodyBase_0', meta)
            self.assertIn(b'meshes/PartBodyBase_0.effres', meta)

    def test_no_raw_native_mesh_is_copied(self):
        with tempfile.TemporaryDirectory() as td:
            package, official = self._packages(Path(td))
            add_body_base_part(package, official, mesh_reader=self._reader())
            copied = [p.name for p in (package / 'meshes').iterdir() if p.suffix == '.mesh']
            self.assertEqual(copied, [])

    def test_missing_official_mesh_is_skipped(self):
        with tempfile.TemporaryDirectory() as td:
            package, official = self._packages(Path(td))
            (official / 'meshes' / 'S_actor_test_body_01_lod0.mesh').unlink()
            self.assertEqual(add_body_base_part(package, official, mesh_reader=self._reader()), [])

    def test_non_body_targets_are_untouched(self):
        with tempfile.TemporaryDirectory() as td:
            package, official = self._packages(Path(td))
            (package / 'mod.ini').write_text(
                '[Mod]\nformat=3\nid=Test\n\n'
                '[ReplaceS_actor_test_face_01_lod0]\n'
                'target.asset=S_actor_test_face_01_lod0\nparts=PartFace\n\n'
                '[PartFace]\nmesh=MeshFace\nvisible=1\nmaterial_slot=0\n',
                encoding='utf-8')
            self.assertEqual(add_body_base_part(package, official, mesh_reader=self._reader()), [])

    # --- the decision read from the source mod's draw plan ------------------

    def test_taken_over_and_covered_in_every_state_adds_no_base(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            package, official = self._packages(root)
            mod = self._source(root, leg_z_low=0.50, leg_switch='')
            before = (package / 'mod.ini').read_bytes()

            report = self._run_adapter(package, official, mod)

            self.assertEqual(report['added_parts'], [])
            self.assertEqual(
                report['applied'],
                ['S_actor_test_body_01_lod0: skipped (author draws reach below '
                 'the official body in every switch state)'],
            )
            coverage = report['evidence']['lower_body_coverage'][
                'S_actor_test_body_01_lod0']
            self.assertEqual(coverage['total_state_count'], 1)
            self.assertEqual(coverage['uncovered_state_count'], 0)
            self.assertIn(0, report['evidence']['taken_over_components'])
            # Nothing was written: no base Part, no mesh clone.
            self.assertEqual((package / 'mod.ini').read_bytes(), before)
            self.assertFalse((package / 'meshes' / 'PartBodyBase_0.effres').exists())

    def test_taken_over_but_not_covered_in_every_state_adds_the_base(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            package, official = self._packages(root)
            # The lower-body draw only exists while ``$leg == 1``; with
            # ``$leg == 0`` nothing reaches the body's lower edge.
            mod = self._source(root, leg_z_low=0.50, leg_switch='$leg == 1')

            report = self._run_adapter(package, official, mod)

            self.assertEqual(report['added_parts'], ['PartBodyBase_0'])
            self.assertTrue((package / 'meshes' / 'PartBodyBase_0.effres').is_file())
            coverage = report['evidence']['lower_body_coverage'][
                'S_actor_test_body_01_lod0']
            self.assertEqual(coverage['total_state_count'], 2)
            self.assertEqual(coverage['uncovered_state_count'], 1)
            self.assertEqual(coverage['uncovered_states'], ['$leg=0'])
            # In that state the draws stop at z 1.20, so the band from the
            # body's lowest point (0.73) up to there is the hole.
            self.assertEqual(coverage['uncovered_z'], {'$leg=0': [0.73, 1.2]})
            # The base is visible where its source Part is not; it is not
            # narrowed to the one state that needs it, and the report says so.
            self.assertTrue(any(
                'undrawn in 1 of 2 switch states, z 0.7300-1.2000 left undrawn'
                in line
                for line in report['downgrade']
            ))

    def _same_mesh_variant(self, root: Path, visible: str) -> tuple[Path, Path, Path]:
        package, official = self._packages(
            root, extra_sections=(
                '\n[PartThigh__cvar1]\nmesh=MeshThighVar\n'
                f'visible={visible}\nmaterial_slot=0\nmaterial=MaterialM_body_3\n\n'
                '[MeshThighVar]\npath=meshes/thigh.effres\n'
            ),
        )
        ini = package / 'mod.ini'
        ini.write_text(
            ini.read_text(encoding='utf-8').replace(
                'parts=PartMask,PartThigh,PartCap', 'parts=PartMask,PartThigh,PartThigh__cvar1,PartCap',
            ),
            encoding='utf-8',
        )
        mod = root / 'mod'
        mod.mkdir()
        _write_source_mod(mod, leg_z_low=0.50, leg_switch='$leg == 1')
        return package, official, mod

    def test_same_mesh_variant_state_is_left_out_of_the_base(self):
        # The colour variant draws the source mesh in ``$switch_1 == 1``;
        # the base must not draw it there too.
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            package, official, mod = self._same_mesh_variant(
                root, '($switch_1 == 1)',
            )
            report = self._run_adapter(package, official, mod)
            self.assertEqual(report['added_parts'], ['PartBodyBase_0'])
            text = (package / 'mod.ini').read_text(encoding='utf-8')
            self.assertIn(
                '[PartBodyBase_0]\nmesh=MeshPartBodyBase_0\nvisible=($switch_1 == 2 || $switch_1 == 3)\n',
                text,
            )

    def test_same_mesh_variant_covering_the_whole_complement_skips_the_base(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            package, official, mod = self._same_mesh_variant(
                root, '($switch_1 == 1 || $switch_1 == 2 || $switch_1 == 3)',
            )
            before = (package / 'mod.ini').read_bytes()
            reports = add_body_base_part(
                package, official, mesh_reader=self._reader(),
            )
            self.assertEqual(reports, [{
                'target': 'S_actor_test_body_01_lod0',
                'part': None,
                'skipped': 'same-mesh variant draws it in every remaining state',
                'official_body_bottom': 0.73,
            }])
            self.assertEqual((package / 'mod.ini').read_bytes(), before)
            self.assertFalse((package / 'meshes' / 'PartBodyBase_0.effres').exists())

    def test_same_mesh_variant_with_an_unresolved_condition_keeps_the_whole_base(self):
        # The variant's ``visible=`` names another variable: it cannot narrow
        # the complement, so the base is added un-narrowed and the report row
        # names the variant.
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            package, official, mod = self._same_mesh_variant(
                root, '($switch_2 == 1)',
            )
            rows = add_body_base_part(
                package, official, mesh_reader=self._reader(),
            )
            self.assertEqual(rows[0]['part'], 'PartBodyBase_0')
            self.assertEqual(rows[0]['excluded_values'], [])
            self.assertEqual(rows[0]['unexcluded_variants'], ['PartThigh__cvar1'])
            text = (package / 'mod.ini').read_text(encoding='utf-8')
            self.assertIn(
                'visible=($switch_1 == 1 || $switch_1 == 2 || $switch_1 == 3)', text,
            )

    def test_cross_buffer_rebind_and_duplicate_ranges_use_the_draw_binding(self):
        """Coverage measures each draw's own binding, not the component default."""
        with tempfile.TemporaryDirectory() as td:
            mod = Path(td) / 'mod'
            meshes = mod / 'Meshes'
            meshes.mkdir(parents=True)
            # Both draws use indices (0, 6).  The conditional draw on the
            # component default reaches below the body; the unconditional
            # draw rebinds a high VB0.  Correct coverage for ``$leg=1`` is
            # therefore negative, even though both draws share first/count.
            low = np.zeros((6, 10), dtype='<f4')
            low[:, 2] = (0.60, 0.50, 0.55, 0.60, 0.50, 0.55)
            high = np.zeros((6, 10), dtype='<f4')
            high[:, 2] = (1.40, 1.30, 1.20, 1.40, 1.30, 1.20)
            (meshes / 'vb0_low.buf').write_bytes(low.tobytes())
            (meshes / 'vb0_high.buf').write_bytes(high.tobytes())
            (meshes / 'vb1.buf').write_bytes(np.zeros((6, 2), dtype='<f4').tobytes())
            (meshes / 'ib.buf').write_bytes(
                np.array([0, 1, 2, 0, 2, 1], dtype='<u2').tobytes()
            )
            (mod / 'mod.ini').write_text(
                '[Constants]\n'
                'global $object_guid = 1\n'
                'global persist $leg = 1\n'
                '\n'
                '[TextureOverride_EntryPoint_Component0]\n'
                'hash = 00000001\n'
                'match_index_count = 6\n'
                'handling = skip\n'
                'run = CommandList_Draw_Component0\n'
                '\n'
                '[CommandList_Draw_Component0]\n'
                'ib = ref Resource_IB\n'
                'vb0 = ref Resource_VB0_LOW\n'
                'vb2 = ref Resource_VB0_LOW\n'
                'vb1 = ref Resource_VB1\n'
                'if $leg == 0\n'
                'drawindexed = 6, 0, 0\n'
                'endif\n'
                'vb0 = ref Resource_VB0_HIGH\n'
                'vb2 = ref Resource_VB0_HIGH\n'
                'drawindexed = 6, 0, 0\n'
                '\n'
                '[Resource_IB]\n'
                'format = DXGI_FORMAT_R16_UINT\n'
                'stride = 6\n'
                'filename = Meshes/ib.buf\n'
                '\n'
                '[Resource_VB0_LOW]\n'
                'stride = 40\n'
                'filename = Meshes/vb0_low.buf\n'
                '\n'
                '[Resource_VB0_HIGH]\n'
                'stride = 40\n'
                'filename = Meshes/vb0_high.buf\n'
                '\n'
                '[Resource_VB1]\n'
                'stride = 8\n'
                'filename = Meshes/vb1.buf\n',
                encoding='utf-8',
            )

            with contextlib.redirect_stdout(io.StringIO()):
                parsed = parse_mod(mod)
            coverage = lower_body_coverage(parsed, mod, _OFFICIAL_BODY_BOTTOM)

            self.assertEqual(coverage.plan.total_state_count, 2)
            self.assertEqual(coverage.uncovered, ['$leg=1'])
            self.assertEqual(set(coverage.uncovered_z), {'$leg=1'})
            low, high = coverage.uncovered_z['$leg=1']
            self.assertAlmostEqual(low, _OFFICIAL_BODY_BOTTOM)
            self.assertAlmostEqual(high, 1.2)

    def test_component_that_does_not_reach_the_lower_edge_never_covers(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            package, official = self._packages(root)
            # Both draws sit above the official body's lowest point, however
            # many states the mod has.
            mod = self._source(root, leg_z_low=0.80, leg_switch='')

            report = self._run_adapter(package, official, mod)

            self.assertEqual(report['added_parts'], ['PartBodyBase_0'])
            coverage = report['evidence']['lower_body_coverage'][
                'S_actor_test_body_01_lod0']
            self.assertEqual(coverage['uncovered_state_count'], 1)

    def test_base_with_non_skin_textures_is_reported(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # The biggest Part spanning the body's lower edge is a stocking:
            # the base copies it, so the whole lower body would wear it.
            package, official = self._packages(
                root,
                thigh_material='MaterialM_stocking',
                extra_sections='[MaterialM_stocking]\ntexture._BaseMap=TextureStocking\n',
            )
            mod = self._source(root, leg_z_low=0.50, leg_switch='$leg == 1')

            report = self._run_adapter(package, official, mod)

            self.assertEqual(report['added_parts'], ['PartBodyBase_0'])
            self.assertEqual(len(report['warnings']), 1)
            self.assertIn('PartBodyBase_0', report['warnings'][0])
            self.assertIn('TextureStocking', report['warnings'][0])
            self.assertIn('TextureSkin', report['warnings'][0])


class CoverageStateSpaceTests(unittest.TestCase):
    """Switches that gate no draw reaching the body edge do not sample the answer.

    M18: Kay Sugar Rush has 75 million switch states; only ``$Socks`` gates
    the draws that reach below the body.  The sampled plan could not prove
    coverage, so the adapter added a whole-body copy that showed under the
    socks.
    """

    def test_unrelated_switches_leave_the_proof_exhaustive(self):
        from unittest import mock

        from studio.pipeline.efmi.model import ComponentDef, DrawRange, ParsedMod

        def draw(first, condition):
            return DrawRange(component_id=0, count=3, first=first, conditions=[condition],
                             mesh_name='Body', commented_vertex_count=None)

        # Draws 0 and 1 reach below the body, one per $leg state (bare legs
        # or socks); the 13 accessory draws sit above it.
        draws = [draw(0, '$leg == 0'), draw(3, '$leg == 1')]
        draws += [draw(6 + 3 * i, f'$acc{i} == 1') for i in range(13)]
        z = {(0, 0): (0.1, 1.0), (0, 1): (0.2, 1.0)}
        z.update({(0, 2 + i): (1.2, 1.4) for i in range(13)})
        swaps = {'$leg': {'values': [0, 1]}}
        swaps.update({f'$acc{i}': {'values': [0, 1]} for i in range(13)})
        parsed = ParsedMod(
            pre_kv={}, sections=[], resources={}, root=None, ini_path=None,
            components={0: ComponentDef(0, draws=draws, hash='00000000')},
            defaults={}, key_swaps=swaps,
        )
        with mock.patch('studio.pipeline.adapters.body_base._draw_z_ranges', return_value=z):
            coverage = lower_body_coverage(parsed, Path('.'), _OFFICIAL_BODY_BOTTOM)
        self.assertTrue(coverage.exhaustive)
        self.assertTrue(coverage.fully_covered)
        self.assertEqual(coverage.plan.total_state_count, 2)


if __name__ == '__main__':
    unittest.main()
