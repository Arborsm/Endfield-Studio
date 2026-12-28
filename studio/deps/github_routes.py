"""Routes for public GitHub releases. Never forward authenticated requests."""
from __future__ import annotations

import concurrent.futures as futures
import http.client
import re
import urllib.request
from collections.abc import Callable


PREFIXES = ('https://gh-proxy.org/', 'https://hk.gh-proxy.org/')
_NETWORK_ERRORS = (OSError, http.client.HTTPException, ValueError)


def query_release(fetch: Callable[[str], dict]) -> dict:
    """Use the real request as a probe. Give GitHub a head start on every check."""
    pool = futures.ThreadPoolExecutor(max_workers=3)
    errors = []
    try:
        direct = pool.submit(fetch, '')
        done, pending = futures.wait([direct], timeout=2)
        if done:
            try:
                return direct.result()
            except _NETWORK_ERRORS as exc:
                errors.append(f'api.github.com: {exc}')
        routes = {direct: 'api.github.com'}
        for prefix in PREFIXES:
            task = pool.submit(fetch, prefix)
            routes[task] = prefix
            pending.add(task)
        for task in futures.as_completed(pending):
            try:
                return task.result()
            except _NETWORK_ERRORS as exc:
                errors.append(f'{routes[task]}: {exc}')
        raise OSError('; '.join(errors))
    finally:
        # A stalled route must not delay a successful one.
        pool.shutdown(wait=False, cancel_futures=True)


def asset_mirrors(url: str, sha256: str | None) -> list[str]:
    if not re.fullmatch(r'[0-9a-fA-F]{64}', sha256 or ''):
        return []
    if not re.fullmatch(r'https://github\.com/[\w.-]+/[\w.-]+/releases/download/[^/?#]+/[^/?#]+', url):
        return []
    return [prefix + url for prefix in PREFIXES]


def open_installer(url: str, user_agent: str, sha256: str):
    mirrors = asset_mirrors(url, sha256)
    for candidate in [url, *mirrors]:
        req = urllib.request.Request(candidate, headers={'User-Agent': user_agent})
        try:
            return urllib.request.urlopen(req, timeout=10 if mirrors else 30)
        except (OSError, http.client.HTTPException):
            if not mirrors or candidate == mirrors[-1]:
                raise
