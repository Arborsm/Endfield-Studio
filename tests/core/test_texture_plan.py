"""Read-only direct texture planner tests: tiers, mip policy and safety skips."""
from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path

from tests import _bootstrap  # noqa: F401

from studio.core import texture_optimizer as texopt


def _write_dds(
    path: Path,
    width: int,
    height: int,
    *,
    mips: int = 1,
    dxgi: int = 99,
    codec: str = 'bc7',
    payload: bytes | None = None,
) -> None:
    """Write one structurally valid DX10 DDS file."""
    header = bytearray(148)
    header[0:4] = b'DDS '
    struct.pack_into('<I', header, 4, 124)
    flags = 0x1007 | 0x80000
    if mips > 1:
        flags |= 0x20000
    struct.pack_into('<I', header, 8, flags)
    struct.pack_into('<IIIII', header, 12, height, width, 0, 0, mips)
    struct.pack_into('<I', header, 76, 32)
    struct.pack_into('<I4s', header, 80, 4, b'DX10')
    struct.pack_into('<I', header, 108, 0x1000 | (0x400008 if mips > 1 else 0))
    struct.pack_into('<I', header, 128, dxgi)
    struct.pack_into('<I', header, 132, 3)
    struct.pack_into('<I', header, 140, 1)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = payload if payload is not None else bytes(texopt._mip_bytes(width, height, mips, codec))
    path.write_bytes(bytes(header) + body)


def _write_package(root: Path, textures: dict[str, dict]) -> None:
    """Write a Format 3 package whose textures are consumed as material base maps."""
    (root / 'textures').mkdir(parents=True, exist_ok=True)
    lines = ['[Mod]', 'format=3', 'id=TestMod']
    for index, (rel, spec) in enumerate(textures.items(), 1):
        _write_dds(root / rel, **spec)
        section = f'Texture{index}'
        lines += [f'[{section}]', f'dds={rel}']
        if spec.get('linear') is not None:
            lines.append(f"linear={'true' if spec['linear'] else 'false'}")
        lines += [f'[Material{index}]', f'texture._BaseMap={section}']
    (root / 'mod.ini').write_text('\n'.join(lines) + '\n', encoding='utf-8')


class ResolveMipPlanTests(unittest.TestCase):
    def test_full_keep_and_auto_resolution(self) -> None:
        full = texopt.resolve_mip_plan(width=4096, height=4096, mip_policy='full')
        self.assertEqual(full['mipCount'], 13)
        self.assertTrue(full['fullChain'])

        keep = texopt.resolve_mip_plan(
            width=4096, height=4096, mip_policy='keep', existing_mips=3,
        )
        self.assertEqual(keep['mipCount'], 3)
        self.assertFalse(keep['fullChain'])

        unknown = texopt.resolve_mip_plan(
            width=4096, height=4096, mip_policy='auto', existing_mips=3,
        )
        self.assertEqual(unknown['mipCount'], 3)
        self.assertEqual(unknown['rationale'], 'auto-template-unknown')

        streams = texopt.resolve_mip_plan(
            width=2048, height=2048, mip_policy='auto', existing_mips=1, source_streams=True,
        )
        self.assertEqual(streams['mipCount'], 12)
        self.assertTrue(streams['fullChain'])

        blocked = texopt.resolve_mip_plan(
            width=2048, height=2048, mip_policy='auto', existing_mips=5, source_streams=False,
        )
        self.assertEqual(blocked['mipCount'], 5)

    def test_invalid_inputs_raise(self) -> None:
        with self.assertRaises(ValueError):
            texopt.resolve_mip_plan(width=0, height=16)
        with self.assertRaises(ValueError):
            texopt.resolve_mip_plan(width=16, height=16, mip_policy='everything')


class PlanDirectTexturesTests(unittest.TestCase):
    def test_smart_never_downscales_but_converts_rgba(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_package(root, {
                'textures/Body_Upper.dds': {'width': 8192, 'height': 8192, 'dxgi': 99, 'codec': 'bc7'},
                'textures/Base.dds': {'width': 4096, 'height': 4096, 'dxgi': 29, 'codec': 'rgba8'},
            })
            plan = texopt.plan_direct_textures(root, tier='smart', mip_policy='keep')
            by_rel = {item['rel']: item for item in plan['textures']}
            self.assertEqual(plan['maxDim'], 0)
            self.assertNotIn('textures/body_upper.dds', by_rel)
            self.assertEqual(plan['skippedReasons']['textures/body_upper.dds'], 'no-change')
            converted = by_rel['textures/base.dds']
            self.assertFalse(converted['resize'])
            self.assertTrue(converted['compress'])
            self.assertEqual(converted['targetWidth'], 4096)
            self.assertEqual(converted['targetMips'], 1)
            self.assertEqual(converted['format'], 'BC7_UNORM_SRGB')

    def test_balanced_caps_8192_and_preserves_real_filename_case(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_package(root, {
                'textures/Body_Upper.dds': {'width': 8192, 'height': 8192, 'dxgi': 99, 'codec': 'bc7'},
            })
            plan = texopt.plan_direct_textures(root, tier='4k', mip_policy='keep')
            self.assertEqual(len(plan['textures']), 1)
            item = plan['textures'][0]
            self.assertEqual(item['rel'], 'textures/body_upper.dds')
            self.assertEqual(item['relPath'], 'textures/Body_Upper.dds')
            self.assertTrue(Path(item['path']).is_file())
            self.assertEqual(Path(item['path']).name, 'Body_Upper.dds')
            self.assertEqual((item['targetWidth'], item['targetHeight']), (4096, 4096))
            self.assertEqual(item['targetMips'], 1)

    def test_exact_mip_tail_retains_encoded_payload_and_rejects_incompatible_targets(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            levels = [bytes([i + 1]) * max(16, (128 >> i)**2) for i in range(8)]
            _write_package(root, {'textures/Base.dds': {
                'width': 128, 'height': 128, 'mips': 8, 'payload': b''.join(levels),
            }})
            path = root / 'textures/Base.dds'
            odd = texopt.plan_direct_textures(root, tier=None, max_dim=60)
            self.assertEqual(odd['textures'][0]['sourceMip'], 0)
            plan = texopt.plan_direct_textures(root, tier=None, max_dim=32, mip_policy='full')
            self.assertEqual(plan['textures'][0]['sourceMip'], 2)
            self.assertEqual(texopt.apply_direct_textures(plan)['optimized'], 1)
            self.assertEqual(path.read_bytes()[148:], b''.join(levels[2:]))
            info = texopt.read_dds_info(path)
            self.assertEqual((info['width'], info['mips'], info['dxgi']), (32, 6, 99))

    def test_mip_policies_respect_exact_count_and_template_streaming(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_package(root, {
                'textures/multi.dds': {
                    'width': 4096, 'height': 4096, 'mips': 3, 'dxgi': 29, 'codec': 'rgba8',
                },
            })
            keep = texopt.plan_direct_textures(root, tier='4k', mip_policy='keep')
            self.assertEqual(keep['textures'][0]['targetMips'], 3)

            auto_keep = texopt.plan_direct_textures(root, tier='4k', mip_policy='auto')
            self.assertEqual(auto_keep['textures'][0]['targetMips'], 3)
            # No declared source template: the DDS cannot natively stream mips,
            # so the exact stored count is preserved.
            self.assertEqual(auto_keep['textures'][0]['mipRationale'], 'auto-template-cannot-stream')

            full = texopt.plan_direct_textures(root, tier='4k', mip_policy='full')
            self.assertEqual(full['textures'][0]['targetMips'], 13)

    def test_auto_generates_full_chain_only_with_proven_streaming_template(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_package(root, {
                'textures/base.dds': {'width': 2048, 'height': 2048, 'dxgi': 29, 'codec': 'rgba8'},
            })
            ini = root / 'mod.ini'
            ini.write_text(
                ini.read_text(encoding='utf-8').replace(
                    'dds=textures/base.dds',
                    'dds=textures/base.dds\nsource.path=assets/a.tga\nsource.asset=A',
                ),
                encoding='utf-8',
            )
            key = texopt.template_flag_key('assets/a.tga', 'A')
            streaming = {
                key: {
                    'streamingMipmaps': True,
                    'isReadable': False,
                    'streamPath': 'archive:/CAB/CAB.resS',
                    'streamSize': 4096,
                    'width': 2048,
                    'height': 2048,
                    'mipCount': 12,
                    'format': 25,
                },
            }
            plan = texopt.plan_direct_textures(
                root, tier='4k', mip_policy='auto', template_flags=streaming,
            )
            item = plan['textures'][0]
            self.assertEqual(item['targetMips'], 12)
            self.assertEqual(item['mipRationale'], 'auto-template-streams')

            # A template that cannot stream (readable, or no external pixels)
            # keeps the stored count instead of inventing levels.
            non_streaming = {
                key: dict(streaming[key], isReadable=True),
            }
            quiet = texopt.plan_direct_textures(
                root, tier='4k', mip_policy='auto', template_flags=non_streaming,
            )
            self.assertEqual(quiet['textures'][0]['targetMips'], 1)

    def test_explicit_full_may_rewrite_existing_chain_but_auto_never_grows_alone(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_package(root, {
                'textures/already.dds': {'width': 4096, 'height': 4096, 'dxgi': 98, 'codec': 'bc7'},
            })
            auto = texopt.plan_direct_textures(root, tier='smart', mip_policy='auto')
            self.assertEqual(auto['textures'], [])
            self.assertEqual(auto['skippedReasons']['textures/already.dds'], 'no-change')

            full = texopt.plan_direct_textures(root, tier='smart', mip_policy='full')
            self.assertEqual(len(full['textures']), 1)
            self.assertTrue(full['textures'][0]['addMips'])
            self.assertEqual(full['textures'][0]['targetMips'], 13)

    def test_blocked_protected_unsupported_and_tiny_textures_are_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_package(root, {
                'textures/lut.dds': {'width': 256, 'height': 256, 'dxgi': 29, 'codec': 'rgba8'},
                'textures/unsupported.dds': {'width': 4096, 'height': 4096, 'dxgi': 95, 'codec': 'bc6h'},
                'textures/tiny.dds': {'width': 32, 'height': 32, 'dxgi': 99, 'codec': 'bc7'},
                'textures/protected.dds': {'width': 8192, 'height': 8192, 'dxgi': 29, 'codec': 'rgba8'},
                'textures/face.dds': {'width': 8192, 'height': 8192, 'dxgi': 29, 'codec': 'rgba8'},
            })
            graph = {
                'blocked': {'textures/lut.dds': 'lut_slot'},
                'protected': {'textures/protected.dds', 'textures/face.dds'},
            }
            plan = texopt.plan_direct_textures(
                root, tier='4k', mip_policy='keep', graph=graph,
            )
            self.assertEqual(plan['skippedReasons']['textures/lut.dds'], 'blocked:lut_slot')
            self.assertEqual(plan['skippedReasons']['textures/unsupported.dds'], 'unsupported-format')
            self.assertEqual(plan['skippedReasons']['textures/tiny.dds'], 'tiny')
            by_rel = {item['rel']: item for item in plan['textures']}
            protected = by_rel['textures/protected.dds']
            self.assertTrue(protected['protectedDetail'])
            self.assertFalse(protected['resize'])
            self.assertTrue(protected['compress'])
            self.assertEqual(protected['targetWidth'], 8192)
            face = by_rel['textures/face.dds']
            self.assertTrue(face['protectedDetail'])

    def test_invalid_and_mixed_linear_textures_are_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_package(root, {
                'textures/truncated.dds': {
                    'width': 4096, 'height': 4096, 'dxgi': 29, 'codec': 'rgba8', 'payload': b'',
                },
                'textures/shared.dds': {'width': 4096, 'height': 4096, 'dxgi': 29, 'codec': 'rgba8'},
            })
            ini = root / 'mod.ini'
            ini.write_text(
                ini.read_text(encoding='utf-8')
                + '\n[TextureShared]\nlinear = false\ndds = textures/shared.dds\n'
                + '[TextureSharedLinear]\nlinear = true\ndds = textures/shared.dds\n',
                encoding='utf-8',
            )
            plan = texopt.plan_direct_textures(root, tier='4k', mip_policy='keep')
            self.assertEqual(plan['skippedReasons']['textures/truncated.dds'], 'invalid-dds')
            self.assertEqual(plan['skippedReasons']['textures/shared.dds'], 'mixed-linear')
            self.assertEqual(plan['textures'], [])

    def test_strict_and_original_plan_no_direct_changes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_package(root, {
                'textures/base.dds': {'width': 8192, 'height': 8192, 'dxgi': 29, 'codec': 'rgba8'},
            })
            for tier in ('strict', 'original'):
                plan = texopt.plan_direct_textures(root, tier=tier, mip_policy='auto')
                self.assertEqual(plan['textures'], [])
                self.assertIn('*', plan['skippedReasons'])

    def test_estimate_matches_plan_and_analyze_counts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_package(root, {
                'textures/base.dds': {'width': 4096, 'height': 4096, 'dxgi': 29, 'codec': 'rgba8'},
            })
            plan = texopt.plan_direct_textures(root, tier='smart', mip_policy='keep')
            estimate = plan['estimated']
            self.assertEqual(estimate['candidates'], 1)
            self.assertGreater(estimate['savedMb'], 0)
            analysis = texopt.analyze_packages([root], max_dim=2048)
            self.assertEqual(analysis['candidate_dds'], 1)
            self.assertEqual(analysis['total_dds'], 1)
            self.assertGreater(analysis['est_saved_mb'], 0)


if __name__ == '__main__':
    unittest.main()
