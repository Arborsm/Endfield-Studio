"""Offline AST contract tests between Studio's Blender hooks and upstream EFF_Blender."""
from __future__ import annotations

from pathlib import Path
import shutil
import tempfile
import unittest

import _bootstrap  # noqa: F401
from scripts.check_eff_addon_contract import (
    check_addon_dir,
    check_submodule_revision,
)

ROOT = Path(__file__).resolve().parents[1]
SUBMODULE = ROOT / 'reference' / 'upstream' / 'EFF-blender'


class EffAddonContractTests(unittest.TestCase):
    def test_submodule_revision_matches_pinned_constant(self):
        if not (SUBMODULE / 'eiem_native_export.py').is_file():
            self.skipTest('reference/upstream/EFF-blender submodule is not checked out')
        errors = check_submodule_revision(ROOT)
        self.assertEqual(errors, [], '\n'.join(errors))

    def test_studio_hooks_match_upstream_eff_blender_signatures(self):
        if not (SUBMODULE / 'eiem_native_export.py').is_file():
            self.skipTest('reference/upstream/EFF-blender submodule is not checked out')
        errors = check_addon_dir(SUBMODULE, ROOT)
        self.assertEqual(errors, [], '\n'.join(errors))

    def test_contract_checker_detects_new_upstream_parameter_regression(self):
        """Guard self-test: proves a #18-style extra upstream arg is caught immediately."""
        if not (SUBMODULE / 'eiem_native_export.py').is_file():
            self.skipTest('reference/upstream/EFF-blender submodule is not checked out')
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp)
            shutil.copy2(SUBMODULE / 'eiem_native_export.py', fake / 'eiem_native_export.py')
            shutil.copy2(SUBMODULE / 'eiem_blender_addon.py', fake / 'eiem_blender_addon.py')

            # Simulate upstream adding a 3rd positional arg to inherited_source_material_slot.
            native_text = (fake / 'eiem_native_export.py').read_text(encoding='utf-8-sig')
            mutated = native_text.replace(
                'def inherited_source_material_slot(author_slot, matched_slot=None):',
                'def inherited_source_material_slot(author_slot, matched_slot=None, extra_ctx=None):',
                1,
            )
            self.assertNotEqual(native_text, mutated)
            (fake / 'eiem_native_export.py').write_text(mutated, encoding='utf-8')

            errors = check_addon_dir(fake, ROOT)
            self.assertTrue(
                any('inherited_source_material_slot' in e for e in errors),
                f'Expected signature mismatch error, got: {errors}',
            )


if __name__ == '__main__':
    unittest.main()
