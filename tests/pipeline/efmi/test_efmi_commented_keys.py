"""Commented-out ``[Key*]`` sections still describe the mod's switch domains."""
import tempfile
from pathlib import Path
import unittest

from studio.pipeline.efmi.key_swaps import collect_commented_key_swaps
from studio.pipeline.efmi.parser import parse_mod


_MOD_INI = '''[Constants]
global persist $swapvar_jiao = 6
global persist $gb_head_hair = 1

; [KeySwapJiao]
; condition = $object_detected == 1
; key = NO_MODIFIERS =
; type = cycle
; $swapvar_jiao = -1, 1, 2, 3, 4, 5, 6

; [KeyGBHeadHairInk]
; condition = $object_detected == 1 && $mod_enabled == 1
; key = NO_MODIFIERS 0
; type = cycle
; $gb_head_hair = 0, 1

[TextureOverride_Texture0]
hash = 01234567
if $slot_active
    this = ResourceA
endif

[ResourceA]
filename = Textures/a.dds
'''


class CommentedKeySwapTests(unittest.TestCase):
    def _mod(self, root: Path) -> Path:
        mod = root / 'mod'
        (mod / 'Textures').mkdir(parents=True)
        (mod / 'Textures' / 'a.dds').write_bytes(b'A')
        (mod / 'mod.ini').write_text(_MOD_INI, encoding='utf-8-sig')
        return mod

    def test_collects_commented_key_definitions(self):
        with tempfile.TemporaryDirectory() as td:
            mod = self._mod(Path(td))
            collected = collect_commented_key_swaps(mod / 'mod.ini')
            self.assertEqual(set(collected), {'$swapvar_jiao', '$gb_head_hair'})
            self.assertEqual(collected['$swapvar_jiao']['values'],
                             [-1, 1, 2, 3, 4, 5, 6])
            self.assertEqual(collected['$swapvar_jiao']['key'], 'NO_MODIFIERS =')
            self.assertFalse(collected['$swapvar_jiao']['enabled'])
            self.assertEqual(collected['$gb_head_hair']['values'], [0, 1])

    def test_parse_mod_keeps_author_bindings_for_variant_draws(self):
        with tempfile.TemporaryDirectory() as td:
            mod = self._mod(Path(td))
            parsed = parse_mod(mod)
            self.assertIn('$swapvar_jiao', parsed.key_swaps)
            self.assertIn('$gb_head_hair', parsed.key_swaps)
            self.assertEqual(parsed.key_swaps['$swapvar_jiao']['values'],
                             [-1, 1, 2, 3, 4, 5, 6])
            self.assertEqual(parsed.defaults.get('$gb_head_hair'), 1)


if __name__ == '__main__':
    unittest.main()
