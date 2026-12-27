"""Unit tests for 3D viewer motion catalog, local audio bridging, and clip resolution."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import urllib.error

from studio.viewer.local_animations import _build_local_moves
from studio.viewer.motion import featured_motion
from studio.viewer.warfarin_clips import (
    FALLBACK_VERSION,
    motion_asset,
    resolve_local_motion_audio,
)


def clip(file: str, duration: float, name: str | None = None, loop: bool = False) -> dict:
    return {
        'file': file,
        'name': name or file,
        'duration': duration,
        'bytes': 100,
        'downloaded': True,
        'loop': loop,
    }


class ViewerMotionTest(unittest.TestCase):
    def test_opening_hands_off_at_controller_exit(self) -> None:
        clips = [clip('intro', 11.5333), clip('idle', 2.5), clip('fromWeapon', 1)]
        states = {
            'Overview.FromOveview': {
                'clip': 'intro',
                'exit': {'to': 'Overview.Idle', 'at': 10.7147, 'fade': 0.8628},
            },
            'Overview.FromWeapon': {
                'clip': 'fromWeapon',
                'exit': {'to': 'Overview.Idle', 'at': 0.9},
            },
            'Overview.Idle': {'clip': 'idle'},
        }
        programs, groups = featured_motion(clips, {'states': states}, {}, {})
        overview = programs['@overview']
        self.assertTrue(overview['loopTail'])
        self.assertEqual([p['file'] for p in overview['parts']], ['intro', 'idle'])
        self.assertEqual(overview['parts'][1]['at'], 10.7147)
        self.assertEqual(overview['parts'][1]['fade'], 0.8628)
        self.assertEqual(overview['routes']['weapon'][0]['file'], 'fromWeapon')
        self.assertEqual(groups[0]['items'][0]['bytes'], 200)

    def test_combat_keeps_camera_and_voice_in_source_time(self) -> None:
        clips = [clip('first', 3), clip('finish', 2)]
        shot = {'at': 0.1, 'duration': 1, 'rate': 60, 'frames': [0] * 8}
        voice = {'time': 0.3}
        move = {
            'id': 'ultimate',
            'key': 'ultimate_skill',
            'parts': [
                {
                    'clip': 'first',
                    'at': 0,
                    'offset': 0.1,
                    'speed': 1,
                    'length': 2.7,
                    'events': {'camera': [shot], 'sounds': [voice]},
                },
                {'clip': 'finish', 'at': 2.7, 'offset': 0.2, 'speed': 0.5, 'length': 3.6},
            ],
        }
        programs, _ = featured_motion(clips, {}, {'rows': [move]}, {})
        parts = programs['@ultimate_skill']['parts']
        self.assertEqual(parts[0]['camera'], [shot])
        self.assertEqual(parts[0]['sounds'], [voice])
        self.assertEqual((parts[1]['at'], parts[1]['offset'], parts[1]['speed']), (2.7, 0.2, 0.5))

    def test_local_motion_audio_remaps_warfarin_hashes_onto_local_glbs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            chr_key = 'chr_0025_ardelia'
            in_dir = root / 'inputs' / 'warfarin' / chr_key
            ca_dir = root / 'work' / 'cache' / 'animations' / 'warfarin' / chr_key
            in_dir.mkdir(parents=True)
            ca_dir.mkdir(parents=True)

            wf_clips = [
                {
                    'file': '8b7f16d4f9858ecd.bin',
                    'name': 'A_actor_ardelia_ui_overview_start_01',
                    'duration': 11.5333,
                },
                {
                    'file': '1111111111111111.bin',
                    'name': 'A_actor_ardelia_ui_overview_loop_01',
                    'duration': 2.5,
                },
                {
                    'file': '842706f070fa6ccb.bin',
                    'name': 'A_actor_ardelia_battle_attack_01',
                    'duration': 3.3667,
                },
            ]
            (in_dir / 'clips.json').write_text(json.dumps(wf_clips), encoding='utf-8')
            atk_voice = {
                'time': 0.12,
                'voice': {'languages': {'CN': [{'sounds': ['ea39e7b7cd7a2db5.m4a']}]}},
            }
            (in_dir / 'metadata.json').write_text(
                json.dumps(
                    {
                        'moves': {
                            'idles': {'relax': {'exit': 0.9, 'fade': 0.5}},
                            'bytes': {'ea39e7b7cd7a2db5.m4a': 48000},
                            'rows': [
                                {
                                    'id': 'attack',
                                    'key': 'attack1',
                                    'swing': 0,
                                    'parts': [
                                        {
                                            'clip': '842706f070fa6ccb.bin',
                                            'at': 0.0,
                                            'offset': 0.0,
                                            'speed': 1.0,
                                            'fade': 0.1,
                                            'length': 3.3667,
                                            'events': {'sounds': [atk_voice]},
                                        }
                                    ],
                                }
                            ],
                        }
                    }
                ),
                encoding='utf-8',
            )
            intro_voice = [
                {
                    'time': 0.0,
                    'delay': 0.0673,
                    'voice': {'languages': {'CN': [{'sounds': ['d155b212ee3123a8.m4a']}]}},
                }
            ]
            (ca_dir / 'sounds.json').write_text(
                json.dumps(
                    {
                        'clips': {'8b7f16d4f9858ecd.bin': intro_voice},
                        'bytes': {'d155b212ee3123a8.m4a': 70577},
                    }
                ),
                encoding='utf-8',
            )
            (ca_dir / 'tracks.json').write_text(
                json.dumps(
                    {
                        'clips': {
                            '8b7f16d4f9858ecd.bin': {
                                'versions': [{'file': '425a5f35e9dafaf5.m4a'}]
                            }
                        },
                        'rows': {
                            'attack1': {
                                'parts': {'0': {'versions': [{'file': 'aee26960f2e5f6f2.m4a'}]}}
                            }
                        },
                        'bytes': {
                            '425a5f35e9dafaf5.m4a': 159214,
                            'aee26960f2e5f6f2.m4a': 49343,
                        },
                    }
                ),
                encoding='utf-8',
            )

            local_clips = [
                clip(
                    'A_actor_ardelia_ui_overview_start_01_aa.glb',
                    11.5333,
                    name='A_actor_ardelia_ui_overview_start_01',
                ),
                clip(
                    'A_actor_ardelia_ui_overview_loop_01_bb.glb',
                    2.5,
                    name='A_actor_ardelia_ui_overview_loop_01',
                    loop=True,
                ),
                clip(
                    'A_actor_ardelia_battle_attack_01_cc.glb',
                    0.0,
                    name='A_actor_ardelia_battle_attack_01',
                ),
            ]
            fallback_moves = _build_local_moves(local_clips, 'ardelia')

            with mock.patch(
                'studio.viewer.warfarin_clips.http_get',
                side_effect=AssertionError('disk cache hit must not perform network I/O'),
            ):
                moves, sounds_manifest, tracks_manifest = resolve_local_motion_audio(
                    root,
                    root,
                    chr_key,
                    local_clips,
                    fallback_moves,
                )

            intro_glb = 'A_actor_ardelia_ui_overview_start_01_aa.glb'
            idle_glb = 'A_actor_ardelia_ui_overview_loop_01_bb.glb'
            atk_glb = 'A_actor_ardelia_battle_attack_01_cc.glb'

            # Missing local clip duration is backfilled from Warfarin metadata.
            self.assertAlmostEqual(local_clips[2]['duration'], 3.3667, places=4)
            self.assertEqual(sounds_manifest['clips'][intro_glb], intro_voice)
            self.assertEqual(
                tracks_manifest['clips'][intro_glb]['versions'][0]['file'],
                '425a5f35e9dafaf5.m4a',
            )

            menu = {
                'states': {
                    'Overview.FromOveview': {
                        'clip': intro_glb,
                        'exit': {'to': 'Overview.Idle', 'at': 10.7147, 'fade': 0.8628},
                    },
                    'Overview.Idle': {'clip': idle_glb},
                }
            }
            programs, groups = featured_motion(
                local_clips,
                menu,
                moves,
                {},
                {},
                sounds_manifest,
                tracks_manifest,
            )
            self.assertIn('@attack1', programs)
            self.assertEqual(programs['@attack1']['parts'][0]['file'], atk_glb)
            self.assertEqual(programs['@attack1']['parts'][0]['sounds'], [atk_voice])
            # Overview bytes include the 2 local clips (200) + track (159214) + CN voice (70577).
            self.assertEqual(groups[0]['items'][0]['bytes'], 200 + 159214 + 70577)

    def test_pure_offline_local_moves_keep_canonical_keys_without_clobbering_menu_skill(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            local_clips = [
                clip('ui_skill.glb', 2.0, name='A_actor_ardelia_ui_skill_loop', loop=True),
                clip('atk1.glb', 3.0, name='A_actor_ardelia_battle_attack_01'),
                clip('bskill.glb', 2.5, name='A_actor_ardelia_battle_normal_skill'),
                clip('ult.glb', 4.0, name='A_actor_ardelia_battle_skill_ult'),
            ]
            fallback_moves = _build_local_moves(local_clips, 'ardelia')
            with mock.patch(
                'studio.viewer.warfarin_clips.http_get',
                side_effect=urllib.error.URLError('offline'),
            ):
                moves, sounds_manifest, tracks_manifest = resolve_local_motion_audio(
                    root,
                    root,
                    'chr_0025_ardelia',
                    local_clips,
                    fallback_moves,
                )

            self.assertEqual(sounds_manifest['clips'], {})
            self.assertEqual(tracks_manifest['clips'], {})
            menu = {'states': {'Skill.FromOverview': {'clip': 'ui_skill.glb'}}}
            programs, _ = featured_motion(
                local_clips,
                menu,
                moves,
                {},
                {},
                sounds_manifest,
                tracks_manifest,
            )
            # Menu `@skill` (Talent) and battle `@normal_skill` remain distinct programs.
            self.assertEqual(programs['@skill']['parts'][0]['file'], 'ui_skill.glb')
            self.assertEqual(programs['@normal_skill']['parts'][0]['file'], 'bskill.glb')
            self.assertEqual(programs['@attack1']['parts'][0]['file'], 'atk1.glb')
            self.assertEqual(programs['@ultimate_skill']['parts'][0]['file'], 'ult.glb')

    def test_motion_asset_refreshes_stale_version_on_404(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cache = root / 'work' / 'cache' / 'animations' / 'warfarin'
            cache.mkdir(parents=True)
            (cache / 'studio_version.txt').write_text('0' * 32, encoding='utf-8')
            audio_name = '425a5f35e9dafaf5.m4a'

            def fake_http_get(url: str, timeout: int = 30) -> bytes:
                del timeout
                if '0' * 32 in url:
                    raise urllib.error.HTTPError(url, 404, 'Not Found', None, None)
                if 'studio.warfarin.wiki' in url:
                    return b'<html></html>'
                if FALLBACK_VERSION in url and url.endswith(audio_name):
                    return b'\x00\x00\x00\x1cftypM4A '
                raise AssertionError(f'unexpected url: {url}')

            with mock.patch('studio.viewer.warfarin_clips.http_get', side_effect=fake_http_get):
                dest = motion_asset(root, 'audio', audio_name)
                self.assertTrue(dest.is_file())
                self.assertEqual(dest.read_bytes(), b'\x00\x00\x00\x1cftypM4A ')


if __name__ == '__main__':
    unittest.main()
