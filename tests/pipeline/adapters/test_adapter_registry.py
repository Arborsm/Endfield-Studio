"""Post-export adapter registry: switches, reports and the CLI spellings."""
import json
import tempfile
import unittest
from pathlib import Path

from studio.pipeline.adapters import (
    Adapter,
    AdapterContext,
    adapter_names,
    apply_adapters,
    get_adapter,
    register_adapter,
    resolve_adapter_switches,
)


class _Package:
    """A converted package with one body target, plus its official source."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.package = root / 'package'
        self.official = root / 'official'
        (self.official / 'meshes').mkdir(parents=True)
        (self.package / 'meshes').mkdir(parents=True)
        (self.official / 'meshes' / 'S_actor_test_body_01_lod0.mesh').write_bytes(
            b'not-a-real-mesh'
        )
        self.ini = self.package / 'mod.ini'
        self.ini.write_text(
            '[ReplaceS_actor_test_body_01_lod0]\n'
            'target.asset=S_actor_test_body_01_lod0\n'
            'parts=PartLeg\n\n'
            '[PartLeg]\nmesh=MeshLeg\nvisible=($switch_1 == 1)\nmaterial_slot=0\n'
            'material=MaterialM\n\n'
            '[MaterialM]\ntexture._BaseMap=TextureSkin\n\n'
            '[KeySwitch1]\n$switch_1=0,1\n\n'
            '[MeshLeg]\npath=meshes/leg.effres\n',
            encoding='utf-8',
        )
        (self.package / 'meshes' / 'leg.effres').write_bytes(b'not-a-real-effres')
        self.mod_root = root / 'mod'
        self.mod_root.mkdir()
        (self.mod_root / 'mod.ini').write_text(
            '[Constants]\nglobal $object_guid = 1\nglobal persist $t1 = 0\n',
            encoding='utf-8',
        )

    def snapshot(self) -> dict[str, bytes]:
        return {
            str(path.relative_to(self.root)): path.read_bytes()
            for path in sorted(self.root.rglob('*'))
            if path.is_file()
        }


def _context(package: _Package, **extras) -> AdapterContext:
    return AdapterContext(
        mod_root=package.mod_root,
        package=package.package,
        official_package=package.official,
        extras=dict(extras),
    )


#: Every built-in adapter, in the order ``apply_adapters`` reports them (the
#: registry's sorted order).  Written out, not read back from the registry:
#: an adapter that is dropped or added must fail the tests below.
ADAPTER_NAMES = [
    'body_base', 'cs_material_controls', 'effect_diagnostics',
    'efmittl_translucency', 'profile_supplement', 'rabbitfx_textures',
    'zenkashiki_overlay',
]


class RegistryTests(unittest.TestCase):
    def test_body_base_is_the_registered_adapter(self):
        self.assertEqual(adapter_names(), ADAPTER_NAMES)
        self.assertEqual(get_adapter('body_base').name, 'body_base')

    def test_every_adapter_is_reported_even_when_disabled(self):
        with tempfile.TemporaryDirectory() as td:
            package = _Package(Path(td))
            before = package.snapshot()
            reports = apply_adapters(_context(package), {'body_base': False})
            after = package.snapshot()
        self.assertEqual([report['name'] for report in reports], ADAPTER_NAMES)
        self.assertFalse(reports[0]['enabled'])
        self.assertEqual(reports[0]['applied'], [])
        self.assertEqual(reports[0]['added_parts'], [])
        self.assertEqual(reports[0]['evidence'], {})
        # A disabled adapter runs none of its hooks, so nothing on disk moves.
        self.assertEqual(before, after)

    def test_report_has_every_key_of_the_schema(self):
        with tempfile.TemporaryDirectory() as td:
            package = _Package(Path(td))
            reports = apply_adapters(_context(package), {'body_base': False})
        self.assertEqual(
            sorted(reports[0]),
            [
                'added_parts', 'applied', 'downgrade', 'enabled', 'evidence',
                'name', 'preconditions', 'reason', 'removed_parts', 'warnings',
            ],
        )
        # The report is written to JSON, so it must survive a round trip.
        self.assertEqual(json.loads(json.dumps(reports)), reports)

    def test_a_reason_rules_out_an_adapter_that_is_switched_on(self):
        with tempfile.TemporaryDirectory() as td:
            package = _Package(Path(td))
            before = package.snapshot()
            reports = apply_adapters(
                _context(package), {'body_base': True},
                reasons={'body_base': '3 parts use local bone palettes'},
            )
            self.assertEqual(before, package.snapshot())
        self.assertFalse(reports[0]['enabled'])
        self.assertEqual(
            reports[0]['reason'], '3 parts use local bone palettes'
        )

    def test_unmet_precondition_skips_the_adapter_and_says_which(self):
        with tempfile.TemporaryDirectory() as td:
            package = _Package(Path(td))
            # The official body mesh is unreadable, so its lower edge is
            # unknown and no base Part can be placed.
            (package.official / 'meshes' / 'S_actor_test_body_01_lod0.mesh').unlink()
            before = package.snapshot()
            reports = apply_adapters(_context(package), {'body_base': True})
            self.assertEqual(before, package.snapshot())
        self.assertTrue(reports[0]['enabled'])
        self.assertEqual(reports[0]['preconditions'], {
            'body_target_present': True,
            'official_body_mesh_readable': False,
        })
        self.assertEqual(reports[0]['applied'], [
            'skipped: unmet official_body_mesh_readable',
        ])

    def test_registering_a_name_twice_is_rejected(self):
        adapter = Adapter(name='body_base', evidence=lambda c: {},
                          preconditions=lambda c: {}, apply=lambda c: ([], [], [], [], []))
        with self.assertRaises(ValueError):
            register_adapter(adapter)


class AdapterSwitchParsingTests(unittest.TestCase):
    """``--adapter`` and the legacy ``--no-body-base`` must agree."""

    @staticmethod
    def _parse(argv):
        from studio.cli.convert import build_arg_parser

        parser = build_arg_parser()
        args = parser.parse_args(argv)
        from studio.pipeline.adapters import resolve_adapter_switches

        return args, resolve_adapter_switches(args.adapter or [])

    def test_adapter_off_matches_no_body_base(self):
        via_flag, _ = self._parse(['--mod', 'm', '--no-body-base'])
        via_adapter, switches = self._parse(
            ['--mod', 'm', '--adapter', 'body_base=off']
        )
        self.assertTrue(via_flag.no_body_base)
        self.assertEqual(switches, {'body_base': False})
        self.assertEqual(resolve_adapter_switches(['body_base=off']), {'body_base': False})

    def test_adapter_on_is_the_default(self):
        _args, switches = self._parse(['--mod', 'm'])
        self.assertEqual(switches, {})
        self.assertEqual(resolve_adapter_switches(['body_base=on']), {'body_base': True})

    def test_the_last_value_for_a_name_wins(self):
        self.assertEqual(
            resolve_adapter_switches(['body_base=off', 'body_base=on']),
            {'body_base': True},
        )

    def test_unknown_name_is_a_usage_error(self):
        import contextlib
        import io

        from studio.cli.convert import main

        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as raised:
            main(['--mod', 'm', '--adapter', 'body_baes=off'])
        self.assertEqual(raised.exception.code, 2)
        self.assertIn('unknown adapter', stderr.getvalue())
        self.assertIn('body_base', stderr.getvalue())

    def test_malformed_value_is_a_usage_error(self):
        with self.assertRaises(ValueError) as raised:
            resolve_adapter_switches(['body_base'])
        self.assertIn('NAME=on|off', str(raised.exception))

    def test_body_base_precedence_in_the_orchestrator(self):
        from studio.ecosystems.eff.orchestrator import resolve_adapter_settings

        # On by default.
        self.assertIs(resolve_adapter_settings({})['body_base'], True)
        # ``--no-body-base`` beats the profile's ``body_base: true``.
        self.assertFalse(
            resolve_adapter_settings({}, no_body_base=True)['body_base']
        )
        # A profile's ``body_base: false`` turns it off on its own.
        self.assertFalse(resolve_adapter_settings({'body_base': False})['body_base'])
        # An explicit ``--adapter body_base=on`` beats the profile.
        self.assertTrue(resolve_adapter_settings(
            {'body_base': False}, explicit={'body_base': True}
        )['body_base'])
        # An explicit ``--adapter body_base=off`` beats ``--no-body-base``
        # being absent and the profile being on.
        self.assertFalse(resolve_adapter_settings(
            {'body_base': True}, explicit={'body_base': False}
        )['body_base'])

    def test_profile_adapters_apply_and_unknown_names_are_dropped(self):
        from studio.ecosystems.eff.orchestrator import resolve_adapter_settings

        resolved = resolve_adapter_settings(
            {'adapters': {'body_base': False, 'not_an_adapter': True}}
        )
        all_on = {name: True for name in ADAPTER_NAMES}
        self.assertEqual(resolved, {**all_on, 'body_base': False})
        self.assertEqual(resolve_adapter_settings({'adapters': {'body_base': False}}), resolved)
        self.assertEqual(
            resolve_adapter_settings(
                {'adapters': {'body_base': False}}, explicit={'body_base': True}
            ),
            all_on,
        )
        # The legacy flag is a command-line choice, so it beats the profile's
        # ``adapters`` table, and the explicit flag beats the legacy one.
        self.assertFalse(resolve_adapter_settings(
            {'adapters': {'body_base': True}}, no_body_base=True
        )['body_base'])
        self.assertTrue(resolve_adapter_settings(
            {}, no_body_base=True, explicit={'body_base': True}
        )['body_base'])
        # The ``adapters`` table is the more specific profile spelling.
        self.assertFalse(resolve_adapter_settings(
            {'body_base': True, 'adapters': {'body_base': False}}
        )['body_base'])


class AdapterContextTests(unittest.TestCase):
    def test_parse_reads_the_mod_once(self):
        with tempfile.TemporaryDirectory() as td:
            package = _Package(Path(td))
            context = _context(package)
            parsed = context.parse()
            self.assertIs(context.parse(), parsed)
            self.assertEqual(parsed.ini_path, package.mod_root / 'mod.ini')


if __name__ == '__main__':
    unittest.main()
