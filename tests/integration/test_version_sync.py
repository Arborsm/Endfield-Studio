"""Regression tests ensuring cross-language version & constant SSOT stays in sync."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import shutil
import tempfile
import tomllib
import unittest

ROOT = Path(__file__).resolve().parents[2]
SYNC_SCRIPT = ROOT / 'scripts' / 'maintenance' / 'sync_version.py'


def _load_sync_module():
    spec = importlib.util.spec_from_file_location('sync_version', SYNC_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    import sys
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class VersionSyncTests(unittest.TestCase):
    def test_repo_manifests_and_constants_match_ssot(self):
        mod = _load_sync_module()
        drifts = mod.check_all(ROOT)
        self.assertEqual(drifts, [], msg=mod.format_drifts(drifts, ROOT) if drifts else '')

    def test_sync_and_bump_detect_and_repair_drift(self):
        mod = _load_sync_module()
        constants = mod.load_version_constants(ROOT / 'studio' / 'version.py')
        with tempfile.TemporaryDirectory() as tmp:
            fake_root = Path(tmp)
            # Copy studio/version.py and all managed targets into temp tree
            rel_files = {'studio/version.py'} | {t.rel_path for t in mod.build_targets(constants)}
            for rel in rel_files:
                src = ROOT / rel
                dst = fake_root / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)

            self.assertEqual(mod.check_all(fake_root), [])

            # Introduce drift in Cargo.lock with explicit CRLF to verify EOL preservation
            cargo_lock = fake_root / 'apps/studio-desktop/src-tauri/Cargo.lock'
            raw = cargo_lock.read_bytes().replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
            self.assertIn(b'\r\n', raw)
            tampered = raw.replace(
                f'name = "studio-desktop"\r\nversion = "{constants["APP_VERSION"]}"'.encode('utf-8'),
                b'name = "studio-desktop"\r\nversion = "0.1.0"',
                1,
            )
            self.assertNotEqual(tampered, raw)
            cargo_lock.write_bytes(tampered)

            drifts = mod.check_all(fake_root)
            self.assertEqual(len(drifts), 1)
            self.assertEqual(drifts[0].actual, '0.1.0')
            self.assertEqual(drifts[0].expected, constants['APP_VERSION'])
            self.assertGreater(drifts[0].line, 0)

            changed = mod.sync_all(fake_root)
            self.assertIn(cargo_lock, changed)
            self.assertEqual(mod.check_all(fake_root), [])
            self.assertIn(b'\r\n', cargo_lock.read_bytes())

            # Test --bump flow updates studio/version.py and all versioned manifests
            mod.sync_all(fake_root, bump='2.3.4')
            bumped = mod.load_version_constants(fake_root / 'studio' / 'version.py')
            self.assertEqual(bumped['APP_VERSION'], '2.3.4')
            project = tomllib.loads((fake_root / 'pyproject.toml').read_text(encoding='utf-8'))
            self.assertEqual(project['project']['version'], bumped['APP_VERSION'])
            self.assertEqual(mod.check_all(fake_root), [])

    def test_no_stale_hardcoded_user_agents_or_repos(self):
        from studio.deps import constants as dc
        from studio import version as ver

        self.assertTrue(dc.ANIMESTUDIO_URL.startswith(f'https://github.com/{dc.ANIMESTUDIO_REPO}/'))
        self.assertTrue(dc.EFF_ADDON_URL.startswith(f'https://github.com/{dc.EFF_ADDON_REPO}/'))
        self.assertTrue(dc.EFF_ADDON_CONTINUOUS_URL.startswith(f'https://github.com/{dc.EFF_ADDON_REPO}/'))

        from studio.server import downloads as gb_downloads
        from studio.server.methods import gamebanana as gb_methods
        expected_ua = f'{ver.PACKAGE_NAME}/{ver.APP_VERSION} (+https://github.com/{ver.GITHUB_REPO})'
        self.assertEqual(gb_downloads.USER_AGENT, expected_ua)
        self.assertEqual(gb_methods.USER_AGENT, expected_ua)


if __name__ == '__main__':
    unittest.main()
