from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from studio.textures.atlas import _resolve, extract_sprite, texture_source


class AtlasExtraction(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.sheet = self.root/'texture.png'
        source = Image.new('RGBA', (8, 8), 'magenta')
        self.tile = Image.new('RGBA', (3, 2), 'red')
        self.tile.putpixel((0, 0), (0, 255, 0, 255))
        self.tile.putpixel((2, 1), (0, 0, 255, 255))
        source.paste(self.tile, (2, 1))
        source.save(self.sheet)
        self.data = Obj(settingsRaw=Obj(packed=1, packingRotation=0, packingMode='Rectangle'),
                        textureRect=Obj(x=2, y=5, width=3, height=2), downscaleMultiplier=1,
                        textureRectOffset=Obj(X=1, Y=2))
        self.sprite = Obj(m_Rect=Obj(x=0, y=0, width=6, height=7), m_Pivot=Obj(X=.5,Y=.5),
                          m_PixelsToUnits=100, m_Border=Obj(X=0,Y=0,Z=0,W=0),m_RD=self.data)

    def test_packed_orientation_offset_and_neighbors(self):
        for rotation, op in enumerate([None,Image.Transpose.FLIP_LEFT_RIGHT,Image.Transpose.FLIP_TOP_BOTTOM,
                                       Image.Transpose.ROTATE_180,Image.Transpose.ROTATE_270]):
            with self.subTest(rotation=rotation):
                self.data.settingsRaw.packingRotation = rotation
                image = extract_sprite(self.sheet,self.sprite,self.data,dict(textureHeight=8),None)
                tile = self.tile if op is None else self.tile.transpose(op)
                expected = Image.new('RGBA',(6,7))
                expected.paste(tile,(1,7-2-tile.height))
                self.assertEqual(image.tobytes(), expected.tobytes())

    def test_logical_rect_preserves_pixels_outside_fractional_mesh(self):
        self.data.settingsRaw.packed = 0
        self.sprite.m_Rect = Obj(x=2,y=5,width=3,height=2)
        self.data.textureRect = Obj(x=2.9,y=5,width=2.1,height=1.4)
        image = extract_sprite(self.sheet,self.sprite,self.data,dict(textureHeight=8),None)
        self.assertEqual(image.tobytes(), self.tile.tobytes())

    def test_unknown_transform_needs_explicit_region(self):
        self.data.settingsRaw.packingRotation = 8
        row = dict(textureHeight=8)
        with self.assertRaises(ValueError):
            extract_sprite(self.sheet,self.sprite,self.data,row,None)
        manual = dict(rect=[2,1,3,2],offset=[1,3])
        image = extract_sprite(self.sheet,self.sprite,self.data,row,None,manual)
        self.assertEqual(image.getbbox(),(1,3,4,5))
        self.assertTrue(row['atlasRegion']['manual'])
        with self.assertRaises(ValueError):
            extract_sprite(self.sheet,self.sprite,self.data,row,None,dict(rect=[0,0,8,8]))

    def test_atlas_key_and_external_cab_are_both_required(self):
        exporter = Mock()
        managers = [Mock() for _ in range(3)]
        exporter.load_bundle.side_effect = managers
        cab1, cab2 = 'CAB-'+'a'*32, 'CAB-'+'b'*32
        def ptr(pid):
            return Obj(m_PathID=pid, m_FileID=1, TryGet=lambda:(False,None))
        self.sprite.assetsFile = Obj(m_Externals=[Obj(fileName=cab1)])
        self.sprite.m_SpriteAtlas = ptr(2)
        self.sprite.m_RenderDataKey = 'correct'
        self.data.texture, self.data.alphaTexture = ptr(3), None
        class Map(dict):
            ContainsKey = dict.__contains__
        atlas = Obj(assetsFile=Obj(fileName=cab1,m_Externals=[Obj(fileName=cab2)]),
                    m_RenderDataMap=Map(wrong=object(),correct=self.data))
        texture = Obj(assetsFile=Obj(fileName=cab2))
        exporter.find_objects.side_effect = [[self.sprite],[atlas],[atlas,texture]]
        with patch('studio.textures.atlas.lookup_cab_bundles', return_value={cab1:'atlas',cab2:'sheet'}):
            with texture_source(exporter,None,dict(kind='Sprite',pathId='1',bundle='sprite')) as result:
                self.assertEqual(result,(self.sprite,texture,self.data))
                self.assertFalse(any(m.Clear.called for m in managers))
            for manager in managers:
                manager.Clear.assert_called_once()
            exporter.load_bundle.side_effect = [Mock()]
            exporter.find_objects.side_effect = [[texture, texture]]
            with ExitStack() as stack, self.assertRaises(ValueError):
                _resolve(atlas,ptr(3),'Texture2D',exporter,None,stack)
