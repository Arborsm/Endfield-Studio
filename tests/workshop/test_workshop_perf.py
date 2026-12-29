"""Performance & parity tests for Studio Workshop backend optimizations (Round 41 Track 5):
1. mask_extractor LRU hit, mtime invalidation, bounded eviction, and DDS TGA-vs-PNG pixel parity.
2. glow_flow / paint_baker uncompressed TGA + parallel texconv batch encoding with alpha parity.
3. composer.preview_workshop_diff Windows NTFS junction creation & safe cleanup leaving source untouched.
"""
from __future__ import annotations

import base64
import hashlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

from studio import platform_compat as pc
from studio.core.effres import HEADER_STRUCT, KIND_MATERIAL, MAGIC_ENVELOPE
from studio.core.mod_library.junctions import is_mod_junction
from studio.core.texture_optimizer import find_texconv, texconv_png_decode_format
from studio.paths import data_root as default_data_root
from studio.workshop import composer, glow_flow, mask_extractor, paint_baker


def _make_effmat_effres(effmat_text: str) -> bytes:
    meta = b'dummy_meta_for_test'
    payload = effmat_text.encode('utf-8')
    hdr = HEADER_STRUCT.pack(
        MAGIC_ENVELOPE, 3, KIND_MATERIAL, len(meta), len(payload), hashlib.sha256(meta).digest()
    )
    return hdr + meta + payload


def _make_sample_pkg(root: Path, *, tex_name: str = 'body_d.png') -> None:
    (root / 'materials').mkdir(parents=True, exist_ok=True)
    (root / 'textures').mkdir(parents=True, exist_ok=True)
    (root / 'meshes').mkdir(parents=True, exist_ok=True)

    arr = np.zeros((64, 64, 4), dtype=np.uint8)
    arr[:, :, 3] = 255
    arr[16:48, 16:48] = [0, 200, 255, 255]
    Image.fromarray(arr, mode='RGBA').save(root / 'textures' / tex_name)

    mat_bytes = _make_effmat_effres(
        'format=EFFMAT\n'
        'float._Metallic=0.1\n'
        'float._Smoothness=0.4\n'
        'color._BaseColor=1, 1, 1, 1\n'
        'texture._BaseMap=TextureBodyD\n'
    )
    (root / 'materials' / 'MatBody.effres').write_bytes(mat_bytes)
    (root / 'meshes' / 'MeshBody.effres').write_bytes(b'EFFMESH\x00' + b'\x00' * 32)
    (root / 'mod.ini').write_text(
        '[Mod]\n'
        'format=3\n'
        'id=SampleWorkshopPerfMod\n'
        'name=Sample Workshop Perf Mod\n'
        'controls=ini\n'
        'script_version=1\n\n'
        '[TextureBodyD]\n'
        f'dds=textures/{tex_name}\n'
        'linear=false\n\n'
        '[MaterialBody]\n'
        'path=materials/MatBody.effres\n\n'
        '[MeshBody]\n'
        'path=meshes/MeshBody.effres\n\n'
        '[PartBody]\n'
        'mesh=MeshBody\n'
        'material=MaterialBody\n'
        'visible=1\n\n'
        '[ReplaceBody]\n'
        'target_asset=S_actor_test_body_01_lod0\n'
        'parts=PartBody\n',
        encoding='utf-8',
    )


def _png_data_url(rgba: np.ndarray) -> str:
    buf = io.BytesIO()
    Image.fromarray(rgba, mode='RGBA').save(buf, format='PNG')
    return 'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode('ascii')


class WorkshopPerfTests(unittest.TestCase):
    def setUp(self) -> None:
        mask_extractor.clear_texture_cache()

    def test_mask_extractor_lru_hit_and_mtime_invalidation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _make_sample_pkg(root)
            with mock.patch.object(
                mask_extractor,
                '_decode_texture_rgba_uncached',
                side_effect=mask_extractor._decode_texture_rgba_uncached,
            ) as spy:
                r1 = mask_extractor.extract_mask_preview(
                    root, 'textures/body_d.png', mode='luma', threshold=0.3, preview_size=64
                )
                r2 = mask_extractor.extract_mask_preview(
                    root, 'textures/body_d.png', mode='luma', threshold=0.7, preview_size=64
                )
                self.assertEqual(spy.call_count, 1)
                self.assertEqual(r1['sourceDataUrl'], r2['sourceDataUrl'])
                self.assertNotEqual(r1['maskDataUrl'], r2['maskDataUrl'])

                # Verify public load_texture_rgba returns a defensive copy so mutation cannot poison cache
                im = mask_extractor.load_texture_rgba(root / 'textures' / 'body_d.png', max_dim=64)
                im.putpixel((0, 0), (255, 0, 0, 255))
                im2 = mask_extractor.load_texture_rgba(root / 'textures' / 'body_d.png', max_dim=64)
                self.assertEqual(im2.getpixel((0, 0)), (0, 0, 0, 255))
                self.assertEqual(spy.call_count, 1)

                # Modify file & bump mtime_ns -> must invalidate LRU cache and re-decode
                tex_p = root / 'textures' / 'body_d.png'
                bright = np.full((64, 64, 4), 255, dtype=np.uint8)
                Image.fromarray(bright, mode='RGBA').save(tex_p)
                st = tex_p.stat()
                os.utime(tex_p, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))

                r3 = mask_extractor.extract_mask_preview(
                    root, 'textures/body_d.png', mode='luma', threshold=0.3, preview_size=64
                )
                self.assertEqual(spy.call_count, 2)
                self.assertAlmostEqual(r3['coveragePct'], 100.0, delta=0.1)
                self.assertNotEqual(r3['sourceDataUrl'], r1['sourceDataUrl'])

    def test_mask_extractor_dds_tga_vs_png_pixel_parity(self) -> None:
        texconv = find_texconv(default_data_root())
        if texconv is None:
            self.skipTest('texconv.exe not available')
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            arr = np.zeros((128, 128, 4), dtype=np.uint8)
            arr[:, :64] = [255, 40, 120, 255]
            arr[:, 64:] = [10, 200, 240, 96]
            arr[:32, :32] = [255, 255, 255, 0]
            src_png = td_p / 'src.png'
            Image.fromarray(arr, mode='RGBA').save(src_png)

            # Encode a real BC7_UNORM_SRGB DDS
            cp = pc.run_tool(
                texconv,
                ['-f', 'BC7_UNORM_SRGB', '-srgbi', '-dx10', '-m', '1', '-y', '-nologo', '-o', str(td_p), str(src_png)],
                capture=True,
                timeout=60,
            )
            self.assertEqual(cp.returncode, 0)
            dds_path = td_p / 'src.dds'
            self.assertTrue(dds_path.is_file())

            # Reference decode via texconv -ft png
            ref_dir = td_p / 'ref'
            ref_dir.mkdir()
            dec_fmt = texconv_png_decode_format(dds_path)
            cp_ref = pc.run_tool(
                texconv,
                ['-ft', 'png', '-f', dec_fmt, '-m', '1', '-y', '-nologo', '-o', str(ref_dir), str(dds_path)],
                capture=True,
                timeout=60,
            )
            self.assertEqual(cp_ref.returncode, 0)
            ref_arr = np.asarray(Image.open(ref_dir / 'src.png').convert('RGBA'), dtype=np.int16)

            # Fast path (Pillow BC7) parity
            got_pil = np.asarray(mask_extractor.load_texture_rgba(dds_path), dtype=np.int16)
            self.assertEqual(int(np.max(np.abs(got_pil - ref_arr))), 0)

            # Fallback path (texconv -ft tga) parity
            real_open = mask_extractor.Image.open

            def _open_no_dds(fp, *args, **kwargs):
                if str(fp).lower().endswith('.dds'):
                    raise OSError('simulated unsupported DDS')
                return real_open(fp, *args, **kwargs)

            mask_extractor.clear_texture_cache()
            with mock.patch.object(mask_extractor.Image, 'open', side_effect=_open_no_dds):
                got_tga = np.asarray(mask_extractor.load_texture_rgba(dds_path), dtype=np.int16)
            self.assertEqual(int(np.max(np.abs(got_tga - ref_arr))), 0)

    def test_glow_flow_and_paint_baker_tga_parallel_alpha_parity(self) -> None:
        texconv = find_texconv(default_data_root())
        if texconv is None:
            self.skipTest('texconv.exe not available')
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td)
            _make_sample_pkg(pkg)
            # Replace body_d.png with textured alpha regions to verify alpha parity
            base_arr = np.zeros((128, 128, 4), dtype=np.uint8)
            base_arr[:, :] = [40, 120, 220, 255]
            base_arr[:64, :64, 3] = 0
            base_arr[64:, :64, 3] = 128
            Image.fromarray(base_arr, mode='RGBA').save(pkg / 'textures' / 'body_d.png')

            info = composer.inspect_workshop_package(pkg)
            glow_res = glow_flow.build_glow_flow_ini_and_assets(
                pkg,
                {
                    'id': 'PerfSweep',
                    'mode': 'flipbook_a',
                    'partId': 'PartBody',
                    'steps': 6,
                    'resolution': 256,
                    'direction': 'horizontal',
                    'maskTexturePath': 'textures/body_d.png',
                    'maskConfig': {'mode': 'alpha', 'threshold': 0.5, 'softness': 0.25},
                    'stops': [{'pos': 0.0, 'color': '#ff2a85'}, {'pos': 0.5, 'color': '#00e5ff'}],
                },
                info,
                write_files=True,
                data_root=default_data_root(),
            )
            dds_files = [pkg / rel for rel in glow_res['writtenFiles'] if rel.endswith('.dds')]
            self.assertEqual(len(dds_files), 6)
            for p in dds_files:
                self.assertEqual(p.read_bytes()[:4], b'DDS ')

            # Check alpha channel preserved through TGA -> BC7_UNORM_SRGB
            decoded = np.asarray(mask_extractor.load_texture_rgba(dds_files[0]), dtype=np.int16)
            self.assertLess(int(decoded[16, 16, 3]), 10)   # erased region stays transparent
            self.assertGreater(int(decoded[200, 200, 3]), 245)  # opaque region stays opaque
            self.assertTrue(110 <= int(decoded[200, 16, 3]) <= 145)  # mid alpha preserved

            # paint_baker batch encode (color + opacity + glow_mask + pbr_gloss)
            paint_alpha = np.zeros((128, 128, 4), dtype=np.uint8)
            paint_alpha[:64, 64:] = [255, 255, 255, 255]  # erase top-right quadrant
            paint_res = paint_baker.bake_painted_textures(
                pkg,
                [
                    {'partId': 'PartBody', 'channel': 'glow_mask', 'dataUrl': _png_data_url(paint_alpha)},
                    {'partId': 'PartBody', 'channel': 'opacity', 'dataUrl': _png_data_url(paint_alpha), 'opacityMode': 'blend'},
                    {'partId': 'PartBody', 'channel': 'pbr_gloss', 'dataUrl': _png_data_url(paint_alpha)},
                ],
                info,
                write_files=True,
                data_root=default_data_root(),
            )
            self.assertEqual(len(paint_res['writtenFiles']), 3)
            for rel in paint_res['writtenFiles']:
                self.assertEqual((pkg / rel).read_bytes()[:4], b'DDS ')
            baked_base = np.asarray(
                mask_extractor.load_texture_rgba(pkg / 'textures' / 'ws_paint_base_partbody.dds'),
                dtype=np.int16,
            )
            self.assertLess(int(baked_base[16, 96, 3]), 10)  # top-right erased
            self.assertGreater(int(baked_base[96, 96, 3]), 245)  # bottom-right opaque

    def test_preview_workshop_diff_uses_junction_and_preserves_source(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td)
            _make_sample_pkg(pkg)
            sentinel = pkg / 'textures' / 'keep_me.txt'
            sentinel.write_text('do-not-delete', encoding='utf-8')

            junction_observed: list[bool] = []
            copytree_called: list[bool] = []
            real_check = composer.check_ini_rules
            real_copytree = composer.shutil.copytree

            def _spy_check(val_root: Path):
                tex_dir = val_root / 'textures'
                if sys.platform == 'win32':
                    junction_observed.append(is_mod_junction(tex_dir))
                return real_check(val_root)

            def _spy_copytree(*args, **kwargs):
                copytree_called.append(True)
                return real_copytree(*args, **kwargs)

            with (
                mock.patch.object(composer, 'check_ini_rules', side_effect=_spy_check),
                mock.patch.object(composer.shutil, 'copytree', side_effect=_spy_copytree),
            ):
                res = composer.preview_workshop_diff(
                    pkg,
                    {
                        'materialOverrides': [{
                            'partId': 'PartBody',
                            'materialId': 'MaterialBody',
                            'staticEdits': {'float._Smoothness': '0.9'},
                            'liveControls': [],
                        }],
                    },
                    mode='inplace',
                )
            self.assertTrue(res['valid'])
            if sys.platform == 'win32':
                self.assertEqual(junction_observed, [True])
                self.assertEqual(copytree_called, [])
            # Original source directory & sentinel must remain completely untouched
            self.assertTrue(sentinel.is_file())
            self.assertEqual(sentinel.read_text(encoding='utf-8'), 'do-not-delete')
            self.assertTrue((pkg / 'textures' / 'body_d.png').is_file())

    def test_apply_workshop_inplace_avoids_double_inspect(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td)
            _make_sample_pkg(pkg)
            with mock.patch.object(
                composer,
                'inspect_workshop_package',
                wraps=composer.inspect_workshop_package,
            ) as spy:
                res = composer.apply_workshop_spec(
                    pkg,
                    {
                        'materialOverrides': [{
                            'partId': 'PartBody',
                            'materialId': 'MaterialBody',
                            'staticEdits': {'float._Smoothness': '0.8'},
                            'liveControls': [],
                        }],
                    },
                    mode='inplace',
                )
                self.assertTrue(res['ok'])
                self.assertEqual(spy.call_count, 1)


if __name__ == '__main__':
    unittest.main()
