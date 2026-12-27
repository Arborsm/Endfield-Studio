"""DeepSeek Platform browser SSO (PKCE) & account profile/wallet client.

Implements the MIT-licensed DeepSeek Harness (``@deepseek-ai/dsh-deepseek-account``)
PKCE loopback browser sign-in protocol natively in Python:

1. ``POST https://platform.deepseek.com/auth-api/v0/dsh/auth_init``
2. System browser approval on ``https://platform.deepseek.com/dsh/authorize``
3. Ephemeral loopback callback ``http://127.0.0.1:<port>/oauth/callback``
4. ``POST https://platform.deepseek.com/auth-api/v0/dsh/auth_exchange``
5. Token persisted in the OS native keyring via :mod:`studio.ai.secrets`
6. Profile (``/auth-api/v0/users/current``), recharge + bonus wallets
   (``/api/v0/users/get_user_summary``), model catalog (``/models``), and
   Anthropic Messages inference (``https://api.deepseek.com/anthropic``)
   authenticated via ``x-dsh-auth-token``.
"""
from __future__ import annotations

import base64
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_UP
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import platform as py_platform
import secrets
import sys
import threading
import time
from typing import Any
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser

from studio.ai.secrets import (
    delete_provider_secret,
    get_provider_secret,
    get_provider_secret_metadata,
    is_os_keyring_locked,
    mask_secret,
    set_provider_secret,
)
from studio.paths import data_root as default_data_root
from studio.paths import Work

__all__ = [
    'ACCOUNT_TOKEN_HEADER',
    'DSH_CLIENT_VERSION',
    'INFERENCE_BASE_URL',
    'INFERENCE_ORIGIN',
    'PLATFORM_ORIGIN',
    'DeepSeekAccountError',
    'DeepSeekAccountUnauthorized',
    'cancel_deepseek_sign_in',
    'clear_deepseek_account_token',
    'fetch_deepseek_account_models',
    'get_deepseek_account_balance',
    'get_deepseek_account_profile',
    'get_deepseek_account_status',
    'get_deepseek_account_token',
    'has_deepseek_account_cached',
    'has_deepseek_account_token',
    'inference_auth_headers',
    'platform_client_headers',
    'sign_out_deepseek_account',
    'start_deepseek_sign_in',
]

PLATFORM_ORIGIN = 'https://platform.deepseek.com'
INFERENCE_ORIGIN = 'https://api.deepseek.com'
INFERENCE_BASE_URL = 'https://api.deepseek.com/anthropic'
ACCOUNT_TOKEN_HEADER = 'x-dsh-auth-token'
DSH_CLIENT_VERSION = '0.4.0'

_TOKEN_SECRET_ID = 'deepseek-account-token'
_DEVICE_SECRET_ID = 'deepseek-account-device'
_MAX_BODY_BYTES = 256 * 1024
_DEFAULT_ATTEMPT_TIMEOUT_S = 300.0
_REQUEST_TIMEOUT_S = 12.0

#: Built-in fallback catalog for DeepSeek Account route (mirrors dsh-llm-deepseek-account).
ACCOUNT_BUILTIN_MODELS: tuple[dict[str, Any], ...] = (
    {
        'id': 'deepseek-flash',
        'name': 'DeepSeek-V4.1-Flash',
        'description': 'DeepSeek V4.1 Flash (1M context, vision + adaptive reasoning)',
        'contextWindow': 1_048_576,
        'maxOutput': 65_536,
        'reasoning': True,
        'toolCall': True,
        'vision': True,
        'source': 'deepseek-account',
    },
    {
        'id': 'deepseek-v4-pro',
        'name': 'DeepSeek-V4-Pro',
        'description': 'DeepSeek V4 Pro (1M context, adaptive reasoning)',
        'contextWindow': 1_048_576,
        'maxOutput': 65_536,
        'reasoning': True,
        'toolCall': True,
        'vision': False,
        'source': 'deepseek-account',
    },
)


class DeepSeekAccountError(RuntimeError):
    """Structured error carrying a safe machine-readable code."""

    def __init__(self, code: str, message: str = '') -> None:
        self.code = code
        super().__init__(message or f'deepseek account error: {code}')


class DeepSeekAccountUnauthorized(DeepSeekAccountError):
    """Raised when DeepSeek Platform rejects the stored account token (401 / 40003)."""

    def __init__(self, message: str = 'DeepSeek account session expired') -> None:
        super().__init__('expired', message)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, f'Redirect blocked ({code})', headers, fp)


_NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirectHandler())


def _desktop_platform() -> str:
    if sys.platform == 'win32':
        return 'desktop-win'
    if sys.platform == 'darwin':
        return 'desktop-mac'
    return 'desktop-linux'


def _wire_locale(locale: str | None) -> str:
    raw = str(locale or '').strip().lower()
    if raw.startswith('en'):
        return 'en_US'
    return 'zh_CN'


def _utc_offset_seconds() -> int:
    try:
        offset = datetime.now().astimezone().utcoffset()
        return int(offset.total_seconds()) if offset is not None else 28800
    except Exception:
        return 28800


def _device_model() -> str:
    plat = {'win32': 'win32', 'darwin': 'darwin'}.get(sys.platform, 'linux')
    mach = (py_platform.machine() or 'x64').lower()
    if mach in ('x86_64', 'amd64'):
        arch = 'x64'
    elif mach in ('aarch64', 'arm64'):
        arch = 'arm64'
    else:
        arch = mach
    return f'{plat}-{arch}'


def _device_os_version() -> str:
    plat = {'win32': 'win32', 'darwin': 'darwin'}.get(sys.platform, 'linux')
    return f'{plat} {py_platform.release()}'


def platform_client_headers(locale: str | None = 'zh_CN') -> dict[str, str]:
    """Build the five Platform client identity headers expected by DeepSeek Platform."""
    return {
        'x-client-bundle-id': '',
        'x-client-platform': _desktop_platform(),
        'x-client-version': DSH_CLIENT_VERSION,
        'x-client-locale': _wire_locale(locale),
        'x-client-timezone-offset': str(_utc_offset_seconds()),
        'Accept': 'application/json',
        'User-Agent': f'deepseek-harness/{DSH_CLIENT_VERSION} Endfield-Studio',
    }


def inference_auth_headers(token: str) -> dict[str, str]:
    """Build headers for DeepSeek account-authenticated inference and ``/models`` requests."""
    return {
        ACCOUNT_TOKEN_HEADER: token,
        'x-client-platform': _desktop_platform(),
        'x-client-version': DSH_CLIENT_VERSION,
    }


def _validate_browser_url(raw_url: str, expected_path: str, origin: str = PLATFORM_ORIGIN) -> str:
    parsed = urllib.parse.urlsplit(str(raw_url or '').strip())
    want = urllib.parse.urlsplit(origin)
    if (
        parsed.scheme != want.scheme
        or parsed.netloc != want.netloc
        or parsed.path != expected_path
        or parsed.username
        or parsed.password
        or parsed.fragment
    ):
        raise DeepSeekAccountError('protocol', f'Unexpected browser URL for {expected_path}')
    return urllib.parse.urlunsplit(parsed)


def _platform_request(
    url: str,
    *,
    method: str = 'GET',
    body: Mapping[str, Any] | None = None,
    headers: Mapping[str, str] | None = None,
    token: str = '',
    timeout: float = _REQUEST_TIMEOUT_S,
) -> Any:
    """Execute one bounded Platform API request and unwrap ``{code:0, data:{biz_code:0, biz_data}}``."""
    req_headers = dict(headers or {})
    data: bytes | None = None
    if token:
        req_headers[ACCOUNT_TOKEN_HEADER] = token
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode('utf-8')
        req_headers['Content-Type'] = 'application/json'

    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with _NO_REDIRECT_OPENER.open(req, timeout=timeout) as resp:
            raw = resp.read(_MAX_BODY_BYTES + 1)
            if len(raw) > _MAX_BODY_BYTES:
                raise DeepSeekAccountError('protocol', 'Platform response exceeded size limit')
            payload = json.loads(raw.decode('utf-8'))
    except urllib.error.HTTPError as exc:
        if exc.code == 401 and token:
            raise DeepSeekAccountUnauthorized('DeepSeek account token rejected (HTTP 401)') from exc
        raise DeepSeekAccountError('network', f'Platform HTTP {exc.code}') from exc
    except DeepSeekAccountError:
        raise
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise DeepSeekAccountError('no-response', f'Unable to reach DeepSeek Platform: {exc}') from exc
    except (ValueError, UnicodeDecodeError) as exc:
        raise DeepSeekAccountError('protocol', f'Invalid Platform JSON response: {exc}') from exc

    if not isinstance(payload, dict):
        raise DeepSeekAccountError('protocol', 'Platform response is not a JSON object')
    code = payload.get('code')
    if code == 40003 and token:
        raise DeepSeekAccountUnauthorized('DeepSeek account token expired (code 40003)')
    if code != 0:
        msg = str(payload.get('msg') or payload.get('message') or f'code={code}')
        raise DeepSeekAccountError('protocol', f'Platform error ({msg})')
    inner = payload.get('data')
    if not isinstance(inner, dict):
        raise DeepSeekAccountError('protocol', 'Platform response missing data envelope')
    biz_code = inner.get('biz_code')
    if biz_code != 0:
        biz_msg = str(inner.get('biz_msg') or f'biz_code={biz_code}')
        raise DeepSeekAccountError('protocol', f'DeepSeek Platform refused request ({biz_msg})')
    return inner.get('biz_data')


def _project_profile(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise DeepSeekAccountError('protocol', 'Invalid user profile payload')
    id_prof = raw.get('id_profile') if isinstance(raw.get('id_profile'), Mapping) else {}
    contact = (
        str(raw.get('mobile') or '').strip()
        or str(raw.get('mobile_number') or '').strip()
        or str(raw.get('email') or '').strip()
    )
    user_id = str(raw.get('id') or '').strip()
    name = str(id_prof.get('name') or '').strip() if isinstance(id_prof, Mapping) else ''
    avatar = str(id_prof.get('picture') or '').strip() if isinstance(id_prof, Mapping) else ''
    return {
        'id': user_id,
        'name': name,
        'contact': contact,
        'avatarUrl': avatar,
    }


def _normalize_decimal_str(raw: Any) -> str:
    """Format decimal strings to 2 places matching DeepSeek Platform Web (truncate positive cents)."""
    s = str(raw if raw is not None else '0').strip()
    try:
        dec = Decimal(s)
        if dec == 0:
            return '0.00'
        if dec > 0:
            q = dec.quantize(Decimal('0.01'), rounding=ROUND_DOWN)
            if q == 0:
                return '<0.01'
            return format(q, 'f')
        q = dec.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        if q == 0:
            return '-0.01'
        return format(q, 'f')
    except (InvalidOperation, ValueError):
        return s or '0.00'


def _project_wallets(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise DeepSeekAccountError('protocol', 'Invalid wallet summary payload')

    def _parse_list(items: Any) -> list[dict[str, str]]:
        out: list[dict[str, str]] = []
        if not isinstance(items, list):
            return out
        for it in items:
            if not isinstance(it, Mapping):
                continue
            cur = str(it.get('currency') or 'CNY').strip().upper()
            bal = str(it.get('balance') if it.get('balance') is not None else '0').strip()
            out.append({'currency': cur, 'balance': _normalize_decimal_str(bal), 'rawBalance': bal})
        return out

    recharge = _parse_list(raw.get('normal_wallets'))
    bonus = _parse_list(raw.get('bonus_wallets'))

    # Combine recharge + bonus by currency into unified balance entries matching DeepSeekBalanceInfo.
    by_cur: dict[str, dict[str, Decimal]] = {}
    for w in recharge:
        cur = w['currency']
        bucket = by_cur.setdefault(cur, {'toppedUp': Decimal('0'), 'granted': Decimal('0')})
        try:
            bucket['toppedUp'] += Decimal(w['rawBalance'])
        except InvalidOperation:
            pass
    for w in bonus:
        cur = w['currency']
        bucket = by_cur.setdefault(cur, {'toppedUp': Decimal('0'), 'granted': Decimal('0')})
        try:
            bucket['granted'] += Decimal(w['rawBalance'])
        except InvalidOperation:
            pass

    currencies = sorted(by_cur.keys(), key=lambda c: (0 if c == 'CNY' else 1, c))
    balances: list[dict[str, str]] = []
    is_available = False
    for cur in currencies:
        top_up = by_cur[cur]['toppedUp']
        granted = by_cur[cur]['granted']
        total = top_up + granted
        if total > 0:
            is_available = True
        balances.append({
            'currency': cur,
            'totalBalance': _normalize_decimal_str(total),
            'toppedUpBalance': _normalize_decimal_str(top_up),
            'grantedBalance': _normalize_decimal_str(granted),
        })

    return {
        'ok': True,
        'isAvailable': is_available,
        'balances': balances,
        'rechargeWallets': [{'currency': w['currency'], 'balance': w['balance']} for w in recharge],
        'bonusWallets': [{'currency': w['currency'], 'balance': w['balance']} for w in bonus],
        'fetchedAt': int(time.time()),
        'error': '',
    }


def _token_fingerprint(token: str) -> str:
    return hashlib.sha256(token.encode('utf-8')).hexdigest()[:16]


def _account_cache_path(data_root: Path | None = None) -> Path:
    root = Path(data_root) if data_root is not None else default_data_root()
    return root / Work.AI_ACCOUNT


def _load_account_cache(data_root: Path | None = None) -> dict[str, Any]:
    path = _account_cache_path(data_root)
    if not path.is_file():
        return {}
    try:
        doc = json.loads(path.read_text(encoding='utf-8'))
        if isinstance(doc, dict):
            return doc
    except (OSError, ValueError):
        pass
    return {}


def _save_account_cache(doc: Mapping[str, Any], data_root: Path | None = None) -> None:
    """Persist non-secret display snapshot (avatar, name, masked contact, cached balance)."""
    try:
        path = _account_cache_path(data_root)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(dict(doc), ensure_ascii=False, indent=2), encoding='utf-8')
        tmp.replace(path)
    except OSError:
        pass


def _clear_account_cache(data_root: Path | None = None) -> None:
    try:
        path = _account_cache_path(data_root)
        if path.is_file():
            path.unlink()
    except OSError:
        pass


def has_deepseek_account_cached(*, data_root: Path | None = None) -> bool:
    """Non-blocking check for stored DeepSeek SSO credential (never prompts OS keyring)."""
    has_meta, _masked, _src, _det = get_provider_secret_metadata(
        _TOKEN_SECRET_ID, data_root=data_root
    )
    if has_meta:
        return True
    cache = _load_account_cache(data_root)
    return bool(cache.get('signedIn'))


def get_deepseek_account_token(*, data_root: Path | None = None) -> tuple[str, str, str]:
    """Return ``(token, source, detail)`` from OS keyring / local vault."""
    return get_provider_secret(_TOKEN_SECRET_ID, data_root=data_root)


def has_deepseek_account_token(*, data_root: Path | None = None) -> bool:
    token, _src, _det = get_deepseek_account_token(data_root=data_root)
    return bool(token)


def clear_deepseek_account_token(*, data_root: Path | None = None, expected_token: str = '') -> None:
    if expected_token:
        current, _src, _det = get_deepseek_account_token(data_root=data_root)
        if current and current != expected_token:
            return
    delete_provider_secret(_TOKEN_SECRET_ID, data_root=data_root)
    _clear_account_cache(data_root)
    _MANAGER.invalidate_cache()


def _get_or_create_device_id(data_root: Path | None = None) -> str:
    existing, _src, _det = get_provider_secret(_DEVICE_SECRET_ID, data_root=data_root)
    if existing:
        try:
            uuid.UUID(existing)
            return existing
        except ValueError:
            pass
    new_id = str(uuid.uuid4())
    try:
        set_provider_secret(_DEVICE_SECRET_ID, new_id, data_root=data_root)
    except Exception:
        pass
    return new_id


@dataclass
class _SignInAttempt:
    id: str
    phase: str = 'initializing'  # initializing | waiting-browser | exchanging | succeeded | cancelled | expired | failed
    authorize_url: str = ''
    authorize_id: str = ''
    expires_at: float = 0.0
    error: str = ''
    error_code: str = ''
    browser_opened: bool = False
    locale: str = 'zh_CN'
    verifier: str = ''
    state: str = ''
    redirect_uri: str = ''
    cancel_event: threading.Event = field(default_factory=threading.Event)
    server: ThreadingHTTPServer | None = None

    def to_public_dict(self) -> dict[str, Any]:
        return {
            'id': self.id,
            'phase': self.phase,
            'authorizeUrl': self.authorize_url if self.phase == 'waiting-browser' else '',
            'expiresAt': int(self.expires_at) if self.expires_at else 0,
            'error': self.error,
            'errorCode': self.error_code,
            'browserOpened': self.browser_opened,
        }


class _DeepSeekAccountManager:
    """Process-local coordinator for DeepSeek browser SSO attempts and profile/balance cache."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._attempt: _SignInAttempt | None = None
        self._cached_fp: str = ''
        self._cached_profile: dict[str, Any] | None = None
        self._cached_balance: dict[str, Any] | None = None
        self._cached_balance_at: float = 0.0
        self._session_expired: bool = False

    def invalidate_cache(self) -> None:
        with self._lock:
            self._cached_fp = ''
            self._cached_profile = None
            self._cached_balance = None
            self._cached_balance_at = 0.0

    def _emit(
        self,
        on_update: Callable[[dict[str, Any]], None] | None,
        data_root: Path | None,
    ) -> None:
        if on_update is None:
            return
        try:
            on_update(self.get_status(data_root=data_root, fetch_details=False))
        except Exception:
            pass

    def _shutdown_server(self, attempt: _SignInAttempt) -> None:
        srv = attempt.server
        attempt.server = None
        if srv is not None:
            try:
                srv.shutdown()
            except Exception:
                pass
            try:
                srv.server_close()
            except Exception:
                pass

    def _fire_remote_cancel(self, authorize_id: str, verifier: str, locale: str) -> None:
        if not authorize_id or not verifier:
            return

        def _bg() -> None:
            try:
                _platform_request(
                    f'{PLATFORM_ORIGIN}/auth-api/v0/dsh/auth_cancel',
                    method='POST',
                    body={'authorize_id': authorize_id, 'code_verifier': verifier},
                    headers=platform_client_headers(locale),
                    timeout=8.0,
                )
            except Exception:
                pass

        threading.Thread(target=_bg, daemon=True).start()

    def _fire_remote_logout(self, token: str, locale: str) -> None:
        if not token:
            return

        def _bg() -> None:
            delays = (0.0, 1.0, 2.0, 4.0)
            for delay in delays:
                if delay > 0:
                    time.sleep(delay)
                try:
                    _platform_request(
                        f'{PLATFORM_ORIGIN}/auth-api/v0/users/logout',
                        method='POST',
                        headers=platform_client_headers(locale),
                        token=token,
                        timeout=8.0,
                    )
                    return
                except DeepSeekAccountUnauthorized:
                    return
                except Exception:
                    continue

        threading.Thread(target=_bg, daemon=True).start()

    def start_sign_in(
        self,
        *,
        data_root: Path | None = None,
        locale: str = 'zh_CN',
        open_browser: bool = True,
        on_update: Callable[[dict[str, Any]], None] | None = None,
        on_signed_in: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        wire_loc = _wire_locale(locale)
        with self._lock:
            if self._attempt is not None and self._attempt.phase in (
                'initializing',
                'waiting-browser',
                'exchanging',
            ):
                return self.get_status(data_root=data_root, fetch_details=False)

            verifier = secrets.token_urlsafe(32)
            state = secrets.token_urlsafe(32)
            challenge = (
                base64.urlsafe_b64encode(hashlib.sha256(verifier.encode('ascii')).digest())
                .rstrip(b'=')
                .decode('ascii')
            )
            attempt = _SignInAttempt(
                id=str(uuid.uuid4()),
                phase='initializing',
                locale=wire_loc,
                verifier=verifier,
                state=state,
                expires_at=time.time() + _DEFAULT_ATTEMPT_TIMEOUT_S,
            )
            self._attempt = attempt
            self._session_expired = False

        # Bind an ephemeral loopback callback HTTP server on 127.0.0.1:0.
        callback_done = threading.Event()
        callback_state: dict[str, Any] = {'code': '', 'completion_url': '', 'exchange_done': threading.Event(), 'ok': False}

        class _CallbackHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def do_GET(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlsplit(self.path)
                if parsed.path != '/oauth/callback':
                    self.send_response(404)
                    self.send_header('Cache-Control', 'no-store')
                    self.end_headers()
                    return
                qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=False)
                codes = qs.get('code') or []
                states = qs.get('state') or []
                recv_code = codes[0] if len(codes) == 1 else ''
                recv_state = states[0] if len(states) == 1 else ''
                valid_state = bool(recv_state) and hmac.compare_digest(recv_state, attempt.state)
                if not valid_state or not recv_code:
                    self.send_response(400)
                    self.send_header('Cache-Control', 'no-store')
                    self.end_headers()
                    return
                if attempt.cancel_event.is_set() or attempt.phase != 'waiting-browser' or callback_done.is_set():
                    self.send_response(410)
                    self.send_header('Cache-Control', 'no-store')
                    self.end_headers()
                    return

                callback_state['code'] = recv_code
                callback_done.set()
                # Hold browser response briefly until code exchange finishes so we can 302 to /dsh/authorized.
                callback_state['exchange_done'].wait(timeout=20.0)
                if callback_state['ok'] and callback_state['completion_url']:
                    self.send_response(302)
                    self.send_header('Location', str(callback_state['completion_url']))
                    self.send_header('Cache-Control', 'no-store')
                    self.end_headers()
                else:
                    msg = (
                        '登录失败，请关闭此标签页并在 Endfield Studio 中重试。'
                        if attempt.locale == 'zh_CN'
                        else 'Sign-in failed. Please close this tab and retry in Endfield Studio.'
                    )
                    html = (
                        f'<!doctype html><html lang="{"zh-CN" if attempt.locale == "zh_CN" else "en"}">'
                        f'<meta charset="utf-8"><title>{msg}</title>'
                        f'<body style="font-family:system-ui,sans-serif;padding:40px;text-align:center">'
                        f'<p>{msg}</p></body></html>'
                    ).encode('utf-8')
                    self.send_response(200)
                    self.send_header('Content-Type', 'text/html; charset=utf-8')
                    self.send_header('Cache-Control', 'no-store')
                    self.send_header('Content-Length', str(len(html)))
                    self.end_headers()
                    self.wfile.write(html)

        try:
            server = ThreadingHTTPServer(('127.0.0.1', 0), _CallbackHandler)
            server.daemon_threads = True
            port = int(server.server_address[1])
            redirect_uri = f'http://127.0.0.1:{port}/oauth/callback'
            attempt.server = server
            attempt.redirect_uri = redirect_uri

            # Synchronous auth_init so caller immediately receives authorizeUrl.
            init_data = _platform_request(
                f'{PLATFORM_ORIGIN}/auth-api/v0/dsh/auth_init',
                method='POST',
                body={
                    'code_challenge': challenge,
                    'code_challenge_method': 'S256',
                    'state': state,
                    'redirect_uri': redirect_uri,
                    'locale': wire_loc,
                    'login_source': 'web',
                },
                headers=platform_client_headers(wire_loc),
                timeout=_REQUEST_TIMEOUT_S,
            )
            if not isinstance(init_data, Mapping):
                raise DeepSeekAccountError('protocol', 'Missing auth_init biz_data')
            auth_url = _validate_browser_url(str(init_data.get('authorize_url') or ''), '/dsh/authorize')
            auth_id = str(init_data.get('authorize_id') or '').strip()
            expires_in = float(init_data.get('expires_in') or _DEFAULT_ATTEMPT_TIMEOUT_S)
            if not auth_id or expires_in <= 0:
                raise DeepSeekAccountError('protocol', 'Invalid auth_init parameters')

            with self._lock:
                attempt.authorize_url = auth_url
                attempt.authorize_id = auth_id
                attempt.expires_at = min(attempt.expires_at, time.time() + expires_in)
                attempt.phase = 'waiting-browser'

            threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.25}, daemon=True).start()

            if open_browser:
                try:
                    attempt.browser_opened = bool(webbrowser.open(auth_url))
                except Exception:
                    attempt.browser_opened = False

            self._emit(on_update, data_root)

            def _wait_and_exchange() -> None:
                try:
                    while not attempt.cancel_event.is_set():
                        remaining = attempt.expires_at - time.time()
                        if remaining <= 0:
                            with self._lock:
                                if attempt.phase == 'waiting-browser':
                                    attempt.phase = 'expired'
                                    attempt.error_code = 'expired'
                                    attempt.error = 'Sign-in attempt expired'
                            self._fire_remote_cancel(attempt.authorize_id, attempt.verifier, attempt.locale)
                            self._emit(on_update, data_root)
                            return
                        if callback_done.wait(timeout=min(0.4, remaining)):
                            break

                    if attempt.cancel_event.is_set() or not callback_state['code']:
                        self._emit(on_update, data_root)
                        return

                    with self._lock:
                        attempt.phase = 'exchanging'
                    self._emit(on_update, data_root)

                    device_id = _get_or_create_device_id(data_root)
                    exch_data = _platform_request(
                        f'{PLATFORM_ORIGIN}/auth-api/v0/dsh/auth_exchange',
                        method='POST',
                        body={
                            'code': callback_state['code'],
                            'code_verifier': attempt.verifier,
                            'redirect_uri': attempt.redirect_uri,
                            'device_id': device_id,
                            'device_model': _device_model(),
                            'os_version': _device_os_version(),
                        },
                        headers=platform_client_headers(attempt.locale),
                        timeout=_REQUEST_TIMEOUT_S,
                    )
                    if not isinstance(exch_data, Mapping):
                        raise DeepSeekAccountError('protocol', 'Invalid auth_exchange payload')
                    token = str(exch_data.get('token') or '').strip()
                    if not token:
                        raise DeepSeekAccountError('protocol', 'Empty token returned from auth_exchange')
                    authorized_url = _validate_browser_url(
                        str(exch_data.get('authorized_url') or ''),
                        '/dsh/authorized',
                    )
                    sep = '&' if '?' in authorized_url else '?'
                    completion_url = f'{authorized_url}{sep}login_source=web'

                    if attempt.cancel_event.is_set():
                        self._fire_remote_logout(token, attempt.locale)
                        return

                    # Persist token in OS native keyring.
                    secret_info = set_provider_secret(_TOKEN_SECRET_ID, token, data_root=data_root)
                    fp = _token_fingerprint(token)
                    init_profile = None
                    if exch_data.get('user') is not None:
                        try:
                            init_profile = _project_profile(exch_data['user'])
                        except Exception:
                            init_profile = None

                    with self._lock:
                        self._cached_fp = fp
                        self._cached_profile = init_profile
                        self._cached_balance = None
                        self._cached_balance_at = 0.0
                        self._session_expired = False
                        attempt.phase = 'succeeded'
                        attempt.error = ''
                        attempt.error_code = ''

                    _save_account_cache(
                        {
                            'signedIn': True,
                            'tokenMasked': mask_secret(token),
                            'tokenSource': 'keyring' if secret_info.get('backend') == 'os-keyring' else 'vault',
                            'tokenDetail': str(secret_info.get('backendName') or ''),
                            'profile': init_profile,
                            'balance': None,
                            'updatedAt': int(time.time()),
                        },
                        data_root=data_root,
                    )

                    callback_state['completion_url'] = completion_url
                    callback_state['ok'] = True
                    callback_state['exchange_done'].set()

                    # Brief pause so the 302 response flushes to the browser before closing the socket.
                    time.sleep(0.35)
                    if on_signed_in is not None:
                        try:
                            on_signed_in()
                        except Exception:
                            pass
                    self._emit(on_update, data_root)
                except DeepSeekAccountError as exc:
                    with self._lock:
                        attempt.phase = 'expired' if exc.code == 'expired' else 'failed'
                        attempt.error_code = exc.code
                        attempt.error = str(exc)
                    callback_state['exchange_done'].set()
                    time.sleep(0.25)
                    self._emit(on_update, data_root)
                except Exception as exc:
                    with self._lock:
                        attempt.phase = 'failed'
                        attempt.error_code = 'protocol'
                        attempt.error = f'{type(exc).__name__}: {exc}'
                    callback_state['exchange_done'].set()
                    time.sleep(0.25)
                    self._emit(on_update, data_root)
                finally:
                    self._shutdown_server(attempt)

            threading.Thread(target=_wait_and_exchange, daemon=True).start()
            return self.get_status(data_root=data_root, fetch_details=False)
        except Exception as exc:
            self._shutdown_server(attempt)
            with self._lock:
                attempt.phase = 'failed'
                attempt.error_code = exc.code if isinstance(exc, DeepSeekAccountError) else 'network'
                attempt.error = str(exc)
            self._emit(on_update, data_root)
            return self.get_status(data_root=data_root, fetch_details=False)

    def cancel_sign_in(
        self,
        *,
        attempt_id: str = '',
        data_root: Path | None = None,
        on_update: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            attempt = self._attempt
            if attempt is None:
                return self.get_status(data_root=data_root, fetch_details=False)
            if attempt_id and attempt.id != attempt_id:
                return self.get_status(data_root=data_root, fetch_details=False)
            if attempt.phase in ('initializing', 'waiting-browser'):
                attempt.cancel_event.set()
                attempt.phase = 'cancelled'
                attempt.error = ''
                attempt.error_code = ''
                auth_id = attempt.authorize_id
                verifier = attempt.verifier
                loc = attempt.locale
            else:
                auth_id = ''
                verifier = ''
                loc = attempt.locale
        if auth_id:
            self._fire_remote_cancel(auth_id, verifier, loc)
        if attempt is not None:
            self._shutdown_server(attempt)
        self._emit(on_update, data_root)
        return self.get_status(data_root=data_root, fetch_details=False)

    def sign_out(
        self,
        *,
        data_root: Path | None = None,
        locale: str = 'zh_CN',
        on_update: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        self.cancel_sign_in(data_root=data_root)
        token, _src, _det = get_deepseek_account_token(data_root=data_root)
        clear_deepseek_account_token(data_root=data_root)
        with self._lock:
            self._attempt = None
            self._session_expired = False
        if token:
            self._fire_remote_logout(token, _wire_locale(locale))
        self._emit(on_update, data_root)
        return self.get_status(data_root=data_root, fetch_details=False)

    def get_profile(
        self,
        *,
        data_root: Path | None = None,
        locale: str = 'zh_CN',
        force_refresh: bool = False,
    ) -> dict[str, Any] | None:
        token, _src, _det = get_deepseek_account_token(data_root=data_root)
        if not token:
            return None
        fp = _token_fingerprint(token)
        with self._lock:
            if not force_refresh and self._cached_fp == fp and self._cached_profile is not None:
                return dict(self._cached_profile)
        try:
            raw = _platform_request(
                f'{PLATFORM_ORIGIN}/auth-api/v0/users/current',
                method='GET',
                headers=platform_client_headers(locale),
                token=token,
                timeout=_REQUEST_TIMEOUT_S,
            )
            prof = _project_profile(raw)
            with self._lock:
                self._cached_fp = fp
                self._cached_profile = prof
                self._session_expired = False
            disk = _load_account_cache(data_root)
            disk.update({
                'signedIn': True,
                'tokenMasked': mask_secret(token),
                'profile': prof,
                'updatedAt': int(time.time()),
            })
            _save_account_cache(disk, data_root=data_root)
            return dict(prof)
        except DeepSeekAccountUnauthorized:
            clear_deepseek_account_token(data_root=data_root, expected_token=token)
            with self._lock:
                self._session_expired = True
            return None
        except DeepSeekAccountError:
            with self._lock:
                if self._cached_fp == fp and self._cached_profile is not None:
                    return dict(self._cached_profile)
            return None

    def get_balance(
        self,
        *,
        data_root: Path | None = None,
        locale: str = 'zh_CN',
        force_refresh: bool = False,
    ) -> dict[str, Any] | None:
        token, _src, _det = get_deepseek_account_token(data_root=data_root)
        if not token:
            return None
        fp = _token_fingerprint(token)
        now = time.time()
        with self._lock:
            if (
                not force_refresh
                and self._cached_fp == fp
                and self._cached_balance is not None
                and (now - self._cached_balance_at) < 45.0
            ):
                return dict(self._cached_balance)
        try:
            raw = _platform_request(
                f'{PLATFORM_ORIGIN}/api/v0/users/get_user_summary',
                method='GET',
                headers=platform_client_headers(locale),
                token=token,
                timeout=_REQUEST_TIMEOUT_S,
            )
            bal = _project_wallets(raw)
            with self._lock:
                self._cached_fp = fp
                self._cached_balance = bal
                self._cached_balance_at = time.time()
                self._session_expired = False
            disk = _load_account_cache(data_root)
            disk.update({
                'signedIn': True,
                'tokenMasked': mask_secret(token),
                'balance': bal,
                'updatedAt': int(time.time()),
            })
            _save_account_cache(disk, data_root=data_root)
            return dict(bal)
        except DeepSeekAccountUnauthorized:
            clear_deepseek_account_token(data_root=data_root, expected_token=token)
            with self._lock:
                self._session_expired = True
            return {
                'ok': False,
                'isAvailable': False,
                'balances': [],
                'rechargeWallets': [],
                'bonusWallets': [],
                'fetchedAt': int(time.time()),
                'error': 'DeepSeek account session expired; please sign in again',
            }
        except DeepSeekAccountError as exc:
            return {
                'ok': False,
                'isAvailable': False,
                'balances': [],
                'rechargeWallets': [],
                'bonusWallets': [],
                'fetchedAt': int(time.time()),
                'error': str(exc),
            }

    def get_status(
        self,
        *,
        data_root: Path | None = None,
        fetch_details: bool = False,
        force_refresh: bool = False,
        locale: str = 'zh_CN',
    ) -> dict[str, Any]:
        # Fast non-blocking path when caller only wants cached display state (or OS keyring is locked).
        if not force_refresh and (not fetch_details or is_os_keyring_locked()):
            has_meta, meta_masked, meta_src, meta_det = get_provider_secret_metadata(
                _TOKEN_SECRET_ID, data_root=data_root
            )
            disk = _load_account_cache(data_root)
            signed_in = has_meta or bool(disk.get('signedIn'))
            with self._lock:
                profile = (
                    dict(self._cached_profile)
                    if self._cached_profile
                    else (dict(disk['profile']) if isinstance(disk.get('profile'), dict) else None)
                )
                balance = (
                    dict(self._cached_balance)
                    if self._cached_balance
                    else (dict(disk['balance']) if isinstance(disk.get('balance'), dict) else None)
                )
                attempt_dict = self._attempt.to_public_dict() if self._attempt is not None else None
                if not signed_in and attempt_dict and attempt_dict['phase'] == 'succeeded':
                    attempt_dict = None
                expired = self._session_expired and not signed_in
            return {
                'signedIn': signed_in,
                'sessionExpired': expired,
                'keyringLocked': is_os_keyring_locked(),
                'tokenMasked': meta_masked or str(disk.get('tokenMasked') or '') if signed_in else '',
                'tokenSource': meta_src if has_meta else (str(disk.get('tokenSource') or 'keyring') if signed_in else 'none'),
                'tokenDetail': meta_det or str(disk.get('tokenDetail') or '') if signed_in else '',
                'profile': profile if signed_in else None,
                'balance': balance if signed_in else None,
                'attempt': attempt_dict,
                'links': {
                    'usageUrl': f'{PLATFORM_ORIGIN}/usage',
                    'topUpUrl': f'{PLATFORM_ORIGIN}/top_up',
                    'apiKeysUrl': f'{PLATFORM_ORIGIN}/api_keys',
                },
            }

        token, source, detail = get_deepseek_account_token(data_root=data_root)
        signed_in = bool(token)
        profile: dict[str, Any] | None = None
        balance: dict[str, Any] | None = None

        if signed_in:
            fp = _token_fingerprint(token)
            if fetch_details or force_refresh:
                profile = self.get_profile(data_root=data_root, locale=locale, force_refresh=force_refresh)
                # Re-check signed_in in case get_profile detected 401/40003 expiry.
                token_after, _s, _d = get_deepseek_account_token(data_root=data_root)
                signed_in = bool(token_after)
                if signed_in:
                    balance = self.get_balance(data_root=data_root, locale=locale, force_refresh=force_refresh)
                    token_after2, _s2, _d2 = get_deepseek_account_token(data_root=data_root)
                    signed_in = bool(token_after2)
            else:
                with self._lock:
                    if self._cached_fp == fp:
                        profile = dict(self._cached_profile) if self._cached_profile else None
                        balance = dict(self._cached_balance) if self._cached_balance else None

        with self._lock:
            attempt_dict = self._attempt.to_public_dict() if self._attempt is not None else None
            if not signed_in and attempt_dict and attempt_dict['phase'] == 'succeeded':
                attempt_dict = None
            expired = self._session_expired and not signed_in

        if signed_in:
            disk = _load_account_cache(data_root)
            disk.update({
                'signedIn': True,
                'tokenMasked': mask_secret(token),
                'tokenSource': source,
                'tokenDetail': detail,
                'profile': profile or disk.get('profile'),
                'balance': balance or disk.get('balance'),
                'updatedAt': int(time.time()),
            })
            _save_account_cache(disk, data_root=data_root)

        return {
            'signedIn': signed_in,
            'sessionExpired': expired,
            'keyringLocked': False,
            'tokenMasked': mask_secret(token) if signed_in else '',
            'tokenSource': source if signed_in else 'none',
            'tokenDetail': detail if signed_in else '',
            'profile': profile if signed_in else None,
            'balance': balance if signed_in else None,
            'attempt': attempt_dict,
            'links': {
                'usageUrl': f'{PLATFORM_ORIGIN}/usage',
                'topUpUrl': f'{PLATFORM_ORIGIN}/top_up',
                'apiKeysUrl': f'{PLATFORM_ORIGIN}/api_keys',
            },
        }


_MANAGER = _DeepSeekAccountManager()


def start_deepseek_sign_in(
    *,
    data_root: Path | None = None,
    locale: str = 'zh_CN',
    open_browser: bool = True,
    on_update: Callable[[dict[str, Any]], None] | None = None,
    on_signed_in: Callable[[], None] | None = None,
) -> dict[str, Any]:
    return _MANAGER.start_sign_in(
        data_root=data_root,
        locale=locale,
        open_browser=open_browser,
        on_update=on_update,
        on_signed_in=on_signed_in,
    )


def cancel_deepseek_sign_in(
    *,
    attempt_id: str = '',
    data_root: Path | None = None,
    on_update: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    return _MANAGER.cancel_sign_in(attempt_id=attempt_id, data_root=data_root, on_update=on_update)


def sign_out_deepseek_account(
    *,
    data_root: Path | None = None,
    locale: str = 'zh_CN',
    on_update: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    return _MANAGER.sign_out(data_root=data_root, locale=locale, on_update=on_update)


def get_deepseek_account_profile(
    *,
    data_root: Path | None = None,
    locale: str = 'zh_CN',
    force_refresh: bool = False,
) -> dict[str, Any] | None:
    return _MANAGER.get_profile(data_root=data_root, locale=locale, force_refresh=force_refresh)


def get_deepseek_account_balance(
    *,
    data_root: Path | None = None,
    locale: str = 'zh_CN',
    force_refresh: bool = False,
) -> dict[str, Any] | None:
    return _MANAGER.get_balance(data_root=data_root, locale=locale, force_refresh=force_refresh)


def get_deepseek_account_status(
    *,
    data_root: Path | None = None,
    fetch_details: bool = False,
    force_refresh: bool = False,
    locale: str = 'zh_CN',
) -> dict[str, Any]:
    return _MANAGER.get_status(
        data_root=data_root,
        fetch_details=fetch_details,
        force_refresh=force_refresh,
        locale=locale,
    )


def fetch_deepseek_account_models(
    *,
    data_root: Path | None = None,
    timeout: float = 10.0,
) -> dict[str, Any]:
    """Query ``GET https://api.deepseek.com/models`` using the stored DeepSeek account token."""
    token, _src, _det = get_deepseek_account_token(data_root=data_root)
    if not token:
        return {'ok': False, 'models': [], 'count': 0, 'error': 'Not signed in to DeepSeek account'}

    t0 = time.time()
    headers = {
        **inference_auth_headers(token),
        'Accept': 'application/json',
        'User-Agent': f'deepseek-harness/{DSH_CLIENT_VERSION} Endfield-Studio',
    }
    req = urllib.request.Request(f'{INFERENCE_ORIGIN}/models', headers=headers, method='GET')
    try:
        with _NO_REDIRECT_OPENER.open(req, timeout=timeout) as resp:
            payload = json.loads(resp.read(_MAX_BODY_BYTES).decode('utf-8'))
        raw_items = payload.get('data') if isinstance(payload, dict) else []
        discovered: list[dict[str, Any]] = []
        if isinstance(raw_items, list):
            for item in raw_items:
                if not isinstance(item, Mapping):
                    continue
                mid = str(item.get('id') or '').strip()
                if not mid:
                    continue
                mods = item.get('input_modalities')
                has_vision = isinstance(mods, list) and 'image' in mods
                cw = item.get('context_window') or item.get('context_length')
                mo = item.get('max_output_tokens')
                discovered.append({
                    'id': mid,
                    'name': str(item.get('name') or item.get('display_name') or mid),
                    'contextWindow': int(cw) if isinstance(cw, (int, float)) and int(cw) > 0 else None,
                    'maxOutput': int(mo) if isinstance(mo, (int, float)) and int(mo) > 0 else None,
                    'toolCall': True,
                    'vision': has_vision,
                    'source': 'deepseek-account',
                })
        return {
            'ok': True,
            'models': discovered or [dict(m) for m in ACCOUNT_BUILTIN_MODELS],
            'count': len(discovered or ACCOUNT_BUILTIN_MODELS),
            'latencyMs': int((time.time() - t0) * 1000),
            'error': '',
        }
    except Exception as exc:
        return {
            'ok': False,
            'models': [dict(m) for m in ACCOUNT_BUILTIN_MODELS],
            'count': len(ACCOUNT_BUILTIN_MODELS),
            'latencyMs': int((time.time() - t0) * 1000),
            'error': f'{type(exc).__name__}: {exc}',
        }
