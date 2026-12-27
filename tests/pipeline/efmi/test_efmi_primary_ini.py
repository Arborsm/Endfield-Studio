"""Primary-INI selection when a folder holds several INIs."""
import tempfile
import unittest
from pathlib import Path

from studio.pipeline.efmi.parser import parse_mod


def _sign_ini(name: str, guid: int) -> str:
    # One standalone EFMI object per INI, as in EF-Sign-10Chars.
    return (
        f'namespace = Sign_{name}\n'
        '[Constants]\n'
        f'global $object_guid = {guid}\n'
        '[TextureOverride_Sign]\nhash = 0000abcd\n'
    )


class IndependentModsInOneFolderTests(unittest.TestCase):
    def test_error_names_every_object_instead_of_guessing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, guid in (('Arcane', 245211), ('Kay', 245208), ('Si', 245212)):
                (root / f'{name}-Sign.ini').write_text(_sign_ini(name, guid), encoding='utf-8')
            with self.assertRaises(ValueError) as caught:
                parse_mod(root)
        message = str(caught.exception)
        self.assertIn('3 independent EFMI mods', message)
        self.assertIn('Kay-Sign.ini ($object_guid=245208)', message)

    def test_shared_object_keeps_the_generic_error(self):
        # Two INIs of one object are not independent mods; the message must
        # not tell the user to split them.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ('A', 'B'):
                (root / f'{name}.ini').write_text(_sign_ini(name, 7), encoding='utf-8')
            with self.assertRaises(ValueError) as caught:
                parse_mod(root)
        self.assertNotIn('independent', str(caught.exception))


if __name__ == '__main__':
    unittest.main()
