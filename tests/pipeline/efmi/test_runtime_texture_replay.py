"""Unit tests for runtime ps-t slot replay across CommandList calls."""
import re
import unittest

from studio.pipeline.efmi.command_parser import replay_external_draws
from studio.pipeline.efmi.model import IniSection, ResourceDef


class RuntimeTextureReplayTests(unittest.TestCase):
    def test_branch_join_rebind_and_clear(self):
        section = IniSection('CommandListRender', lines=[
            'ps-t18 = ResourceA', 'if $mode', 'ps-t18 = ResourceB',
            'drawindexed = 6, 0, 0', 'else', 'drawindexed = 6, 6, 0',
            'endif', 'drawindexed = 6, 12, 0',
            'if $other', 'ps-t18 = ResourceA', 'else', 'ps-t18 = ResourceA',
            'endif', 'drawindexed = 6, 18, 0',
            'ps-t18 = null', 'drawindexed = 6, 24, 0',
        ])
        never = re.compile(r'(?!)')
        components = {}
        replay_external_draws(
            [(section.name, 3, [], {}, {})], {section.name: section},
            re.compile(r'drawindexed = ([0-9]+), ([0-9]+), 0'),
            never, never, never, never, re.compile(r'^ps-t[0-9]+ = (Resource[A-Z])$'),
            {n: ResourceDef(n, type='Texture2D') for n in ('ResourceA', 'ResourceB')},
            components, lambda *args, **kwargs: None, lambda value: None,
        )
        self.assertEqual([(d.first, d.runtime_texture_slots) for d in components[3].draws],
                         [(0, {'ps-t18': 'ResourceB'}), (6, {'ps-t18': 'ResourceA'}),
                          (12, {}), (18, {'ps-t18': 'ResourceA'}), (24, {})])
