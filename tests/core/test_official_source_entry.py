"""Regression tests for direct official-source generation entries."""
from __future__ import annotations

import io
import os
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from tests import _bootstrap  # noqa: F401

from studio.deps.cli import cli_main
from studio.paths import DATA_ROOT_ENV
from studio.server.context import ServerContext
from studio.server.methods import build_registry


class OfficialSourceEntryTests(unittest.TestCase):
    def test_deps_cli_generate_source_uses_active_data_root_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            target = root / 'inputs' / 'eff-character-sources' / 'chen_postmodel.eff'
            captured: dict[str, object] = {}

            def fake_generate(_anime, _game, prefab, target_arg, work, log, **kwargs):
                captured.update({
                    'prefab': prefab,
                    'target': Path(target_arg).resolve(),
                    'work': Path(work).resolve(),
                    'log': Path(log).resolve(),
                    'workspace': Path(kwargs['workspace']).resolve(),
                    'regenerate': kwargs['regenerate'],
                })
                return Path(target_arg).resolve()

            with (
                mock.patch.dict(os.environ, {DATA_ROOT_ENV: str(root)}),
                mock.patch(
                    'studio.ecosystems.eff.source_gen.generate_eff_source',
                    side_effect=fake_generate,
                ),
                mock.patch('sys.stdout', io.StringIO()),
            ):
                rc = cli_main([
                    '--action', 'generate-source',
                    '--yes',
                    '--data-root', str(root),
                    '--prefab', 'assets/x/chen_postmodel.prefab',
                    '--target', str(target),
                    '--regenerate',
                ])
            self.assertEqual(rc, 0)
            self.assertEqual(captured['prefab'], 'assets/x/chen_postmodel.prefab')
            self.assertEqual(captured['target'], target)
            self.assertEqual(captured['work'], root / 'work' / 'jobs' / 'official-source')
            self.assertEqual(captured['workspace'], root / 'dependencies' / 'animestudio-workspace')
            self.assertTrue(captured['regenerate'])

    def test_rpc_infers_actor_and_starts_generate_source_job(self) -> None:
        repo = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp).resolve() / 'data'
            data.mkdir()
            pkg = Path(tmp).resolve() / 'modpkg'
            pkg.mkdir()
            (pkg / 'mod.ini').write_text(
                '\n'.join([
                    '[Mod]',
                    'format=3',
                    'id=testpkg',
                    '',
                    '[ReplaceS_actor_wolfgd_body_01_lod0]',
                    'target.path=assets/beyond/arts/entity/actor/girl/wolfgd/models/s_actor_wolfgd_body_01_lod0.asset',
                    'target.asset=S_actor_wolfgd_body_01_lod0',
                    'parts=PartA',
                    '',
                    '[PartA]',
                    'mesh=MeshA',
                ]),
                encoding='utf-8',
            )
            ctx = ServerContext(repo, data, io.BytesIO())
            started = SimpleNamespace(id='job-test')
            with (
                mock.patch.dict(os.environ, {DATA_ROOT_ENV: str(data)}),
                mock.patch.object(ctx.jobs, 'start', return_value=started) as start,
            ):
                result = build_registry()['eff.source.generate'](ctx, {'packageDir': str(pkg)})
            self.assertEqual(result['jobId'], 'job-test')
            self.assertEqual(result['actor'], 'wolfgd')
            self.assertIn('--prefab', start.call_args.args[1])
            cmd = start.call_args.args[1]
            prefab = cmd[cmd.index('--prefab') + 1]
            self.assertIn('wolfgd', prefab.lower())
            self.assertEqual(start.call_args.args[0], 'eff-source')
            self.assertIn(str(data / 'inputs' / 'eff-character-sources'), result['target'])


if __name__ == '__main__':
    unittest.main()
