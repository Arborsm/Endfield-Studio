"""Unit tests for 3D viewer blend-shape variable bindings."""
import tempfile
import unittest
from pathlib import Path

from studio.server.methods.viewer import describe_package


class ViewerShapeBindingTests(unittest.TestCase):
    def test_format3_control_drives_two_parts_with_different_channel_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp)
            (package / 'mod.ini').write_text(
                '[Mod]\nformat=3\nid=test\n'
                '[Control1]\nvariable=$size\nlabel=Size\nmin=-1\nmax=2\n'
                '[PartBody]\nmesh=MeshBody\nshape.BodySize=$size\n'
                '[PartCloth]\nmesh=MeshCloth\nshape.ClothSize=$size\n',
                encoding='utf-8',
            )
            model = describe_package(package)
        self.assertEqual(model['shapeControls'], [
            dict(section='Control1', variable='$size', label='Size', min='-1', max='2')
        ])
        self.assertEqual(model['parts']['Body']['shapeBindings'], {'BodySize': '$size'})
        self.assertEqual(model['parts']['Cloth']['shapeBindings'], {'ClothSize': '$size'})
