"""Unit tests for user-facing viewer error translation (e.g. PermissionError)."""
import errno
from pathlib import Path
import unittest
from unittest import mock

from tests import _bootstrap  # noqa: F401
from studio.server.methods import viewer as viewer_methods
from studio.server.rpc import INVALID_PARAMS, JsonRpcError


class ViewerErrorTranslationTests(unittest.TestCase):
    def test_describe_package_translates_permission_error_to_invalid_params(self):
        fake_dir = Path('C:/Users/NEAL/AppData/Roaming/Endfield-Studio/data/inputs/eff-character-sources/chr_0021_whiten_postmodel.eff')
        fake_ini = str(fake_dir / 'mod.ini')
        err = PermissionError(errno.EACCES, 'Permission denied', fake_ini)
        with mock.patch.object(viewer_methods, '_describe_package_impl', side_effect=err):
            with self.assertRaises(JsonRpcError) as ctx:
                viewer_methods.describe_package(fake_dir)
        self.assertEqual(ctx.exception.code, INVALID_PARAMS)
        self.assertIn('mod.ini', ctx.exception.message)
        self.assertIn('--keep-elevated', ctx.exception.message)


if __name__ == '__main__':
    unittest.main()
