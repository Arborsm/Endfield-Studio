"""Unit tests for UV atlas repacking, health inspection, backup/revert, and RPC registration."""
from __future__ import annotations

import shutil
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from PIL import Image

from studio.ecosystems.eff.atlas_repacker import (
    TEX_BACKUP_DIR,
    TEX_OPT_META_FILE,
    _cell_px_for_dim,
    _dilate_rgba,
    _extract_uv_clusters_from_meshes,
    _remap_image_by_placements,
    _remap_uv0_array,
    clear_texture_backup,
    inspect_package_optimization,
    optimize_package_textures,
    pack_clusters_bitmap,
    revert_package_textures,
)
from studio.server.methods import build_registry
from tests.ecosystems.eff.test_texture_symmetry import _dds


def _write_test_dds(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _dds(path, 1024, 1024, bytes((255, 0, 0, 0, 0, 0, 0, 0)) * 131071 + bytes(8), fmt=83)


def _write_minimal_format3_package(root: Path) -> None:
    (root / 'textures').mkdir(parents=True)
    (root / 'meshes').mkdir(parents=True)
    _write_test_dds(root / 'textures' / 'a.dds')
    (root / 'meshes' / 'm.effres').write_bytes(b'not-parsed-when-mocked')
    (root / 'mod.ini').write_text(
        '\n'.join([
            '[Mod]',
            'format=3',
            'id=test',
            '[TextureT]',
            'dds=textures/a.dds',
            '[MaterialM]',
            'texture._BaseMap=TextureT',
            '[MeshM]',
            'path=meshes/m.effres',
            '[PartP]',
            'mesh=MeshM',
            'material=MaterialM',
            '[ReplaceR]',
            'parts=PartP',
            'target.path=res://x',
            'target.asset=body_lod0',
            'lod.0.asset=body_lod0',
            '',
        ]),
        encoding='utf-8',
    )


def _write_raw_effmesh_uv_test(path: Path) -> None:
    def floats(values: list[float]) -> bytes:
        data = bytearray(struct.pack('<i', len(values)))
        if values:
            data.extend(struct.pack(f'<{len(values)}f', *values))
        return bytes(data)

    out = bytearray(b'EFFMESH' + bytes(1))
    out.extend(struct.pack('<i', 1))
    for text in ('eff', 'test', 'tri'):
        encoded = text.encode('utf-8')
        out.append(len(encoded))
        out.extend(encoded)
    out.extend(struct.pack('<i', 3))
    out.extend(floats([0.0] * 9))
    out.extend(floats([0.0] * 9))
    out.extend(floats([0.0] * 12))
    out.extend(floats([0.0] * 12))
    out.extend(floats([0.0, 0.0, 0.5, 0.0, 0.0, 0.5]))
    for _ in range(7):
        out.extend(floats([]))
    out.extend(struct.pack('<i', 3))
    out.extend(struct.pack('<3I', 0, 1, 2))
    path.write_bytes(bytes(out))


class TestAtlasRepacker(unittest.TestCase):
    def test_rpc_registry_registers_eff_optimize_methods(self) -> None:
        reg = build_registry()
        for name in (
            'eff.optimize.inspect',
            'eff.optimize.textures',
            'eff.optimize.revertTextures',
            'eff.optimize.clearBackup',
        ):
            self.assertIn(name, reg)

    def test_uv_index_only_mesh_reader_supports_raw_effmesh(self) -> None:
        class FailFullDecode:
            def read_format3_mesh_resource(self, _path):
                raise AssertionError('full mesh decode should not be needed')

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_raw_effmesh_uv_test(root / 'a.effres')
            _write_raw_effmesh_uv_test(root / 'b.effres')
            info = _extract_uv_clusters_from_meshes(
                root,
                ['a.effres', 'b.effres'],
                FailFullDecode(),
                grid_size=64,
                use_backup=False,
            )
            self.assertFalse(info['wrapUnsafe'])
            self.assertEqual(info['meshTris'], 2)
            self.assertEqual(len(info['clusters']), 1)
            self.assertGreater(info['uvOccupancyPct'], 0.0)

    def test_bitmap_packing_no_overlap_and_exact_uv_pixel_mapping(self) -> None:
        # Create two non-overlapping 128x128 clusters inside a 1024x1024 source texture
        m1 = np.ones((32, 32), dtype=bool)
        m2 = np.ones((32, 32), dtype=bool)
        clusters = [
            {
                'id': 0,
                'gx0': 32,
                'gy0': 32,
                'gx1': 64,
                'gy1': 64,
                'u0': 32 / 512.0,
                'v0': 32 / 512.0,
                'u1': 64 / 512.0,
                'v1': 64 / 512.0,
                'mask': m1,
            },
            {
                'id': 1,
                'gx0': 256,
                'gy0': 256,
                'gx1': 288,
                'gy1': 288,
                'u0': 256 / 512.0,
                'v0': 256 / 512.0,
                'u1': 288 / 512.0,
                'v1': 288 / 512.0,
                'mask': m2,
            },
        ]
        placements = pack_clusters_bitmap(
            clusters, 1024, 1024, 512, 512, 1.0, cell_px=16, margin_px=8
        )
        self.assertIsNotNone(placements)
        assert placements is not None
        self.assertEqual(len(placements), 2)

        # Assert placed AABBs do not overlap
        rects = []
        for pl in placements:
            w = pl['srcX1'] - pl['srcX0']
            h = pl['srcY1'] - pl['srcY0']
            rects.append((pl['dstX0'], pl['dstY0'], pl['dstX0'] + w, pl['dstY0'] + h))
        r0, r1 = rects
        overlap = not (r0[2] <= r1[0] or r1[2] <= r0[0] or r0[3] <= r1[1] or r1[3] <= r0[1])
        self.assertFalse(overlap)

        # Paint distinct colors in source image and verify exact pixel lookup after UV remap
        src_arr = np.zeros((1024, 1024, 4), dtype=np.uint8)
        src_arr[64:128, 64:128] = [200, 40, 20, 255]
        src_arr[512:576, 512:576] = [20, 180, 220, 255]
        src_img = Image.fromarray(src_arr, mode="RGBA")
        dst_img = _remap_image_by_placements(
            src_img, placements, 1024, 1024, 512, 512, 1.0, dilation_px=4
        )
        dst_arr = np.asarray(dst_img)

        uv0 = np.array([[96 / 1024.0, 96 / 1024.0], [544 / 1024.0, 544 / 1024.0]], dtype=np.float32)
        idx = np.array([0, 0, 0, 1, 1, 1], dtype=np.int64)
        new_uv = _remap_uv0_array(uv0, idx, placements, 1024, 1024, 512, 512, 1.0)
        dx0, dy0 = int(round(new_uv[0, 0] * 512)), int(round(new_uv[0, 1] * 512))
        dx1, dy1 = int(round(new_uv[1, 0] * 512)), int(round(new_uv[1, 1] * 512))
        self.assertEqual(tuple(dst_arr[dy0, dx0, :3].tolist()), (200, 40, 20))
        self.assertEqual(tuple(dst_arr[dy1, dx1, :3].tolist()), (20, 180, 220))

    def test_dilation_preserves_rgba_priority_without_wrapping(self) -> None:
        canvas = np.zeros((3, 5, 4), dtype=np.uint8)
        canvas[0, 1] = [3, 7, 11, 13]
        canvas[1, 0] = [17, 19, 23, 29]
        mask = canvas[..., 3] > 0
        out = _dilate_rgba(canvas, mask, iterations=1)
        np.testing.assert_array_equal(out[1, 1], canvas[0, 1])
        np.testing.assert_array_equal(out[2, 0], canvas[1, 0])
        self.assertFalse(out[1, -1].any() or out[2, 1].any())
        self.assertFalse(canvas[1, 1].any() or mask[1, 1])

    def test_dilation_advances_one_step_per_pass_across_blocks(self) -> None:
        canvas = np.zeros((520, 520, 4), dtype=np.uint8).transpose(1, 0, 2)
        canvas[501, 20] = [1, 2, 3, 4]
        mask = np.asfortranarray(canvas[..., 3] > 0)
        out = _dilate_rgba(canvas, mask, iterations=4)
        y, x = np.ogrid[:520, :520]
        expected = np.zeros_like(canvas)
        expected[abs(y - 501) + abs(x - 20) <= 4] = canvas[501, 20]
        np.testing.assert_array_equal(out, expected)

    def test_edge_dilation_fills_border(self) -> None:
        canvas = np.zeros((16, 16, 4), dtype=np.uint8)
        mask = np.zeros((16, 16), dtype=bool)
        canvas[6:10, 6:10] = [100, 150, 200, 255]
        mask[6:10, 6:10] = True
        out = _dilate_rgba(canvas, mask, iterations=2)
        self.assertEqual(tuple(out[5, 6, :3].tolist()), (100, 150, 200))
        self.assertEqual(tuple(out[4, 6, :3].tolist()), (100, 150, 200))

    def test_quick_inspect_skips_uv_runtime_and_detailed_inspect_uses_group_cache(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            root = base / 'pkg'
            data_root = base / 'data'
            root.mkdir()
            _write_minimal_format3_package(root)

            mesh_meta = SimpleNamespace(vertex_count=100, index_count=300)
            extract_calls = []

            def fake_extract(*args, **kwargs):
                extract_calls.append((args, kwargs))
                return {
                    'wrapUnsafe': False,
                    'uvOccupancyPct': 42.5,
                    'clusters': [],
                    'meshTris': 100,
                }

            with (
                patch('studio.ecosystems.eff.atlas_repacker.read_mesh_resource_meta', return_value=mesh_meta),
                patch('studio.ecosystems.eff.atlas_repacker._load_eff_authoring_runtime', return_value={'eiem_format': object()}) as runtime_mock,
                patch('studio.ecosystems.eff.atlas_repacker._extract_uv_clusters_from_meshes', side_effect=fake_extract),
            ):
                quick = inspect_package_optimization(root, include_uv_analysis=False, data_root=data_root)
                self.assertEqual(quick['uvAnalysisMode'], 'quick')
                self.assertEqual(quick['health']['lod0Triangles'], 100)
                self.assertEqual(runtime_mock.call_count, 0)
                self.assertEqual(len(extract_calls), 0)
                self.assertEqual(quick['textureGroups'][0]['analysisState'], 'pending')
                self.assertIsNone(quick['textureGroups'][0]['uvOccupancyPct'])

                detailed = inspect_package_optimization(root, include_uv_analysis=True, data_root=data_root)
                self.assertEqual(detailed['uvAnalysisMode'], 'detailed')
                self.assertEqual(detailed['uvAnalysisCacheMisses'], 1)
                self.assertEqual(detailed['textureGroups'][0]['analysisState'], 'ready')
                self.assertEqual(detailed['textureGroups'][0]['uvOccupancyPct'], 42.5)
                self.assertEqual(len(extract_calls), 1)

                cached = inspect_package_optimization(root, include_uv_analysis=True, data_root=data_root)
                self.assertEqual(cached['uvAnalysisCacheHits'], 1)
                self.assertEqual(cached['uvAnalysisCacheMisses'], 0)
                self.assertEqual(len(extract_calls), 1)

                backup_mesh = root / TEX_BACKUP_DIR / 'meshes' / 'm.effres'
                backup_mesh.parent.mkdir(parents=True)
                shutil.copy2(root / 'meshes' / 'm.effres', backup_mesh)
                with (root / 'meshes' / 'm.effres').open('ab') as stream:
                    stream.write(b'optimized-live-mesh')
                live = inspect_package_optimization(root, include_uv_analysis=True, data_root=data_root)
                self.assertEqual(live['uvAnalysisCacheMisses'], 1)
                self.assertEqual(len(extract_calls), 2)
                self.assertEqual(extract_calls[-1][1]['use_backup'], False)

                with (root / 'textures' / 'a.dds').open('r+b') as stream:
                    stream.seek(148)
                    stream.write(b'changed')
                changed = inspect_package_optimization(root, include_uv_analysis=True, data_root=data_root)
                self.assertEqual(changed['uvAnalysisCacheMisses'], 1)
                self.assertEqual(len(extract_calls), 3)

                # Quick inspect reuses an already-populated cache without loading authoring runtime
                runtime_before = runtime_mock.call_count
                quick_cached = inspect_package_optimization(root, include_uv_analysis=False, data_root=data_root)
                self.assertEqual(runtime_mock.call_count, runtime_before)
                self.assertEqual(quick_cached['textureGroups'][0]['analysisState'], 'ready')
                self.assertEqual(quick_cached['textureGroups'][0]['uvOccupancyPct'], 42.5)

    def test_exact_mode_reduces_constant_dds_and_reverts_without_touching_mesh_or_ini(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_minimal_format3_package(root)
            tex = root / 'textures' / 'a.dds'
            _dds(tex, 32, 16, bytes((45, 90, 123, 231)) * 32 * 16)
            mesh = root / 'meshes' / 'm.effres'
            ini = root / 'mod.ini'
            ini.write_text(ini.read_text().replace('dds=textures/a.dds',
                'dds=textures/a.dds\nsource.path=assets/body.tga\nsource.asset=Body'))
            original = {path: path.read_bytes() for path in (tex, mesh, ini)}
            result = optimize_package_textures(root, mode='exact')
            self.assertEqual(result['optimized'], 1)
            self.assertEqual(result['savedBytes'], 32 * 15 * 4)
            self.assertEqual(struct.unpack_from('<II', tex.read_bytes(), 12), (1, 32))
            for path in (mesh, ini):
                self.assertEqual(path.read_bytes(), original[path])
            self.assertEqual(optimize_package_textures(root, mode='exact')['optimized'], 0)
            with patch('studio.ecosystems.eff.atlas_repacker.validate_package_manifest', return_value=(True, 'OK')):
                self.assertEqual(revert_package_textures(root)['restoredFiles'], 1)
            for path, content in original.items():
                self.assertEqual(path.read_bytes(), content)

    def test_shared_dds_with_conflicting_linear_semantics_is_not_reencoded(self) -> None:
        from studio.core.texture_optimizer import analyze_packages

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_minimal_format3_package(root)
            path = root / 'mod.ini'
            path.write_text(path.read_text().replace('dds=textures/a.dds', 'dds=textures/a.dds\nlinear=true')
                            + '\n[TextureOther]\nlinear = false\ndds = textures/a.dds\n')
            self.assertEqual(analyze_packages([root], max_dim=512)['candidate_dds'], 0)

    def test_explicit_anisotropic_sampling_excludes_repeated_rows(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_minimal_format3_package(root)
            path = root / 'mod.ini'
            path.write_text(path.read_text().replace('dds=textures/a.dds', 'dds=textures/a.dds\naniso = 8'))
            tex = root / 'textures/a.dds'
            _dds(tex, 16, 16, bytes(range(64)) * 16)
            self.assertEqual(optimize_package_textures(root, mode='exact')['optimized'], 0)

    def test_exact_mode_does_not_shrink_shared_size_sensitive_texture(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_minimal_format3_package(root)
            tex = root / 'textures' / 'a.dds'
            _dds(tex, 16, 16, bytes((45, 90, 123, 231)) * 256)
            original = tex.read_bytes()
            with (root / 'mod.ini').open('a', encoding='utf-8') as ini:
                ini.write('\n[TextureLut]\ndds=textures/a.dds\n[MaterialLut]\ntexture._ShadowLutTex=TextureLut\n')
            self.assertEqual(optimize_package_textures(root, mode='exact')['optimized'], 0)
            self.assertEqual(tex.read_bytes(), original)
            self.assertFalse((root / TEX_BACKUP_DIR).exists())

    def test_cell_px_scales_with_target_dimension(self) -> None:
        self.assertEqual(_cell_px_for_dim(8192, 4096), 64)
        self.assertEqual(_cell_px_for_dim(4096, 4096), 32)
        self.assertEqual(_cell_px_for_dim(2048, 2048), 16)
        self.assertEqual(_cell_px_for_dim(1024, 1024), 8)

    def test_downscale_mode_restores_backed_up_meshes_and_textures(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_minimal_format3_package(root)
            (root / 'textures' / 'a.dds').write_bytes(b'REPACKED_DDS')
            (root / 'meshes' / 'm.effres').write_bytes(b'REPACKED_UV_MESH')
            (root / TEX_BACKUP_DIR / 'textures').mkdir(parents=True)
            (root / TEX_BACKUP_DIR / 'meshes').mkdir(parents=True)
            (root / TEX_BACKUP_DIR / 'textures' / 'a.dds').write_bytes(b'ORIG_DDS')
            (root / TEX_BACKUP_DIR / 'meshes' / 'm.effres').write_bytes(b'ORIG_MESH')

            with patch(
                'studio.ecosystems.eff.atlas_repacker.apply_direct_textures',
                return_value={'optimized': 1, 'skipped': 0, 'failed': 0, 'before_mb': 1.0, 'after_mb': 0.5, 'saved_mb': 0.5},
            ):
                optimize_package_textures(root, mode='downscale', max_dim=2048, backup=True)

            self.assertEqual((root / 'textures' / 'a.dds').read_bytes(), b'ORIG_DDS')
            self.assertEqual((root / 'meshes' / 'm.effres').read_bytes(), b'ORIG_MESH')

    def test_backup_revert_and_clear_backup(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "textures").mkdir()
            (root / "meshes").mkdir()
            (root / "mod.ini").write_text("[Mod]\nformat=3\nid=test\n", encoding="utf-8")
            (root / "textures/a.dds").write_bytes(b"NEW_DDS")
            (root / "meshes/m.effres").write_bytes(b"NEW_MESH")
            (root / TEX_BACKUP_DIR / "textures").mkdir(parents=True)
            (root / TEX_BACKUP_DIR / "meshes").mkdir(parents=True)
            (root / TEX_BACKUP_DIR / "textures/a.dds").write_bytes(b"ORIG_DDS")
            (root / TEX_BACKUP_DIR / "meshes/m.effres").write_bytes(b"ORIG_MESH")
            (root / TEX_OPT_META_FILE).write_text("{}", encoding="utf-8")

            rev = revert_package_textures(root)
            self.assertTrue(rev["reverted"])
            self.assertEqual(rev["restoredFiles"], 2)
            self.assertEqual((root / "textures/a.dds").read_bytes(), b"ORIG_DDS")
            self.assertEqual((root / "meshes/m.effres").read_bytes(), b"ORIG_MESH")
            self.assertFalse((root / TEX_BACKUP_DIR).exists())
            self.assertFalse((root / TEX_OPT_META_FILE).exists())

            # Also verify clear_texture_backup removes backup while keeping live files
            (root / TEX_BACKUP_DIR / "textures").mkdir(parents=True)
            (root / TEX_BACKUP_DIR / "textures/a.dds").write_bytes(b"BACKUP_BYTES")
            clr = clear_texture_backup(root)
            self.assertTrue(clr["cleared"])
            self.assertFalse((root / TEX_BACKUP_DIR).exists())
            self.assertEqual((root / "textures/a.dds").read_bytes(), b"ORIG_DDS")

    def test_texconv_png_decode_format_handles_bc5_and_srgb(self) -> None:
        import struct
        from studio.core.texture_optimizer import (
            DXGI_BC3_UNORM_SRGB,
            DXGI_BC5_SNORM,
            DXGI_BC5_UNORM,
            DXGI_BC7_UNORM,
            DXGI_BC7_UNORM_SRGB,
            texconv_png_decode_format,
        )

        def write_dx10_dds(p: Path, dxgi_fmt: int) -> None:
            hdr = bytearray(148)
            hdr[0:4] = b'DDS '
            struct.pack_into('<I', hdr, 4, 124)
            struct.pack_into('<II', hdr, 12, 4, 4)
            struct.pack_into('<I4sI', hdr, 80, 0x4, b'DX10', 0)
            struct.pack_into('<I', hdr, 128, dxgi_fmt)
            p.write_bytes(bytes(hdr))

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            for dxgi, expected in (
                (DXGI_BC5_UNORM, 'R8G8B8A8_UNORM'),
                (DXGI_BC5_SNORM, 'R8G8B8A8_UNORM'),
                (DXGI_BC7_UNORM, 'R8G8B8A8_UNORM'),
                (DXGI_BC7_UNORM_SRGB, 'R8G8B8A8_UNORM_SRGB'),
                (DXGI_BC3_UNORM_SRGB, 'R8G8B8A8_UNORM_SRGB'),
            ):
                f = base / f'fmt_{dxgi}.dds'
                write_dx10_dds(f, dxgi)
                self.assertEqual(texconv_png_decode_format(f), expected)
            non_dds = base / 'plain.png'
            non_dds.write_bytes(b'\x89PNG')
            self.assertEqual(texconv_png_decode_format(non_dds), 'R8G8B8A8_UNORM')


if __name__ == '__main__':
    unittest.main()
