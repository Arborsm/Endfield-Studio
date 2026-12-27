"""Unit tests for Studio backend translation lookup and fallback behavior."""
import os
import unittest
from unittest.mock import patch

from tests import _bootstrap  # noqa: F401
from studio.i18n.manager import normalize_language, resolve_language, tr


class I18nTests(unittest.TestCase):
    def test_normalize_language(self):
        self.assertEqual(normalize_language('zh_CN'), 'zh-CN')
        self.assertEqual(normalize_language('en-US'), 'en-US')
        self.assertEqual(normalize_language('auto'), 'system')

    def test_translate_and_fallback(self):
        self.assertEqual(tr('common.cancel', language='en-US'), 'Cancel')
        self.assertEqual(tr('common.cancel', language='zh-CN'), '取消')
        self.assertEqual(tr('missing.test.key', language='en-US'), 'missing.test.key')

    def test_plural_selection(self):
        self.assertEqual(tr('workspace.convert.finished', language='en-US', count=1), 'Conversion finished (1 mod)')
        self.assertEqual(tr('workspace.convert.finished', language='en-US', count=3), 'Conversion finished (3 mods)')

    def test_explicit_environment_overrides_configured_language(self):
        with patch.dict(os.environ, {'EFMI2EFF_LANG': 'en-US'}):
            self.assertEqual(resolve_language('zh-CN'), 'en-US')

if __name__ == '__main__':
    unittest.main()
