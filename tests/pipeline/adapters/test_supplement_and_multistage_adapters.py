"""Tests for multi-stage adapters, efmi2eff.json v2 supplements, and 5-ledger gap detection."""
from __future__ import annotations

import json
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from studio.pipeline.adapters import (
    AdapterContext,
    collect_export_policies,
    decide_materials,
    run_slot_map_adapters,
)
from studio.pipeline.blender.export.transfer import filter_unmodified_targets
from studio.pipeline.diagnostics import build_actionable_gaps
from studio.pipeline.efmi.parser import parse_mod
from studio.pipeline.supplement import (
    apply_slot_map_supplement,
    validate_supplement,
)


def _write_minimal_mod(root: Path, ini_text: str) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / 'mod.ini').write_text(ini_text, encoding='utf-8')
    # Write a tiny valid 12-index R32_UINT IB (4 triangles) + DDS placeholder.
    (root / 'Buffers').mkdir(exist_ok=True)
    (root / 'Textures').mkdir(exist_ok=True)
    (root / 'Buffers' / 'comp2.ib').write_bytes(
        struct.pack('<12I', 0, 1, 2, 2, 1, 3, 4, 5, 6, 6, 5, 7)
    )
    (root / 'Textures' / 'Components-5 t=9750205d.dds').write_bytes(b'DDS ' + b'\x00' * 124)
    (root / 'Textures' / 'alt_diffuse.dds').write_bytes(b'DDS ' + b'\x00' * 124)


def _sample_mod_ini() -> str:
    return """\
[Constants]
global $object_guid = 1
global persist $mode = 0

[KeySwap_Mode]
key = 1
type = cycle
$mode = 0,1

[TextureOverride_EntryPoint_Component2]
hash = cb71c5cd
match_index_count = 21849
handling = skip
run = CommandList_Draw_Component2

[CommandList_Draw_Component2]
ib = Resource_Comp2_IB
vb0 = Resource_Comp2_Pos
if $broken_guard == 1 && $mystery_var == 2
    drawindexed = 6, 0, 0
endif

[CommandList_OrphanBranch]
ib = Resource_Comp2_IB
vb0 = Resource_Comp2_Pos
if $mode == 0
    ps-t0 = Resource_Alt_Diffuse
    drawindexed = 6, 0, 0
elif $mode == 1
    ps-t0 = Resource_Tex5
    drawindexed = 6, 6, 0
endif

[Resource_Comp2_IB]
type = Buffer
format = DXGI_FORMAT_R32_UINT
filename = Buffers/comp2.ib

[Resource_Comp2_Pos]
type = Buffer
stride = 40
filename = Buffers/comp2.ib

[Resource_Tex5]
filename = Textures/Components-5 t=9750205d.dds

[Resource_Alt_Diffuse]
filename = Textures/alt_diffuse.dds
"""


class MultiStageSupplementTests(unittest.TestCase):
    def test_parse_supplement_repairs_branches_and_replays_orphan_commandlist(self):
        with tempfile.TemporaryDirectory() as td:
            mod_root = Path(td) / 'rossi_mod'
            _write_minimal_mod(mod_root, _sample_mod_ini())

            # Baseline without supplement: Component 2 has 1 draw gated by unknown variables,
            # and CommandList_OrphanBranch was never reached.
            base = parse_mod(mod_root, apply_supplement=False)
            self.assertIn(2, base.components)
            self.assertEqual(len(base.components[2].draws), 1)

            gaps = build_actionable_gaps(mod_root, parsed=base)
            self.assertTrue(gaps['has_gaps'])
            self.assertIn(
                '$mystery_var',
                gaps['branch_and_draw_anomalies']['unknown_condition_variables'],
            )
            orphan_names = [
                row['section']
                for row in gaps['branch_and_draw_anomalies']['orphan_ini_draw_sections']
            ]
            self.assertIn('CommandList_OrphanBranch', orphan_names)

            # Now apply declarative supplement repairing variables, stripping broken guard,
            # and replaying CommandList_OrphanBranch through native BranchTracker.
            profile = {
                'schema_version': 2,
                'supplement': {
                    'parse': {
                        'runtime_guards': ['$broken_guard'],
                        'switch_domains': {
                            '$mystery_var': {'values': [0, 2], 'default': 2, 'label': '神秘开关'},
                        },
                        'patch_draws': [
                            {
                                'match': {'component': 2, 'draw_index': 0},
                                'remove_conditions': ['$broken_guard == 1'],
                                'set_textures': {'Diffuse': 'Resource_Alt_Diffuse'},
                            }
                        ],
                        'extra_entry_runs': [
                            {
                                'component': 2,
                                'section': 'CommandList_OrphanBranch',
                                'pre_conditions': ['$mystery_var == 2'],
                            }
                        ],
                        'insert_draws': [
                            {
                                'component': 2,
                                'clone_from': {'component': 2, 'draw_index': 0},
                                'mesh_name': 'Component2_Cloned',
                                'conditions': ['$mystery_var == 0'],
                                'texture_refs': {'Diffuse': 'Resource_Tex5'},
                            }
                        ],
                    },
                },
            }

            val = validate_supplement(mod_root, profile)
            self.assertTrue(val['valid'], msg=f'unexpected errors: {val["errors"]}')
            self.assertEqual(val['before_after']['draws']['before'], 1)
            # 1 original + 2 replayed from CommandList_OrphanBranch (if/elif) + 1 cloned = 4
            self.assertEqual(val['before_after']['draws']['after'], 4)
            self.assertEqual(val['before_after']['unknown_variables']['after'], [])

            patched = parse_mod(mod_root, profile=profile)
            self.assertEqual(len(patched.components[2].draws), 4)
            self.assertEqual(
                patched.components[2].draws[0].texture_refs.get('Diffuse'),
                'Resource_Alt_Diffuse',
            )

    def test_slot_map_and_export_policy_handle_rossi_drift_and_unmodified_targets(self):
        with tempfile.TemporaryDirectory() as td:
            mod_root = Path(td) / 'rossi_mod'
            _write_minimal_mod(mod_root, _sample_mod_ini())
            parsed = parse_mod(mod_root, apply_supplement=False)

            official_meshes = [
                {
                    'file': 'S_actor_wulfa_body_01_lod0.mesh',
                    'name': 'S_actor_wulfa_body_01_lod0',
                    'lod': 0,
                    'index_count': 23220,
                    'vertex_count': 5000,
                    'submeshes': [(0, 0, 23220, 0, 0, 5000)],
                    'bone_paths': ['root/spine', 'root/tail_01', 'root/ear_L'],
                    'bone_index_paths': [],
                    'index_hash': 'deadbeef',
                },
            ]
            slot_map = {
                'mod_root': str(mod_root),
                'source_package': '',
                'components': {},
                'donor_only_components': {},
                'texture_sections': {},
                'total_slots': 0,
                'warnings': ['component 2: no official mesh matches index count 21849'],
            }
            profile = {
                'schema_version': 2,
                'supplement': {
                    'slot_map': {
                        'component_targets': {
                            '2': {
                                'official_mesh': 'S_actor_wulfa_body_01_lod0',
                                'submesh': 0,
                                'bone_palette_fallback': True,
                            },
                        },
                        'texture_hash_aliases': {
                            '9750205d': {
                                'official_texture': 'TextureT_actor_wulfa_face_01_D',
                                'component': 2,
                                'kind': 'Diffuse',
                            },
                        },
                    },
                    'material_decisions': [
                        {
                            'component': 2,
                            'source_index': 0,
                            'textures': {'Diffuse': 'Resource_Alt_Diffuse'},
                            'material_props': {'float._Cutoff': 0.5},
                        },
                    ],
                    'export': {
                        'keep_unmodified_targets': [
                            'S_actor_wulfa_hairshadow_01_lod0',
                            'S_actor_wulfa_eyeshadow_01_lod0',
                        ],
                    },
                },
            }

            ctx = AdapterContext(
                mod_root=mod_root,
                package=None,
                official_package=None,
                parsed=parsed,
                profile=profile,
            )
            records = run_slot_map_adapters(slot_map, official_meshes, ctx)
            self.assertTrue(records)
            self.assertIn('2', slot_map['components'])
            self.assertEqual(
                slot_map['components']['2']['official_name'],
                'S_actor_wulfa_body_01_lod0',
            )
            self.assertEqual(len(slot_map['components']['2']['slots']), 3)
            self.assertEqual(slot_map['warnings'], [])
            self.assertIn('TextureT_actor_wulfa_face_01_D', slot_map['texture_sections'])

            # Material decisions from priority=0 profile_supplement must resolve.
            decisions = decide_materials(ctx)
            self.assertIn((2, 0), decisions)
            self.assertEqual(decisions[(2, 0)].textures.get('Diffuse'), 'Resource_Alt_Diffuse')
            self.assertEqual(decisions[(2, 0)].material_props.get('float._Cutoff'), 0.5)

            # Export policy must preserve unmodified hairshadow/eyeshadow targets.
            policies = collect_export_policies(ctx)
            self.assertIn('S_actor_wulfa_hairshadow_01_lod0', policies['keep_unmodified_targets'])

            class _FakeObj:
                def __init__(self, name: str, polys: int) -> None:
                    self.name = name
                    self.hide_render = False
                    self.data = SimpleNamespace(polygons=[None] * polys)

                def get(self, _k, default=None):
                    return default

            obj_hair = _FakeObj('C4_hairshadow', 134)
            obj_other = _FakeObj('C9_unchanged', 50)
            officials = {
                'S_actor_wulfa_hairshadow_01_lod0': _FakeObj('S_actor_wulfa_hairshadow_01_lod0', 134),
                'S_actor_wulfa_other_01_lod0': _FakeObj('S_actor_wulfa_other_01_lod0', 50),
            }
            tokens = {
                'C4_hairshadow': 'S_actor_wulfa_hairshadow_01_lod0',
                'C9_unchanged': 'S_actor_wulfa_other_01_lod0',
            }
            kept, skipped = filter_unmodified_targets(
                [obj_hair, obj_other],
                lambda o: tokens[o.name],
                lambda tok: officials[tok],
                {},
                {'C4_hairshadow': 0.99, 'C9_unchanged': 0.99},
                {'C4_hairshadow': False, 'C9_unchanged': False},
                keep_targets=policies['keep_unmodified_targets'],
            )
            self.assertEqual([o.name for o in kept], ['C4_hairshadow'])
            self.assertEqual([s['target_token'] for s in skipped], ['S_actor_wulfa_other_01_lod0'])

    def test_validator_rejects_bad_effmat_keys_missing_sections_and_oob_ib(self):
        with tempfile.TemporaryDirectory() as td:
            mod_root = Path(td) / 'bad_mod'
            _write_minimal_mod(mod_root, _sample_mod_ini())
            bad_profile = {
                'supplement': {
                    'parse': {
                        'extra_entry_runs': [
                            {'component': 2, 'section': 'CommandList_DoesNotExist'},
                        ],
                        'patch_draws': [
                            {'match': {'component': 99, 'draw_index': 0}, 'drop': True},
                        ],
                        'insert_draws': [
                            {
                                'component': 2,
                                'first': 0,
                                'count': 999,
                                'resources': {'ib': 'Resource_Comp2_IB'},
                            },
                        ],
                    },
                    'material_decisions': [
                        {
                            'component': 2,
                            'source_index': 0,
                            'textures': {'Diffuse': 'Resource_NoSuchTex'},
                            'material_props': {'linear._BaseMap': 1},
                        },
                    ],
                },
            }
            val = validate_supplement(mod_root, bad_profile)
            self.assertFalse(val['valid'])
            joined = '\n'.join(val['errors'])
            self.assertIn('CommandList_DoesNotExist', joined)
            self.assertIn('matched 0 draws', joined)
            self.assertIn('out of bounds', joined)
            self.assertIn('Resource_NoSuchTex', joined)
            self.assertIn('forbidden EFFMAT key', joined)

    def test_split_mesh_hide_official_targets_merged_bones_and_report_diagnostics(self):
        from studio.core.conversion_summary import build_conversion_summary

        with tempfile.TemporaryDirectory() as td:
            mod_root = Path(td) / 'rossi_split'
            _write_minimal_mod(mod_root, _sample_mod_ini())
            parsed = parse_mod(mod_root)
            official_meshes = [
                {
                    'file': 'S_actor_wulfa_hair_02_lod0.mesh',
                    'name': 'S_actor_wulfa_hair_02_lod0',
                    'lod': 0,
                    'index_count': 18471,
                    'vertex_count': 5053,
                    'submeshes': [(0, 0, 18471, 0, 0, 5053)],
                    'bone_paths': ['Root/Spine', 'Root/Tail01', 'Root/EarL'],
                },
                {
                    'file': 'S_actor_wulfa_cloth_07_lod0.mesh',
                    'name': 'S_actor_wulfa_cloth_07_lod0',
                    'lod': 0,
                    'index_count': 3378,
                    'vertex_count': 836,
                    'submeshes': [(0, 0, 3378, 0, 0, 836)],
                    'bone_paths': ['Root/Spine', 'Root/L_Thigh', 'Root/R_Thigh'],
                },
            ]
            slot_map = {
                'components': {},
                'donor_only_components': {},
                'texture_sections': {},
                'warnings': [],
                'total_slots': 0,
            }
            profile = {
                'schema_version': 2,
                'supplement': {
                    'slot_map': {
                        'component_targets': {
                            '2': {
                                'official_mesh': 'S_actor_wulfa_hair_02_lod0',
                                'extra_bone_meshes': ['S_actor_wulfa_cloth_07_lod0'],
                            },
                        },
                    },
                    'export': {
                        'hide_official_targets': ['S_actor_wulfa_cloth_07_lod0'],
                    },
                },
            }
            ctx = AdapterContext(
                mod_root=mod_root,
                package=None,
                official_package=None,
                parsed=parsed,
                profile=profile,
            )
            run_slot_map_adapters(slot_map, official_meshes, ctx)
            c2_slots = slot_map['components']['2']['slots']
            # 3 bones from hair_02 + 2 unique extra bones from cloth_07 = 5 slots.
            self.assertEqual(len(c2_slots), 5)
            policies = collect_export_policies(ctx)
            self.assertEqual(policies['hide_official_targets'], ['S_actor_wulfa_cloth_07_lod0'])

            # Conversion summary must surface skin_sanitized, split_mesh_overlaps, and unresolved_textures.
            rep_file = Path(td) / 'rossi-conversion-report.json'
            rep_file.write_text(
                json.dumps({
                    'export': {'meshes': 37, 'materials': 40, 'textures': 19, 'effects': 0},
                    'skin_sanitized': [
                        {'object': 'C2_tail', 'removed_groups': ['vg_8205', 'vg_8206'], 'reassigned_vertices': 3756},
                        {'object': 'C2_tail__mpass1', 'removed_groups': ['vg_8205', 'vg_8206'], 'reassigned_vertices': 3756},
                    ],
                    'actionable_gaps': {
                        'split_mesh_overlaps': [
                            {
                                'component_id': 2,
                                'mapped_official': 'S_actor_wulfa_hair_02_lod0',
                                'source_match_index_count': 21849,
                                'official_index_count': 18471,
                                'index_delta': 3378,
                                'overlapping_vanilla_mesh': 'S_actor_wulfa_cloth_07_lod0',
                                'overlapping_index_count': 3378,
                            }
                        ],
                        'unresolved_resources': {
                            'unresolved_textures': [{'resource': 'Resource_Texture0', 'filename': 'Textures/foo.dds'}],
                        },
                    },
                }),
                encoding='utf-8',
            )
            summary = build_conversion_summary(
                status='done',
                artifacts={'reports': str(rep_file), 'out': td},
            )
            cats = [d['category'] for d in summary['diagnostics']]
            self.assertIn('rigging', cats)
            self.assertIn('component', cats)
            self.assertIn('texture', cats)
            self.assertEqual(summary['warningCount'], 2)
            # Duplicate __mpass1 entry should be deduplicated into a single rigging warning.
            self.assertEqual(sum(1 for d in summary['diagnostics'] if d['category'] == 'rigging'), 1)

    def test_deterministic_split_mesh_solver_and_preservation(self) -> None:
        """Core split_mesh_solver finds exact 2-sum splits, correlates shuffled slots & routes draws."""
        import struct
        from types import SimpleNamespace
        from unittest import mock

        from studio.pipeline.blender.split_mesh_solver import (
            assign_draws_to_split_targets,
            find_split_mesh_match,
            solve_split_bone_palette,
        )
        from studio.pipeline.efmi.model import ComponentDef, DrawRange, ParsedMod, ResourceDef

        with tempfile.TemporaryDirectory() as td:
            mod_root = Path(td) / 'mod'
            pkg_dir = Path(td) / 'official'
            (mod_root / 'Buffers').mkdir(parents=True)
            (pkg_dir / 'meshes').mkdir(parents=True)
            # Write dummy placeholder mesh files so is_file() checks succeed.
            (pkg_dir / 'meshes' / 'S_actor_x_hair_02_lod0.mesh').write_bytes(b'x')
            (pkg_dir / 'meshes' / 'S_actor_x_cloth_07_lod0.mesh').write_bytes(b'x')

            # Mod has 2 draws: draw 0 (verts 0..2 near z=1.5, bone slot 2 -> Head, slot 3 -> Ear)
            # and draw 1 (verts 3..5 near z=0.5, bone slot 0 -> Thigh, slot 1 -> Spine).
            # Notice the mod's slot order [Thigh, Spine, Head, Ear] does NOT match
            # naive concatenation [Spine, Head, Ear, Thigh]!
            ib_data = struct.pack('<6I', 0, 1, 2, 3, 4, 5)
            (mod_root / 'Buffers' / 'c2.ib').write_bytes(ib_data)

            # VB0 stride 16 = 3 float32 positions + 1 uint32 packed normal/tangent frame.
            mod_positions = [
                (0.0, 0.0, 1.50), (0.05, 0.0, 1.55), (0.10, 0.0, 1.60),  # draw 0 (head/ear)
                (0.0, 0.0, 0.50), (0.05, 0.0, 0.55), (0.10, 0.0, 0.60),  # draw 1 (thigh/spine)
            ]
            vb0_bytes = b''.join(struct.pack('<3fI', *p, 0) for p in mod_positions)
            (mod_root / 'Buffers' / 'c2.vb0').write_bytes(vb0_bytes)

            # VB2 stride 16 = 4 uint16 weights + 4 uint16 indices (or float4 + uint4; use stride 32).
            # Check decode_blend stride 32: 4 float32 weights + 4 uint32 indices.
            vb2_rows = [
                ((0.8, 0.2, 0.0, 0.0), (2, 3, 0, 0)),  # v0: 0.8 slot2 (Head), 0.2 slot3 (Ear)
                ((0.2, 0.8, 0.0, 0.0), (2, 3, 0, 0)),  # v1: 0.2 slot2 (Head), 0.8 slot3 (Ear)
                ((0.0, 1.0, 0.0, 0.0), (2, 3, 0, 0)),  # v2: 1.0 slot3 (Ear)
                ((0.9, 0.1, 0.0, 0.0), (0, 1, 0, 0)),  # v3: 0.9 slot0 (Thigh), 0.1 slot1 (Spine)
                ((0.1, 0.9, 0.0, 0.0), (0, 1, 0, 0)),  # v4: 0.1 slot0 (Thigh), 0.9 slot1 (Spine)
                ((0.5, 0.5, 0.0, 0.0), (0, 1, 0, 0)),  # v5: 0.5 slot0 (Thigh), 0.5 slot1 (Spine)
            ]
            vb2_bytes = b''.join(
                struct.pack('<4f4I', *w, *b) for w, b in vb2_rows
            )
            (mod_root / 'Buffers' / 'c2.vb2').write_bytes(vb2_bytes)

            comp = ComponentDef(
                component_id=2,
                hash='cb71c5cd',
                match_index_count=21849,
                draws=[
                    DrawRange(
                        component_id=2,
                        first=0,
                        count=3,
                        mesh_name='ear',
                        conditions=[],
                        commented_vertex_count=3,
                        resources={'ib': 'ResIB', 'vb0': 'ResVB0', 'vb2': 'ResVB2'},
                    ),
                    DrawRange(
                        component_id=2,
                        first=3,
                        count=3,
                        mesh_name='pants',
                        conditions=[],
                        commented_vertex_count=3,
                        resources={'ib': 'ResIB', 'vb0': 'ResVB0', 'vb2': 'ResVB2'},
                    ),
                ],
            )
            parsed = ParsedMod(
                root=mod_root,
                ini_path=mod_root / 'mod.ini',
                pre_kv={},
                sections=[],
                components={2: comp},
                resources={
                    'ResIB': ResourceDef(name='ResIB', format='DXGI_FORMAT_R32_UINT', filename='Buffers/c2.ib'),
                    'ResVB0': ResourceDef(name='ResVB0', stride=16, filename='Buffers/c2.vb0'),
                    'ResVB2': ResourceDef(name='ResVB2', stride=32, filename='Buffers/c2.vb2'),
                },
                defaults={},
                key_swaps={},
            )

            unclaimed = [
                {
                    'file': 'S_actor_x_hair_02_lod0.mesh',
                    'name': 'S_actor_x_hair_02_lod0',
                    'lod': 0,
                    'index_count': 18471,
                    'vertex_count': 3,
                    'submeshes': [(0, 0, 18471, 0, 0, 3)],
                    'bone_paths': ['Root/Spine', 'Root/Head', 'Root/Ear'],
                },
                {
                    'file': 'S_actor_x_cloth_07_lod0.mesh',
                    'name': 'S_actor_x_cloth_07_lod0',
                    'lod': 0,
                    'index_count': 3378,
                    'vertex_count': 3,
                    'submeshes': [(0, 0, 3378, 0, 0, 3)],
                    'bone_paths': ['Root/Spine', 'Root/Thigh'],
                },
                {
                    'file': 'S_actor_x_vfx_01_lod0.mesh',
                    'name': 'S_actor_x_vfx_01_lod0',
                    'lod': 0,
                    'index_count': 4068,
                    'vertex_count': 3,
                    'submeshes': [(0, 0, 4068, 0, 0, 3)],
                    'bone_paths': ['Root/Spine'],
                },
            ]

            pair = find_split_mesh_match(comp, unclaimed, mod_root=mod_root, parsed=parsed, expected_bone_count=4)
            self.assertIsNotNone(pair)
            assert pair is not None
            self.assertEqual([m['name'] for m in pair], ['S_actor_x_hair_02_lod0', 'S_actor_x_cloth_07_lod0'])

            fake_meshes = {
                'S_actor_x_hair_02_lod0.mesh': {
                    'vertices': [(0.0, 0.0, 1.50), (0.05, 0.0, 1.55), (0.10, 0.0, 1.60)],
                    'bone_paths': ['Root/Spine', 'Root/Head', 'Root/Ear'],
                    'skin': [
                        ((0.8, 0.2, 0.0, 0.0), (1, 2, 0, 0)),
                        ((0.2, 0.8, 0.0, 0.0), (1, 2, 0, 0)),
                        ((0.0, 1.0, 0.0, 0.0), (1, 2, 0, 0)),
                    ],
                },
                'S_actor_x_cloth_07_lod0.mesh': {
                    'vertices': [(0.0, 0.0, 0.50), (0.05, 0.0, 0.55), (0.10, 0.0, 0.60)],
                    'bone_paths': ['Root/Spine', 'Root/Thigh'],
                    'skin': [
                        ((0.9, 0.1, 0.0, 0.0), (1, 0, 0, 0)),
                        ((0.1, 0.9, 0.0, 0.0), (1, 0, 0, 0)),
                        ((0.5, 0.5, 0.0, 0.0), (1, 0, 0, 0)),
                    ],
                },
            }
            fake_ef = SimpleNamespace(read_mesh=lambda p: fake_meshes[Path(p).name])
            with mock.patch('studio.pipeline.blender.bone_slots._load_eiem_format', return_value=fake_ef):
                resolved = solve_split_bone_palette(
                    mod_root, parsed, comp, pair, pkg_dir=pkg_dir, all_meshes=unclaimed, expected_slot_count=4
                )
                draw_targets = assign_draws_to_split_targets(
                    mod_root, parsed, comp, pair, pkg_dir=pkg_dir
                )

            by_local = {row['local_index']: row for row in resolved}
            self.assertEqual(by_local[0]['path'], 'Root/Thigh')
            self.assertEqual(by_local[0]['donor_mesh'], 'S_actor_x_cloth_07_lod0')
            self.assertEqual(by_local[0]['donor_local_index'], 1)
            self.assertEqual(by_local[1]['path'], 'Root/Spine')
            self.assertEqual(by_local[2]['path'], 'Root/Head')
            self.assertEqual(by_local[2]['donor_mesh'], 'S_actor_x_hair_02_lod0')
            self.assertEqual(by_local[2]['donor_local_index'], 1)
            self.assertEqual(by_local[3]['path'], 'Root/Ear')
            self.assertEqual(
                draw_targets,
                {'0': 'S_actor_x_hair_02_lod0', '1': 'S_actor_x_cloth_07_lod0'},
            )

            # A legacy single-mesh supplement naming the same primary mesh must NOT clobber
            # an already-solved auto split-mesh entry.
            slot_map = {
                'components': {
                    '2': {
                        'offset': 8192,
                        'count': 4,
                        'mesh': 'S_actor_x_hair_02_lod0.mesh',
                        'official_name': 'S_actor_x_hair_02_lod0',
                        'split_companion_meshes': ['S_actor_x_cloth_07_lod0'],
                        'slots': {str(8192 + r['local_index']): r for r in resolved},
                    },
                },
                'donor_only_components': {},
                'warnings': [],
            }
            legacy_sup = {
                'component_targets': {
                    '2': {'official_mesh': 'S_actor_x_hair_02_lod0'},
                },
            }
            apply_slot_map_supplement(slot_map, unclaimed, parsed, legacy_sup)
            self.assertEqual(len(slot_map['components']['2']['slots']), 4)
            self.assertEqual(
                slot_map['components']['2']['split_companion_meshes'],
                ['S_actor_x_cloth_07_lod0'],
            )

    def test_summarize_supplement_items_covers_component_patches_guards_ignore_and_force_include(self) -> None:
        from studio.pipeline.supplement import summarize_supplement_items

        sup = {
            'parse': {
                'component_patches': {'16': {'taken_over': False}},
                'runtime_guards': ['$frame_active'],
                'ignore_sections': ['TextureOverride_Broken'],
            },
            'export': {
                'force_include_components': [16],
            },
        }
        items = summarize_supplement_items(sup)
        by_id = {it['id']: it for it in items}
        self.assertIn('parse.component_patches.16', by_id)
        self.assertEqual(by_id['parse.component_patches.16']['path'], ['parse', 'component_patches', '16'])
        self.assertEqual(by_id['parse.component_patches.16']['value'], {'taken_over': False})
        self.assertIn('parse.runtime_guards.0', by_id)
        self.assertEqual(by_id['parse.runtime_guards.0']['value'], '$frame_active')
        self.assertIn('parse.ignore_sections.0', by_id)
        self.assertEqual(by_id['parse.ignore_sections.0']['value'], 'TextureOverride_Broken')
        self.assertIn('export.force_include_components.16', by_id)
        self.assertEqual(by_id['export.force_include_components.16']['value'], 16)


if __name__ == '__main__':
    unittest.main()
