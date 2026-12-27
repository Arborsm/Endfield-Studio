"""Unit tests for toggle-panel selection coverage auditing."""
import tempfile
import unittest
from pathlib import Path

from scripts.audit.panel_selection_coverage import inspect_file


class PanelSelectionCoverageTests(unittest.TestCase):
    def test_only_calls_writing_selection_are_counted(self):
        with tempfile.TemporaryDirectory() as tmp:
            ini = Path(tmp) / 'panel.ini'
            ini.write_text(
                '[CommandListPanel]\n$tmp = $style\nrun = CommandListButton\n'
                'run = CommandListPaint\nrun = CommandListButton\n$style = $tmp\n'
                '[CommandListButton]\nif $clicked\n$tmp = $index\nendif\n'
                '[CommandListPaint]\n$shade = 1\n', encoding='utf-8',
            )
            missing, = inspect_file(ini, set())
            present, = inspect_file(ini, {'$style'})
        self.assertEqual(missing['calls'], [3, 5])
        self.assertEqual(missing['write_line'], 6)
        self.assertEqual(missing['variable'], '$style')
        self.assertFalse(missing['exported'])
        self.assertEqual(present, {**missing, 'exported': True})
