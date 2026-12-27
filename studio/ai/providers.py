"""LLM provider resolution, OS keyring lookup, and Pydantic AI model factory."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
import time
from typing import Any

from studio.ai.catalog import (
    CURATED_PROVIDERS,
    get_provider_entry,
    load_user_ai_config,
    resolve_model_limits,
    resolve_model_thinking_spec,
)
from studio.ai.deepseek_account import (
    INFERENCE_BASE_URL as DEEPSEEK_ACCOUNT_BASE_URL,
    get_deepseek_account_token,
    inference_auth_headers as deepseek_account_headers,
)
from studio.ai.secrets import get_provider_secret

__all__ = [
    'LlmConfig',
    'PROVIDER_PRESETS',
    'build_model_settings',
    'build_pydantic_model',
    'config_from_settings',
    'list_provider_presets',
    'test_connection',
]


@dataclass(frozen=True)
class ProviderPreset:
    id: str
    name: str
    protocol: str
    base_url: str
    default_model: str
    models: tuple[str, ...]
    requires_api_key: bool = True
    docs_url: str = ''

    def to_dict(self) -> dict[str, Any]:
        return {
            'id': self.id,
            'name': self.name,
            'protocol': self.protocol,
            'baseUrl': self.base_url,
            'defaultModel': self.default_model,
            'models': list(self.models),
            'requiresApiKey': self.requires_api_key,
            'docsUrl': self.docs_url,
        }


PROVIDER_PRESETS: tuple[ProviderPreset, ...] = tuple(
    ProviderPreset(
        id=p['id'],
        name=p['name'],
        protocol=p['protocol'],
        base_url=p.get('baseUrl', ''),
        default_model=p.get('defaultModel', ''),
        models=tuple(m['id'] for m in (p.get('fallbackModels') or ())) or ((p['defaultModel'],) if p.get('defaultModel') else ()),
        requires_api_key=bool(p.get('requiresApiKey', True)),
        docs_url=p.get('docsUrl', ''),
    )
    for p in CURATED_PROVIDERS
) + (
    ProviderPreset(
        id='custom',
        name='Custom OpenAI-Compatible',
        protocol='openai-completions',
        base_url='',
        default_model='',
        models=(),
        requires_api_key=False,
        docs_url='',
    ),
)

_PRESETS_BY_ID: dict[str, ProviderPreset] = {p.id: p for p in PROVIDER_PRESETS}


def list_provider_presets() -> list[dict[str, Any]]:
    return [preset.to_dict() for preset in PROVIDER_PRESETS]


def get_provider_preset(provider_id: str) -> ProviderPreset:
    return _PRESETS_BY_ID.get(str(provider_id or '').strip().lower(), _PRESETS_BY_ID['custom'])


@dataclass
class LlmConfig:
    provider: str = 'deepseek'
    api_key: str = ''
    base_url: str = ''
    model: str = ''
    protocol: str = ''
    headers: dict[str, str] = field(default_factory=dict)
    reasoning_effort: str = 'medium'  # 'off' | 'low' | 'medium' | 'high'
    temperature: float = 0.1
    max_retries: int = 3
    requires_api_key: bool | None = None
    auth_mode: str = ''  # '' | 'api_key' | 'deepseek-account'
    tools_enabled: bool | None = None  # None inherits the provider preference.

    def resolved(self, *, data_root: Path | None = None) -> 'LlmConfig':
        pid = str(self.provider or 'deepseek').strip().lower()
        entry = get_provider_entry(pid, data_root=data_root)
        preset = get_provider_preset(pid)
        eff_proto = (
            str(self.protocol or '').strip()
            or (str(entry.get('protocol') or '') if entry else '')
            or preset.protocol
        )
        eff_base = (
            str(self.base_url or '').strip()
            or (str(entry.get('baseUrl') or '') if entry else '')
            or preset.base_url
        )
        eff_model = (
            str(self.model or '').strip()
            or (str(entry.get('defaultModel') or '') if entry else '')
            or preset.default_model
        )
        env_var = str(entry.get('envVar') or '') if entry else ''
        raw_explicit_key = str(self.api_key or '').strip()
        if not raw_explicit_key:
            resolved_key, _src, _det = get_provider_secret(
                pid, env_var=env_var, data_root=data_root
            )
            eff_key = resolved_key
        else:
            resolved_key, _src, _det = get_provider_secret(
                pid, env_var=env_var, raw_override=raw_explicit_key, data_root=data_root
            )
            eff_key = resolved_key

        eff_headers: dict[str, str] = {}
        if entry and isinstance(entry.get('headers'), Mapping):
            eff_headers.update({str(k): str(v) for k, v in entry['headers'].items()})
        if self.headers:
            eff_headers.update({str(k): str(v) for k, v in self.headers.items()})

        eff_auth_mode = str(self.auth_mode or '').strip().lower()
        if pid == 'deepseek' and not raw_explicit_key:
            want_account = (
                eff_auth_mode in ('account', 'deepseek-account')
                or (
                    not eff_auth_mode
                    and (
                        (entry and entry.get('authMode') == 'account')
                        or not eff_key
                    )
                )
            )
            if want_account:
                acc_tok, _asrc, _adet = get_deepseek_account_token(data_root=data_root)
                if acc_tok:
                    eff_auth_mode = 'deepseek-account'
                    eff_key = acc_tok
                    eff_proto = 'anthropic-messages'
                    if (
                        not str(self.base_url or '').strip()
                        or eff_base.rstrip('/') in ('https://api.deepseek.com', 'https://api.deepseek.com/v1')
                    ):
                        eff_base = DEEPSEEK_ACCOUNT_BASE_URL
                    eff_headers.update(deepseek_account_headers(acc_tok))
                elif eff_auth_mode in ('account', 'deepseek-account'):
                    eff_auth_mode = 'deepseek-account'
                    eff_key = ''

        req_key = (
            self.requires_api_key
            if self.requires_api_key is not None
            else (bool(entry.get('requiresApiKey', True)) if entry else preset.requires_api_key)
        )
        effort = str(self.reasoning_effort or '').strip().lower()
        if effort not in ('', 'off', 'on', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'):
            effort = ''

        return LlmConfig(
            provider=pid,
            api_key=eff_key,
            base_url=eff_base,
            model=eff_model,
            protocol=eff_proto,
            headers=eff_headers,
            reasoning_effort=effort,
            temperature=float(self.temperature),
            max_retries=max(1, min(6, int(self.max_retries))),
            requires_api_key=req_key,
            auth_mode=eff_auth_mode,
            tools_enabled=(
                self.tools_enabled if self.tools_enabled is not None else (entry or {}).get('toolsEnabled', True)
            ),
        )


def config_from_settings(
    settings: Mapping[str, Any] | None,
    override: Mapping[str, Any] | None = None,
    *,
    role: str = 'default',
    data_root: Path | None = None,
) -> LlmConfig:
    """Resolve effective :class:`LlmConfig` from multi-provider vault + OS keyring."""
    user_cfg = load_user_ai_config(data_root)
    src = dict(settings or {})
    ov = dict(override or {})

    role_cfg = (user_cfg.get('roles') or {}).get(role) or {}
    default_role = (user_cfg.get('roles') or {}).get('default') or {}
    if not role_cfg.get('provider'):
        role_cfg = default_role

    provider = str(
        ov.get('provider')
        or role_cfg.get('provider')
        or src.get('ai_provider')
        or 'deepseek'
    ).strip().lower()
    model = str(
        ov.get('model')
        or (role_cfg.get('model') if not ov.get('provider') else '')
        or (src.get('ai_model') if not ov.get('provider') else '')
        or ''
    ).strip()
    api_key = str(
        ov['apiKey'] if 'apiKey' in ov else (ov.get('api_key') if 'api_key' in ov else src.get('ai_api_key', ''))
    ).strip()
    base_url = str(
        ov['baseUrl'] if 'baseUrl' in ov else (ov.get('base_url') if 'base_url' in ov else '')
    ).strip()
    protocol = str(ov.get('protocol') or '').strip()
    auth_mode = str(ov.get('authMode') or ov.get('auth_mode') or '').strip().lower()
    headers = dict(ov.get('headers')) if isinstance(ov.get('headers'), Mapping) else {}
    effort = str(
        ov.get('reasoningEffort')
        or ov.get('reasoning_effort')
        or role_cfg.get('effort')
        or user_cfg.get('reasoningEffort')
        or ''
    ).strip().lower()

    temp_raw = ov.get('temperature', user_cfg.get('temperature', src.get('ai_temperature', 0.1)))
    try:
        temp = float(temp_raw) if temp_raw is not None else 0.1
    except (TypeError, ValueError):
        temp = 0.1
    retries_raw = ov.get('maxRetries', user_cfg.get('maxRetries', src.get('ai_max_retries', 3)))
    try:
        max_retries = int(retries_raw) if retries_raw is not None else 3
    except (TypeError, ValueError):
        max_retries = 3

    return LlmConfig(
        provider=provider,
        api_key=api_key,
        base_url=base_url,
        model=model,
        protocol=protocol,
        headers=headers,
        reasoning_effort=effort,
        temperature=temp,
        max_retries=max_retries,
        auth_mode=auth_mode,
        tools_enabled=ov.get('toolsEnabled') if isinstance(ov.get('toolsEnabled'), bool) else None,
    ).resolved(data_root=data_root)


def build_model_settings(
    config: LlmConfig,
    *,
    data_root: Path | None = None,
    max_tokens: int | None = None,
) -> dict[str, Any]:
    """Build provider- and model-accurate Pydantic AI ``model_settings``."""
    limits = resolve_model_limits(
        config.provider,
        config.model,
        config.protocol,
        reasoning_effort=config.reasoning_effort,
        data_root=data_root,
    )
    eff_max_tokens = (
        max(512, int(max_tokens))
        if isinstance(max_tokens, int) and max_tokens > 0
        else int(limits['effectiveMaxOutput'])
    )
    settings: dict[str, Any] = {
        'temperature': config.temperature,
        'max_tokens': eff_max_tokens,
    }
    spec = resolve_model_thinking_spec(config.provider, config.protocol, config.model)
    mode = spec['mode']
    options: list[str] = list(spec.get('options') or ())
    wire = spec.get('wire', 'none')

    if mode == 'none' or not options:
        return settings

    effort = str(config.reasoning_effort or '').strip().lower()
    if effort not in options:
        effort = str(spec.get('default') or options[0])

    if wire == 'always_on':
        # Reasoning models like deepseek-reasoner / grok-4 reject temperature/effort flags,
        # while still honoring max_tokens output bounds.
        return {'max_tokens': eff_max_tokens}

    if wire == 'deepseek_effort':
        is_anthropic_wire = str(config.protocol or '').lower() in ('anthropic', 'anthropic-messages')
        if is_anthropic_wire:
            if effort == 'off':
                settings['extra_body'] = {'thinking': {'type': 'disabled'}}
            else:
                settings.pop('temperature', None)
                settings['extra_body'] = {
                    'thinking': {'type': 'enabled'},
                    'output_config': {'effort': effort},
                }
            return settings
        if effort == 'off':
            settings['extra_body'] = {
                'thinking': {'type': 'disabled'},
                'reasoning_effort': 'none',
            }
        else:
            settings.pop('temperature', None)
            settings['extra_body'] = {
                'thinking': {'type': 'enabled'},
                'reasoning_effort': effort,
            }
        return settings

    if wire == 'deepseek_thinking':
        settings['extra_body'] = {
            'thinking': {'type': 'enabled' if effort != 'off' else 'disabled'}
        }
        return settings

    if wire == 'qwen_enable_thinking':
        settings['extra_body'] = {'enable_thinking': effort != 'off'}
        return settings

    if wire == 'openai_effort':
        if effort != 'off':
            settings['openai_reasoning_effort'] = effort
            settings.pop('temperature', None)
        return settings

    if wire == 'pydantic_thinking':
        if effort == 'off':
            settings['thinking'] = False
        else:
            settings['thinking'] = effort
            if str(config.protocol or '').lower() in ('anthropic', 'anthropic-messages', 'openai', 'openai-completions', 'openai-responses'):
                settings.pop('temperature', None)
        return settings

    return settings


def build_pydantic_model(config: LlmConfig, *, data_root: Path | None = None) -> Any:
    """Instantiate the matching ``pydantic_ai`` model for ``config``."""
    cfg = config.resolved(data_root=data_root)
    if not cfg.model:
        raise ValueError(f'No model configured for provider {cfg.provider}')
    if cfg.requires_api_key and not cfg.api_key:
        raise ValueError(f'API key is required for provider {cfg.provider}')

    proto = str(cfg.protocol or 'openai-completions').lower()

    http_client = None
    if cfg.headers:
        try:
            import httpx

            http_client = httpx.AsyncClient(headers=cfg.headers)
        except Exception:
            try:
                import httpx2 as httpx

                http_client = httpx.AsyncClient(headers=cfg.headers)
            except Exception:
                http_client = None

    if proto == 'deepseek':
        from pydantic_ai.models.openai import OpenAIChatModel
        from pydantic_ai.providers.deepseek import DeepSeekProvider

        kwargs: dict[str, Any] = {'api_key': cfg.api_key}
        if cfg.base_url and cfg.base_url.rstrip('/') != 'https://api.deepseek.com':
            kwargs['base_url'] = cfg.base_url
        if http_client is not None:
            kwargs['http_client'] = http_client
        return OpenAIChatModel(cfg.model, provider=DeepSeekProvider(**kwargs))

    if proto in ('anthropic', 'anthropic-messages'):
        from pydantic_ai.models.anthropic import AnthropicModel
        from pydantic_ai.providers.anthropic import AnthropicProvider

        if cfg.auth_mode == 'deepseek-account':
            import anthropic

            # DeepSeek Account route authenticates strictly via ``x-dsh-auth-token``
            # (omit Anthropic's default ``x-api-key`` / ``authorization`` headers).
            ds_headers: dict[str, Any] = {
                **cfg.headers,
                'x-api-key': anthropic.omit,
                'authorization': anthropic.omit,
            }
            client = anthropic.AsyncAnthropic(
                api_key='deepseek-account',
                base_url=cfg.base_url or DEEPSEEK_ACCOUNT_BASE_URL,
                default_headers=ds_headers,
            )
            return AnthropicModel(cfg.model, provider=AnthropicProvider(anthropic_client=client))

        kwargs = {'api_key': cfg.api_key}
        if cfg.base_url and cfg.base_url.rstrip('/') != 'https://api.anthropic.com':
            kwargs['base_url'] = cfg.base_url
        if http_client is not None:
            kwargs['http_client'] = http_client
        return AnthropicModel(cfg.model, provider=AnthropicProvider(**kwargs))

    if proto in ('google', 'google-generative-ai'):
        from pydantic_ai.models.google import GoogleModel
        from pydantic_ai.providers.google import GoogleProvider

        kwargs = {'api_key': cfg.api_key}
        if cfg.base_url:
            kwargs['base_url'] = cfg.base_url
        if http_client is not None:
            kwargs['http_client'] = http_client
        return GoogleModel(cfg.model, provider=GoogleProvider(**kwargs))

    from pydantic_ai.models.openai import OpenAIChatModel, OpenAIResponsesModel
    from pydantic_ai.providers.openai import OpenAIProvider

    if not cfg.base_url:
        raise ValueError(f'Base URL is required for provider {cfg.provider}')
    kwargs = {
        'base_url': cfg.base_url,
        'api_key': cfg.api_key or 'local-no-key',
    }
    if http_client is not None:
        kwargs['http_client'] = http_client
    model_class = OpenAIResponsesModel if proto == 'openai-responses' else OpenAIChatModel
    return model_class(cfg.model, provider=OpenAIProvider(**kwargs))


def test_connection(
    config: LlmConfig,
    *,
    model_override: Any = None,
    data_root: Path | None = None,
    timeout_sec: float = 25.0,
) -> dict[str, Any]:
    """Send a minimal test message to verify model reachability and non-empty reply."""
    import asyncio
    from pydantic_ai import Agent

    cfg = config.resolved(data_root=data_root)
    t0 = time.time()
    try:
        model = (
            model_override
            if model_override is not None
            else build_pydantic_model(cfg, data_root=data_root)
        )
        agent = Agent(model, instructions='Reply with the single word OK.')

        async def _ping() -> Any:
            return await asyncio.wait_for(agent.run('Ping'), timeout=max(3.0, float(timeout_sec)))

        result = asyncio.run(_ping())
        reply = str(result.output or '').strip()
        latency_ms = int((time.time() - t0) * 1000)
        if not reply:
            return {
                'ok': False,
                'provider': cfg.provider,
                'model': cfg.model,
                'reply': '',
                'latencyMs': latency_ms,
                'error': 'Model returned an empty response (no reply)',
            }
        return {
            'ok': True,
            'provider': cfg.provider,
            'model': cfg.model,
            'reply': reply[:120],
            'latencyMs': latency_ms,
            'error': '',
        }
    except TimeoutError:
        return {
            'ok': False,
            'provider': cfg.provider,
            'model': cfg.model,
            'reply': '',
            'latencyMs': int((time.time() - t0) * 1000),
            'error': f'No response within {int(timeout_sec)}s (timeout)',
        }
    except Exception as exc:
        return {
            'ok': False,
            'provider': cfg.provider,
            'model': cfg.model,
            'reply': '',
            'latencyMs': int((time.time() - t0) * 1000),
            'error': f'{type(exc).__name__}: {exc}',
        }
