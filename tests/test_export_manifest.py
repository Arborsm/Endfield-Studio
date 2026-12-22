"""Unit tests for EFF export manifest writing and staleness checks."""
import tempfile
import unittest
from pathlib import Path

from studio.core.export_manifest import (
    EXPORT_FORMAT_VERSION,
    EXPORT_MANIFEST_NAME,
    mod_export_status,
    write_export_manifest,
)
from studio.core.source_versions import write_source_info
from studio.deps.constants import ANIMESTUDIO_VERSION


class ExportManifestTest(unittest.TestCase):
    def test_roundtrip_and_current(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / 'chr_x_postmodel.eff'
            src.mkdir()
            (src / 'mod.ini').write_text('[Mod]\n', encoding='utf-8')
            write_source_info(src, 'p')
            out = root / 'mymod'
            out.mkdir()
            write_export_manifest(out, character='liino', source_eff=src)
            status = mod_export_status(out)
            self.assertEqual(status['state'], 'current')
            self.assertEqual(status['severity'], '')
            mf = status['manifest']
            self.assertEqual(mf['source_animestudio_version'], ANIMESTUDIO_VERSION)
            self.assertEqual(mf['export_format_version'], EXPORT_FORMAT_VERSION)
            self.assertEqual(mf['character'], 'liino')

    def test_unknown_without_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            mod = Path(td) / 'thirdparty-mod'
            mod.mkdir()
            status = mod_export_status(mod)
            self.assertEqual(status['state'], 'unknown')
            self.assertEqual(status['severity'], '')

    def test_outdated_format_is_critical(self):
        with tempfile.TemporaryDirectory() as td:
            mod = Path(td) / 'oldmod'
            mod.mkdir()
            write_export_manifest(mod)
            import json
            mf = json.loads((mod / EXPORT_MANIFEST_NAME).read_text(encoding='utf-8'))
            mf['export_format_version'] = EXPORT_FORMAT_VERSION - 1
            (mod / EXPORT_MANIFEST_NAME).write_text(json.dumps(mf), encoding='utf-8')
            status = mod_export_status(mod)
            self.assertEqual(status['state'], 'outdated')
            self.assertEqual(status['severity'], 'critical')

    def test_outdated_source_is_info(self):
        with tempfile.TemporaryDirectory() as td:
            mod = Path(td) / 'modoldsrc'
            mod.mkdir()
            write_export_manifest(mod)
            import json
            mf = json.loads((mod / EXPORT_MANIFEST_NAME).read_text(encoding='utf-8'))
            mf['source_animestudio_version'] = '1.9.8'
            (mod / EXPORT_MANIFEST_NAME).write_text(json.dumps(mf), encoding='utf-8')
            status = mod_export_status(mod)
            self.assertEqual(status['state'], 'outdated')
            self.assertEqual(status['severity'], 'info')

    def test_source_from_199_stays_current_under_1910_toolchain(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / 'chr_x_postmodel.eff'
            src.mkdir()
            (src / 'mod.ini').write_text('[Mod]\n', encoding='utf-8')
            write_source_info(src, 'p', animestudio_version='1.9.9')
            out = root / 'mymod199'
            out.mkdir()
            write_export_manifest(out, character='liino', source_eff=src)
            status = mod_export_status(out)
            self.assertEqual(status['state'], 'current')
            self.assertEqual(status['severity'], '')
            self.assertEqual(status['manifest']['source_animestudio_version'], '1.9.9')
            self.assertEqual(status['manifest']['toolchain']['animestudio'], '1.9.10')


if __name__ == '__main__':
    unittest.main()
