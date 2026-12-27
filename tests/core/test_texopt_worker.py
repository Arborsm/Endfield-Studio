"""Regression tests for the frozen texture-optimization worker contract."""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import _bootstrap  # noqa: F401

from studio.core import texture_optimizer as texopt


class TexoptWorkerTests(unittest.TestCase):
    def test_progress_json_is_ascii_safe_on_cp950_stdout(self) -> None:
        raw = io.BytesIO()
        stream = io.TextIOWrapper(raw, encoding='cp950', errors='strict')
        with mock.patch.object(sys, 'stdout', stream):
            texopt.emit_texopt_progress(0, 1, 'yvonne丽 (1/1)')
        stream.flush()
        payload = raw.getvalue().decode('ascii')
        self.assertIn('\\u4e3d', payload)
        self.assertIn('[PROGRESS] ', payload)

    def test_run_cli_reconfigures_stdio_to_utf8(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mods_file = Path(tmp) / 'mods.json'
            mods_file.write_text('[]', encoding='utf-8')
            out_raw = io.BytesIO()
            err_raw = io.BytesIO()
            out = io.TextIOWrapper(out_raw, encoding='cp950', errors='strict')
            err = io.TextIOWrapper(err_raw, encoding='cp950', errors='strict')
            with (
                mock.patch.object(sys, 'stdout', out),
                mock.patch.object(sys, 'stderr', err),
            ):
                rc = texopt.run_texopt_cli([
                    '--mods', str(mods_file),
                    '--analyze-only',
                ])
            self.assertEqual(rc, 0)
            self.assertEqual(out.encoding.lower().replace('_', '-'), 'utf-8')
            self.assertEqual(err.encoding.lower().replace('_', '-'), 'utf-8')

    def test_run_cli_uses_data_root_for_texconv_lookup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            data_root = base / 'separate-data'
            data_root.mkdir()
            mods_file = base / 'mods.json'
            mods_file.write_text(json.dumps([]), encoding='utf-8')
            captured: dict[str, Path] = {}

            def fake_optimize(root, *_args, **_kwargs):
                captured['root'] = Path(root).resolve()
                return {
                    'optimized': 0,
                    'skipped': 0,
                    'failed': 0,
                    'saved_mb': 0.0,
                    'errors': [],
                }

            with (
                mock.patch.object(texopt, 'optimize_eff_packages', side_effect=fake_optimize),
                mock.patch.object(sys, 'stdout', io.StringIO()),
                mock.patch.object(sys, 'stderr', io.StringIO()),
            ):
                rc = texopt.run_texopt_cli([
                    '--mods', str(mods_file),
                    '--data-root', str(data_root),
                    '--max-dim', '2048',
                ])
            self.assertEqual(rc, 0)
            self.assertEqual(captured.get('root'), data_root.resolve())


if __name__ == '__main__':
    unittest.main()
