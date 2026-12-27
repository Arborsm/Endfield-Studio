"""AI token usage tracking, genai-prices cost estimation, and DeepSeek balance API."""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
import json
from pathlib import Path
import time
from typing import Any
import urllib.error
import urllib.request

from studio.ai.catalog import get_provider_entry
from studio.ai.deepseek_account import get_deepseek_account_balance, has_deepseek_account_token
from studio.ai.secrets import get_provider_secret
from studio.paths import data_root as default_data_root
from studio.paths import Work

__all__ = [
    'USD_TO_CNY_RATE',
    'estimate_usage_cost',
    'fetch_deepseek_balance',
    'get_ai_usage_summary',
    'record_ai_usage',
    'reset_ai_usage',
]

#: Reference USD -> CNY conversion rate for display estimates.
USD_TO_CNY_RATE = 7.25

_PROVIDER_PRICE_ALIASES: dict[str, str] = {
    'deepseek': 'deepseek',
    'openai': 'openai',
    'anthropic': 'anthropic',
    'google': 'google',
    'openrouter': 'openrouter',
    'dashscope': 'alibaba',
    'moonshot': 'moonshotai',
    'zhipu': 'zhipuai',
    'xai': 'x-ai',
    'groq': 'groq',
    'mistral': 'mistral',
}


def _usage_file(data_root: Path | None = None) -> Path:
    root = Path(data_root) if data_root is not None else default_data_root()
    return root / Work.AI_USAGE


def _load_usage_store(data_root: Path | None = None) -> dict[str, Any]:
    path = _usage_file(data_root)
    if not path.is_file():
        return {'version': 1, 'totals': {}, 'byProvider': {}, 'byModel': {}, 'recent': []}
    try:
        doc = json.loads(path.read_text(encoding='utf-8'))
        if isinstance(doc, dict):
            doc.setdefault('version', 1)
            doc.setdefault('totals', {})
            doc.setdefault('byProvider', {})
            doc.setdefault('byModel', {})
            doc.setdefault('recent', [])
            return doc
    except (OSError, ValueError):
        pass
    return {'version': 1, 'totals': {}, 'byProvider': {}, 'byModel': {}, 'recent': []}


def _save_usage_store(doc: dict[str, Any], data_root: Path | None = None) -> None:
    path = _usage_file(data_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.json.tmp')
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(path)


def estimate_usage_cost(
    provider: str,
    model: str,
    *,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
) -> dict[str, Any]:
    """Estimate USD and reference CNY cost via ``genai-prices`` offline catalog."""
    inp = max(0, int(input_tokens or 0))
    out = max(0, int(output_tokens or 0))
    cache_r = max(0, int(cache_read_tokens or 0))
    cache_w = max(0, int(cache_write_tokens or 0))
    pid = str(provider or '').strip().lower()
    mid = str(model or '').strip()

    if pid in ('ollama', 'lmstudio', 'local'):
        return {
            'priced': True,
            'isFree': True,
            'inputCostUsd': 0.0,
            'outputCostUsd': 0.0,
            'totalCostUsd': 0.0,
            'totalCostCny': 0.0,
            'matchedModel': mid,
        }

    try:
        from genai_prices import Usage, calc_price

        price_prov = _PROVIDER_PRICE_ALIASES.get(pid, pid) or None
        usage_kwargs: dict[str, Any] = {
            'input_tokens': inp,
            'output_tokens': out,
        }
        if cache_r > 0:
            usage_kwargs['cache_read_tokens'] = cache_r
        if cache_w > 0:
            usage_kwargs['cache_write_tokens'] = cache_w
        usage_obj = Usage(**usage_kwargs)

        calc = None
        candidates: list[tuple[str, str | None]] = [(mid, price_prov)]
        if '/' in mid:
            tail = mid.split('/', 1)[1]
            candidates.append((tail, price_prov))
            candidates.append((tail, None))
        if price_prov is not None:
            candidates.append((mid, None))

        for m_ref, p_ref in candidates:
            if not m_ref:
                continue
            try:
                calc = calc_price(usage_obj, model_ref=m_ref, provider_id=p_ref)
                break
            except Exception:
                continue

        if calc is not None:
            inp_usd = float(calc.input_price or 0.0)
            out_usd = float(calc.output_price or 0.0)
            tot_usd = float(calc.total_price or 0.0)
            return {
                'priced': True,
                'isFree': False,
                'inputCostUsd': round(inp_usd, 6),
                'outputCostUsd': round(out_usd, 6),
                'totalCostUsd': round(tot_usd, 6),
                'totalCostCny': round(tot_usd * USD_TO_CNY_RATE, 6),
                'matchedModel': str(getattr(calc.model, 'id', '') or mid),
            }
    except Exception:
        pass

    return {
        'priced': False,
        'isFree': False,
        'inputCostUsd': 0.0,
        'outputCostUsd': 0.0,
        'totalCostUsd': 0.0,
        'totalCostCny': 0.0,
        'matchedModel': '',
    }


def _bump_bucket(
    bucket: dict[str, Any],
    *,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int,
    total_tokens: int,
    requests: int,
    cost_usd: float,
    cost_cny: float,
) -> None:
    bucket['runs'] = int(bucket.get('runs', 0)) + 1
    bucket['requests'] = int(bucket.get('requests', 0)) + max(0, int(requests))
    bucket['inputTokens'] = int(bucket.get('inputTokens', 0)) + max(0, int(input_tokens))
    bucket['outputTokens'] = int(bucket.get('outputTokens', 0)) + max(0, int(output_tokens))
    bucket['cacheReadTokens'] = int(bucket.get('cacheReadTokens', 0)) + max(0, int(cache_read_tokens))
    bucket['totalTokens'] = int(bucket.get('totalTokens', 0)) + max(0, int(total_tokens))
    bucket['costUsd'] = round(float(bucket.get('costUsd', 0.0)) + float(cost_usd), 6)
    bucket['costCny'] = round(float(bucket.get('costCny', 0.0)) + float(cost_cny), 6)


def record_ai_usage(
    data_root: Path | None,
    *,
    provider: str,
    model: str,
    mod_name: str = '',
    kind: str = 'diagnose',
    input_tokens: int = 0,
    output_tokens: int = 0,
    cache_read_tokens: int = 0,
    total_tokens: int = 0,
    requests: int = 1,
    cost: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Persist one completed AI run into ``<data_root>/work/config/ai/ai-usage.json``."""
    eff_total = int(total_tokens or (int(input_tokens or 0) + int(output_tokens or 0)))
    if eff_total <= 0 and int(requests or 0) <= 0:
        return get_ai_usage_summary(data_root)

    cost_info = (
        dict(cost)
        if isinstance(cost, Mapping)
        else estimate_usage_cost(
            provider,
            model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cache_read_tokens=cache_read_tokens,
        )
    )
    cost_usd = float(cost_info.get('totalCostUsd', 0.0) or 0.0)
    cost_cny = float(cost_info.get('totalCostCny', 0.0) or 0.0)

    doc = _load_usage_store(data_root)
    pid = str(provider or 'unknown').strip().lower()
    mid = str(model or 'unknown').strip()
    mkey = f'{pid}::{mid}'

    _bump_bucket(
        doc['totals'],
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cache_read_tokens=cache_read_tokens,
        total_tokens=eff_total,
        requests=requests,
        cost_usd=cost_usd,
        cost_cny=cost_cny,
    )
    prov_bucket = doc['byProvider'].setdefault(pid, {'provider': pid})
    _bump_bucket(
        prov_bucket,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cache_read_tokens=cache_read_tokens,
        total_tokens=eff_total,
        requests=requests,
        cost_usd=cost_usd,
        cost_cny=cost_cny,
    )
    model_bucket = doc['byModel'].setdefault(mkey, {'provider': pid, 'model': mid})
    _bump_bucket(
        model_bucket,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cache_read_tokens=cache_read_tokens,
        total_tokens=eff_total,
        requests=requests,
        cost_usd=cost_usd,
        cost_cny=cost_cny,
    )

    recent: list[dict[str, Any]] = list(doc.get('recent') or ())
    recent.insert(0, {
        'timestamp': datetime.now(timezone.utc).isoformat(),
        'provider': pid,
        'model': mid,
        'modName': str(mod_name or ''),
        'kind': str(kind or 'diagnose'),
        'inputTokens': int(input_tokens or 0),
        'outputTokens': int(output_tokens or 0),
        'cacheReadTokens': int(cache_read_tokens or 0),
        'totalTokens': eff_total,
        'requests': int(requests or 0),
        'costUsd': round(cost_usd, 6),
        'costCny': round(cost_cny, 6),
        'priced': bool(cost_info.get('priced', False)),
    })
    doc['recent'] = recent[:120]
    _save_usage_store(doc, data_root)
    return get_ai_usage_summary(data_root)


def get_ai_usage_summary(data_root: Path | None = None) -> dict[str, Any]:
    """Return aggregated AI token usage and estimated cost summary."""
    doc = _load_usage_store(data_root)
    totals = doc.get('totals') or {}
    by_provider = sorted(
        (v for v in (doc.get('byProvider') or {}).values() if isinstance(v, dict)),
        key=lambda r: float(r.get('costUsd', 0.0)),
        reverse=True,
    )
    by_model = sorted(
        (v for v in (doc.get('byModel') or {}).values() if isinstance(v, dict)),
        key=lambda r: int(r.get('totalTokens', 0)),
        reverse=True,
    )
    return {
        'runs': int(totals.get('runs', 0)),
        'requests': int(totals.get('requests', 0)),
        'inputTokens': int(totals.get('inputTokens', 0)),
        'outputTokens': int(totals.get('outputTokens', 0)),
        'cacheReadTokens': int(totals.get('cacheReadTokens', 0)),
        'totalTokens': int(totals.get('totalTokens', 0)),
        'costUsd': round(float(totals.get('costUsd', 0.0)), 6),
        'costCny': round(float(totals.get('costCny', 0.0)), 6),
        'usdToCnyRate': USD_TO_CNY_RATE,
        'byProvider': by_provider[:20],
        'byModel': by_model[:20],
        'recent': list(doc.get('recent') or ())[:20],
    }


def reset_ai_usage(data_root: Path | None = None) -> dict[str, Any]:
    """Clear persisted AI usage ledger and return empty summary."""
    _save_usage_store(
        {'version': 1, 'totals': {}, 'byProvider': {}, 'byModel': {}, 'recent': []},
        data_root,
    )
    return get_ai_usage_summary(data_root)


def fetch_deepseek_balance(
    *,
    data_root: Path | None = None,
    api_key: str = '',
    base_url: str = '',
    timeout: float = 10.0,
) -> dict[str, Any]:
    """Query DeepSeek balance via either signed-in account wallets or Developer API key."""
    entry = get_provider_entry('deepseek', data_root=data_root) or {}
    if (
        not str(api_key or '').strip()
        and has_deepseek_account_token(data_root=data_root)
        and (entry.get('authMode') == 'account' or not entry.get('hasApiKey'))
    ):
        acc_bal = get_deepseek_account_balance(data_root=data_root, force_refresh=True)
        if acc_bal is not None:
            return acc_bal

    eff_base = str(base_url or entry.get('baseUrl') or 'https://api.deepseek.com').strip().rstrip('/')
    env_var = str(entry.get('envVar') or 'DEEPSEEK_API_KEY')
    secret, _src, _det = get_provider_secret(
        'deepseek',
        env_var=env_var,
        raw_override=api_key,
        data_root=data_root,
    )
    if not secret:
        return {
            'ok': False,
            'isAvailable': False,
            'balances': [],
            'fetchedAt': int(time.time()),
            'error': 'DeepSeek API key is not configured',
        }

    # Official endpoint lives at https://api.deepseek.com/user/balance (strip /v1 if user entered it).
    root_url = eff_base[:-3] if eff_base.endswith('/v1') else eff_base
    url = f'{root_url}/user/balance'
    headers = {
        'Authorization': f'Bearer {secret}',
        'Accept': 'application/json',
        'User-Agent': 'Endfield-Studio/1.6',
    }
    try:
        req = urllib.request.Request(url, headers=headers, method='GET')
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode('utf-8'))
        if not isinstance(payload, dict):
            return {
                'ok': False,
                'isAvailable': False,
                'balances': [],
                'fetchedAt': int(time.time()),
                'error': 'Unexpected balance response format',
            }
        balances: list[dict[str, Any]] = []
        for item in payload.get('balance_infos') or ():
            if not isinstance(item, dict):
                continue
            balances.append({
                'currency': str(item.get('currency') or 'CNY').upper(),
                'totalBalance': str(item.get('total_balance') or '0.00'),
                'grantedBalance': str(item.get('granted_balance') or '0.00'),
                'toppedUpBalance': str(item.get('topped_up_balance') or '0.00'),
            })
        return {
            'ok': True,
            'isAvailable': bool(payload.get('is_available', False)),
            'balances': balances,
            'fetchedAt': int(time.time()),
            'error': '',
        }
    except urllib.error.HTTPError as exc:
        body = ''
        try:
            body = exc.read().decode('utf-8', errors='replace')[:200]
        except Exception:
            pass
        return {
            'ok': False,
            'isAvailable': False,
            'balances': [],
            'fetchedAt': int(time.time()),
            'error': f'HTTP {exc.code}: {body or exc.reason}',
        }
    except Exception as exc:
        return {
            'ok': False,
            'isAvailable': False,
            'balances': [],
            'fetchedAt': int(time.time()),
            'error': f'{type(exc).__name__}: {exc}',
        }
