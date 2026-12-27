"""The frozen ``efmi2eff-cli`` entry script must run from a source checkout.

``packaging/convert_cli.py`` is what the PyInstaller spec freezes for both
release platforms, so a broken path bootstrap there only surfaces at package
build time otherwise.
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENTRY = ROOT / 'packaging' / 'convert_cli.py'


class CliEntryTests(unittest.TestCase):
    def test_entry_script_prints_help_from_any_cwd(self):
        with tempfile.TemporaryDirectory() as td:
            proc = subprocess.run(
                [sys.executable, str(ENTRY), '--help'],
                cwd=td,
                capture_output=True,
                text=True,
                timeout=120,
            )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn('usage:', proc.stdout)


if __name__ == '__main__':
    unittest.main()
