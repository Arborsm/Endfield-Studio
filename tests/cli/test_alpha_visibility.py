import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from studio.pipeline.material_visibility import check_alpha_visibility


class AlphaVisibilityTests(unittest.TestCase):
    def test_sample_actual_uv_and_inherit_only_unedited_properties(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'materials').mkdir()
            (root / 'materials/base.mat').write_text(
                'format=EFFMAT\nfloat._EnableAlphaTest=1\nfloat._AlphaClipThreshold=0.4\n')
            edit = 'format=EFFMAT\nsource=base.mat\noverrides=true\n'
            (root / 'edit.mat').write_text(edit)
            image = Image.new('RGBA', (2, 2), (255, 255, 255, 255))
            image.putpixel((0, 0), (0, 0, 0, 90))
            image.save(root / 'map.png')
            uv = np.array([[0., 0.], [.2, .1], [.1, .3]])
            export = {
                'ini': {'sections': {'M': {'path': 'edit.mat', 'texture._BaseMap': 'T'},
                                     'T': {'dds': 'map.png'}}},
                'parts': [{'part': 'P', 'material': 'M'}],
                'meshes': [{'part': 'P', 'indices': np.arange(3), 'uv0': uv}],
            }
            report = check_alpha_visibility(root, export, root)
            self.assertEqual(report['status'], 'warn')
            self.assertEqual(report['near_total_clip'][0]['max_u8'], 90)
            uv[:, 1] += .6
            self.assertEqual(check_alpha_visibility(root, export, root)['status'], 'ok')
            uv[:, 1] -= .6
            (root / 'edit.mat').write_text(edit + 'float._EnableAlphaTest=0\n')
            self.assertEqual(check_alpha_visibility(root, export, root)['status'], 'skip')
