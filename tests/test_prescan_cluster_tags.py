"""The cluster tag of ``scripts/audit/prescan_efmi_corpus.py``.

The tag names the framework a mod is parsed with; a raw CrossIB parse and a
main-path parse without a merged skeleton are different things and must not
share a tag.
"""
from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_SPEC = importlib.util.spec_from_file_location(
    'prescan_efmi_corpus', ROOT / 'scripts' / 'audit' / 'prescan_efmi_corpus.py',
)
prescan = importlib.util.module_from_spec(_SPEC)
sys.modules['prescan_efmi_corpus'] = prescan
_SPEC.loader.exec_module(prescan)


def _tags(flags: list[str]) -> str:
    record = {'category': 'efmi_character', 'mods': [{
        'flags': flags, 'parse_ok': True, 'component_count': 1, 'draw_count': 1,
        'missing_resource_count': 0, 'resource_file_refs': 2, 'character_id': 'C',
        'has_official_source': True, 'cpu_posed_components': 0,
    }]}
    return prescan._compute_cluster_key(record)


class ClusterTagTests(unittest.TestCase):
    def test_a_raw_crossib_parse_is_tagged_raw_crossib(self):
        # Arcane: no EFMI entrypoint, so the raw parser draws it.
        self.assertEqual(_tags(['raw_crossib', 'no_merged_skeleton']), 'ready:raw_crossib+no_merged_skeleton')

    def test_a_main_parse_without_a_merged_skeleton_is_not_raw(self):
        # Estella, SERENAGILBERTA: an EFMI entrypoint component, no merged skeleton.
        tag = _tags(['main_parse', 'no_merged_skeleton'])
        self.assertEqual(tag, 'ready:no_merged_skeleton')
        self.assertNotIn('raw_crossib', tag)

    def test_crossib_text_without_a_raw_parse_is_its_own_tag(self):
        # The INI says CrossIB but the mod still parses on the main path.
        tag = _tags(['main_parse', 'crossib', 'merged_skeleton'])
        self.assertEqual(tag, 'ready:crossib_text')
        self.assertNotIn('raw_crossib', tag)


class InferFlagsTests(unittest.TestCase):
    def test_flags_name_the_parse_path_and_the_skeleton_apart(self):
        class Parsed:
            has_merged_skeleton = False
            key_swaps: dict = {}
            parse_path = 'main'
            components: dict = {}

        self.assertIn('main_parse', prescan._infer_flags(['drawindexed = 36,0,0'], Parsed(), 1))
        Parsed.parse_path = 'raw_crossib'
        self.assertIn('raw_crossib', prescan._infer_flags(['drawindexed = 36,0,0'], Parsed(), 1))


if __name__ == '__main__':
    unittest.main()
