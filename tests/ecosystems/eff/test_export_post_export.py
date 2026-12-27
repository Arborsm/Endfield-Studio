"""Post-export failure handling and the output-directory guard of the exporter."""
import json
import sys
import shutil
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from studio.core.export_manifest import (
    EXPORT_MANIFEST_NAME,
    EXPORT_PARTIAL_NAME,
    clear_export_partial,
    write_export_manifest,
    write_export_partial,
)
import studio.pipeline.adapters as registry
from studio.pipeline.adapters import Adapter, AdapterContext, AdapterReport, adapter_names
from studio.pipeline.adapters import apply_adapters
from studio.ecosystems.eff.post_export import backup_replaced_target
from studio.ecosystems.eff.post_export import check_install_target
from studio.ecosystems.eff.post_export import install_exported_package
from studio.ecosystems.eff.post_export import validate_export_audits
from studio.pipeline.blender.export.entry import FATAL_POST_EXPORT_STAGES
from studio.pipeline.blender.export.entry import post_export_error
from studio.pipeline.blender.export.entry import post_export_exit_code
from studio.pipeline.blender.export.entry import run_post_export_stage
from studio.pipeline.blender.export.entry import ttl_export_args
from studio.pipeline.blender.export.entry import ttl_material_token_arg
from studio.pipeline.blender.export.outguard import OutputDirError, check_output_dir
from studio.pipeline.blender.export.outguard import installed_roots_for
from studio.pipeline.blender.export.outguard import installed_roots_from_game


def _boom(context):
    raise OSError('disk on fire')


def _stage_boom():
    raise OSError('disk on fire')


def _no_change(context):
    return [], [], [], [], []


def _adapter(name, **hooks):
    hooks.setdefault('evidence', lambda c: {})
    hooks.setdefault('preconditions', lambda c: {'ok': True})
    hooks.setdefault('apply', _no_change)
    return Adapter(name=name, **hooks)


def _run_registry(adapters):
    """Run ``adapters`` (``{name: Adapter}``) as the whole registry.

    The registry is module state that ``apply_adapters`` refills with the
    built-in adapters on every call; a private registry and a stubbed
    refill keep the tests independent of the order they run in.
    """
    context = AdapterContext(mod_root=None, package=None, official_package=None)
    with (
        mock.patch.object(registry, '_REGISTRY', dict(adapters)),
        mock.patch.object(registry, 'load_adapters'),
    ):
        return apply_adapters(context)


class PostExportStageTests(unittest.TestCase):
    """A stage that raises is recorded, not swallowed, and later stages still run."""

    def test_a_failing_stage_is_recorded_and_returns_the_default(self):
        failures = []
        value = run_post_export_stage('ini_normalize', _stage_boom, None, failures)
        self.assertIsNone(value)
        self.assertEqual(failures, [{'stage': 'ini_normalize', 'error': 'OSError: disk on fire'}])
        self.assertEqual(post_export_error(ValueError('bad')), 'ValueError: bad')

    def test_a_passing_stage_records_nothing(self):
        failures = []
        self.assertEqual(run_post_export_stage('adapters', lambda: ['a'], [], failures), ['a'])
        self.assertEqual(failures, [])

    def test_later_stages_still_run_after_a_failure(self):
        failures = []
        calls = []
        run_post_export_stage('ini_normalize', _stage_boom, None, failures)
        run_post_export_stage('resource_dedupe', lambda: calls.append(1), {}, failures)
        self.assertEqual(calls, [1])
        self.assertEqual([f['stage'] for f in failures], ['ini_normalize'])

    def test_only_an_ini_normalization_failure_fails_the_export(self):
        # An unnormalized mod.ini cannot be loaded in game; the other stages
        # only cost fidelity, so they are reported without failing the export.
        self.assertEqual(post_export_exit_code([{'stage': 'ini_normalize', 'error': 'x'}]), 2)
        self.assertEqual(post_export_exit_code([{'stage': 'texture_variants', 'error': 'x'}]), 0)
        self.assertEqual(post_export_exit_code([]), 0)
        self.assertEqual(FATAL_POST_EXPORT_STAGES, frozenset({'ini_normalize'}))

    def test_the_export_report_assembles_when_the_adapters_stage_failed(self):
        # ``adapter_reports`` starts as an empty list, so assembling the export
        # report cannot hit an unbound name, and the failure is in the report.
        adapter_reports: list = []
        failures = []
        adapter_reports = run_post_export_stage('adapters', _stage_boom, [], failures) or []
        report = {'adapters': adapter_reports, 'post_export_failures': list(failures)}
        self.assertEqual(json.loads(json.dumps(report)), {
            'adapters': [],
            'post_export_failures': [
                {'stage': 'adapters', 'error': 'OSError: disk on fire'},
            ],
        })


class AdapterFailureTests(unittest.TestCase):
    """One raising adapter is reported and does not stop the others."""

    def test_each_raising_hook_is_reported_and_the_next_adapter_still_runs(self):
        good = _adapter('zz_good', apply=lambda c: (['did it'], [], [], [], []))
        for hook in ('evidence', 'preconditions', 'apply'):
            with self.subTest(hook=hook):
                failed, passed = _run_registry({'aa_bad': _adapter('aa_bad', **{hook: _boom}),
                                                'zz_good': good})
                self.assertEqual(failed['failed'], {
                    'stage': hook, 'type': 'OSError', 'message': 'disk on fire',
                })
                self.assertEqual(failed['reason'], f'failed in {hook}: OSError: disk on fire')
                self.assertTrue(failed['enabled'])
                self.assertEqual(failed['applied'], [])
                self.assertEqual(passed['applied'], ['did it'])
                self.assertNotIn('failed', passed)

    def test_the_failure_report_keeps_every_schema_key(self):
        schema = set(AdapterReport('x', True).to_json())
        failed, passed = _run_registry({
            'aa_bad': _adapter('aa_bad', apply=_boom), 'zz_good': _adapter('zz_good'),
        })
        self.assertTrue(schema <= set(failed))
        self.assertEqual(set(passed), schema)

    def test_a_failure_in_apply_drops_what_was_made_before_it(self):
        bad = _adapter('aa_bad', evidence=lambda c: {'k': 1}, apply=_boom)
        (report,) = _run_registry({'aa_bad': bad})
        self.assertEqual(report['failed']['stage'], 'apply')
        self.assertEqual(report['evidence'], {'k': 1})
        self.assertEqual(report['preconditions'], {'ok': True})
        self.assertEqual(report['applied'], [])

    def test_an_adapter_ruled_out_by_a_reason_still_reports_without_failure(self):
        (report,) = _run_registry({'aa_bad': _adapter('aa_bad')})
        self.assertNotIn('failed', report)

    def test_every_switched_off_builtin_adapter_keeps_its_report(self):
        registry.load_adapters()
        reports = apply_adapters(
            AdapterContext(mod_root=None, package=Path('.'), official_package=None),
            {name: False for name in adapter_names()},  # fills the registry first
        )
        self.assertEqual([r['name'] for r in reports], adapter_names())
        for report in reports:
            self.assertFalse(report['enabled'])
            self.assertNotIn('failed', report)


class TtlMaterialTokenTests(unittest.TestCase):
    """``--no-ttl`` leaves ``--ttl-transparent`` out, and then the token too."""

    ARGS = ['map.json', 'out', '--ttl-material-token', 'MaterialM_actor_cloth_01_1']

    def test_the_token_is_read_while_ttl_export_is_on(self):
        self.assertEqual(
            ttl_material_token_arg(self.ARGS, True), 'MaterialM_actor_cloth_01_1'
        )

    def test_the_token_is_not_read_while_ttl_export_is_off(self):
        # The desktop app can send ``--no-ttl`` and a token together; the
        # token is then ignored rather than looked up and validated.
        self.assertIsNone(ttl_material_token_arg(self.ARGS + ['--no-ttl'], False))
        self.assertIsNone(ttl_material_token_arg(self.ARGS, False))

    def test_no_token_is_none(self):
        self.assertIsNone(ttl_material_token_arg(['map.json', 'out'], True))
        self.assertIsNone(ttl_material_token_arg(['--ttl-material-token'], True))


class TtlExportArgsTests(unittest.TestCase):
    """Both callers forward ``--ttl-material-token`` only while TTL export is on."""

    def test_the_flags_follow_ttl_export(self):
        self.assertEqual(
            ttl_export_args(True, 'MaterialM_actor_cloth_01_1'),
            ['--ttl-transparent', '--ttl-material-token', 'MaterialM_actor_cloth_01_1'],
        )
        self.assertEqual(ttl_export_args(True, ''), ['--ttl-transparent'])
        self.assertEqual(ttl_export_args(False, 'MaterialM_actor_cloth_01_1'), [])
        self.assertEqual(ttl_export_args(False, ''), [])


class _GuardedDirMixin:
    """A scratch home with the paths the output guard protects."""

    def _check(self, out, **kwargs):
        return check_output_dir(out, self.mod, self.repo, home=self.home, **kwargs)

    def _refused(self, out, **kwargs):
        with self.assertRaises(OutputDirError):
            self._check(out, **kwargs)


class OutputDirGuardTests(_GuardedDirMixin, unittest.TestCase):
    """``check_output_dir`` refuses what ``shutil.rmtree`` must never delete."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.fs_root = Path(tmp.name).resolve()
        self.home = self.fs_root / 'home'
        self.repo = self.home / 'repo'
        self.mod = self.home / 'mods' / 'mod'
        self.repo.mkdir(parents=True)
        self.mod.mkdir(parents=True)

    def test_an_output_under_the_repository_is_allowed(self):
        out = self.repo / 'outputs' / 'exports' / 'x'
        self.assertEqual(self._check(out), out)
        out.mkdir(parents=True)
        self.assertEqual(self._check(out), out)

    def test_an_output_inside_the_mod_is_allowed(self):
        out = self.mod / 'build' / 'out'
        self.assertEqual(self._check(out), out)

    def test_the_mod_root_and_its_ancestors_are_refused_even_with_force(self):
        for out in (self.mod, self.mod.parent, self.mod.parent.parent):
            with self.subTest(out=out):
                self._refused(out)
                self._refused(out, force=True)

    def test_the_repository_root_and_its_ancestors_are_refused(self):
        for out in (self.repo, self.home, self.fs_root):
            with self.subTest(out=out):
                self._refused(out)

    def test_the_filesystem_root_is_refused_even_with_force(self):
        self._refused(Path(self.fs_root.anchor))
        self._refused(Path(self.fs_root.anchor), force=True)

    def test_the_home_directory_and_its_ancestors_are_refused(self):
        for out in (self.home, self.fs_root, Path(self.fs_root.anchor)):
            with self.subTest(out=out):
                self._refused(out)

    def test_an_existing_file_is_refused(self):
        path = self.repo / 'file.txt'
        path.write_text('x')
        self._refused(path)

    def test_a_symlink_is_judged_by_its_target(self):
        target = self.repo / 'file.txt'
        target.write_text('x')
        (self.repo / 'file-link').symlink_to(target)
        self._refused(self.repo / 'file-link')
        (self.repo / 'mod-link').symlink_to(self.mod.parent, target_is_directory=True)
        self._refused(self.repo / 'mod-link')
        (self.repo / 'home-link').symlink_to(self.home, target_is_directory=True)
        self._refused(self.repo / 'home-link')
        (self.repo / 'ok-link').symlink_to(self.repo / 'outputs', target_is_directory=True)
        self.assertEqual(self._check(self.repo / 'ok-link'), self.repo / 'outputs')

    def test_a_non_empty_directory_needs_an_export_marker_or_force(self):
        out = self.repo / 'outputs' / 'exports' / 'x'
        out.mkdir(parents=True)
        (out / 'keep.txt').write_text('precious')
        self._refused(out)
        (out / EXPORT_MANIFEST_NAME).write_text('{}')
        self.assertEqual(self._check(out), out)
        (out / EXPORT_MANIFEST_NAME).unlink()
        self.assertEqual(self._check(out, force=True), out)
        self.assertEqual((out / 'keep.txt').read_text(), 'precious')

    def test_a_directory_with_only_the_partial_marker_is_replaced_without_force(self):
        out = self.repo / 'outputs' / 'exports' / 'x'
        write_export_partial(out)
        (out / 'mod.ini').write_text('[Mod]\n')
        self.assertEqual(self._check(out), out)

    def test_an_interrupted_export_is_rerun_into_the_same_directory_without_force(self):
        out = self.repo / 'outputs' / 'exports' / 'x'
        out.mkdir(parents=True)
        (out / 'user-file.txt').write_text('precious')
        self._refused(out)
        # The exporter: delete, write the partial marker, then fail part-way.
        shutil.rmtree(out)
        write_export_partial(out)
        (out / 'mod.ini').write_text('[Mod]\n')
        self.assertEqual(self._check(out), out)

    def test_a_non_empty_directory_without_either_marker_is_still_refused(self):
        out = self.repo / 'outputs' / 'exports' / 'x'
        out.mkdir(parents=True)
        (out / (EXPORT_MANIFEST_NAME + '.bak')).write_text('{}')
        (out / (EXPORT_PARTIAL_NAME + '.bak')).write_text('{}')
        self._refused(out)

    def _installed_package(self, folder):
        """A package a previous export installed with ``--install``."""
        package = self.home / 'plugin' / folder / 'CharA'
        package.mkdir(parents=True)
        write_export_manifest(package, character='CharA')
        (package / 'meshes').mkdir()
        (package / 'meshes' / 'body.effres').write_bytes(b'mesh')
        (package / 'mod.ini.off').write_text('[Mod]\n')
        (package / 'preview.png').write_bytes(b'png')
        return package

    def test_an_installed_package_is_not_replaced_without_force(self):
        # The manifest travels with the installed package, so it cannot be
        # what vouches for the directory: the installer disabled its INI and
        # the user's switches and preview live there too.
        for folder in ('mod_library', 'mods'):
            with self.subTest(folder=folder):
                package = self._installed_package(folder)
                self._refused(package)
                self.assertEqual(
                    {p.name for p in package.iterdir()},
                    {'.eff-studio-export.json', 'meshes', 'mod.ini.off', 'preview.png'},
                )
                self.assertEqual(self._check(package, force=True), package)

    def test_an_export_output_is_replaced_without_force(self):
        # A fresh export writes a live ``mod.ini``, so it is not an installed
        # package wherever it sits, including a folder named like the game's.
        for out in (
            self.repo / 'outputs' / 'exports' / 'CharA',
            self.repo / 'outputs' / 'mod_library' / 'CharA',
        ):
            with self.subTest(out=out):
                out.mkdir(parents=True)
                write_export_manifest(out, character='CharA')
                (out / 'mod.ini').write_text('[Mod]\n')
                self.assertEqual(self._check(out), out)

    def test_the_manifest_replaces_the_partial_marker(self):
        out = self.repo / 'outputs' / 'exports' / 'x'
        write_export_partial(out)
        write_export_manifest(out, character='x')
        self.assertTrue((out / EXPORT_MANIFEST_NAME).is_file())
        self.assertFalse((out / EXPORT_PARTIAL_NAME).exists())
        clear_export_partial(out)
        clear_export_partial(self.repo / 'missing')


class InstallPackageTests(unittest.TestCase):
    """``--install`` replaces an existing target only with ``--force-out``."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.fs_root = Path(tmp.name).resolve()
        self.home = self.fs_root / 'home'
        self.repo = self.home / 'repo'
        self.mod = self.home / 'mods' / 'mod'
        self.plugin = self.home / 'game' / 'plugin'
        for path in (self.repo, self.mod, self.plugin / 'mods', self.plugin / 'mod_library'):
            path.mkdir(parents=True, exist_ok=True)

    def _export(self, name='CharA-eff'):
        """A fresh export: manifest, a mesh and a live ``mod.ini``."""
        out = self.repo / 'outputs' / name
        out.mkdir(parents=True)
        write_export_manifest(out, character='CharA')
        (out / 'meshes').mkdir()
        (out / 'meshes' / 'body.effres').write_bytes(b'new mesh')
        (out / 'mod.ini').write_text('[Mod]\nname=CharA\n')
        return out

    def _installed_in_mods(self, name='CharA-eff'):
        """A package the installer put into ``mods`` and the studio edited."""
        package = self.plugin / 'mods' / name
        package.mkdir()
        write_export_manifest(package, character='CharA')
        (package / 'mod.ini').write_text('[Mod]\nname=CharA\nswitch=1\n')
        (package / '.eff_managed').write_text('{}')
        (package / 'preview.png').write_bytes(b'png')
        (package / 'meshes').mkdir()
        (package / 'meshes' / 'body.effres').write_bytes(b'old mesh')
        return package

    def _tree(self, path):
        return {
            str(p.relative_to(path)): (p.read_bytes() if p.is_file() else None)
            for p in sorted(path.rglob('*'))
        }

    def test_a_package_installed_in_mods_is_not_replaced_without_force(self):
        for keep_out_copy in (False, True):
            with self.subTest(keep_out_copy=keep_out_copy):
                out = self._export(f'out-{keep_out_copy}')
                package = self._installed_in_mods(out.name)
                before = self._tree(package)
                out_before = self._tree(out)
                with self.assertRaises(OutputDirError):
                    install_exported_package(
                        out,
                        self.plugin / 'mods',
                        keep_out_copy=keep_out_copy,
                    )
                self.assertEqual(self._tree(package), before)
                self.assertEqual(self._tree(out), out_before)

    def test_a_package_installed_in_mods_is_replaced_with_force(self):
        out = self._export()
        self._installed_in_mods()
        # Without ``--out`` the export is moved into the game's folder.
        before = self._tree(out)
        final_out = install_exported_package(
            out, self.plugin / 'mods', keep_out_copy=False, force=True
        )
        self.assertEqual(final_out, self.plugin / 'mods' / 'CharA-eff')
        self.assertFalse(out.exists())
        self.assertEqual(self._tree(final_out), before)
        # The user's edits in the replaced package are gone, as with any
        # forced replacement.
        self.assertFalse((final_out / '.eff_managed').exists())

    def test_a_forced_replacement_keeps_a_backup_outside_the_mod_folders(self):
        out = self._export()
        package = self._installed_in_mods()
        before = self._tree(package)
        install_exported_package(
            out, self.plugin / 'mods', keep_out_copy=False, force=True
        )
        backups = list((self.plugin / '_studio_backups').iterdir())
        self.assertEqual(len(backups), 1, backups)
        backup = backups[0]
        self.assertTrue(backup.name.startswith(f'{package.name}.backup-'), backup.name)
        # The user's package comes back exactly as it was, switches and preview
        # included.
        self.assertEqual(self._tree(backup), before)
        # EFF loads every sub-directory of the mod folders, so the backup lives
        # beside them instead of inside.
        for root in ('mods', 'mod_library'):
            self.assertNotIn(self.plugin / root, backup.parents)
            self.assertFalse((self.plugin / root / backup.name).exists())

    def test_a_failed_backup_keeps_both_the_package_and_the_export(self):
        out = self._export()
        package = self._installed_in_mods()
        (self.plugin / '_studio_backups').write_text('not a folder')
        before = self._tree(package)
        out_before = self._tree(out)
        with self.assertRaises(OutputDirError):
            install_exported_package(
                out, self.plugin / 'mods', keep_out_copy=False, force=True
            )
        self.assertEqual(self._tree(package), before)
        self.assertEqual(self._tree(out), out_before)

    def test_two_backups_with_the_same_stamp_do_not_overwrite_each_other(self):
        first = self._installed_in_mods('A')
        (first / 'first.txt').write_text('one')
        second = self._installed_in_mods('B')
        (second / 'second.txt').write_text('two')
        stamp = '20260101-000000'
        backup_a = backup_replaced_target(first, stamp=stamp)
        backup_b = backup_replaced_target(second, stamp=stamp)
        self.assertNotEqual(backup_a, backup_b)
        self.assertEqual((backup_a / 'first.txt').read_text(), 'one')
        self.assertEqual((backup_b / 'second.txt').read_text(), 'two')

    def test_a_backup_onto_another_filesystem_copies_the_package(self):
        package = self._installed_in_mods()
        before = self._tree(package)
        with mock.patch(
            'studio.ecosystems.eff.post_export.os.replace',
            side_effect=OSError(18, 'Invalid cross-device link'),
        ):
            backup = backup_replaced_target(package)
        self.assertEqual(self._tree(backup), before)
        self.assertFalse(package.exists())

    def test_a_failed_copy_onto_another_filesystem_leaves_no_partial_backup(self):
        package = self._installed_in_mods()
        before = self._tree(package)
        real_copytree = shutil.copytree
        calls = []

        def copy_then_fail(src, dst, *args, **kwargs):
            # The first file lands, the next one fills the disk.
            if calls:
                raise OSError(28, 'No space left on device')
            calls.append(src)
            return shutil.copy2(src, dst, *args, **kwargs)

        def failing_copytree(src, dst, *args, **kwargs):
            # ``shutil`` recurses into sub-folders through the patched name and
            # passes the copy function on positionally.
            if not args:
                kwargs['copy_function'] = copy_then_fail
            return real_copytree(src, dst, *args, **kwargs)

        with mock.patch(
            'studio.ecosystems.eff.post_export.os.replace',
            side_effect=OSError(18, 'Invalid cross-device link'),
        ), mock.patch(
            'studio.ecosystems.eff.post_export.shutil.copytree', side_effect=failing_copytree
        ):
            with self.assertRaises(OutputDirError):
                backup_replaced_target(package)
        self.assertEqual(self._tree(package), before)
        self.assertEqual(list((self.plugin / '_studio_backups').iterdir()), [])

    def test_a_symlinked_package_is_backed_up_as_the_link(self):
        elsewhere = self.fs_root / 'elsewhere' / 'pkg'
        elsewhere.mkdir(parents=True)
        (elsewhere / 'mod.ini').write_text('[Mod]\n')
        link = self.plugin / 'mods' / 'linked'
        link.symlink_to(elsewhere, target_is_directory=True)
        backup = backup_replaced_target(link)
        # The link moved; the directory it points at stayed where it was.
        self.assertTrue(backup.is_symlink())
        self.assertEqual(backup.parent, self.plugin / '_studio_backups')
        self.assertFalse(link.exists() or link.is_symlink())
        self.assertEqual((elsewhere / 'mod.ini').read_text(), '[Mod]\n')

    def test_a_package_in_the_library_is_not_replaced_without_force(self):
        for folder in ('mod_library', 'mods'):
            with self.subTest(folder=folder):
                out = self._export(f'out-{folder}')
                package = self.plugin / folder / out.name
                package.mkdir()
                write_export_manifest(package, character='CharA')
                (package / 'mod.ini.off').write_text('[Mod]\nswitch=1\n')
                (package / 'preview.png').write_bytes(b'png')
                before = self._tree(package)
                with self.assertRaises(OutputDirError):
                    install_exported_package(out, self.plugin / folder, keep_out_copy=False)
                self.assertEqual(self._tree(package), before)
                self.assertTrue(out.is_dir())

    def test_a_missing_or_empty_target_is_installed_without_force(self):
        for i, existing in enumerate((False, True)):
            with self.subTest(existing=existing):
                out = self._export(f'out-{i}')
                target = self.plugin / 'mods' / out.name
                if existing:
                    target.mkdir()
                before = self._tree(out)
                final_out = install_exported_package(
                    out, self.plugin / 'mods', keep_out_copy=False
                )
                self.assertFalse(out.exists())
                self.assertEqual(self._tree(final_out), before)
        self.assertFalse((self.plugin / 'mods' / 'nothing').exists())

    def test_a_target_that_is_a_file_is_refused(self):
        out = self._export()
        target = self.plugin / 'mods' / out.name
        target.write_text('not a package')
        for force in (False, True):
            with self.subTest(force=force), self.assertRaises(OutputDirError):
                install_exported_package(
                    out, self.plugin / 'mods', keep_out_copy=False, force=force
                )
        self.assertEqual(target.read_text(), 'not a package')
        self.assertTrue(out.is_dir())

    def test_the_export_directory_is_never_the_target_even_with_force(self):
        # ``<install root>/<name of out>`` is the export itself, or the folder
        # holding it: deleting either would delete the export to install.
        exports = self.repo / 'outputs'
        for out, install_root in (
            (exports / 'CharA-eff', exports),
            (exports / 'CharA-eff' / 'inner', exports / 'CharA-eff'),
        ):
            with self.subTest(out=out):
                shutil.rmtree(out.parent, ignore_errors=True)
                out.mkdir(parents=True)
                (out / 'mod.ini').write_text('[Mod]\n')
                before = self._tree(exports)
                for force in (False, True):
                    with self.subTest(force=force), self.assertRaises(OutputDirError):
                        install_exported_package(
                            out, install_root, keep_out_copy=False, force=force
                        )
                self.assertEqual(self._tree(exports), before)

    def test_a_dry_run_reports_a_refused_target_and_writes_nothing(self):
        out = self._export()
        package = self._installed_in_mods()
        before = self._tree(self.fs_root)
        with self.assertRaises(OutputDirError):
            install_exported_package(
                out, self.plugin / 'mods', keep_out_copy=False, dry=True
            )
        self.assertEqual(self._tree(self.fs_root), before)

    def test_a_dry_run_writes_nothing_into_an_acceptable_target(self):
        out = self._export()
        final_out = install_exported_package(
            out, self.plugin / 'mods', keep_out_copy=False, dry=True
        )
        self.assertEqual(final_out, out)
        self.assertEqual(list((self.plugin / 'mods').iterdir()), [])
        self.assertFalse((self.plugin / 'new').exists())
        install_exported_package(out, self.plugin / 'new', keep_out_copy=False, dry=True)
        self.assertFalse((self.plugin / 'new').exists())

    def test_the_install_check_runs_on_the_orchestrator_paths(self):
        out = self._export()
        self.assertEqual(
            check_install_target(out, self.plugin / 'mods'), self.plugin / 'mods' / out.name
        )
        self._installed_in_mods()
        with self.assertRaises(OutputDirError):
            check_install_target(out, self.plugin / 'mods')
        self.assertEqual(
            check_install_target(out, self.plugin / 'mods', force=True),
            self.plugin / 'mods' / out.name,
        )

    def test_installed_roots_come_from_the_install_root(self):
        for folder in ('mods', 'mod_library', 'MODS'):
            with self.subTest(folder=folder):
                self.assertEqual(
                    installed_roots_for(self.plugin / folder),
                    (self.plugin / 'mods', self.plugin / 'mod_library'),
                )
        self.assertEqual(installed_roots_for(self.plugin), ())
        self.assertEqual(installed_roots_for(self.home / 'Documents'), ())

    def test_installed_roots_come_from_the_game_directory(self):
        game = self.plugin.parent
        self.assertEqual(
            installed_roots_from_game(game),
            (self.plugin / 'mods', self.plugin / 'mod_library'),
        )
        # Only folders that exist can hold a package.
        (self.plugin / 'mod_library').rmdir()
        self.assertEqual(installed_roots_from_game(game), (self.plugin / 'mods',))
        self.assertEqual(installed_roots_from_game(None), ())
        self.assertEqual(installed_roots_from_game(self.home / 'Documents'), ())

class InstalledRootGuardTests(_GuardedDirMixin, unittest.TestCase):
    """``installed_roots`` turns the game's mod folders into protected ground."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.fs_root = Path(tmp.name).resolve()
        self.home = self.fs_root / 'home'
        self.repo = self.home / 'repo'
        self.mod = self.home / 'mods' / 'mod'
        self.plugin = self.home / 'game' / 'plugin'
        self.roots = installed_roots_for(self.plugin / 'mods')
        for path in (self.repo, self.mod, *self.roots):
            path.mkdir(parents=True, exist_ok=True)

    def _package(self, folder, name='CharA'):
        package = self.plugin / folder / name
        package.mkdir()
        write_export_manifest(package, character='CharA')
        (package / 'mod.ini').write_text('[Mod]\n')
        return package

    def test_a_package_inside_the_folder_needs_force_whatever_it_holds(self):
        for folder in ('mods', 'mod_library'):
            with self.subTest(folder=folder):
                package = self._package(folder)
                # Inside the game's folders the manifest does not vouch for
                # the directory, even though the same files pass outside.
                self._refused(package, installed_roots=self.roots)
                self.assertTrue((package / 'mod.ini').is_file())
                self.assertEqual(
                    self._check(package, installed_roots=self.roots, force=True), package
                )

    def test_the_game_directory_protects_its_packages_without_install(self):
        # Without ``--install`` the folders are learned from the game directory.
        package = self._package('mod_library')
        self._refused(package, installed_roots=installed_roots_from_game(self.plugin.parent))
        self.assertEqual(
            self._check(package, installed_roots=installed_roots_from_game(self.plugin.parent), force=True),
            package,
        )

    def test_a_fresh_export_is_still_replaced_without_force_outside_the_folders(self):
        outside = self.home / 'mod_library' / 'CharA'
        outside.mkdir(parents=True)
        write_export_manifest(outside, character='CharA')
        (outside / 'mod.ini').write_text('[Mod]\n')
        self.assertEqual(self._check(outside, installed_roots=self.roots), outside)
        self.assertEqual(self._check(outside), outside)

    def test_the_folders_themselves_and_what_is_above_them_are_refused_even_with_force(self):
        for out in (*self.roots, self.plugin, self.home):
            with self.subTest(out=out):
                self._refused(out, installed_roots=self.roots)
                self._refused(out, installed_roots=self.roots, force=True)

    def test_an_empty_or_missing_directory_inside_the_folders_is_allowed(self):
        (self.roots[0] / 'empty').mkdir()
        for name in ('empty', 'missing'):
            with self.subTest(name=name):
                out = self.roots[0] / name
                self.assertEqual(self._check(out, installed_roots=self.roots), out)

    def test_the_folders_are_judged_by_their_resolved_path(self):
        (self.roots[0] / 'CharA').mkdir()
        (self.roots[0] / 'CharA' / 'keep.txt').write_text('precious')
        link = self.repo / 'mods-link'
        link.symlink_to(self.roots[0], target_is_directory=True)
        self._refused(link, installed_roots=self.roots, force=True)
        self._refused(link / 'CharA', installed_roots=self.roots)
        self.assertEqual(
            self._check(link / 'CharA', installed_roots=self.roots, force=True),
            self.roots[0] / 'CharA',
        )
        self.assertEqual(
            self._check(link / 'missing', installed_roots=self.roots),
            self.roots[0] / 'missing',
        )


class PartialMarkerWarningTests(unittest.TestCase):
    def test_an_undeletable_partial_marker_only_warns(self):
        def refuse(self, missing_ok=False):
            raise OSError('busy')

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with mock.patch('pathlib.Path.unlink', refuse):
            clear_export_partial(tmp.name)


class InProcessScriptTest(unittest.TestCase):
    def test_a_clean_exit_in_a_staged_script_lets_the_pipeline_continue(self):
        from studio.pipeline.blender import fast_pipeline

        order = []
        exit_code = None
        original_argv = sys.argv[:]
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, 'stage.py')
            script.write_text("import sys\nraise SystemExit(int(sys.argv[-1]))\n")

            def stage(code: str) -> None:
                order.append('run')
                fast_pipeline._run_script_in_process(script, [code])

            stage('0')
            order.append('after')
            try:
                stage('3')
            except SystemExit as exc:
                exit_code = exc.code
        self.assertEqual(order, ['run', 'after', 'run'])
        self.assertEqual(exit_code, 3)
        self.assertEqual(sys.argv, original_argv)


_MODEL_TEXTURE_INI = """\
namespace = TestMod

[ResourceBodyTexture]
filename = Textures/Body.dds

[TextureOverrideBody]
hash = 01234567
match_index_count = 300
ps-t0 = ref ResourceBodyTexture
drawindexed = 300, 0, 0
"""

_UI_TEXTURE_INI = """\
namespace = TestMod

[Present]
run = CommandListUi

[ResourceMenuIcon]
filename = UI/Menu.dds

[CommandListUi]
ps-t0 = ref ResourceMenuIcon
draw = 6, 0
"""

_MESH_ONLY_INI = """\
namespace = TestMod

[TextureOverrideBody]
hash = 01234567
match_index_count = 300
drawindexed = 300, 0, 0
"""

_UNUSED_TEXTURE_INI = """\
namespace = TestMod

[ResourceUnused]
filename = Textures/Unused.dds

[TextureOverrideBody]
hash = 01234567
match_index_count = 300
drawindexed = 300, 0, 0
"""


def _audit_case(
    tmp: str,
    ini: str,
    *,
    textures: dict[str, bytes] | None = None,
    exported: tuple[str, ...] = (),
) -> tuple[Path, Path, Path, Path, Path]:
    """Write a source package, export directory and the three audit reports."""
    root = Path(tmp)
    mod = root / 'src'
    out = root / 'out'
    reports = root / 'reports'
    for directory in (mod, out, reports):
        directory.mkdir(parents=True, exist_ok=True)
    (mod / 'mod.ini').write_text(textwrap.dedent(ini), encoding='utf-8')
    for relative, payload in (textures or {}).items():
        path = mod / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
    (out / 'mod.ini').write_text('', encoding='utf-8')
    for name in exported:
        path = out / 'textures' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'DDS ')
    (reports / 'bone.json').write_text(
        json.dumps({'counts': {'checked_groups': 0, 'mismatched_groups': 0}}),
        encoding='utf-8',
    )
    (reports / 'import.json').write_text(
        json.dumps({
            'import_result': ['FINISHED'],
            'counts': {'meshes': 1, 'materials': 0},
        }),
        encoding='utf-8',
    )
    (reports / 'geom.json').write_text(json.dumps({'objects': []}), encoding='utf-8')
    return (
        mod, out,
        reports / 'bone.json', reports / 'import.json', reports / 'geom.json',
    )


class ExportAuditTextureLossTests(unittest.TestCase):
    """--audit fails a model export that dropped every source material texture."""

    def test_model_textures_with_zero_exported_dds_fail_the_audit(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod, out, bone, imp, geom = _audit_case(
                tmp, _MODEL_TEXTURE_INI,
                textures={'Textures/Body.dds': b'DDS '},
            )
            with self.assertRaises(SystemExit) as raised:
                validate_export_audits(mod, out, bone, imp, geom)
        self.assertIn('model texture', str(raised.exception))
        self.assertIn('Textures/Body.dds', str(raised.exception))

    def test_ui_textures_are_not_model_textures(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod, out, bone, imp, geom = _audit_case(
                tmp, _UI_TEXTURE_INI,
                textures={'UI/Menu.dds': b'DDS '},
            )
            validate_export_audits(mod, out, bone, imp, geom)

    def test_declared_but_unreferenced_and_undeclared_dds_are_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod, out, bone, imp, geom = _audit_case(
                tmp, _UNUSED_TEXTURE_INI,
                textures={
                    'Textures/Unused.dds': b'DDS ',
                    'preview.dds': b'DDS ',
                },
            )
            validate_export_audits(mod, out, bone, imp, geom)

    def test_metadata_and_saved_resource_references_are_not_material_bindings(self):
        ini = _UNUSED_TEXTURE_INI + '\n[Constants]\n$label = ResourceUnused\n[CommandListSave]\nResourceUnused = ref ps-t0\n'
        with tempfile.TemporaryDirectory() as tmp:
            validate_export_audits(*_audit_case(tmp, ini, textures={'Textures/Unused.dds': b'DDS '}))

    def test_a_mesh_only_package_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod, out, bone, imp, geom = _audit_case(tmp, _MESH_ONLY_INI)
            validate_export_audits(mod, out, bone, imp, geom)

    def test_disabled_materials_never_expect_exported_textures(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod, out, bone, imp, geom = _audit_case(
                tmp, _MODEL_TEXTURE_INI,
                textures={'Textures/Body.dds': b'DDS '},
            )
            validate_export_audits(
                mod, out, bone, imp, geom, materials_enabled=False,
            )

    def test_declared_paths_resolve_case_insensitively_through_nesting(self):
        ini = _MODEL_TEXTURE_INI.replace(
            'filename = Textures/Body.dds',
            'filename = Textures\\Sub\\Body.DDS',
        )
        with tempfile.TemporaryDirectory() as tmp:
            mod, out, bone, imp, geom = _audit_case(
                tmp, ini, textures={'textures/sub/body.dds': b'DDS '},
            )
            with self.assertRaises(SystemExit):
                validate_export_audits(mod, out, bone, imp, geom)

    def test_uppercase_exported_dds_counts_as_textures(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod, out, bone, imp, geom = _audit_case(
                tmp, _MODEL_TEXTURE_INI,
                textures={'Textures/Body.dds': b'DDS '},
                exported=('Body.DDS',),
            )
            validate_export_audits(mod, out, bone, imp, geom)

    def test_a_texture_bound_only_inside_a_switch_branch_counts(self):
        ini = """\
namespace = TestMod

[Constants]
global $material_mode = 0

[ResourceBodyTexture]
filename = Textures/Body.dds

[TextureOverrideBody]
hash = 01234567
match_index_count = 300
if $material_mode == 1
    ps-t0 = ref ResourceBodyTexture
endif
drawindexed = 300, 0, 0
"""
        with tempfile.TemporaryDirectory() as tmp:
            mod, out, bone, imp, geom = _audit_case(
                tmp, ini, textures={'Textures/Body.dds': b'DDS '},
            )
            with self.assertRaises(SystemExit):
                validate_export_audits(mod, out, bone, imp, geom)

    def test_a_this_resource_texture_override_is_a_model_texture(self):
        ini = """\
namespace = TestMod

[ResourceBodyTexture]
filename = Textures/Body.dds

[TextureOverrideBodyTexture]
hash = 01234567
if $object_detected
    this = ResourceBodyTexture
endif
"""
        with tempfile.TemporaryDirectory() as tmp:
            mod, out, bone, imp, geom = _audit_case(
                tmp, ini, textures={'Textures/Body.dds': b'DDS '},
            )
            with self.assertRaises(SystemExit):
                validate_export_audits(mod, out, bone, imp, geom)


if __name__ == '__main__':
    unittest.main()
