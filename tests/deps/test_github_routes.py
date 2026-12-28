import io
import json
import unittest
from unittest.mock import Mock, patch

from studio.core import update_checker as updates
from studio.deps import github_routes as routes


class GitHubRoutesTest(unittest.TestCase):
    def test_healthy_direct_does_not_contact_proxies(self):
        fetch = Mock(return_value={'tag': 'v1'})
        self.assertEqual(routes.query_release(fetch)['tag'], 'v1')
        fetch.assert_called_once_with('')

    def test_invalid_direct_and_wrong_mirror_repo_cannot_win(self):
        def serve(request, timeout):
            if request.full_url.startswith('https://api.github.com'):
                return io.BytesIO(b'<html>blocked</html>')
            repo = 'other/repo' if request.full_url.startswith(routes.PREFIXES[0]) else updates.GITHUB_REPO
            return io.BytesIO(json.dumps({
                'tag_name': 'v3.0.0',
                'html_url': f'https://github.com/{repo}/releases/tag/v3.0.0',
                'assets': [{'name': 'installer.exe', 'browser_download_url': 'https://example.org/a'}],
                'body': 'untrusted',
            }).encode())

        with patch('urllib.request.urlopen', side_effect=serve):
            result = updates._fetch_latest_github_release(updates.GITHUB_REPO)
        self.assertEqual(result['source'], routes.PREFIXES[1])
        self.assertEqual(result['tag'], 'v3.0.0')
        self.assertEqual(result['assets'], [])
        self.assertEqual(result['notes'], '')

    def test_installer_fallback_requires_digest_and_public_url(self):
        url = 'https://github.com/org/repo/releases/download/v1/setup.exe'
        digest = '1' * 64
        self.assertEqual(routes.asset_mirrors(url + '?token=secret', digest), [])
        self.assertEqual(routes.asset_mirrors(url, ''), [])
        with patch('urllib.request.urlopen', side_effect=[TimeoutError(), io.BytesIO(b'ok')]) as send:
            with routes.open_installer(url, 'test', digest) as response:
                self.assertEqual(response.read(), b'ok')
            self.assertEqual(send.call_args.args[0].full_url, routes.PREFIXES[0] + url)
