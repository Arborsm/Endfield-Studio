"""Regression tests for component -> official mesh index-count matching."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from tests import _bootstrap  # noqa: F401
from scripts.generate.build_character_fingerprints import sync_fingerprints
from studio.core.characters import _load_static_fingerprints
from studio.pipeline.blender.bone_slots import _match_mesh
from studio.pipeline.blender.bone_slots import match_components
from studio.pipeline.efmi.boss_palettes import index_hash


def mesh(name, index_count, lod=0):
    return {
        'file': f'{name}.mesh',
        'name': name,
        'lod': lod,
        'index_count': index_count,
        'submeshes': [(0, 0, index_count, 0, 0, 0)],
    }


class MatchMeshTests(unittest.TestCase):
    def test_count_collision_uses_native_ib_before_lod_preference(self):
        from studio.cli.analyze import official_matches, lod_tier_duplicate_components
        cloth = dict(mesh('cloth_lod0', 3), indices=[0, 1, 2])
        low = dict(mesh('body_lod1', 3, 1), indices=[2, 1, 0])
        meshes = [cloth, low, mesh('body_lod0', 12)]
        comp = SimpleNamespace(hash=index_hash(low['indices']).upper(), match_index_count=3)
        parsed = SimpleNamespace(components={1: SimpleNamespace(match_index_count=12), 5: comp}, sections={})
        matches = official_matches(parsed, meshes)
        self.assertIs(matches[5][0], low)
        self.assertEqual(lod_tier_duplicate_components(parsed, matches), {5: 0})
        comp.hash = 'deadbeef'
        self.assertIs(official_matches(parsed, meshes)[5][0], cloth)
        profile = {'supplement': {'slot_map': {'component_targets': {'5': {'official_mesh': low['name']}}}}}
        forced = official_matches(parsed, meshes, profile=profile)
        self.assertEqual(lod_tier_duplicate_components(parsed, forced), {5: 0})

    def test_hash_only_prefers_finest_same_family_but_rejects_collision(self):
        digest = index_hash([0, 1, 2])
        comp = SimpleNamespace(hash=digest.upper(), match_index_count=None)
        high = dict(mesh('face_lod0', 3), indices=[0, 1, 2])
        low = dict(mesh('face_lod1', 3, 1), indices=[0, 1, 2])
        other = dict(mesh('eye_lod0', 3), indices=[0, 1, 2])
        self.assertEqual(match_components({5: comp}, [low, high])[5], (high, None, 0))
        self.assertIsNone(match_components({5: comp}, [high, other])[5][0])
        self.assertIsNone(_match_mesh(SimpleNamespace(match_index_count=None), [high])[0])

    def test_legacy_hash_requires_current_prefab_and_live_ib(self):
        comp = SimpleNamespace(hash='6ec0fbe0', match_index_count=None)
        cloth = dict(mesh('cloth_lod0', 102882), index_hash='aed09102')
        body = dict(mesh('body_lod0', 17037), index_hash='52ebe5f7')
        package = Path('chr_0016_laevat_postmodel.eff')

        def resolve(*meshes, source=package):
            return match_components({9: comp}, list(meshes), pkg_dir=source)[9][0]

        self.assertIs(resolve(body, cloth), cloth)
        self.assertIsNone(resolve(body))
        self.assertIsNone(resolve(cloth, source=Path('other.eff')))
        live = dict(mesh('legacy_lod0', 102927), index_hash=comp.hash)
        self.assertIs(resolve(cloth, live), live)
        comp.match_index_count = 17037
        self.assertIs(resolve(body, cloth, live), body)

    def test_sync_retains_verified_aliases_for_detection(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = root / 'inputs/eff-character-sources/chr_test_postmodel.eff'
            (source / 'source').mkdir(parents=True)
            (source / 'mod.ini').touch()
            (source / 'source/manifest.json').write_text(json.dumps({
                'meshes': [{'name': 'body_lod0', 'ibHash': '11223344', 'indexCount': 321}],
            }))
            config = root / 'config/character_fingerprints.json'
            config.parent.mkdir()
            config.write_text(json.dumps({'characters': {'chr_test': {
                'ib_hash_aliases': {'aabbccdd': '11223344', 'deadbeef': '00000000'},
            }}}))
            sync_fingerprints(root, config)
            fingerprints, aliases = _load_static_fingerprints(root)
            self.assertEqual(aliases['chr_test'], {'aabbccdd': '11223344'})
            hashes, counts = fingerprints['chr_test']
            self.assertEqual(hashes, {'11223344', 'aabbccdd'})
            self.assertEqual(counts, {321})

    def test_exact_index_count_still_wins(self):
        body = mesh('body_01_lod0', 17037)
        comp = SimpleNamespace(match_index_count=17037)
        matched, _sub, slot = _match_mesh(comp, [body, mesh('cloth_01_lod0', 102882)])
        self.assertIs(matched, body)
        self.assertEqual(slot, 0)

    def test_near_index_count_matches_laevatain_maid_components(self):
        # EFMI maid components carry a few extra indices:
        # 102927 -> cloth_01 102882, 17337 -> body_01 17037, 61923 -> cloth_02 61935
        body = mesh('body_01_lod0', 17037)
        cloth1 = mesh('cloth_01_lod0', 102882)
        cloth2 = mesh('cloth_02_lod0', 61935)
        meshes = [body, cloth1, cloth2]
        for count, expected in ((102927, cloth1), (17337, body), (61923, cloth2)):
            matched, _sub, _slot = _match_mesh(
                SimpleNamespace(match_index_count=count), meshes
            )
            self.assertIs(matched, expected, count)

    def test_count_far_outside_tolerance_is_unmapped(self):
        body = mesh('body_01_lod0', 17037)
        matched, _sub, _slot = _match_mesh(
            SimpleNamespace(match_index_count=40000), [body]
        )
        self.assertIsNone(matched)


if __name__ == '__main__':
    unittest.main()
