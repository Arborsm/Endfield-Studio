"""EFMI live toggle/shape state read from d3dx_user.ini."""
import tempfile
import unittest
from pathlib import Path

from studio.pipeline.efmi.user_state import read_persisted_user_state


class UserStateTests(unittest.TestCase):
    def _state(self, mod_rel, lines):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'EFMI'
            root.mkdir(parents=True, exist_ok=True)
            (root / 'd3dx_user.ini').write_text(
                '\n'.join(lines) + '\n', encoding='utf-8'
            )
            mod = root / 'MODS' / mod_rel
            mod.mkdir(parents=True)
            return read_persisted_user_state(mod)

    def test_disabled_prefix_and_case_are_matched(self):
        state = self._state('Rossi/DISABLED body_writing', [
            r'$\mods\rossi\body_writing\mod.ini\boobsize = 1.0',
            r'$\mods\rossi\body_writing\mod.ini\pregnant = 0',
            r'$\mods\rossi\body_writing\mod.ini\mx = 0.05',
            r'$\mods\other\body_writing\mod.ini\pregnant = 1',
            r'$\rabbitfx\censor = 1',
        ])
        self.assertEqual(state, {'boobsize': 1.0, 'pregnant': 0.0, 'mx': 0.05})

    def test_missing_state_is_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod = Path(tmp) / 'body'
            mod.mkdir()
            self.assertEqual(read_persisted_user_state(mod), {})

    def test_non_numeric_values_are_ignored(self):
        state = self._state('a/b', [
            r'$\mods\a\b\mod.ini\shape = on',
            r'$\mods\a\b\mod.ini\size = 0.5',
        ])
        self.assertEqual(state, {'size': 0.5})


if __name__ == '__main__':
    unittest.main()
