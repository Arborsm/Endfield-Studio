"""Unit tests for DeepSeek Platform browser SSO (PKCE), wallets, and dual-mode inference."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock
import urllib.error
import urllib.parse
import urllib.request

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from studio.ai import deepseek_account as ds
from studio.ai.catalog import load_ai_registry_state, load_user_ai_config, save_user_ai_config
from studio.ai.providers import LlmConfig, build_model_settings, build_pydantic_model
from studio.ai.secrets import set_provider_secret
from studio.ai.usage import fetch_deepseek_balance


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, msg, headers, fp)


class DeepSeekAccountSsoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        # Force deterministic local-vault fallback so tests never touch host OS keyring.
        self._kr_patch = mock.patch(
            'studio.ai.secrets._detect_os_keyring',
            return_value=(False, 'test.NullKeyring', 'NullKeyring'),
        )
        self._kr_patch.start()
        ds._MANAGER.invalidate_cache()
        ds._MANAGER._attempt = None
        ds._MANAGER._session_expired = False

    def tearDown(self):
        try:
            ds.cancel_deepseek_sign_in(data_root=self.root)
        except Exception:
            pass
        self._kr_patch.stop()
        self.tmp.cleanup()

    def test_pkce_loopback_sign_in_profile_wallets_and_sign_out(self):
        captured: dict[str, dict] = {}

        def fake_platform_request(url, *, method='GET', body=None, headers=None, token='', timeout=12.0):
            if url.endswith('/auth-api/v0/dsh/auth_init'):
                captured['init'] = dict(body or {})
                return {
                    'authorize_url': 'https://platform.deepseek.com/dsh/authorize?ticket=abc',
                    'authorize_id': 'auth-123',
                    'expires_in': 120,
                }
            if url.endswith('/auth-api/v0/dsh/auth_exchange'):
                captured['exchange'] = dict(body or {})
                return {
                    'token': 'dsh_live_token_xyz123456',
                    'authorized_url': 'https://platform.deepseek.com/dsh/authorized?ok=1',
                    'user': {
                        'id': 'u_9001',
                        'email': 'test@example.com',
                        'mobile': '138****8888',
                        'id_profile': {
                            'name': 'Arbor',
                            'picture': 'https://cdn.deepseek.com/avatar.png',
                        },
                    },
                }
            if url.endswith('/auth-api/v0/users/current'):
                self.assertEqual(token, 'dsh_live_token_xyz123456')
                return {
                    'id': 'u_9001',
                    'email': 'test@example.com',
                    'mobile': '138****8888',
                    'id_profile': {
                        'name': 'Arbor',
                        'picture': 'https://cdn.deepseek.com/avatar.png',
                    },
                }
            if url.endswith('/api/v0/users/get_user_summary'):
                self.assertEqual(token, 'dsh_live_token_xyz123456')
                return {
                    'normal_wallets': [{'currency': 'CNY', 'balance': '12.345'}],
                    'bonus_wallets': [
                        {'currency': 'CNY', 'balance': '0E-16'},
                        {'currency': 'CNY', 'balance': '5.50'},
                    ],
                }
            if url.endswith('/auth-api/v0/users/logout'):
                captured['logout'] = {'token': token}
                return {}
            raise AssertionError(f'unexpected url: {url}')

        with mock.patch.object(ds, '_platform_request', side_effect=fake_platform_request):
            snap = ds.start_deepseek_sign_in(
                data_root=self.root,
                locale='zh-CN',
                open_browser=False,
            )
            self.assertFalse(snap['signedIn'])
            self.assertEqual(snap['attempt']['phase'], 'waiting-browser')
            self.assertTrue(
                snap['attempt']['authorizeUrl'].startswith('https://platform.deepseek.com/dsh/authorize')
            )

            redirect_uri = captured['init']['redirect_uri']
            state = captured['init']['state']
            self.assertTrue(redirect_uri.startswith('http://127.0.0.1:'))
            self.assertTrue(redirect_uri.endswith('/oauth/callback'))

            opener = urllib.request.build_opener(_NoRedirect())

            # Bogus state must be refused with HTTP 400.
            with self.assertRaises(urllib.error.HTTPError) as ctx_bad:
                opener.open(f'{redirect_uri}?code=bad&state=wrong-state', timeout=5)
            self.assertEqual(ctx_bad.exception.code, 400)

            # Valid callback must exchange code and redirect 302 to /dsh/authorized?login_source=web.
            with self.assertRaises(urllib.error.HTTPError) as ctx_ok:
                opener.open(
                    f'{redirect_uri}?code=authcode_777&state={urllib.parse.quote(state)}',
                    timeout=10,
                )
            self.assertEqual(ctx_ok.exception.code, 302)
            loc = ctx_ok.exception.headers.get('Location', '')
            self.assertIn('/dsh/authorized', loc)
            self.assertIn('login_source=web', loc)

            # Wait briefly for background thread to mark attempt succeeded.
            deadline = time.time() + 5.0
            while time.time() < deadline:
                cur = ds.get_deepseek_account_status(data_root=self.root, fetch_details=False)
                if cur['signedIn'] and cur['attempt']['phase'] == 'succeeded':
                    break
                time.sleep(0.05)

            full = ds.get_deepseek_account_status(
                data_root=self.root,
                fetch_details=True,
                force_refresh=True,
            )
            self.assertTrue(full['signedIn'])
            self.assertEqual(full['profile']['id'], 'u_9001')
            self.assertEqual(full['profile']['name'], 'Arbor')
            self.assertEqual(full['profile']['contact'], '138****8888')
            self.assertEqual(full['profile']['avatarUrl'], 'https://cdn.deepseek.com/avatar.png')
            self.assertTrue(full['balance']['ok'])
            self.assertTrue(full['balance']['isAvailable'])
            self.assertEqual(full['balance']['balances'][0]['currency'], 'CNY')
            self.assertEqual(full['balance']['balances'][0]['toppedUpBalance'], '12.34')
            self.assertEqual(full['balance']['balances'][0]['grantedBalance'], '5.50')
            self.assertEqual(full['balance']['balances'][0]['totalBalance'], '17.84')

            # Unified fetch_deepseek_balance routes to account wallets when signed in without API key.
            bal_via_usage = fetch_deepseek_balance(data_root=self.root)
            self.assertTrue(bal_via_usage['ok'])
            self.assertEqual(bal_via_usage['balances'][0]['totalBalance'], '17.84')

            # Sign out clears local token immediately.
            after_out = ds.sign_out_deepseek_account(data_root=self.root)
            self.assertFalse(after_out['signedIn'])
            self.assertFalse(ds.has_deepseek_account_token(data_root=self.root))

    def test_unauthorized_clears_token_and_marks_session_expired(self):
        set_provider_secret('deepseek-account-token', 'dsh_stale_tok_999', data_root=self.root)
        self.assertTrue(ds.has_deepseek_account_token(data_root=self.root))

        with mock.patch.object(
            ds,
            '_platform_request',
            side_effect=ds.DeepSeekAccountUnauthorized('expired'),
        ):
            status = ds.get_deepseek_account_status(
                data_root=self.root,
                fetch_details=True,
                force_refresh=True,
            )
        self.assertFalse(status['signedIn'])
        self.assertTrue(status['sessionExpired'])
        self.assertFalse(ds.has_deepseek_account_token(data_root=self.root))

    def test_dual_mode_resolution_and_anthropic_wire_headers(self):
        set_provider_secret('deepseek-account-token', 'dsh_tok_live_abc', data_root=self.root)

        # Without API key, DeepSeek automatically selects account SSO mode & exposes built-in models.
        state = load_ai_registry_state({}, data_root=self.root)
        ds_prov = next(p for p in state['providers'] if p['id'] == 'deepseek')
        self.assertEqual(ds_prov['authMode'], 'account')
        self.assertTrue(ds_prov['accountSignedIn'])
        self.assertTrue(ds_prov['configured'])
        model_ids = {m['id'] for m in ds_prov['models']}
        self.assertIn('deepseek-flash', model_ids)
        self.assertIn('deepseek-v4-pro', model_ids)

        # LlmConfig resolves to Anthropic Messages with x-dsh-auth-token.
        cfg = LlmConfig(
            provider='deepseek',
            model='deepseek-flash',
            reasoning_effort='high',
        ).resolved(data_root=self.root)
        self.assertEqual(cfg.auth_mode, 'deepseek-account')
        self.assertEqual(cfg.protocol, 'anthropic-messages')
        self.assertEqual(cfg.base_url, ds.INFERENCE_BASE_URL)
        self.assertEqual(cfg.headers.get(ds.ACCOUNT_TOKEN_HEADER), 'dsh_tok_live_abc')

        # Anthropic Messages wire settings use output_config.effort (not OpenAI reasoning_effort).
        ms = build_model_settings(cfg, data_root=self.root)
        self.assertEqual(
            ms.get('extra_body'),
            {'thinking': {'type': 'enabled'}, 'output_config': {'effort': 'high'}},
        )

        # Pydantic AI AnthropicModel omits x-api-key and authorization and carries x-dsh-auth-token.
        model = build_pydantic_model(cfg, data_root=self.root)
        import anthropic

        req = model.client._build_request(
            anthropic._models.FinalRequestOptions(
                method='post',
                url='/v1/messages',
                json_data={'model': 'deepseek-flash', 'max_tokens': 16, 'messages': []},
            )
        )
        hdrs = {k.lower(): v for k, v in req.headers.items()}
        self.assertEqual(hdrs.get('x-dsh-auth-token'), 'dsh_tok_live_abc')
        self.assertNotIn('x-api-key', hdrs)
        self.assertNotIn('authorization', hdrs)

        # Explicitly switching back to API key mode uses standard DeepSeek Bearer path.
        set_provider_secret('deepseek', 'sk-manual-key-12345', data_root=self.root)
        ucfg = load_user_ai_config(self.root)
        ucfg['providers'].setdefault('deepseek', {})['authMode'] = 'api_key'
        save_user_ai_config(ucfg, self.root)

        cfg_key = LlmConfig(provider='deepseek', model='deepseek-chat').resolved(data_root=self.root)
        self.assertNotEqual(cfg_key.auth_mode, 'deepseek-account')
        self.assertEqual(cfg_key.protocol, 'deepseek')
        self.assertEqual(cfg_key.api_key, 'sk-manual-key-12345')

    def test_catalog_and_status_never_block_on_locked_os_keyring(self):
        # Populate disk metadata + non-secret DeepSeek cache from an earlier unlocked session.
        set_provider_secret('deepseek-account-token', 'dsh_cached_tok_1234', data_root=self.root)
        ds._save_account_cache(
            {
                'signedIn': True,
                'tokenMasked': 'dsh_••••1234',
                'tokenSource': 'keyring',
                'tokenDetail': 'Linux Secret Service',
                'profile': {
                    'id': 'u_cached',
                    'name': 'Arbor',
                    'contact': '132******76',
                    'avatarUrl': 'https://cdn.deepseek.com/a.png',
                },
                'balance': {
                    'ok': True,
                    'isAvailable': True,
                    'balances': [
                        {
                            'currency': 'CNY',
                            'totalBalance': '3.30',
                            'toppedUpBalance': '3.30',
                            'grantedBalance': '0.00',
                        }
                    ],
                    'fetchedAt': 1700000000,
                    'error': '',
                },
            },
            data_root=self.root,
        )
        # Simulate fresh app launch with in-memory cache empty and OS keyring locked.
        ds._MANAGER.invalidate_cache()

        with (
            mock.patch(
                'studio.ai.secrets._detect_os_keyring',
                return_value=(True, 'keyring.backends.SecretService.Keyring', 'Linux Secret Service'),
            ),
            mock.patch('studio.ai.secrets.is_os_keyring_locked', return_value=True),
            mock.patch('studio.ai.deepseek_account.is_os_keyring_locked', return_value=True),
            mock.patch('studio.ai.catalog.is_os_keyring_locked', return_value=True),
            mock.patch(
                'studio.ai.secrets.get_provider_secret',
                side_effect=AssertionError('keyring.get_password must not be called on initial UI render'),
            ),
        ):
            state = load_ai_registry_state({}, data_root=self.root)
            ds_prov = next(p for p in state['providers'] if p['id'] == 'deepseek')
            self.assertTrue(ds_prov['accountSignedIn'])
            self.assertTrue(ds_prov['configured'])
            self.assertEqual(ds_prov['authMode'], 'account')

            snap = ds.get_deepseek_account_status(
                data_root=self.root,
                fetch_details=True,
                force_refresh=False,
            )
            self.assertTrue(snap['signedIn'])
            self.assertTrue(snap['keyringLocked'])
            self.assertEqual(snap['profile']['name'], 'Arbor')
            self.assertEqual(snap['balance']['balances'][0]['totalBalance'], '3.30')


if __name__ == '__main__':
    unittest.main()
