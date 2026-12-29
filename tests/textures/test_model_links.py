import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

from studio.server.context import ServerContext
from studio.server.methods import build_registry
from studio.textures.packages import install, prepare


class ModelLinks(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.game = self.root/'game'
        self.plugin = self.game/'plugin'
        self.plugin.mkdir(parents=True)
        (self.game/'Endfield.exe').touch()
        self.ctx = ServerContext(Path.cwd(), self.root, io.BytesIO())
        self.ctx.merge_settings(dict(game_dir=str(self.game)))
        self.registry = build_registry()
        Image.new('RGBA',(4,4)).save(self.root/'frame.png')
        rule = dict(id='menu', type='Sprite', scope='resource', all=1, name='menu', width=4, height=4,
                    frames=[dict(id='a', source='frame.png')])
        prepare(self.root, dict(id='card', name='Card', rules=[rule]), self.root/'stage')
        install(self.plugin, self.root/'stage')
        self.model = self.plugin/'mod_library/hero/mod.ini.off'
        self.model.parent.mkdir(parents=True)
        self.model.write_text('[Mod]\nname=Hero\n')
        self.call('textures.package',id='card',model='hero')
        self.record = self.plugin/'ui_texture_state/links/card.json'

    def call(self, method, **params):
        return self.registry[method](self.ctx, params)

    def test_library_and_texture_toggle_then_unlink(self):
        info = self.call('textures.list')['packages'][0]
        self.assertEqual(info['linkedModel'], 'hero')
        self.assertFalse(json.loads(self.record.read_text())['modelEnabled'])
        activated = self.call('library.activate',folder='hero',inMods=False)
        self.assertFalse(activated['linkedTexture']['disabled'])
        self.assertTrue((self.plugin/'mods/hero/mod.ini').exists())
        disabled = self.call('library.deactivate',folder='hero',inMods=True)
        self.assertTrue(disabled['linkedTexture']['disabled'])
        self.assertTrue((self.plugin/'disabled_mods/.textures/card/texture.ini').exists())
        entries = disabled['scan']['entries']
        self.assertEqual([item['folder_name'] for item in entries], ['hero'])
        self.assertFalse(entries[0]['active'])
        self.call('textures.package',id='card',enabled=True)
        self.assertTrue((self.plugin/'mods/hero/mod.ini').exists())
        self.call('textures.package',id='card',enabled=False)
        self.call('textures.package',id='card',model='')
        self.call('library.activate',folder='hero',inMods=False)
        self.assertTrue((self.plugin/'mods/hero/mod.ini').exists())
        self.assertTrue((self.plugin/'disabled_mods/.textures/card/texture.ini').exists())
        self.assertFalse(self.record.exists())

    def test_failed_relation_write_restores_both_and_old_archive_ini(self):
        old = self.record.read_bytes()
        with patch('studio.textures.packages.write_json',side_effect=PermissionError('busy')):
            with self.assertRaises(PermissionError):
                self.call('library.activate',folder='hero',inMods=False)
        self.assertTrue(self.model.exists())
        self.assertEqual(old,self.record.read_bytes())
        self.call('library.activate',folder='hero',inMods=False)
        old = self.record.read_bytes()
        with patch('studio.textures.packages.write_json',side_effect=PermissionError('busy')):
            with self.assertRaises(PermissionError):
                self.call('library.deactivate',folder='hero',inMods=True)
        self.assertTrue((self.plugin/'mods/hero/mod.ini').exists())
        self.assertTrue((self.plugin/'mods/.textures/card/texture.ini').exists())
        self.assertEqual(old,self.record.read_bytes())

    def test_exclusive_activation_does_not_evict_a_peer_from_either_page(self):
        from studio.server.rpc import JsonRpcError
        peer = self.plugin/'mods/peer/mod.ini'
        peer.parent.mkdir(parents=True)
        peer.write_text('[Mod]\nname=Peer\n')
        self.call('textures.package', id='card', enabled=False)
        with patch('studio.core.mod_library.scanner.match_package_character', return_value=('hero','Hero',0)):
            with self.assertRaisesRegex(ValueError, 'peer'):
                self.call('library.activate', folder='hero', inMods=False, exclusive=True)
            with self.assertRaisesRegex(JsonRpcError, 'peer'):
                self.call('textures.package', id='card', enabled=True)
        self.assertTrue(peer.exists())
        self.assertTrue((self.plugin/'disabled_mods/hero/mod.ini.off').exists())
        self.assertTrue((self.plugin/'disabled_mods/.textures/card/texture.ini').exists())

    def test_delete_requires_unlink_and_corrupt_records_do_not_hide_packages(self):
        from studio.server.rpc import JsonRpcError
        for permanent in (True, False):
            with self.assertRaisesRegex(JsonRpcError, '解除贴图联动'):
                self.call('library.delete', folder='hero', inMods=False, confirm=True, permanent=permanent)
            self.assertTrue(self.model.exists())
        self.record.write_text('{')
        result = self.call('textures.list')
        self.assertIn('card.json',result['linkErrors'][0])
        self.assertEqual(result['packages'][0]['id'],'card')
        self.call('textures.package', id='card', model='')
        self.assertFalse(self.record.exists())
