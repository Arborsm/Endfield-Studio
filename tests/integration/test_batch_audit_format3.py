"""Unit tests for Format 3 batch package audit reporting."""
import json
import tempfile
import unittest
from pathlib import Path

from scripts.audit.batch_audit_packages import find_packages, static_ini_scan


class BatchAuditFormatTests(unittest.TestCase):
    def test_manifest_and_format3_package_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            package = root / 'sample'
            for item in ['mod.ini', 'meshes/a.effres', 'materials/b.effres', 'textures/c.dds', 'preview.png']:
                path = package / item
                path.parent.mkdir(exist_ok=True, parents=True)
                path.touch()
            manifest = root / 'selection.json'
            manifest.write_text(json.dumps(['sample']), encoding='utf-8')
            self.assertEqual(find_packages(manifest), [package.resolve()])
            counts = static_ini_scan(package)
            self.assertEqual([counts[k] for k in ('mesh_files', 'mat_files', 'tex_files')], [1, 1, 1])
