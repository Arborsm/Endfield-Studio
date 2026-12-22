"""Regression tests for Better-Endfield v4.3.6 / BEM-Tools 1.7.5 ecosystem upgrades (Module E).

Covers:
  1. BEM 1.7.2 character catalog loading (including ``chr_0039_mimino``,
     ``chr_0015_lifeng``, ``chr_0026_lastrite``) without recursing into ``skeletons/``.
  2. ``discover_skeleton_catalog_dirs`` and ``load_skeleton_catalog`` against the
     real upstream ``reference/upstream/Better-Endfield/tools/CustomModel/catalog``.
  3. Graceful skipping of 1.7.2 ``unsupported_source_layouts`` (e.g. lifeng eyebrow,
     mimino brow/fur) in ``convert_efmi_to_bem`` with descriptive ``skipped_components`` entries.
  4. BEM 1.6 manifest validation allowing fractional floats/quaternions in ``prop_offsets``
     (matching upstream ``bem_v1.py:146``) plus skeleton/bind_space sanity checks.
  5. BEM 1.0–1.6 3D Viewer preview compatibility including BEM 1.6 skeleton retargeting
     and ``load_skeleton_catalog()`` fallback.
"""
from __future__ import annotations

import base64
import copy
import io
import json
import math
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from studio.core.effmesh_io import read_effmesh_skin_metadata, write_effmesh
from studio.ecosystems.bem.audits import (
    MANIFEST_FLOAT_ALLOWED_KEYS,
    audit_bem_package,
    validate_bem_manifest,
)
from studio.ecosystems.bem.catalog import (
    discover_skeleton_catalog_dirs,
    load_catalogs,
    load_skeleton_catalog,
)
from studio.ecosystems.bem.converter import convert_efmi_to_bem, write_bem_binary
from studio.ecosystems.bem.reader import read_bem_manifest
from studio.ecosystems.bem.viewer import describe_bem_for_viewer
from studio.server.context import ServerContext


def _find_upstream_catalog_dir() -> Path | None:
    rel = Path('reference/upstream/Better-Endfield/tools/CustomModel/catalog')
    direct = REPO / rel
    if direct.is_dir() and any(direct.glob('*.json')):
        return direct
    try:
        cp = subprocess.run(
            ['git', 'rev-parse', '--git-common-dir'],
            cwd=str(REPO),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
            check=False,
        )
        if cp.returncode == 0 and cp.stdout.strip():
            common = Path(cp.stdout.strip())
            if not common.is_absolute():
                common = (REPO / common).resolve()
            candidate = common.parent / rel
            if candidate.is_dir() and any(candidate.glob('*.json')):
                return candidate
    except OSError:
        pass
    return None


UPSTREAM_CATALOG_DIR = _find_upstream_catalog_dir()


def _make_ctx(tmp: Path, settings_override: dict | None = None) -> ServerContext:
    ctx = ServerContext(REPO, tmp, io.BytesIO())
    data = dict(settings_override or {})
    ctx.settings = lambda: dict(data)  # type: ignore[method-assign]
    return ctx


def _make_base_composable_bem16(
    char_id: str = 'chr_0035_liino',
    *,
    with_prop_offsets: bool = False,
    with_skeletons: bool = False,
    animated_driver: bool = False,
) -> tuple[dict, list[bytes]]:
    """Build a spec-compliant composable BEM 1.6 manifest + payload list."""
    v_pos = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype='<f4')
    v_tbn = np.zeros((3, 1), dtype='<u4')
    s0 = np.hstack([v_pos.view(np.uint8).reshape(3, 12), v_tbn.view(np.uint8).reshape(3, 4)]).tobytes()
    s1 = np.zeros((3, 12), dtype=np.uint8).tobytes()
    s2 = b''.join(struct.pack('<4H4B', 65535, 0, 0, 0, 0, 0, 0, 0) for _ in range(3))
    ib = np.array([0, 1, 2], dtype='<u2').tobytes()
    payloads: list[bytes] = [ib, s0, s1, s2]

    world_res = f'{char_id}_postmodel'
    ui_res = f'{char_id}_uimodel'
    caps = ['composable-options', 'native-materials', 'palette-u8', 'indices-u32']
    comp0: dict = {
        'id': 0,
        'mesh_name': 'S_actor_demo_body_01_lod0',
        'original_index_count': 3,
        'bone_names': ['Bip001_Pelvis'],
        'materials': ['M_actor_demo_body_01'],
    }
    target: dict = {
        'character_id': char_id,
        'platform': 'windows-x64',
        'profile_id': f'{char_id}-pc',
        'revision': '20261216',
        'snapshot': '',
        'world_resource': world_res,
        'ui_resource': ui_res,
        'components': [comp0],
    }

    if with_prop_offsets:
        caps.append('prop-offsets-v1')
        target['prop_offsets'] = {
            world_res: [
                {
                    'anchor_path': 'Root/Bip001/Bip001_R_Hand/wep_R',
                    'prop_name': 'wpn_demo_sword',
                    'translation': [0.0, -0.02, 0.015],
                    'rotation': [-0.1, 0.0, 0.0, math.sqrt(0.99)],
                }
            ]
        }

    if with_skeletons:
        caps.append('skeleton-v1')
        if animated_driver:
            caps.append('skeleton-animation-retarget-v1')
        target['skeletons'] = {}
        comp0['bone_paths'] = {}
        comp0['bind_space'] = {}
        ident_trs = struct.pack('<10f', 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 1.0, 1.0, 1.0)
        child_trs = struct.pack('<10f', 0.0, 0.9, 0.0, 0.0, 0.0, 0.0, 1.0, 1.0, 1.0, 1.0)
        custom_trs = struct.pack('<10f', 0.0, -0.1, 0.05, 0.0, 0.0, 0.0, 1.0, 1.0, 1.0, 1.0)
        ident_mat = struct.pack('<16f', *np.eye(4, dtype=np.float32).ravel().tolist())
        for rid in (world_res, ui_res):
            src_pid = len(payloads)
            payloads.append(ident_trs + child_trs)
            tgt_pid = len(payloads)
            payloads.append(ident_trs + child_trs + custom_trs)
            bp_pid = len(payloads)
            payloads.append(ident_mat)
            target['skeletons'][rid] = {
                'coordinate_system': 'unity-y-up-left-handed',
                'root_path': 'ModRig',
                'rest_poses': {
                    'encoding': 'trs-f32-le-v1',
                    'source_payload': src_pid,
                    'source_count': 2,
                    'target_payload': tgt_pid,
                    'target_count': 3,
                },
                'nodes': [
                    {
                        'path': 'ModRig',
                        'parent': None,
                        'source_path': 'Root/Bip001',
                        'driver': {'mode': 'identity'},
                    },
                    {
                        'path': 'ModRig/Pelvis',
                        'parent': 'ModRig',
                        'source_path': 'Root/Bip001/Bip001_Pelvis',
                        'driver': {'mode': 'retarget_source' if animated_driver else 'identity'},
                    },
                    {
                        'path': 'ModRig/Pelvis/CustomSkirt01',
                        'parent': 'ModRig/Pelvis',
                        'source_path': None,
                        'driver': (
                            {'mode': 'follow_source', 'source_path': 'Root/Bip001/Bip001_Pelvis'}
                            if animated_driver
                            else {'mode': 'identity'}
                        ),
                    },
                ],
            }
            comp0['bone_paths'][rid] = ['ModRig/Pelvis']
            comp0['bind_space'][rid] = {
                'mode': 'package',
                'count': 1,
                'encoding': 'matrix4x4-f32-colmajor',
                'poses': bp_pid,
            }

    manifest = {
        'schema': 1,
        'package_id': f'{char_id}-bem16-test',
        'name': 'BEM 1.6 Test',
        'author': 'StudioTest',
        'version': '1.0',
        'required_capabilities': caps,
        'target': target,
        'option_groups': [],
        'component_rules': [
            {'target': 0, 'candidates': [{'when': True, 'operation': 'replace', 'mesh': 0}]}
        ],
        'meshes': [
            {
                'vertex_count': 3,
                'index_size': 2,
                'streams': [
                    {'stride': 16, 'payload': 1},
                    {'stride': 12, 'payload': 2},
                    {'stride': 12, 'payload': 3},
                ],
                'attributes': [
                    [0, 0, 3, 0, 0], [1, 0, 1, 0, 12],
                    [4, 0, 2, 1, 0], [5, 3, 4, 1, 8],
                    [12, 4, 4, 2, 0], [13, 6, 4, 2, 8],
                ],
                'bones': [{'component': 0, 'index': 0, 'name': 'Bip001_Pelvis'}],
                'draws': [
                    {
                        'when': True,
                        'indices': 0,
                        'count': 3,
                        'material_component': 0,
                        'material_slot': 0,
                        'material_name': 'M_actor_demo_body_01',
                        'textures': [],
                    }
                ],
            }
        ],
        'textures': [],
    }
    return manifest, payloads


def _write_synthetic_efmi_mod(
    mod_dir: Path,
    components: list[dict],
) -> Path:
    """Create a minimal EFMI mod directory for ``convert_efmi_to_bem`` tests.

    Each entry in ``components`` needs: ``cid``, ``hash``, ``match_index_count``,
    ``vb0_stride``, ``vb1_stride``, ``vb2_stride``.
    """
    mod_dir.mkdir(parents=True, exist_ok=True)
    meshes_dir = mod_dir / 'Meshes'
    meshes_dir.mkdir(exist_ok=True)
    lines = ['[Constants]', 'global $mod_enabled = 1', '']

    for comp in components:
        cid = int(comp['cid'])
        vb0_s = int(comp.get('vb0_stride', 16))
        vb1_s = int(comp.get('vb1_stride', 12))
        vb2_s = int(comp.get('vb2_stride', 12))

        # 4 vertices, 2 triangles (avoid EFMI's 3-index degenerate placeholder heuristic)
        vcount = 4
        vb0_buf = bytearray(vcount * vb0_s)
        for vi, (x, y, z) in enumerate(((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0))):
            struct.pack_into('<3f', vb0_buf, vi * vb0_s, x, y, z)
        vb1_buf = bytes(vcount * vb1_s)
        if vb2_s == 12:
            vb2_buf = b''.join(struct.pack('<4H4B', 65535, 0, 0, 0, 0, 0, 0, 0) for _ in range(vcount))
        elif vb2_s == 4:
            vb2_buf = bytes(vcount * 4)
        else:
            vb2_buf = b''.join(struct.pack('<4f4I', 1.0, 0.0, 0.0, 0.0, 0, 0, 0, 0) for _ in range(vcount))
        ib_buf = struct.pack('<6H', 0, 1, 2, 0, 2, 3)

        (meshes_dir / f'c{cid}_vb0.buf').write_bytes(bytes(vb0_buf))
        (meshes_dir / f'c{cid}_vb1.buf').write_bytes(vb1_buf)
        (meshes_dir / f'c{cid}_vb2.buf').write_bytes(vb2_buf)
        (meshes_dir / f'c{cid}_ib.buf').write_bytes(ib_buf)

        lines.extend([
            f'[TextureOverride_EntryPoint_Component{cid}]',
            f'hash = {comp["hash"]}',
            f'match_index_count = {comp["match_index_count"]}',
            'if $mod_enabled && DRAW_TYPE == 4',
            '    handling = skip',
            f'    $\\EFMIv1\\component_id = {cid}',
            f'    CommandList\\EFMIv1\\Callback_Component_DrawCustom = ref CommandList_Draw_Component{cid}',
            'endif',
            '',
            f'[CommandList_Draw_Component{cid}]',
            f'vb0 = ref ResourceC{cid}VB0',
            f'vb1 = ref ResourceC{cid}VB1',
            f'vb2 = ref ResourceC{cid}VB2',
            f'ib = ref ResourceC{cid}IB',
            'drawindexed = 6, 0, 0',
            '',
            f'[ResourceC{cid}VB0]',
            'type = Buffer',
            f'stride = {vb0_s}',
            f'filename = Meshes/c{cid}_vb0.buf',
            '',
            f'[ResourceC{cid}VB1]',
            'type = Buffer',
            f'stride = {vb1_s}',
            f'filename = Meshes/c{cid}_vb1.buf',
            '',
            f'[ResourceC{cid}VB2]',
            'type = Buffer',
            f'stride = {vb2_s}',
            f'filename = Meshes/c{cid}_vb2.buf',
            '',
            f'[ResourceC{cid}IB]',
            'type = Buffer',
            'format = DXGI_FORMAT_R16_UINT',
            f'filename = Meshes/c{cid}_ib.buf',
            '',
        ])

    (mod_dir / 'mod.ini').write_text('\n'.join(lines), encoding='utf-8')
    return mod_dir


class Catalog172AndSkeletonTests(unittest.TestCase):
    @unittest.skipUnless(UPSTREAM_CATALOG_DIR is not None, 'Upstream Better-Endfield submodule not checked out')
    def test_load_catalogs_172_includes_mimino_and_lifeng_without_recursing_skeletons(self):
        with tempfile.TemporaryDirectory() as td:
            cats = load_catalogs(Path(td), explicit=UPSTREAM_CATALOG_DIR)
        by_id = {c['character_id']: c for c in cats}
        self.assertEqual(len(by_id), 37)
        self.assertIn('chr_0039_mimino', by_id)
        self.assertIn('chr_0015_lifeng', by_id)
        self.assertIn('chr_0026_lastrite', by_id)

        # Verify load_catalogs never recursed into skeletons/ or loaded skeleton docs
        for cat in cats:
            self.assertEqual(cat['kind'], 'bem-character-catalog')
            self.assertNotEqual(Path(cat['_source_path']).parent.name.lower(), 'skeletons')

        mimino = by_id['chr_0039_mimino']
        self.assertEqual(len(mimino['components']), 12)
        unsup_mimino = {
            c['mesh_name']
            for c in mimino['components'].values()
            if c.get('source_layout_supported') is False
        }
        self.assertEqual(
            unsup_mimino,
            {'S_actor_mimino_brow_01_lod0', 'S_actor_mimino_fur_01_lod0_20', 'S_actor_mimino_fur_02_lod0_20'},
        )

        lifeng = by_id['chr_0015_lifeng']
        self.assertEqual(lifeng['components']['4']['mesh_name'], 'S_actor_lifeng_eyebrow_01_lod0')
        self.assertIs(lifeng['components']['4']['source_layout_supported'], False)

    @unittest.skipUnless(UPSTREAM_CATALOG_DIR is not None, 'Upstream Better-Endfield submodule not checked out')
    def test_discover_and_load_skeleton_catalog_against_upstream(self):
        with tempfile.TemporaryDirectory() as td:
            empty_root = Path(td)
            # Works whether explicit points at CustomModel, catalog/, or catalog/skeletons/
            for explicit_path in (
                UPSTREAM_CATALOG_DIR.parent,
                UPSTREAM_CATALOG_DIR,
                UPSTREAM_CATALOG_DIR / 'skeletons',
            ):
                dirs = discover_skeleton_catalog_dirs(empty_root, explicit=explicit_path)
                self.assertEqual(len(dirs), 1)
                self.assertEqual(dirs[0], (UPSTREAM_CATALOG_DIR / 'skeletons').resolve())

            for cid in ('chr_0039_mimino', 'chr_0015_lifeng', 'chr_0026_lastrite', 'chr_0003_endminf'):
                skel = load_skeleton_catalog(cid, empty_root, explicit=UPSTREAM_CATALOG_DIR)
                self.assertIsNotNone(skel, f'missing skeleton catalog for {cid}')
                self.assertEqual(skel['kind'], 'bem-character-skeleton')
                self.assertEqual(skel['character_id'], cid)
                world = skel['world_resource']
                ui = skel['ui_resource']
                self.assertIn(world, skel['skeletons'])
                self.assertIn(ui, skel['skeletons'])
                w_sk = skel['skeletons'][world]
                self.assertEqual(len(w_sk['names']), len(w_sk['parents']))
                raw_trs = base64.b64decode(w_sk['rest_poses']['data'])
                self.assertEqual(len(raw_trs), len(w_sk['names']) * 40)
                comp0 = next(iter(skel['components'].values()))
                bp = comp0['bind_space'][world]['bindposes']
                self.assertEqual(bp['encoding'], 'matrix4x4-f32-colmajor')
                self.assertEqual(len(base64.b64decode(bp['data'])), bp['count'] * 64)

    def test_load_skeleton_catalog_safety_rejects_traversal_and_invalid_docs(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sdir = root / 'dependencies' / 'bem-tools' / 'catalog' / 'skeletons'
            sdir.mkdir(parents=True)
            (sdir / 'bad_json.json').write_text('{not valid json', encoding='utf-8')
            (sdir / 'wrong_kind.json').write_text(
                json.dumps({'schema': 1, 'kind': 'bem-character-catalog', 'character_id': 'wrong_kind'}),
                encoding='utf-8',
            )
            (sdir / 'bad_counts.json').write_text(
                json.dumps({
                    'schema': 1,
                    'kind': 'bem-character-skeleton',
                    'platform': 'windows-x64',
                    'character_id': 'bad_counts',
                    'skeletons': {
                        'w': {'names': ['Root'], 'parents': [-1, 0], 'rest_poses': {'encoding': 'trs-f32-le-v1', 'count': 1, 'data': ''}}
                    },
                }),
                encoding='utf-8',
            )
            self.assertIsNone(load_skeleton_catalog('../evil', root))
            self.assertIsNone(load_skeleton_catalog('a/b', root))
            self.assertIsNone(load_skeleton_catalog('', root))
            self.assertIsNone(load_skeleton_catalog('bad_json', root))
            self.assertIsNone(load_skeleton_catalog('wrong_kind', root))
            self.assertIsNone(load_skeleton_catalog('bad_counts', root))
            self.assertIsNone(load_skeleton_catalog('chr_9999_missing', root))


class UnsupportedSourceLayoutConversionTests(unittest.TestCase):
    @unittest.skipUnless(UPSTREAM_CATALOG_DIR is not None, 'Upstream Better-Endfield submodule not checked out')
    def test_convert_lifeng_skips_unsupported_eyebrow_layout_cleanly(self):
        lifeng = json.loads((UPSTREAM_CATALOG_DIR / 'chr_0015_lifeng.json').read_text(encoding='utf-8-sig'))
        hash_by_nid = {int(nid): h for h, nid in lifeng['entries'].items()}
        body_comp = lifeng['components']['0']
        brow_comp = lifeng['components']['4']
        self.assertEqual(brow_comp['mesh_name'], 'S_actor_lifeng_eyebrow_01_lod0')
        self.assertEqual(brow_comp['strides'], [40, 8, 32])
        self.assertIs(brow_comp['source_layout_supported'], False)

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            mod_dir = _write_synthetic_efmi_mod(
                base / 'lifeng-mod',
                [
                    {
                        'cid': 0,
                        'hash': hash_by_nid[0],
                        'match_index_count': body_comp['original_index_count'],
                        'vb0_stride': 16,
                        'vb1_stride': 12,
                        'vb2_stride': 12,
                    },
                    {
                        'cid': 4,
                        'hash': hash_by_nid[4],
                        'match_index_count': brow_comp['original_index_count'],
                        'vb0_stride': 40,
                        'vb1_stride': 8,
                        'vb2_stride': 32,
                    },
                ],
            )
            out_bem = base / 'lifeng-out.bem'
            report = convert_efmi_to_bem(
                mod_dir,
                out_bem,
                data_root=base,
                bem_tools_dir=UPSTREAM_CATALOG_DIR,
                prefer_bem_converter=False,
            )
            self.assertTrue(report['ok'])
            self.assertEqual(report['character_id'], 'chr_0015_lifeng')
            self.assertEqual(report['replaced_components'], 1)
            self.assertEqual(report['skipped_components'], 1)
            details = report['skipped_component_details']
            self.assertEqual(len(details), 1)
            self.assertEqual(details[0]['reason'], 'UNSUPPORTED_SOURCE_LAYOUT')
            self.assertEqual(details[0]['mesh_name'], 'S_actor_lifeng_eyebrow_01_lod0')
            self.assertEqual(details[0]['strides'], [40, 8, 32])
            self.assertTrue(any(w.get('code') == 'UNSUPPORTED_SOURCE_LAYOUT' for w in report['warnings']))

            # Native component 4 must remain 'keep' and package audit must pass
            _ver, manifest, _entries = read_bem_manifest(out_bem)
            ops = {c['target']: c['operation'] for c in manifest['appearances'][0]['components']}
            self.assertEqual(ops[0], 'replace')
            self.assertEqual(ops[4], 'keep')
            audit = audit_bem_package(out_bem)
            self.assertTrue(audit['ok'], audit['errors'])

    @unittest.skipUnless(UPSTREAM_CATALOG_DIR is not None, 'Upstream Better-Endfield submodule not checked out')
    def test_convert_mimino_skips_unsupported_brow_and_fur_layouts(self):
        mimino = json.loads((UPSTREAM_CATALOG_DIR / 'chr_0039_mimino.json').read_text(encoding='utf-8-sig'))
        # Inject test EFMI hashes for body (0), brow (1, [40,8,32]), and fur_01 (7, [16,16,12] unsupported)
        mimino_copy = copy.deepcopy(mimino)
        mimino_copy['entries'] = {'11111111': 0, '22222222': 1, '33333333': 7}

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            cat_dir = base / 'cat'
            cat_dir.mkdir()
            (cat_dir / 'chr_0039_mimino.json').write_text(json.dumps(mimino_copy), encoding='utf-8')
            mod_dir = _write_synthetic_efmi_mod(
                base / 'mimino-mod',
                [
                    {
                        'cid': 0,
                        'hash': '11111111',
                        'match_index_count': mimino['components']['0']['original_index_count'],
                        'vb0_stride': 16,
                        'vb1_stride': 12,
                        'vb2_stride': 12,
                    },
                    {
                        'cid': 1,
                        'hash': '22222222',
                        'match_index_count': mimino['components']['1']['original_index_count'],
                        'vb0_stride': 40,
                        'vb1_stride': 8,
                        'vb2_stride': 32,
                    },
                    {
                        'cid': 7,
                        'hash': '33333333',
                        'match_index_count': mimino['components']['7']['original_index_count'],
                        'vb0_stride': 16,
                        'vb1_stride': 16,
                        'vb2_stride': 12,
                    },
                ],
            )
            out_bem = base / 'mimino-out.bem'
            report = convert_efmi_to_bem(
                mod_dir,
                out_bem,
                data_root=base,
                bem_tools_dir=cat_dir,
                prefer_bem_converter=False,
            )
            self.assertTrue(report['ok'])
            self.assertEqual(report['character_id'], 'chr_0039_mimino')
            self.assertEqual(report['replaced_components'], 1)
            self.assertEqual(report['skipped_components'], 2)
            skipped_names = {d['mesh_name'] for d in report['skipped_component_details']}
            self.assertEqual(skipped_names, {'S_actor_mimino_brow_01_lod0', 'S_actor_mimino_fur_01_lod0_20'})
            for d in report['skipped_component_details']:
                self.assertEqual(d['reason'], 'UNSUPPORTED_SOURCE_LAYOUT')

            audit = audit_bem_package(out_bem)
            self.assertTrue(audit['ok'], audit['errors'])


class PropOffsetsAndBem16AuditTests(unittest.TestCase):
    def test_prop_offsets_fractional_quaternion_validation_and_roundtrip(self):
        self.assertIn('prop_offsets', MANIFEST_FLOAT_ALLOWED_KEYS)
        manifest, payloads = _make_base_composable_bem16(with_prop_offsets=True)
        errs = validate_bem_manifest(
            manifest,
            payload_count=len(payloads),
            payload_lengths=[len(p) for p in payloads],
            minor=6,
        )
        self.assertEqual(errs, [])

        with tempfile.TemporaryDirectory() as td:
            bem_path = Path(td) / 'prop-offsets.bem'
            write_bem_binary(bem_path, manifest, payloads, minor=6, validate=True)
            audit = audit_bem_package(bem_path)
            self.assertTrue(audit['ok'], audit['errors'])
            self.assertEqual(audit['format_version'], '1.6')
            self.assertTrue(audit['has_prop_offsets'])
            self.assertFalse(audit['has_skeletons'])

    def test_prop_offsets_rejects_bad_quaternions_missing_cap_and_stray_floats(self):
        # Non-unit quaternion must fail
        manifest, payloads = _make_base_composable_bem16(with_prop_offsets=True)
        world = manifest['target']['world_resource']
        manifest['target']['prop_offsets'][world][0]['rotation'] = [1.0, 1.0, 0.0, 0.0]
        errs = validate_bem_manifest(manifest, payload_count=len(payloads), minor=6)
        self.assertTrue(any('unit quaternion' in e for e in errs), errs)

        # Missing prop-offsets-v1 capability must fail
        manifest2, payloads2 = _make_base_composable_bem16(with_prop_offsets=True)
        manifest2['required_capabilities'].remove('prop-offsets-v1')
        errs2 = validate_bem_manifest(manifest2, payload_count=len(payloads2), minor=6)
        self.assertTrue(any('prop-offsets-v1' in e for e in errs2), errs2)

        # Header minor < 6 with prop_offsets must fail
        manifest3, payloads3 = _make_base_composable_bem16(with_prop_offsets=True)
        errs3 = validate_bem_manifest(manifest3, payload_count=len(payloads3), minor=5)
        self.assertTrue(any('minor 6' in e for e in errs3), errs3)

        # Stray float outside float-allowed keys must still fail
        manifest4, payloads4 = _make_base_composable_bem16(with_prop_offsets=True)
        manifest4['meshes'][0]['vertex_count'] = 3.5
        errs4 = validate_bem_manifest(manifest4, payload_count=len(payloads4), minor=6)
        self.assertTrue(any('UInt32' in e for e in errs4), errs4)

    def test_bem16_skeleton_manifest_validation_valid_and_invalid(self):
        manifest, payloads = _make_base_composable_bem16(with_skeletons=True, animated_driver=True)
        with tempfile.TemporaryDirectory() as td:
            bem_path = Path(td) / 'skeleton-v16.bem'
            write_bem_binary(bem_path, manifest, payloads, minor=6, validate=True)
            audit = audit_bem_package(bem_path)
            self.assertTrue(audit['ok'], audit['errors'])
            self.assertEqual(audit['format_version'], '1.6')
            self.assertTrue(audit['has_skeletons'])

        # Missing animation retarget capability when follow_source is present
        bad_cap = copy.deepcopy(manifest)
        bad_cap['required_capabilities'].remove('skeleton-animation-retarget-v1')
        errs_cap = validate_bem_manifest(
            bad_cap, payload_count=len(payloads), payload_lengths=[len(p) for p in payloads], minor=6,
        )
        self.assertTrue(any('skeleton-animation-retarget-v1' in e for e in errs_cap), errs_cap)

        # Invalid parent reference
        bad_parent = copy.deepcopy(manifest)
        world = bad_parent['target']['world_resource']
        bad_parent['target']['skeletons'][world]['nodes'][1]['parent'] = 'MissingParent'
        errs_parent = validate_bem_manifest(
            bad_parent, payload_count=len(payloads), payload_lengths=[len(p) for p in payloads], minor=6,
        )
        self.assertTrue(any('parent' in e for e in errs_parent), errs_parent)

        # Truncated bind_space payload length
        bad_lengths = [len(p) for p in payloads]
        bp_pid = manifest['target']['components'][0]['bind_space'][world]['poses']
        bad_lengths[bp_pid] = 32
        errs_bp = validate_bem_manifest(
            manifest, payload_count=len(payloads), payload_lengths=bad_lengths, minor=6,
        )
        self.assertTrue(any('bind_space' in e for e in errs_bp), errs_bp)


class Bem16ViewerPreviewTests(unittest.TestCase):
    def test_viewer_previews_bem16_with_package_skeleton_and_official_retargeting(self):
        manifest, payloads = _make_base_composable_bem16(
            char_id='chr_0098_b16demo',
            with_prop_offsets=True,
            with_skeletons=True,
            animated_driver=True,
        )
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            bem_file = base / 'demo-v16.bem'
            write_bem_binary(bem_file, manifest, payloads, minor=6, validate=True)

            # 1. Without official source: viewer synthesizes EFFSKEL v2 from BEM 1.6 target.skeletons
            ctx = _make_ctx(base, {})
            model = describe_bem_for_viewer(ctx, bem_file)
            self.assertEqual(model['format'], 'BEM v1.6')
            self.assertTrue(bool(model['skeletons']))
            self.assertTrue(model['capabilities']['animation'])
            skel_rel = next(iter(model['skeletons'].values()))['path']
            skel_bytes = (Path(model['packageDir']) / skel_rel).read_bytes()
            self.assertTrue(skel_bytes.startswith(b'EFFSKEL\x00'))
            mesh_rel = next(iter(model['meshes'].values()))['path']
            mesh_skin = read_effmesh_skin_metadata(Path(model['packageDir']) / mesh_rel)
            self.assertEqual(mesh_skin['bone_paths'], ['ModRig/Pelvis'])

            # 2. With official source: BEM 1.6 retargeted ModRig/Pelvis resolves to official Root/Bip001/Bip001_Pelvis
            off_dir = base / 'inputs' / 'eff-character-sources' / 'chr_0098_b16demo_postmodel.eff'
            (off_dir / 'meshes').mkdir(parents=True)
            (off_dir / 'skeletons').mkdir(parents=True)
            (off_dir / 'skeletons' / 'chr_0098_b16demo.skeleton').write_bytes(b'EFFSKEL\x00')
            write_effmesh(
                off_dir / 'meshes' / 'S_actor_demo_body_01_lod0.mesh',
                name='S_actor_demo_body_01_lod0',
                vertices=np.zeros((3, 3), dtype=np.float32),
                indices=np.array([0, 1, 2], dtype=np.uint32),
                skin_weights=np.array([[1, 0, 0, 0]] * 3, dtype=np.float32),
                skin_bones=np.zeros((3, 4), dtype=np.uint32),
                bindposes=np.eye(4, dtype=np.float32).ravel()[None, :],
                bone_paths=['Root/Bip001/Bip001_Pelvis'],
            )
            (off_dir / 'mod.ini').write_text(
                '[Mod]\nid=chr_0098_b16demo_postmodel\nformat=EFF_MOD_1\n'
                '[Skeleton0]\npath=skeletons/chr_0098_b16demo.skeleton\n'
                '[MeshS_actor_demo_body_01_lod0]\npath=meshes/S_actor_demo_body_01_lod0.mesh\n'
                '[RenderS_actor_demo_body_01_lod0]\nasset=S_actor_demo_body_01_lod0\nmesh=MeshS_actor_demo_body_01_lod0\n',
                encoding='utf-8',
            )
            model_off = describe_bem_for_viewer(ctx, bem_file)
            self.assertEqual(model_off['format'], 'BEM v1.6')
            self.assertTrue(model_off['capabilities']['animation'])
            mesh_rel_off = next(iter(model_off['meshes'].values()))['path']
            mesh_skin_off = read_effmesh_skin_metadata(Path(model_off['packageDir']) / mesh_rel_off)
            self.assertEqual(mesh_skin_off['bone_paths'], ['Root/Bip001/Bip001_Pelvis'])

    @unittest.skipUnless(UPSTREAM_CATALOG_DIR is not None, 'Upstream Better-Endfield submodule not checked out')
    def test_viewer_uses_skeleton_catalog_sidecar_fallback_without_official_source(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            skel_dst = base / 'dependencies' / 'bem-tools' / 'catalog' / 'skeletons'
            skel_dst.mkdir(parents=True)
            shutil.copy2(UPSTREAM_CATALOG_DIR / 'skeletons' / 'chr_0039_mimino.json', skel_dst / 'chr_0039_mimino.json')

            # Build a BEM 1.0 package for chr_0039_mimino with no official .eff installed
            manifest, payloads = _make_base_composable_bem16(char_id='chr_0039_mimino')
            manifest['target']['components'][0]['mesh_name'] = 'S_actor_mimino_body_01_lod0'
            manifest['target']['components'][0]['bone_names'] = ['Bip001_Head']
            manifest['meshes'][0]['bones'] = [{'component': 0, 'index': 0, 'name': 'Bip001_Head'}]
            bem_file = base / 'mimino-v11.bem'
            write_bem_binary(bem_file, manifest, payloads, minor=1, validate=True)

            ctx = _make_ctx(base, {})
            model = describe_bem_for_viewer(ctx, bem_file)
            self.assertEqual(model['format'], 'BEM v1.1')
            self.assertTrue(bool(model['skeletons']))
            self.assertTrue(model['capabilities']['animation'])
            mesh_rel = next(iter(model['meshes'].values()))['path']
            mesh_skin = read_effmesh_skin_metadata(Path(model['packageDir']) / mesh_rel)
            self.assertEqual(mesh_skin['bone_paths'], ['Root/Bip001/Bip001_Pelvis/Bip001_Spine/Bip001_Spine1/Bip001_Spine2/Bip001_Neck/Bip001_Head'])

    def test_viewer_compatibility_for_bem14_static_single_stream_mesh(self):
        pos_raw = np.zeros((3, 4), dtype='<f4').tobytes()
        ib_raw = np.array([0, 1, 2], dtype='<u2').tobytes()
        manifest = {
            'schema': 1,
            'package_id': 'static-prop-v14',
            'name': 'Static BEM 1.4',
            'author': 'Test',
            'version': '1.0',
            'required_capabilities': ['composable-options', 'multi-resource-targets', 'static-meshes'],
            'target': {
                'kind': 'prop',
                'id': 'prop_demo',
                'resources': [{'id': 'world', 'name': 'prop_demo_world'}],
                'components': [{'id': 0, 'resource': 'world', 'renderer_kind': 'static', 'mesh_name': 'S_prop_demo'}],
            },
            'option_groups': [],
            'component_rules': [{'target': 0, 'candidates': [{'when': True, 'operation': 'replace', 'mesh': 0}]}],
            'meshes': [{
                'vertex_count': 3,
                'index_size': 2,
                'renderer_kind': 'static',
                'streams': [{'stride': 16, 'payload': 0}],
                'bones': [],
                'draws': [{'when': True, 'indices': 1, 'count': 3, 'material_component': 0, 'material_slot': 0, 'material_name': 'M_prop', 'textures': []}],
            }],
            'textures': [],
        }
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            bem_file = base / 'prop-v14.bem'
            write_bem_binary(bem_file, manifest, [pos_raw, ib_raw], minor=4, validate=True)
            audit = audit_bem_package(bem_file)
            self.assertTrue(audit['ok'], audit['errors'])

            ctx = _make_ctx(base, {})
            model = describe_bem_for_viewer(ctx, bem_file)
            self.assertEqual(model['format'], 'BEM v1.4')
            self.assertEqual(len(model['parts']), 1)
            self.assertFalse(model['capabilities']['animation'])

    def test_viewer_compatibility_for_bem13_flat_deformations_and_bem16_prop_offsets(self):
        from studio.ecosystems.bem.converter import encode_sparse_position_deltas

        manifest, payloads = _make_base_composable_bem16(
            char_id='chr_0097_flatmorph',
            with_prop_offsets=True,
        )
        deltas = np.zeros((3, 3), dtype=np.float32)
        deltas[1] = [0.0, 0.25, 0.0]
        delta_raw, delta_cnt = encode_sparse_position_deltas(deltas)
        delta_pid = len(payloads)
        payloads.append(delta_raw)
        manifest['required_capabilities'].extend(['body-parameters', 'mesh-position-deltas'])
        manifest['parameters'] = [
            {'id': 'bust', 'name': 'Bust', 'min': 0, 'max': 100, 'neutral': 0, 'default': 0, 'step': 1},
        ]
        manifest['mesh_deformations'] = [
            {
                'mesh': 0,
                'parameter': 'bust',
                'frames': [
                    {'value': 0, 'neutral': True},
                    {'value': 100, 'payload': delta_pid, 'count': delta_cnt, 'encoding': 'sparse-position-f32'},
                ],
            }
        ]
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            bem_file = base / 'combo-v16.bem'
            write_bem_binary(bem_file, manifest, payloads, minor=6, validate=True)
            audit = audit_bem_package(bem_file)
            self.assertTrue(audit['ok'], audit['errors'])

            ctx = _make_ctx(base, {})
            model = describe_bem_for_viewer(ctx, bem_file)
            self.assertEqual(model['format'], 'BEM v1.6')
            self.assertEqual(len(model['shapeControls']), 1)
            self.assertEqual(model['shapeControls'][0]['variable'], '$param_bust')
            for part in model['parts'].values():
                self.assertEqual(part.get('shapeBindings'), {'bust': '$param_bust'})


if __name__ == '__main__':
    unittest.main()
