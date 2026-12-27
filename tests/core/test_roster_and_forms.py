"""Regression tests for roster icons/variants, weapon separation metadata, and ult/boss INI scanning."""
from __future__ import annotations

import io
from pathlib import Path
import tempfile
import unittest

from studio.core.characters import character_variant_info, list_characters
from studio.core.mod_library.scanner import build_char_token_map, match_char_from_ini
from studio.server.context import ServerContext
from studio.server.methods import chars as chars_method

ROOT = Path(__file__).resolve().parents[2]


class RosterAndFormTests(unittest.TestCase):
    def test_character_variant_info_maps_ult_boss_and_alt_forms(self) -> None:
        self.assertEqual(character_variant_info('zhuangfangyi_ult'), ('zhuangfangyi', 'ult'))
        self.assertEqual(character_variant_info('si_boss'), ('jsspsi', 'boss'))
        self.assertEqual(character_variant_info('endminfink'), ('endminf', 'alt'))
        self.assertEqual(character_variant_info('chenpast'), ('chen', 'alt'))
        self.assertIsNone(character_variant_info('zhuangfangyi'))

    def test_chars_list_resolves_variant_fallback_icons_and_weapon_kind(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_root = Path(tmp)
            wpn_dir = data_root / 'work' / 'cache' / 'viewer' / 'previews' / 'weapon-icons'
            wpn_dir.mkdir(parents=True)
            (wpn_dir / 'wpn_pistol_0008.png').write_bytes(b'\x89PNG\r\n\x1a\n')

            ctx = ServerContext(ROOT, data_root, io.BytesIO())
            ctx.roots.register('resource', ROOT)
            registry: dict = {}
            chars_method.register(registry)

            res = registry['chars.list'](ctx, {'force': True})
            by_id = {c['id']: c for c in res['characters']}

            ult = by_id['zhuangfangyi_ult']
            self.assertEqual(ult.get('kind'), 'character')
            self.assertEqual(ult.get('base_id'), 'zhuangfangyi')
            self.assertEqual(ult.get('variant_kind'), 'ult')
            self.assertIsNotNone(ult.get('icon'))
            self.assertTrue(ult['icon']['relativePath'].endswith('zhuangfangyi.png'))

            boss = by_id['si_boss']
            self.assertEqual(boss.get('base_id'), 'jsspsi')
            self.assertEqual(boss.get('variant_kind'), 'boss')
            self.assertIsNotNone(boss.get('icon'))
            self.assertTrue(boss['icon']['relativePath'].endswith('jsspsi.png'))

            wpn = by_id['wpn_pistol_0008']
            self.assertEqual(wpn.get('kind'), 'weapon')
            self.assertIsNotNone(wpn.get('icon'))
            self.assertEqual(wpn['icon']['relativePath'], 'wpn_pistol_0008.png')

            # Uncached weapon icon returns None rather than a dead 404 ref
            other_wpn = by_id['wpn_claym_0017']
            self.assertEqual(other_wpn.get('kind'), 'weapon')
            self.assertIsNone(other_wpn.get('icon'))

    def test_scanner_separates_base_from_ult_and_boss_without_manifest(self) -> None:
        token_map = build_char_token_map(ROOT)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)

            # Base Zhuang Fangyi uses body_01 + cloth_02 + sk_actor_zhuangfy_01
            base_ini = tmp_dir / 'fangyi_base.ini'
            base_ini.write_text(
                '[Part0]\n'
                'target.path=assets/beyond/arts/entity/actor/lady/zhuangfy/models/s_actor_zhuangfy_body_01_lod0.asset\n'
                'target.asset=S_actor_zhuangfy_body_01_lod0\n'
                '[Part1]\n'
                'target.path=assets/beyond/arts/entity/actor/lady/zhuangfy/models/s_actor_zhuangfy_cloth_02_lod0.asset\n'
                'target.asset=S_actor_zhuangfy_cloth_02_lod0\n'
                '[Part2]\n'
                'target.path=assets/beyond/arts/entity/actor/lady/zhuangfy/models/sk_actor_zhuangfy_01.fbx\n',
                encoding='utf-8',
            )
            cid, _, _ = match_char_from_ini(base_ini, token_map)
            self.assertEqual(cid, 'zhuangfangyi')

            # Ult Zhuang Fangyi overrides shared textures + body_02
            ult_ini = tmp_dir / 'fangyi_ult.ini'
            ult_ini.write_text(
                '[Tex0]\ntarget.path=assets/beyond/arts/entity/actor/lady/zhuangfy/textures/t_actor_zhuangfy_cloth_02_d.tga\n'
                '[Tex1]\ntarget.path=assets/beyond/arts/entity/actor/lady/zhuangfy/textures/t_actor_zhuangfy_hair_02_d.tga\n'
                '[Tex2]\ntarget.path=assets/beyond/arts/entity/actor/lady/zhuangfy/textures/t_actor_zhuangfy_face_02_d.tga\n'
                '[Part0]\ntarget.path=assets/beyond/arts/entity/actor/lady/zhuangfy/models/s_actor_zhuangfy_body_02_lod0.asset\n',
                encoding='utf-8',
            )
            cid, _, _ = match_char_from_ini(ult_ini, token_map)
            self.assertEqual(cid, 'zhuangfangyi_ult')

            # Boss Si overrides more shared base textures than boss meshes
            boss_ini = tmp_dir / 'si_boss.ini'
            boss_ini.write_text(
                '[Tex0]\ntarget.path=assets/beyond/arts/entity/actor/girl/jsspsi/textures/t_actor_jsspsi_body_01_d.tga\n'
                '[Tex1]\ntarget.path=assets/beyond/arts/entity/actor/girl/jsspsi/textures/t_actor_jsspsi_cloth_01_d.tga\n'
                '[Tex2]\ntarget.path=assets/beyond/arts/entity/actor/girl/jsspsi/textures/t_actor_jsspsi_face_01_d.tga\n'
                '[Part0]\ntarget.path=assets/beyond/arts/entity/monster/boss/jsspsi/models/sk_monster_boss_jsspsi_01.fbx\n'
                'target.asset=S_monster_boss_jsspsi_body_01_lod0\n',
                encoding='utf-8',
            )
            cid, _, _ = match_char_from_ini(boss_ini, token_map)
            self.assertEqual(cid, 'si_boss')

    def test_list_characters_attaches_variant_fields(self) -> None:
        roster = list_characters(ROOT)
        by_id = {c['id']: c for c in roster}
        self.assertEqual(by_id['zhuangfangyi_ult'].get('variant_kind'), 'ult')
        self.assertEqual(by_id['si_boss'].get('variant_kind'), 'boss')

    def test_queue_start_single_item_emits_live_job_id_and_leaves_others_pending(self) -> None:
        import time
        from unittest import mock
        from studio.server.methods import queue as queue_method

        with tempfile.TemporaryDirectory() as tmp:
            data_root = Path(tmp)
            ctx = ServerContext(ROOT, data_root, io.BytesIO())
            notifications: list[tuple[str, dict]] = []
            ctx.notify = lambda method, params=None: notifications.append((method, params or {}))  # type: ignore[method-assign]

            class _FakeJob:
                def __init__(self, jid: str) -> None:
                    self.id = jid
                    self.status = 'running'
                    self.error = ''
                    self.artifacts = {'out': str(data_root / 'out')}

            fake_job = _FakeJob('job-single-1')

            def _fake_start(kind, cmd, cwd=None, label=''):
                self.assertEqual(kind, 'convert')
                # Finish shortly after queue emits running+jobId notification
                import threading
                def _finish():
                    time.sleep(0.05)
                    fake_job.status = 'done'
                threading.Thread(target=_finish, daemon=True).start()
                return fake_job

            ctx.jobs.start = _fake_start  # type: ignore[method-assign]
            registry: dict = {}
            queue_method.register(registry)

            added = registry['queue.add'](ctx, {
                'items': [
                    {'modDir': str(data_root / 'mod_a'), 'name': 'mod_a'},
                    {'modDir': str(data_root / 'mod_b'), 'name': 'mod_b'},
                ],
            })['added']
            qid_b = added[1]['queueId']

            with mock.patch.object(queue_method, 'build_convert_command', return_value=['echo', 'ok']):
                started = registry['queue.start'](ctx, {'queueId': qid_b})
                self.assertTrue(started['started'])
                q = queue_method.queue_for(ctx)
                if q._thread is not None:
                    q._thread.join(timeout=5)

            snap = {it['queueId']: it for it in registry['queue.list'](ctx, {})['items']}
            self.assertEqual(snap[added[0]['queueId']]['status'], 'pending')
            self.assertEqual(snap[qid_b]['status'], 'done')
            self.assertEqual(snap[qid_b]['jobId'], 'job-single-1')

            # Verify a running queue.changed notification carried jobId BEFORE completion.
            running_with_job = [
                p for m, p in notifications
                if m == 'queue.changed'
                and any(
                    it['queueId'] == qid_b and it['status'] == 'running' and it.get('jobId') == 'job-single-1'
                    for it in p.get('items', [])
                )
            ]
            self.assertTrue(running_with_job, 'expected running queue.changed with jobId')

    def test_efmi_scan_includes_archives_and_drop_extracts_nested_archives(self) -> None:
        import zipfile
        from studio.core.mod_library.drop import classify_and_prepare_drop
        from studio.server.methods import efmi as efmi_method

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scan_dir = root / 'mixed_mods'
            mod_a = scan_dir / 'ModFolderA'
            mod_a.mkdir(parents=True)
            (mod_a / 'mod.ini').write_text(
                '[TextureOverrideComponent0]\nhash = deadbeef\ndrawindexed = 100, 0, 0\n',
                encoding='utf-8',
            )
            (mod_a / 'Component0.ib').write_bytes(b'\x00' * 16)

            arc_path = scan_dir / 'ZippedModB.zip'
            with zipfile.ZipFile(arc_path, 'w') as zf:
                zf.writestr(
                    'ZippedModB/mod.ini',
                    '[TextureOverrideComponent0]\nhash = cafe1234\ndrawindexed = 120, 0, 0\n',
                )
                zf.writestr('ZippedModB/Component0.ib', b'\x00' * 16)

            ctx = ServerContext(ROOT, root, io.BytesIO())
            registry: dict = {}
            efmi_method.register(registry)
            res = registry['efmi.scan'](ctx, {'dir': str(scan_dir), 'includeArchives': True})
            kinds = {(m['name'], m.get('kind')) for m in res['mods']}
            self.assertIn(('ModFolderA', 'folder'), kinds)
            self.assertIn(('ZippedModB', 'archive'), kinds)

            staging = root / 'staging'
            kind, targets, _reason = classify_and_prepare_drop(scan_dir, staging)
            self.assertEqual(kind, 'efmi')
            names = {p.name for p in targets}
            self.assertIn('ModFolderA', names)
            self.assertIn('ZippedModB', names)


if __name__ == '__main__':
    unittest.main()
