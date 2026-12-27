r"""Regression tests for the 4 studio audit fixes:
1. Dependency install single-flight dedup, sequential install-all, and atomic .part download.
2. Diagnostic ZIP fallback to auto-detected game_dir in env_info.
3. EFMI framework internal guard filtering ($\EFMIv1\merged_skeleton_connected, etc.).
4. EFF Mod Switcher default hotkey unification (END) + dynamic toggle_key detection.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import tempfile
import unittest
import urllib.error
import zipfile
from pathlib import Path
from unittest import mock

from tests import _bootstrap  # noqa: F401
from studio.deps.resolver import DependencyResolver
from studio.paths import DATA_ROOT_ENV
from studio.pipeline.blender.export.conditions import (
    _is_static_component_wrapper,
    draw_switch_conditions,
    simple_swapkey_condition,
)
from studio.server.context import ServerContext
from studio.server.jobs import Job
from studio.server.methods import deps as deps_methods
from studio.server.methods.logs import write_diagnostic_zip


class _FakeJob:
    def __init__(self, job_id: str, status: str = 'running'):
        self.id = job_id
        self.status = status


class _FakeResponse:
    def __init__(self, payload: bytes):
        self._buf = io.BytesIO(payload)
        self.headers = {'content-length': str(len(payload))}

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class AuditFixTests(unittest.TestCase):
    def _ctx(self, root: Path) -> ServerContext:
        sink = open(os.devnull, 'wb')
        self.addCleanup(sink.close)
        return ServerContext(root, root, sink)

    # ── 1. Dependency single-flight dedup, sequential install-all, atomic download ──

    def test_deps_install_single_flight_and_cross_resource_dedup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctx = self._ctx(root)
            registry: dict = {}
            deps_methods.register(registry)
            deps_install = registry['deps.install']

            spawned: list[tuple[str, str, list[str]]] = []
            jobs_by_id: dict[str, _FakeJob] = {}

            def fake_start(kind, cmd, *, cwd=None, env_extra=None, label='', on_exit=None):
                jid = f'job-{len(spawned) + 1}'
                job = _FakeJob(jid, status='running')
                jobs_by_id[jid] = job
                spawned.append((kind, label, list(cmd)))
                return job

            ctx.jobs.start = fake_start  # type: ignore[assignment]
            ctx.jobs.get = lambda jid: jobs_by_id.get(jid)  # type: ignore[assignment]

            # Same component twice -> deduplicated
            r1 = deps_install(ctx, {'component': 'blender'})
            r2 = deps_install(ctx, {'component': 'install-blender'})
            self.assertEqual(r1, {'jobId': 'job-1', 'deduplicated': False})
            self.assertEqual(r2, {'jobId': 'job-1', 'deduplicated': True})
            self.assertEqual(len(spawned), 1)

            # shared-tools depends on blender -> shares lock and deduplicates onto job-1
            r3 = deps_install(ctx, {'component': 'shared-tools'})
            self.assertEqual(r3, {'jobId': 'job-1', 'deduplicated': True})
            self.assertEqual(len(spawned), 1)

            # animestudio is independent -> starts job-2
            r4 = deps_install(ctx, {'component': 'animestudio'})
            self.assertEqual(r4, {'jobId': 'job-2', 'deduplicated': False})
            self.assertEqual(len(spawned), 2)

            # download-index shares lock with animestudio -> deduplicates onto job-2
            r5 = deps_install(ctx, {'component': 'download-index'})
            self.assertEqual(r5, {'jobId': 'job-2', 'deduplicated': True})
            self.assertEqual(len(spawned), 2)

            # Once job-1 completes, installing blender again starts a fresh job
            jobs_by_id['job-1'].status = 'done'
            r6 = deps_install(ctx, {'component': 'blender'})
            self.assertEqual(r6, {'jobId': 'job-3', 'deduplicated': False})
            self.assertEqual(len(spawned), 3)

    def test_deps_install_all_runs_single_sequential_job(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctx = self._ctx(root)
            registry: dict = {}
            deps_methods.register(registry)
            deps_install = registry['deps.install']

            spawned: list[tuple[str, str, list[str]]] = []
            jobs_by_id: dict[str, _FakeJob] = {}

            def fake_start(kind, cmd, *, cwd=None, env_extra=None, label='', on_exit=None):
                jid = f'job-{len(spawned) + 1}'
                job = _FakeJob(jid, status='running')
                jobs_by_id[jid] = job
                spawned.append((kind, label, list(cmd)))
                return job

            ctx.jobs.start = fake_start  # type: ignore[assignment]
            ctx.jobs.get = lambda jid: jobs_by_id.get(jid)  # type: ignore[assignment]

            res = deps_install(ctx, {'component': 'all', 'components': ['blender', 'addon', 'shared-tools']})
            self.assertEqual(res['jobId'], 'job-1')
            self.assertEqual(res['jobIds'], ['job-1'])
            self.assertFalse(res['deduplicated'])
            self.assertEqual(len(spawned), 1)
            kind, label, cmd = spawned[0]
            self.assertEqual(kind, 'deps')
            self.assertEqual(label, 'install-all')
            self.assertIn('--components', cmd)
            comp_arg = cmd[cmd.index('--components') + 1]
            self.assertEqual(comp_arg, 'install-blender,install-addon,install-shared-tools')

            # Duplicate install-all or single component in the locked set returns the same job
            res2 = deps_install(ctx, {'component': 'all'})
            res3 = deps_install(ctx, {'component': 'addon'})
            self.assertEqual(res2['jobId'], 'job-1')
            self.assertTrue(res2['deduplicated'])
            self.assertEqual(res3['jobId'], 'job-1')
            self.assertTrue(res3['deduplicated'])
            self.assertEqual(len(spawned), 1)

    def test_download_uses_atomic_part_file_and_cleans_up_on_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            resolver = DependencyResolver(root, interactive=False, assume_yes=True, allow_download=True)
            good_payload = b'valid-archive-bytes'
            good_sha = hashlib.sha256(good_payload).hexdigest()
            url = 'https://example.invalid/sample.zip'

            with mock.patch('urllib.request.urlopen', return_value=_FakeResponse(good_payload)):
                archive = resolver.download('Sample', url, sha256=good_sha)
            self.assertEqual(archive.read_bytes(), good_payload)
            self.assertEqual(list(resolver.downloads.glob('*.part')), [])

            # Bad SHA-256 must fail, clean up .part, and NOT clobber the existing verified file
            bad_payload = b'corrupted-bytes'
            with mock.patch('urllib.request.urlopen', return_value=_FakeResponse(bad_payload)):
                with self.assertRaises(RuntimeError):
                    resolver.download('Sample', url, sha256='0' * 64)
            self.assertEqual(archive.read_bytes(), good_payload)
            self.assertEqual(list(resolver.downloads.glob('*.part')), [])

    def test_download_resumes_interrupted_transfer_with_range(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            resolver = DependencyResolver(root, interactive=False, assume_yes=True, allow_download=True)
            url = 'https://example.invalid/sample.zip'
            payload = b'A' * (600 * 1024)  # larger than one 512 KiB read

            class _CutResponse(_FakeResponse):
                """Serve one chunk, then drop the connection."""

                def read(self, n: int = -1) -> bytes:
                    if self._buf.tell() > 0:
                        raise ConnectionResetError('cut')
                    return self._buf.read(n)

            class _ResumeResponse(_FakeResponse):
                status = 206

                def __init__(self, remaining: bytes):
                    super().__init__(remaining)
                    self.headers = {'content-length': str(len(remaining))}

            seen_range: list[str | None] = []

            def _open(req, timeout=0):
                seen_range.append(req.get_header('Range'))
                if seen_range[-1] is None:
                    return _CutResponse(payload)
                offset = int(seen_range[-1].removeprefix('bytes=').rstrip('-'))
                return _ResumeResponse(payload[offset:])

            with mock.patch('urllib.request.urlopen', side_effect=_open), \
                    mock.patch('time.sleep') as slept:
                archive = resolver.download('Sample', url, sha256=hashlib.sha256(payload).hexdigest())
            self.assertEqual(archive.read_bytes(), payload)
            self.assertEqual(len(seen_range), 2)
            self.assertIsNone(seen_range[0])
            self.assertEqual(seen_range[1], f'bytes={512 * 1024}-')
            slept.assert_called_once()
            self.assertEqual(list(resolver.downloads.glob('*.part')), [])

    def test_download_404_reports_unavailable_link_without_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            resolver = DependencyResolver(Path(tmp), interactive=False, assume_yes=True, allow_download=True)
            error = urllib.error.HTTPError(
                'https://example.invalid/gone.zip', 404, 'Not Found', {}, io.BytesIO(b'')
            )
            with mock.patch('urllib.request.urlopen', side_effect=error) as opened, \
                    mock.patch('time.sleep') as slept:
                with self.assertRaisesRegex(RuntimeError, 'HTTP 404'):
                    resolver.download('Sample', 'https://example.invalid/gone.zip')
            opened.assert_called_once()
            slept.assert_not_called()

    def test_download_uses_github_api_asset_endpoint_with_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            resolver = DependencyResolver(Path(tmp), interactive=False, assume_yes=True, allow_download=True)
            payload = b'PK\x03\x04demo-asset'
            asset_name = 'BEM-Tools-1.7.5-win-x64.zip'
            browser_url = (
                'https://github.com/Dr-hydra/Better-Endfield/releases/download/v4.4.4/'
                + asset_name
            )
            api_url = 'https://api.github.com/repos/Dr-hydra/Better-Endfield/releases/assets/945628836'
            release_url = 'https://api.github.com/repos/Dr-hydra/Better-Endfield/releases/tags/v4.4.4'
            seen: list[tuple[str, str | None]] = []

            def _open(req, timeout=0):
                seen.append((req.full_url, req.get_header('Accept')))
                if req.full_url == release_url:
                    return _FakeResponse(json.dumps({
                        'assets': [{'name': asset_name, 'url': api_url}],
                    }).encode('utf-8'))
                if req.full_url == api_url:
                    raise OSError('api asset endpoint blocked')
                if req.full_url == browser_url:
                    return _FakeResponse(payload)
                raise AssertionError(req.full_url)

            with mock.patch('urllib.request.urlopen', side_effect=_open), \
                    mock.patch('time.sleep'):
                archive = resolver.download('BEM-Tools', browser_url)
            self.assertEqual(archive.read_bytes(), payload)
            self.assertEqual(seen[0][0], release_url)
            self.assertEqual(seen[1], (api_url, 'application/octet-stream'))
            self.assertEqual(seen[2][0], browser_url)

    def test_download_keeps_part_on_transient_503_and_retry_exhaustion(self):
        with tempfile.TemporaryDirectory() as tmp:
            resolver = DependencyResolver(Path(tmp), interactive=False, assume_yes=True, allow_download=True)
            url = 'https://example.invalid/big.zip'
            payload = b'B' * (600 * 1024)

            class _CutResponse(_FakeResponse):
                def read(self, n: int = -1) -> bytes:
                    if self._buf.tell() > 0:
                        raise ConnectionResetError('drop')
                    return self._buf.read(n)

            calls = 0

            def _open(req, timeout=0):
                nonlocal calls
                calls += 1
                if calls == 1:
                    return _CutResponse(payload)
                raise urllib.error.HTTPError(url, 503, 'Unavailable', {}, io.BytesIO(b''))

            with mock.patch('urllib.request.urlopen', side_effect=_open), \
                    mock.patch('time.sleep'):
                with self.assertRaises(RuntimeError):
                    resolver.download('Sample', url)
            part = resolver.downloads / 'big.zip.part'
            self.assertTrue(part.is_file(), 'partial download must be kept for resume after retries exhaust')
            self.assertEqual(part.stat().st_size, 512 * 1024)

    def test_download_recovers_from_http_416_by_restarting(self):
        with tempfile.TemporaryDirectory() as tmp:
            resolver = DependencyResolver(Path(tmp), interactive=False, assume_yes=True, allow_download=True)
            url = 'https://example.invalid/fresh.zip'
            payload = b'fresh-bytes'
            resolver.downloads.mkdir(parents=True, exist_ok=True)
            (resolver.downloads / 'fresh.zip.part').write_bytes(b'x' * 9999)

            seen_range: list[str | None] = []

            def _open(req, timeout=0):
                seen_range.append(req.get_header('Range'))
                if seen_range[-1] is not None:
                    raise urllib.error.HTTPError(url, 416, 'Range Not Satisfiable', {}, io.BytesIO(b''))
                return _FakeResponse(payload)

            with mock.patch('urllib.request.urlopen', side_effect=_open), \
                    mock.patch('time.sleep'):
                archive = resolver.download('Sample', url, sha256=hashlib.sha256(payload).hexdigest())
            self.assertEqual(archive.read_bytes(), payload)
            self.assertEqual(seen_range, ['bytes=9999-', None])

    def test_reconstruct_parse_args_ignores_adapters_option_value(self):
        from studio.pipeline.blender import reconstruct

        adapters_json = json.dumps({'body_base': False, 'rabbitfx_textures': True})
        argv_no_diffuse = [
            '/mod', '/out.blend', '/previews', '/manifest.json',
            '--adapters', adapters_json,
        ]
        parsed = reconstruct.parse_args(argv_no_diffuse)
        self.assertEqual(parsed[:4], [Path('/mod'), Path('/out.blend'), Path('/previews'), Path('/manifest.json')])
        self.assertIsNone(parsed[4])
        self.assertEqual(
            reconstruct.parse_adapter_switches(argv_no_diffuse),
            {'body_base': False, 'rabbitfx_textures': True},
        )

        argv_with_diffuse = [
            '/mod', '/out.blend', '/previews', '/manifest.json', '/diffuse.json',
            '--adapters', adapters_json,
        ]
        self.assertEqual(reconstruct.parse_args(argv_with_diffuse)[4], Path('/diffuse.json'))
        self.assertEqual(
            reconstruct.parse_adapter_switches(['/mod', '/out.blend', '/previews', '/manifest.json', f'--adapters={adapters_json}']),
            {'body_base': False, 'rabbitfx_textures': True},
        )

    # ── 2. Diagnostic ZIP auto-detected game_dir fallback ──

    def test_diagnostic_zip_falls_back_to_autodetected_game_dir(self):
        with tempfile.TemporaryDirectory() as tmp_raw:
            root = Path(tmp_raw)
            game = root / 'auto-detected-game'
            plugin = game / 'plugin'
            plugin.mkdir(parents=True)
            (plugin / 'eff_log.txt').write_text('auto eff log\n', encoding='utf-8')
            (plugin / 'eff_mod_switcher_log.txt').write_text('auto switcher log\n', encoding='utf-8')
            # Deliberately leave settings['game_dir'] unset!
            fake_probe = {
                'game_dir': {'ok': True, 'path': str(game), 'hint': 'Player.log'},
            }
            with (
                mock.patch.dict(os.environ, {DATA_ROOT_ENV: str(root)}),
                mock.patch.object(
                    DependencyResolver, 'probe_all', return_value=fake_probe
                ),
            ):
                ctx = self._ctx(root)
                dest = root / 'diag.zip'
                write_diagnostic_zip(ctx, dest, '[job-1] log\n')

            with zipfile.ZipFile(dest) as zf:
                names = set(zf.namelist())
                self.assertIn('game_logs/plugin_eff_log.txt', names)
                self.assertIn('game_logs/plugin_eff_mod_switcher_log.txt', names)
                self.assertNotIn('game_logs/README.txt', names)
                self.assertEqual(
                    zf.read('game_logs/plugin_eff_log.txt').decode('utf-8').replace('\r\n', '\n'),
                    'auto eff log\n',
                )

    # ── 3. EFMI framework guard filtering ──

    def test_efmi_framework_guards_filtered_while_preserving_user_switches(self):
        # Standalone framework guard -> ignored (no leaked KeySwitch)
        self.assertIsNone(simple_swapkey_condition({'efmi_conditions': r'$\EFMIv1\merged_skeleton_connected'}, {}))
        self.assertEqual(draw_switch_conditions({'efmi_conditions': r'$\EFMIv1\merged_skeleton_connected'}, {}), [])
        self.assertEqual(draw_switch_conditions({'efmi_conditions': r'$\EFMIv1\merged_skeleton_initialized == 1'}, {}), [])

        # Framework guard conjoined with a single user switch -> preserves the user switch
        self.assertEqual(
            draw_switch_conditions({'efmi_conditions': r'$\EFMIv1\merged_skeleton_connected && $swapkey0 == 1'}, {}),
            [('$swapkey0', 1)],
        )

        # Framework guard conjoined with multiple user switches -> preserves all user switches
        self.assertEqual(
            draw_switch_conditions(
                {'efmi_conditions': r'($\EFMIv1\merged_skeleton_connected == 1) && $swapkey0 == 1 && $swapkey1 == 0'},
                {},
            ),
            [('$swapkey0', 1), ('$swapkey1', 0)],
        )

        # Framework guard conjoined with a joint alias -> preserves the joint switch
        aliases = {'$joint_outfit': ('joint', [('$outfit', (1,), None)])}
        self.assertEqual(
            draw_switch_conditions({'efmi_conditions': r'$\EFMIv1\merged_skeleton_connected && $joint_outfit'}, aliases),
            [('$outfit', (1,))],
        )

        # Boolean derived-variable expr aliases (Si Ink Mist CommandList023 pattern)
        expr_aliases = {'$v101': ['expr', '($v086 == 1)']}
        self.assertEqual(
            simple_swapkey_condition({'efmi_conditions': '$v101'}, expr_aliases),
            ('$v086', 1),
        )
        self.assertEqual(
            draw_switch_conditions({'efmi_conditions': '$v101'}, expr_aliases),
            [('$v086', 1)],
        )
        # Compound expressions cannot be represented by the lightweight path -> no crash, no bogus switch
        compound_aliases = {'$v112': ['expr', '($v090 == 1 && $v088 == 0)']}
        self.assertIsNone(simple_swapkey_condition({'efmi_conditions': '$v112'}, compound_aliases))
        # Negated derived variables are not representable either -> no crash
        self.assertIsNone(simple_swapkey_condition({'efmi_conditions': '!$v101'}, expr_aliases))
        # != comparisons are not translatable either
        neq_aliases = {'$v102': ['expr', '($v086 != 1)']}
        self.assertIsNone(simple_swapkey_condition({'efmi_conditions': '$v102'}, neq_aliases))

        # Defense in depth in _is_static_component_wrapper (respecting explicit key_swaps)
        self.assertTrue(_is_static_component_wrapper(r'$\EFMIv1\merged_skeleton_connected', [], {}, {}))
        self.assertFalse(
            _is_static_component_wrapper(
                r'$\EFMIv1\merged_skeleton_connected',
                [],
                {},
                {r'$\EFMIv1\merged_skeleton_connected': {'values': [0, 1]}},
            )
        )

    # ── 4. EFF Mod Switcher hotkey unification (END) & dynamic ini detection ──

    def test_switcher_locales_default_to_end_and_probe_reads_ini_key(self):
        repo = Path(__file__).resolve().parents[2]
        for loc in ('zh-CN.json', 'en-US.json'):
            data = json.loads((repo / 'locales' / 'studio' / loc).read_text(encoding='utf-8'))
            msgs = data['messages']
            self.assertIn('toggle_key=END', msgs['deps.switcher.config_template'])
            self.assertNotIn('toggle_key=F9', msgs['deps.switcher.config_template'])
            for k, v in msgs.items():
                if isinstance(v, str):
                    self.assertNotIn('F9', v, f'unexpected F9 in {loc}:{k}')

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gdir = root / 'EndfieldGame'
            (gdir / 'Endfield.exe').parent.mkdir(parents=True, exist_ok=True)
            (gdir / 'Endfield.exe').write_bytes(b'MZ')
            (gdir / 'Endfield_Data').mkdir(parents=True, exist_ok=True)
            plugin = gdir / 'plugin'
            plugin.mkdir(parents=True, exist_ok=True)
            (plugin / 'eff_mod_switcher.dll').write_bytes(b'dll')
            (plugin / 'eff_mod_switcher.ini').write_text('[gui]\ntoggle_key=F10\n', encoding='utf-8')

            resolver = DependencyResolver(root, interactive=False, assume_yes=False, allow_download=False)
            info = resolver.probe_all(explicit_game=str(gdir))
            self.assertEqual(info['eff_switcher']['toggle_key'], 'F10')
            self.assertIn('F10', info['eff_switcher']['hint'])

    # ── 5. Better Endfield Next spaced install path detection ──

    def test_detect_be_launcher_finds_programs_better_endfield_next_with_spaces(self):
        from studio.ecosystems.bem.runtime import detect_be_launcher, probe_bem_runtime

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_local = root / 'LocalAppData'
            exe = fake_local / 'Programs' / 'Better Endfield Next' / 'BetterEndfieldNext.exe'
            exe.parent.mkdir(parents=True, exist_ok=True)
            exe.write_bytes(b'MZ')
            ctx = self._ctx(root)
            with mock.patch.dict(os.environ, {'LOCALAPPDATA': str(fake_local), 'ProgramFiles': '', 'ProgramFiles(x86)': ''}):
                found = detect_be_launcher(ctx)
                self.assertEqual(found, exe.resolve())
                st = probe_bem_runtime(ctx)
                self.assertTrue(st.installed)
                self.assertEqual(st.details['launcherExe'], str(exe.resolve()))


if __name__ == '__main__':
    unittest.main()
