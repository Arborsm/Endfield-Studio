"""Targeted cache-invalidation tests for list_characters() and shared activation roster."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from studio.core.characters import clear_characters_cache, list_characters
from studio.core.mod_library.activation import activate_mod_in_library
from studio.core.mod_library.scanner import build_char_token_map
from studio.i18n import set_language


def _write_json(path: Path, payload: dict, *, bump_ns: int = 0) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
    if bump_ns:
        st = path.stat()
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + bump_ns))


class ListCharactersCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        clear_characters_cache()

    def tearDown(self) -> None:
        set_language('zh-CN')
        clear_characters_cache()

    def test_cache_returns_isolated_clones(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_json(
                root / 'config' / 'characters.json',
                {
                    'characters': [
                        {
                            'id': 'alpha',
                            'internal': 'chr_0001_alpha',
                            'display_names': {'zh-CN': '阿尔法', 'en-US': 'Alpha'},
                            'aliases': ['alp'],
                        }
                    ]
                },
            )
            first = list_characters(root)
            self.assertEqual(len(first), 1)
            first[0]['display_name'] = 'MUTATED'
            first[0]['display_names']['zh-CN'] = 'MUTATED'
            first[0]['aliases'].append('poison')

            second = list_characters(root)
            self.assertEqual(second[0]['display_name'], '阿尔法')
            self.assertEqual(second[0]['display_names']['zh-CN'], '阿尔法')
            self.assertNotIn('poison', second[0]['aliases'])

    def test_cache_invalidates_on_config_edits_and_additions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / 'config' / 'characters.json'
            _write_json(
                cfg,
                {'characters': [{'id': 'alpha', 'internal': 'chr_0001_alpha', 'display_name': 'Alpha'}]},
            )
            self.assertEqual([e['id'] for e in list_characters(root)], ['alpha'])

            # In-place edit (same path, same directory mtime possible on Windows)
            _write_json(
                cfg,
                {'characters': [{'id': 'bravo', 'internal': 'chr_0002_bravo', 'display_name': 'Bravo'}]},
                bump_ns=1_000_000,
            )
            self.assertEqual([e['id'] for e in list_characters(root)], ['bravo'])

            # Add standalone config/*.json
            _write_json(
                root / 'config' / 'gamma.json',
                {
                    'id': 'gamma',
                    'internal': 'chr_0003_gamma',
                    'display_name': 'Gamma',
                    'prefab': 'assets/beyond/dynamicassets/gameplay/actors/postmodels/characters/chr_0003_gamma_postmodel.prefab',
                },
            )
            self.assertEqual({e['id'] for e in list_characters(root)}, {'bravo', 'gamma'})

    def test_cache_invalidates_on_official_source_and_mod_ini_changes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_json(
                root / 'config' / 'characters.json',
                {'characters': [{'id': 'alpha', 'internal': 'chr_0001_alpha', 'display_name': 'Alpha'}]},
            )
            eff_dir = root / 'inputs' / 'eff-character-sources' / 'chr_0001_alpha_postmodel.eff'
            eff_dir.mkdir(parents=True)
            self.assertFalse(list_characters(root)[0]['has_source'])

            # Creating mod.ini inside an existing empty .eff dir must invalidate cache
            ini = eff_dir / 'mod.ini'
            ini.write_text('[Mod]\nid=test\n', encoding='utf-8')
            self.assertTrue(list_characters(root)[0]['has_source'])

            # Deleting mod.ini must invalidate cache
            ini.unlink()
            self.assertFalse(list_characters(root)[0]['has_source'])

            # Adding a brand-new chr_*_postmodel.eff package must be discovered
            extra_dir = root / 'inputs' / 'eff-character-sources' / 'chr_0099_nova_postmodel.eff'
            extra_dir.mkdir(parents=True)
            (extra_dir / 'mod.ini').write_text('[Mod]\nid=nova\n', encoding='utf-8')
            self.assertIn('nova', {e['id'] for e in list_characters(root)})

    def test_cache_invalidates_on_external_official_source_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'studio'
            ext = Path(tmp) / 'external_src' / 'custom.eff'
            ext.mkdir(parents=True)
            _write_json(
                root / 'config' / 'characters.json',
                {
                    'characters': [
                        {
                            'id': 'alpha',
                            'internal': 'chr_0001_alpha',
                            'display_name': 'Alpha',
                            'official_source_dir': str(ext),
                        }
                    ]
                },
            )
            self.assertFalse(list_characters(root)[0]['has_source'])
            (ext / 'mod.ini').write_text('[Mod]\nid=ext\n', encoding='utf-8')
            self.assertTrue(list_characters(root)[0]['has_source'])

    def test_cache_respects_language_switch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_json(
                root / 'config' / 'characters.json',
                {
                    'characters': [
                        {
                            'id': 'alpha',
                            'internal': 'chr_0001_alpha',
                            'display_names': {'zh-CN': '阿尔法', 'en-US': 'Alpha'},
                        }
                    ]
                },
            )
            set_language('zh-CN')
            self.assertEqual(list_characters(root)[0]['display_name'], '阿尔法')
            set_language('en-US')
            self.assertEqual(list_characters(root)[0]['display_name'], 'Alpha')

    def test_activate_mod_reuses_prebuilt_roster_and_token_map(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_json(
                root / 'config' / 'characters.json',
                {'characters': [{'id': 'alpha', 'internal': 'chr_0001_alpha', 'display_name': 'Alpha'}]},
            )
            plugin = root / 'plugin'
            mod_dir = plugin / 'mod_library' / 'alpha_skin'
            mod_dir.mkdir(parents=True)
            (mod_dir / 'mod.ini.off').write_text('[Mod]\nid=alpha_skin\n', encoding='utf-8')

            roster = list_characters(root)
            token_map = build_char_token_map(root, characters=roster)
            with (
                mock.patch('studio.core.mod_library.activation.list_characters') as mock_list,
                mock.patch('studio.core.mod_library.activation.build_char_token_map') as mock_map,
            ):
                res = activate_mod_in_library(
                    root,
                    plugin,
                    'alpha_skin',
                    data_root=root,
                    roster=roster,
                    token_map=token_map,
                )
            self.assertEqual(res['activated'], 'alpha_skin')
            mock_list.assert_not_called()
            mock_map.assert_not_called()


if __name__ == '__main__':
    unittest.main()
