"""Unified multi-provider AI catalog, models.dev sync, remote /models & omp import.

Combines four authoritative sources into one clean provider/model registry:
1. Built-in curated provider specs (protocols, base URLs, env vars, icons).
2. ``genai-prices`` offline snapshot (47+ providers, up-to-date context windows
   and token pricing bundled directly with ``pydantic-ai``).
3. ``models.dev`` live catalog sync (``https://models.dev/api.json`` cached to
   ``<data_root>/work/cache/ai/catalog/models-dev.json``).
4. Per-user multi-provider config (``<data_root>/work/config/ai/ai-providers.json``) for
   custom providers, custom headers, remote ``/models`` discovery, model roles
   (``default`` / ``fast``), reasoning effort, and one-click ``~/.omp`` import.

API keys are NEVER written into ``ai-providers.json``; all credentials live in
:mod:`studio.ai.secrets` (OS native keyring with ``0600`` local fallback).
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import time
from typing import Any

from studio.ai.deepseek_account import (
    ACCOUNT_BUILTIN_MODELS,
    fetch_deepseek_account_models,
    has_deepseek_account_cached,
    has_deepseek_account_token,
)
from studio.ai.secrets import (
    delete_provider_secret,
    get_provider_secret,
    get_provider_secret_metadata,
    is_os_keyring_locked,
    keyring_status,
    mask_secret,
    set_provider_secret,
)
from studio.paths import data_root as default_data_root
from studio.paths import Work

__all__ = [
    'MODELS_DEV_URL',
    'fetch_remote_models',
    'get_provider_entry',
    'import_from_omp',
    'load_ai_registry_state',
    'load_user_ai_config',
    'resolve_model_limits',
    'resolve_model_supports_vision',
    'resolve_model_thinking_spec',
    'save_user_ai_config',
    'sync_models_dev',
]

MODELS_DEV_URL = 'https://models.dev/api.json'
LEGACY_MODEL_CUTOFF = '2026-01-01'

_ISO_DATE_RE = re.compile(r'\b(202[0-9])[-_](0[1-9]|1[0-2])(?:[-_](0[1-9]|[12]\d|3[01]))?\b')
_COMPACT_DATE_RE = re.compile(r'(?:^|[^0-9])(202[0-9])(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?:[^0-9]|$)')

# Rolling/latest unversioned aliases that always track the vendor's current flagship.
_ROLLING_CURRENT_RE = re.compile(
    r'^(?:deepseek-chat|deepseek-reasoner|qwen-plus|qwen-max|qwen-turbo|'
    r'mistral-large-latest|mistral-medium-latest|mistral-small-latest|'
    r'codestral-latest|grok-beta|kimi-latest|glm-4-plus)$',
    re.IGNORECASE,
)

# Curated fallback release-date patterns (most-specific first) for catalog entries
# that lack an explicit ``release_date`` from models.dev or ``created`` from /models.
_FALLBACK_RELEASE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # 2026+ releases
    (re.compile(r'(?:claude[-_.])?(?:opus|sonnet|haiku)[-_.]?4[-_.]?6|\bclaude[-_.]?4[-_.]?6', re.I), '2026-02-17'),
    (re.compile(r'\bgpt[-_.]?5[-_.]?4\b', re.I), '2026-05-01'),
    (re.compile(r'\bgpt[-_.]?5[-_.]?3\b', re.I), '2026-03-15'),
    (re.compile(r'\bgpt[-_.]?5[-_.]?2\b', re.I), '2026-01-20'),
    (re.compile(r'\bgemini[-_.]?3(?:\.\d+)?', re.I), '2026-02-01'),
    (re.compile(r'\bdeepseek[-_.]?(?:v4(?:\.\d+)?|flash)', re.I), '2026-03-01'),
    (re.compile(r'\bqwen[-_.]?4\b|\bqwen4[-_.]|\bqwen[-_.]?3\.5\b', re.I), '2026-02-15'),
    (re.compile(r'\bkimi[-_.]?k2\.5\b', re.I), '2026-01-27'),
    (re.compile(r'\bglm[-_.]?(?:4\.[789]|5(?:\.\d+)?)\b', re.I), '2026-02-01'),
    (re.compile(r'\bminimax[-_.]?m2', re.I), '2026-01-15'),
    (re.compile(r'\bgrok[-_.]?4\.2|\bgrok[-_.]?5\b', re.I), '2026-03-01'),
    (re.compile(r'\bllama[-_.]?4\b', re.I), '2026-01-10'),
    # 2025 releases
    (re.compile(r'\bgpt[-_.]?5[-_.]?1\b', re.I), '2025-11-13'),
    (re.compile(r'\bgpt[-_.]?5(?:\b|[-_](?:mini|nano|pro|chat|codex))', re.I), '2025-08-07'),
    (re.compile(r'(?:claude[-_.])?(?:opus|sonnet|haiku)[-_.]?4[-_.]?5|\bclaude[-_.]?4[-_.]?5', re.I), '2025-10-15'),
    (re.compile(r'(?:claude[-_.])?(?:opus|sonnet)[-_.]?4\b|\bclaude[-_.]?4(?:\b|[-_.]?0)', re.I), '2025-05-22'),
    (re.compile(r'claude[-_.]?3[-_.]?7', re.I), '2025-02-24'),
    (re.compile(r'\bgpt[-_.]?4\.5\b', re.I), '2025-02-27'),
    (re.compile(r'\bgpt[-_.]?4\.1\b', re.I), '2025-04-14'),
    (re.compile(r'\bo4[-_.]?mini\b|\bo3\b|\bo3[-_.]?(?:mini|pro)\b', re.I), '2025-04-16'),
    (re.compile(r'\bgemini[-_.]?2\.5\b', re.I), '2025-03-25'),
    (re.compile(r'\bdeepseek[-_.]?v3\.[12]\b', re.I), '2025-09-29'),
    (re.compile(r'\bdeepseek[-_.]?(?:v3|r1)\b', re.I), '2025-01-20'),
    (re.compile(r'\bqwen[-_.]?3\b|\bqwen3[-_.]', re.I), '2025-04-29'),
    (re.compile(r'\bkimi[-_.]?k2\b', re.I), '2025-07-11'),
    (re.compile(r'\bglm[-_.]?4\.[56]\b', re.I), '2025-07-28'),
    (re.compile(r'\bminimax[-_.]?m1\b', re.I), '2025-06-16'),
    (re.compile(r'\bgrok[-_.]?4\b', re.I), '2025-07-09'),
    (re.compile(r'\bgrok[-_.]?3\b', re.I), '2025-02-17'),
    # 2024 & earlier releases
    (re.compile(r'\bgemini[-_.]?2\.0\b', re.I), '2024-12-11'),
    (re.compile(r'\bgemini[-_.]?1\.[05]\b', re.I), '2024-02-15'),
    (re.compile(r'\bo1\b|\bo1[-_.]?(?:mini|preview|pro)\b', re.I), '2024-12-05'),
    (re.compile(r'\bgpt[-_.]?4o\b', re.I), '2024-05-13'),
    (re.compile(r'\bgpt[-_.]?4[-_.]?turbo\b', re.I), '2024-04-09'),
    (re.compile(r'\bgpt[-_.]?4\b', re.I), '2023-03-14'),
    (re.compile(r'\bgpt[-_.]?3\.5\b', re.I), '2023-03-01'),
    (re.compile(r'claude[-_.]?3[-_.]?5', re.I), '2024-06-20'),
    (re.compile(r'claude[-_.]?3\b', re.I), '2024-03-04'),
    (re.compile(r'claude[-_.]?2\b', re.I), '2023-07-11'),
    (re.compile(r'\bdeepseek[-_.]?v2\b', re.I), '2024-05-07'),
    (re.compile(r'\bqwen[-_.]?2\.5\b|\bqwen2\.5', re.I), '2024-09-19'),
    (re.compile(r'\bqwen[-_.]?2\b|\bqwen2[-_.]', re.I), '2024-06-07'),
    (re.compile(r'\bllama[-_.]?3\.[123]\b', re.I), '2024-07-23'),
    (re.compile(r'\bllama[-_.]?3\b', re.I), '2024-04-18'),
    (re.compile(r'\bgrok[-_.]?2\b', re.I), '2024-08-13'),
    (re.compile(r'\bglm[-_.]?4\b', re.I), '2024-06-05'),
)


def _normalize_release_date(raw: Any) -> str:
    """Normalize an ISO date string or Unix timestamp into ``YYYY-MM-DD``."""
    if raw is None or isinstance(raw, bool):
        return ''
    if isinstance(raw, (int, float)):
        ts = float(raw)
        if ts > 1_000_000_000_000:
            ts /= 1000.0
        if 1_577_836_800 <= ts <= 2_524_608_000:  # 2020-01-01 .. 2050-01-01
            return datetime.fromtimestamp(ts, tz=timezone.utc).strftime('%Y-%m-%d')
        return ''
    text = str(raw).strip()
    if not text:
        return ''
    m = _ISO_DATE_RE.search(text)
    if m:
        return f'{m.group(1)}-{m.group(2)}-{m.group(3) or "01"}'
    m2 = _COMPACT_DATE_RE.search(text)
    if m2:
        return f'{m2.group(1)}-{m2.group(2)}-{m2.group(3)}'
    return ''


def _infer_model_vision(
    model_id: str,
    name: str = '',
    description: str = '',
    *,
    modalities: Mapping[str, Any] | None = None,
    explicit: Any = None,
) -> bool:
    """Infer whether a model accepts image/vision inputs from metadata or known multimodal families."""
    if isinstance(explicit, bool):
        return explicit
    if isinstance(modalities, Mapping):
        in_mods = modalities.get('input')
        if isinstance(in_mods, (list, tuple, set)):
            return any(str(m).strip().lower() in ('image', 'vision', 'video') for m in in_mods)
    low = f'{model_id} {name} {description}'.lower()
    if any(k in low for k in ('embedding', 'tts', 'whisper', 'rerank', 'deepseek-v4-pro', 'deepseek-reasoner')):
        return False
    return any(
        k in low
        for k in (
            'vision',
            'visual',
            'multimodal',
            'image',
            '-vl',
            'vl-',
            '4o',
            '4.1',
            'gpt-5',
            'gpt-6',
            'gemini',
            'claude',
            'deepseek-flash',
            'deepseek-v4.1',
            'glm-5',
            'glm-4v',
            'kimi-k2.5',
            'group/cheap-first',
        )
    )


def _infer_model_release_date(model_id: str, name: str = '', explicit: Any = None) -> str:
    """Return ``YYYY-MM-DD`` release date from explicit metadata, ID date, or known family."""
    norm = _normalize_release_date(explicit)
    if norm:
        return norm
    tail = str(model_id or '').strip().rsplit('/', 1)[-1]
    from_id = _normalize_release_date(tail)
    if from_id:
        return from_id
    combined = f'{tail} {name}'
    for pattern, date_str in _FALLBACK_RELEASE_PATTERNS:
        if pattern.search(combined):
            return date_str
    return ''


def _is_legacy_model(model: Mapping[str, Any]) -> bool:
    """Return True if ``model`` is deprecated or released earlier than ``2026-01-01``."""
    if str(model.get('source') or '') == 'custom':
        return False
    tail = str(model.get('id') or '').strip().rsplit('/', 1)[-1]
    if _ROLLING_CURRENT_RE.fullmatch(tail):
        return False
    if model.get('deprecated'):
        return True
    rdate = str(model.get('releaseDate') or '').strip()
    if rdate and rdate < LEGACY_MODEL_CUTOFF:
        return True
    return False

#: Curated first-class provider metadata (order = default sidebar order).
CURATED_PROVIDERS: tuple[dict[str, Any], ...] = (
    {
        'id': 'deepseek',
        'name': 'DeepSeek',
        'protocol': 'deepseek',
        'baseUrl': 'https://api.deepseek.com',
        'envVar': 'DEEPSEEK_API_KEY',
        'icon': 'deepseek',
        'defaultModel': 'deepseek-chat',
        'requiresApiKey': True,
        'docsUrl': 'https://platform.deepseek.com',
        'genaiId': 'deepseek',
        'modelsDevId': 'deepseek',
    },
    {
        'id': 'openai',
        'name': 'OpenAI',
        'protocol': 'openai-completions',
        'baseUrl': 'https://api.openai.com/v1',
        'envVar': 'OPENAI_API_KEY',
        'icon': 'openai',
        'defaultModel': 'gpt-4.1-mini',
        'requiresApiKey': True,
        'docsUrl': 'https://platform.openai.com',
        'genaiId': 'openai',
        'modelsDevId': 'openai',
    },
    {
        'id': 'anthropic',
        'name': 'Anthropic Claude',
        'protocol': 'anthropic-messages',
        'baseUrl': 'https://api.anthropic.com',
        'envVar': 'ANTHROPIC_API_KEY',
        'icon': 'claude',
        'defaultModel': 'claude-sonnet-4-5',
        'requiresApiKey': True,
        'docsUrl': 'https://console.anthropic.com',
        'genaiId': 'anthropic',
        'modelsDevId': 'anthropic',
    },
    {
        'id': 'google',
        'name': 'Google Gemini',
        'protocol': 'google-generative-ai',
        'baseUrl': '',
        'envVar': 'GEMINI_API_KEY',
        'icon': 'gemini',
        'defaultModel': 'gemini-2.5-flash',
        'requiresApiKey': True,
        'docsUrl': 'https://aistudio.google.com',
        'genaiId': 'google',
        'modelsDevId': 'google',
    },
    {
        'id': 'openrouter',
        'name': 'OpenRouter',
        'protocol': 'openai-completions',
        'baseUrl': 'https://openrouter.ai/api/v1',
        'envVar': 'OPENROUTER_API_KEY',
        'icon': 'openrouter',
        'defaultModel': 'deepseek/deepseek-chat-v3-0324',
        'requiresApiKey': True,
        'docsUrl': 'https://openrouter.ai',
        'genaiId': 'openrouter',
        'modelsDevId': 'openrouter',
    },
    {
        'id': 'dashscope',
        'name': '阿里云百炼 (Qwen)',
        'protocol': 'openai-completions',
        'baseUrl': 'https://dashscope.aliyuncs.com/compatible-mode/v1',
        'envVar': 'DASHSCOPE_API_KEY',
        'icon': 'qwen',
        'defaultModel': 'qwen-plus',
        'requiresApiKey': True,
        'docsUrl': 'https://bailian.console.aliyun.com',
        'modelsDevId': 'alibaba',
        'fallbackModels': [
            {'id': 'qwen-plus', 'name': 'Qwen Plus', 'contextWindow': 131072, 'toolCall': True},
            {'id': 'qwen-max', 'name': 'Qwen Max', 'contextWindow': 131072, 'toolCall': True},
            {'id': 'qwen3-coder-plus', 'name': 'Qwen3 Coder Plus', 'contextWindow': 1000000, 'toolCall': True, 'reasoning': True},
        ],
    },
    {
        'id': 'moonshot',
        'name': 'Moonshot (Kimi)',
        'protocol': 'openai-completions',
        'baseUrl': 'https://api.moonshot.cn/v1',
        'envVar': 'MOONSHOT_API_KEY',
        'icon': 'kimi',
        'defaultModel': 'kimi-k2-0711-preview',
        'requiresApiKey': True,
        'docsUrl': 'https://platform.moonshot.cn',
        'genaiId': 'moonshotai',
        'modelsDevId': 'moonshotai-cn',
    },
    {
        'id': 'siliconflow',
        'name': '硅基流动 (SiliconFlow)',
        'protocol': 'openai-completions',
        'baseUrl': 'https://api.siliconflow.cn/v1',
        'envVar': 'SILICONFLOW_API_KEY',
        'icon': 'siliconcloud',
        'defaultModel': 'deepseek-ai/DeepSeek-V3',
        'requiresApiKey': True,
        'docsUrl': 'https://cloud.siliconflow.cn',
        'modelsDevId': 'siliconflow',
        'fallbackModels': [
            {'id': 'deepseek-ai/DeepSeek-V3', 'name': 'DeepSeek V3', 'contextWindow': 128000, 'toolCall': True},
            {'id': 'deepseek-ai/DeepSeek-R1', 'name': 'DeepSeek R1', 'contextWindow': 128000, 'reasoning': True, 'toolCall': True},
            {'id': 'Qwen/Qwen3-32B', 'name': 'Qwen3 32B', 'contextWindow': 131072, 'toolCall': True},
        ],
    },
    {
        'id': 'zhipu',
        'name': '智谱清言 (GLM)',
        'protocol': 'openai-completions',
        'baseUrl': 'https://open.bigmodel.cn/api/paas/v4',
        'envVar': 'ZHIPU_API_KEY',
        'icon': 'zhipu',
        'defaultModel': 'glm-4.5',
        'requiresApiKey': True,
        'docsUrl': 'https://open.bigmodel.cn',
        'genaiId': 'zhipuai',
        'modelsDevId': 'zhipuai',
    },
    {
        'id': 'xai',
        'name': 'xAI (Grok)',
        'protocol': 'openai-completions',
        'baseUrl': 'https://api.x.ai/v1',
        'envVar': 'XAI_API_KEY',
        'icon': 'xai',
        'defaultModel': 'grok-3-mini',
        'requiresApiKey': True,
        'docsUrl': 'https://console.x.ai',
        'genaiId': 'x-ai',
        'modelsDevId': 'xai',
    },
    {
        'id': 'groq',
        'name': 'Groq',
        'protocol': 'openai-completions',
        'baseUrl': 'https://api.groq.com/openai/v1',
        'envVar': 'GROQ_API_KEY',
        'icon': 'groq',
        'defaultModel': 'llama-3.3-70b-versatile',
        'requiresApiKey': True,
        'docsUrl': 'https://console.groq.com',
        'genaiId': 'groq',
        'modelsDevId': 'groq',
    },
    {
        'id': 'mistral',
        'name': 'Mistral AI',
        'protocol': 'openai-completions',
        'baseUrl': 'https://api.mistral.ai/v1',
        'envVar': 'MISTRAL_API_KEY',
        'icon': 'mistral',
        'defaultModel': 'mistral-large-latest',
        'requiresApiKey': True,
        'docsUrl': 'https://console.mistral.ai',
        'genaiId': 'mistral',
        'modelsDevId': 'mistral',
    },
    {
        'id': 'minimax',
        'name': 'MiniMax',
        'protocol': 'openai-completions',
        'baseUrl': 'https://api.minimax.chat/v1',
        'envVar': 'MINIMAX_API_KEY',
        'icon': 'minimax',
        'defaultModel': 'MiniMax-M1',
        'requiresApiKey': True,
        'docsUrl': 'https://platform.minimaxi.com',
        'genaiId': 'minimax',
        'modelsDevId': 'minimax',
    },
    {
        'id': 'together',
        'name': 'Together AI',
        'protocol': 'openai-completions',
        'baseUrl': 'https://api.together.xyz/v1',
        'envVar': 'TOGETHER_API_KEY',
        'icon': 'together',
        'defaultModel': 'deepseek-ai/DeepSeek-V3',
        'requiresApiKey': True,
        'docsUrl': 'https://api.together.xyz',
        'genaiId': 'together',
        'modelsDevId': 'togetherai',
    },
    {
        'id': 'fireworks',
        'name': 'Fireworks AI',
        'protocol': 'openai-completions',
        'baseUrl': 'https://api.fireworks.ai/inference/v1',
        'envVar': 'FIREWORKS_API_KEY',
        'icon': 'fireworks',
        'defaultModel': 'accounts/fireworks/models/deepseek-v3',
        'requiresApiKey': True,
        'docsUrl': 'https://fireworks.ai',
        'genaiId': 'fireworks',
        'modelsDevId': 'fireworks-ai',
    },
    {
        'id': 'ollama',
        'name': 'Ollama (Local)',
        'protocol': 'openai-completions',
        'baseUrl': 'http://localhost:11434/v1',
        'envVar': '',
        'icon': 'ollama',
        'defaultModel': 'qwen2.5-coder:14b',
        'requiresApiKey': False,
        'docsUrl': 'https://ollama.com',
        'fallbackModels': [
            {'id': 'qwen2.5-coder:14b', 'name': 'Qwen 2.5 Coder 14B', 'contextWindow': 32768, 'toolCall': True},
            {'id': 'deepseek-r1:14b', 'name': 'DeepSeek R1 14B', 'contextWindow': 65536, 'reasoning': True},
            {'id': 'llama3.1:8b', 'name': 'Llama 3.1 8B', 'contextWindow': 131072, 'toolCall': True},
        ],
    },
)

_CURATED_BY_ID: dict[str, dict[str, Any]] = {p['id']: p for p in CURATED_PROVIDERS}


def _config_path(data_root: Path | None = None) -> Path:
    root = Path(data_root) if data_root is not None else default_data_root()
    return root / Work.AI_PROVIDERS


def _models_dev_cache_path(data_root: Path | None = None) -> Path:
    root = Path(data_root) if data_root is not None else default_data_root()
    return root / Work.AI_CATALOG / 'models-dev.json'


def _default_user_config() -> dict[str, Any]:
    return {
        'version': 2,
        'roles': {
            'default': {'provider': 'deepseek', 'model': 'deepseek-chat', 'effort': ''},
            'fast': {'provider': '', 'model': '', 'effort': ''},
        },
        'reasoningEffort': '',
        'temperature': 0.1,
        'maxRetries': 3,
        'providers': {},  # provider_id -> {name?, protocol?, baseUrl?, headers?, custom?, enabled?, customModels?, remoteModels?}
    }


_EFFORT_ORDER: tuple[str, ...] = ('off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max')


def _pget(prof: Any, key: str, default: Any = False) -> Any:
    if isinstance(prof, Mapping):
        return prof.get(key, default)
    return getattr(prof, key, default)


def resolve_model_thinking_spec(
    provider_id: str,
    protocol: str,
    model_id: str,
    *,
    description: str = '',
    reasoning_flag: bool | None = None,
) -> dict[str, Any]:
    """Return accurate per-model thinking/reasoning capabilities and valid options.

    Combines ``pydantic_ai.profiles`` (for OpenAI, Anthropic, Google, Grok,
    DeepSeek) with known binary-toggle thinking models (DeepSeek V4/V3.2,
    Qwen3, GLM-4.5) so the UI and wire settings only offer levels the model
    genuinely supports.
    """
    pid = str(provider_id or '').strip().lower()
    proto = str(protocol or '').strip().lower()
    mid = str(model_id or '').strip().lower()
    tail = mid.rsplit('/', 1)[-1]
    desc_low = str(description or '').lower()

    # 1. DeepSeek family (native or via relay/OpenRouter)
    if pid == 'deepseek' or proto == 'deepseek' or 'deepseek' in tail:
        if 'reasoner' in tail or 'r1' in tail:
            return {'mode': 'always_on', 'options': ['on'], 'default': 'on', 'wire': 'always_on'}
        if any(k in tail for k in ('deepseek-flash', 'v4')):
            # Official DeepSeek V4 / V4.1 API supports off(none) / low / high / max (default high).
            return {
                'mode': 'effort',
                'options': ['off', 'low', 'high', 'max'],
                'default': 'high',
                'wire': 'deepseek_effort',
            }
        if 'v3.2' in tail or 'non-thinking and thinking' in desc_low:
            return {'mode': 'toggle', 'options': ['off', 'on'], 'default': 'on', 'wire': 'deepseek_thinking'}
        return {'mode': 'none', 'options': [], 'default': '', 'wire': 'none'}

    # 2. Anthropic Claude family
    if pid == 'anthropic' or proto == 'anthropic-messages' or 'claude' in tail:
        try:
            from pydantic_ai.profiles.anthropic import anthropic_model_profile

            prof = anthropic_model_profile(tail)
            if prof and _pget(prof, 'supports_thinking', False):
                opts = [] if _pget(prof, 'thinking_always_enabled', False) else ['off']
                opts.extend(['low', 'medium', 'high'])
                if _pget(prof, 'anthropic_supports_xhigh_effort', False):
                    opts.append('xhigh')
                if _pget(prof, 'anthropic_supports_max_effort', False):
                    opts.append('max')
                return {
                    'mode': 'effort',
                    'options': opts,
                    'default': 'medium' if _pget(prof, 'thinking_enabled_by_default', False) else 'off',
                    'wire': 'pydantic_thinking',
                }
            return {'mode': 'none', 'options': [], 'default': '', 'wire': 'none'}
        except Exception:
            pass

    # 3. Google Gemini family
    if pid == 'google' or proto == 'google-generative-ai' or 'gemini' in tail:
        try:
            from pydantic_ai.profiles.google import google_model_profile

            prof = google_model_profile(tail)
            if prof and _pget(prof, 'supports_thinking', False):
                always = bool(_pget(prof, 'thinking_always_enabled', False))
                opts: list[str] = [] if always else ['off']
                if _pget(prof, 'google_supports_minimal_thinking_level', False) and not always:
                    opts.append('minimal')
                opts.extend(['low', 'medium', 'high'])
                return {
                    'mode': 'effort',
                    'options': opts,
                    'default': 'medium',
                    'wire': 'pydantic_thinking',
                }
            return {'mode': 'none', 'options': [], 'default': '', 'wire': 'none'}
        except Exception:
            pass

    # Use the same provider profile as the SDK, including Chat-only restrictions.
    if pid == 'openai' or tail.startswith(('o1', 'o3', 'o4', 'gpt-')):
        try:
            from pydantic_ai.providers.openai import OpenAIProvider

            prof = OpenAIProvider.model_profile(tail)
            if prof and _pget(prof, 'supports_thinking', False):
                responses = proto == 'openai-responses'
                pinned = _pget(prof, 'openai_reasoning_efforts', None)
                if pinned is None:
                    efforts = {'low', 'medium', 'high'}
                    if _pget(prof, 'openai_supports_reasoning_effort_none'):
                        efforts.add('none')
                    if _pget(prof, 'openai_supports_minimal_reasoning_effort'):
                        efforts.add('minimal')
                else:
                    efforts = set(pinned)
                if 'none' in efforts:
                    efforts.add('off')
                api = 'responses' if responses else 'chat'
                if not _pget(prof, f'openai_{api}_supports_max_reasoning_effort'):
                    efforts.discard('max')
                opts = [level for level in _EFFORT_ORDER if level in efforts]
                if not opts:
                    return {'mode': 'always_on', 'options': ['on'], 'default': 'on', 'wire': 'always_on'}
                return {
                    'mode': 'effort',
                    'options': opts,
                    'default': 'medium' if 'medium' in opts else opts[0],
                    'wire': 'pydantic_thinking',
                    'toolsRequireReasoningOff': not responses and bool(
                        _pget(prof, 'openai_chat_function_tools_require_reasoning_off')
                    ),
                }
            return {'mode': 'none', 'options': [], 'default': '', 'wire': 'none'}
        except Exception:
            pass

    # 5. xAI Grok family
    if pid == 'xai' or 'grok' in tail:
        if 'grok-3-mini' in tail:
            return {'mode': 'effort', 'options': ['low', 'high'], 'default': 'low', 'wire': 'openai_effort'}
        if 'grok-4' in tail:
            return {'mode': 'always_on', 'options': ['on'], 'default': 'on', 'wire': 'always_on'}
        return {'mode': 'none', 'options': [], 'default': '', 'wire': 'none'}

    # 6. Qwen3 / DashScope toggleable thinking models
    if 'qwen3' in tail or 'qwq' in tail:
        if 'qwq' in tail:
            return {'mode': 'always_on', 'options': ['on'], 'default': 'on', 'wire': 'always_on'}
        return {'mode': 'toggle', 'options': ['off', 'on'], 'default': 'on', 'wire': 'qwen_enable_thinking'}

    # 7. Zhipu GLM-4.5+ / Kimi K2 Thinking / MiniMax M1
    if 'glm-4.5' in tail or 'glm-4.6' in tail or 'glm-4.7' in tail or 'glm-5' in tail:
        return {'mode': 'toggle', 'options': ['off', 'on'], 'default': 'on', 'wire': 'deepseek_thinking'}
    if 'thinking' in tail or 'minimax-m1' in tail:
        return {'mode': 'always_on', 'options': ['on'], 'default': 'on', 'wire': 'always_on'}

    # Fallback: use models.dev / genai-prices reasoning flag if explicitly marked.
    if reasoning_flag:
        return {'mode': 'toggle', 'options': ['off', 'on'], 'default': 'on', 'wire': 'none'}
    return {'mode': 'none', 'options': [], 'default': '', 'wire': 'none'}


def load_user_ai_config(data_root: Path | None = None) -> dict[str, Any]:
    """Load non-secret multi-provider configuration from ``ai-providers.json``."""
    cfg = _default_user_config()
    path = _config_path(data_root)
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding='utf-8-sig'))
            if isinstance(raw, dict):
                if isinstance(raw.get('roles'), dict):
                    for role_name in ('default', 'fast'):
                        if isinstance(raw['roles'].get(role_name), dict):
                            cfg['roles'][role_name].update(raw['roles'][role_name])
                if raw.get('reasoningEffort') in ('', 'off', 'on', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'):
                    cfg['reasoningEffort'] = raw['reasoningEffort']
                if isinstance(raw.get('temperature'), (int, float)):
                    cfg['temperature'] = float(raw['temperature'])
                if isinstance(raw.get('maxRetries'), int):
                    cfg['maxRetries'] = max(1, min(6, raw['maxRetries']))
                if isinstance(raw.get('providers'), dict):
                    cfg['providers'] = dict(raw['providers'])
        except (OSError, ValueError):
            pass
    return cfg


def save_user_ai_config(cfg: Mapping[str, Any], data_root: Path | None = None) -> Path:
    """Atomically write non-secret AI configuration (scrubbing any accidental apiKey fields)."""
    clean = json.loads(json.dumps(cfg))
    for pdata in (clean.get('providers') or {}).values():
        if isinstance(pdata, dict):
            pdata.pop('apiKey', None)
            pdata.pop('api_key', None)
    path = _config_path(data_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(path)
    return path


def _load_genai_prices_models() -> dict[str, list[dict[str, Any]]]:
    """Extract normalized model catalog per provider from bundled ``genai-prices``."""
    out: dict[str, list[dict[str, Any]]] = {}
    try:
        from genai_prices import data_snapshot

        snap = data_snapshot.get_snapshot()
    except Exception:
        return out

    for prov in getattr(snap, 'providers', ()) or ():
        pid = str(getattr(prov, 'id', '') or '').strip().lower()
        if not pid:
            continue
        models: list[dict[str, Any]] = []
        for m in getattr(prov, 'models', ()) or ():
            mid = str(getattr(m, 'id', '') or '').strip()
            if not mid or getattr(m, 'deprecated', False):
                continue
            name = str(getattr(m, 'name', '') or mid)
            desc = str(getattr(m, 'description', '') or '')
            ctx_win = getattr(m, 'context_window', None)
            in_cost = None
            out_cost = None
            cache_cost = None
            prices = getattr(m, 'prices', None)
            if prices:
                # ``prices`` is either a ``ModelPrice`` or a ``list[ConditionalPrice]``.
                chosen = prices[-1] if isinstance(prices, (list, tuple)) else prices
                mp = getattr(chosen, 'prices', chosen)
                raw_in = getattr(mp, 'input_mtok', None)
                raw_out = getattr(mp, 'output_mtok', None)
                raw_cache = getattr(mp, 'cache_read_mtok', None)
                if raw_in is not None:
                    try:
                        in_cost = float(raw_in)
                    except (TypeError, ValueError):
                        pass
                if raw_out is not None:
                    try:
                        out_cost = float(raw_out)
                    except (TypeError, ValueError):
                        pass
                if raw_cache is not None:
                    try:
                        cache_cost = float(raw_cache)
                    except (TypeError, ValueError):
                        pass
            low = f'{mid} {name} {desc}'.lower()
            rdate = _infer_model_release_date(mid, name)
            models.append({
                'id': mid,
                'name': name,
                'description': desc[:180],
                'contextWindow': int(ctx_win) if isinstance(ctx_win, (int, float)) else None,
                'maxOutput': None,
                'inputCost': in_cost,
                'outputCost': out_cost,
                'cacheReadCost': cache_cost,
                'reasoning': any(k in low for k in ('reason', 'thinking', 'r1', 'o1', 'o3', 'o4', 'v4', 'pro', 'opus')),
                'toolCall': 'embedding' not in low and 'tts' not in low and 'whisper' not in low,
                'vision': _infer_model_vision(mid, name, desc),
                'releaseDate': rdate,
                'deprecated': bool(getattr(m, 'deprecated', False)),
                'source': 'genai-prices',
            })
        if models:
            out[pid] = models
    return out


def _load_models_dev_cache(data_root: Path | None = None) -> tuple[dict[str, list[dict[str, Any]]], str]:
    """Read cached ``models.dev/api.json`` if present; return ``(by_provider, updated_at)``."""
    cache_path = _models_dev_cache_path(data_root)
    if not cache_path.is_file():
        return {}, ''
    try:
        envelope = json.loads(cache_path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}, ''
    updated_at = str(envelope.get('updatedAt') or '')
    raw_data = envelope.get('data') if isinstance(envelope.get('data'), dict) else envelope
    if not isinstance(raw_data, dict):
        return {}, updated_at

    by_provider: dict[str, list[dict[str, Any]]] = {}
    for pid, pinfo in raw_data.items():
        if not isinstance(pinfo, dict):
            continue
        raw_models = pinfo.get('models')
        if not isinstance(raw_models, dict):
            continue
        rows: list[dict[str, Any]] = []
        for mid, minfo in raw_models.items():
            if not isinstance(minfo, dict):
                continue
            limit = minfo.get('limit') if isinstance(minfo.get('limit'), dict) else {}
            cost = minfo.get('cost') if isinstance(minfo.get('cost'), dict) else {}
            modalities = minfo.get('modalities') if isinstance(minfo.get('modalities'), dict) else {}
            in_mods = modalities.get('input') if isinstance(modalities.get('input'), list) else []
            m_id = str(minfo.get('id') or mid)
            m_name = str(minfo.get('name') or mid)
            rdate = _infer_model_release_date(
                m_id,
                m_name,
                minfo.get('release_date') or minfo.get('last_updated'),
            )
            rows.append({
                'id': m_id,
                'name': m_name,
                'description': '',
                'contextWindow': int(limit['context']) if isinstance(limit.get('context'), (int, float)) else None,
                'maxOutput': int(limit['output']) if isinstance(limit.get('output'), (int, float)) else None,
                'inputCost': float(cost['input']) if isinstance(cost.get('input'), (int, float)) else None,
                'outputCost': float(cost['output']) if isinstance(cost.get('output'), (int, float)) else None,
                'cacheReadCost': float(cost['cache_read']) if isinstance(cost.get('cache_read'), (int, float)) else None,
                'reasoning': bool(minfo.get('reasoning')),
                'toolCall': bool(minfo.get('tool_call', True)),
                'vision': 'image' in in_mods,
                'releaseDate': rdate,
                'deprecated': bool(minfo.get('status') == 'deprecated'),
                'source': 'models.dev',
            })
        if rows:
            by_provider[str(pid).lower()] = rows
    return by_provider, updated_at


def sync_models_dev(data_root: Path | None = None, *, timeout: float = 15.0) -> dict[str, Any]:
    """Download and cache the latest ``models.dev/api.json`` catalog."""
    import urllib.request

    t0 = time.time()
    try:
        req = urllib.request.Request(
            MODELS_DEV_URL,
            headers={'User-Agent': 'Endfield-Studio/1.6'},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode('utf-8')
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError('models.dev response is not a JSON object')
        updated_at = datetime.now(timezone.utc).isoformat()
        cache_path = _models_dev_cache_path(data_root)
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(
            json.dumps({'updatedAt': updated_at, 'data': data}, ensure_ascii=False),
            encoding='utf-8',
        )
        parsed, _ = _load_models_dev_cache(data_root)
        model_count = sum(len(v) for v in parsed.values())
        return {
            'ok': True,
            'providerCount': len(parsed),
            'modelCount': model_count,
            'updatedAt': updated_at,
            'latencyMs': int((time.time() - t0) * 1000),
            'error': '',
        }
    except Exception as exc:
        return {
            'ok': False,
            'providerCount': 0,
            'modelCount': 0,
            'updatedAt': '',
            'latencyMs': int((time.time() - t0) * 1000),
            'error': f'{type(exc).__name__}: {exc}',
        }


def _merge_model_lists(*lists: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge model lists by ``id``; later entries enrich/override earlier ones."""
    merged: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for rows in lists:
        for row in rows:
            mid = str(row.get('id') or '').strip()
            if not mid:
                continue
            if mid not in merged:
                merged[mid] = dict(row)
                order.append(mid)
            else:
                existing = merged[mid]
                for k, v in row.items():
                    if v is not None and v != '':
                        existing[k] = v
    return [merged[mid] for mid in order]


def load_ai_registry_state(
    settings: Mapping[str, Any] | None = None,
    *,
    data_root: Path | None = None,
    probe_keyring: bool = False,
) -> dict[str, Any]:
    """Assemble the complete provider & model catalog for UI and backend runtime.

    By default (``probe_keyring=False``), reads only non-blocking local metadata,
    the ``0600`` vault, and environment variables — NEVER calling
    ``keyring.get_password()`` — so opening the AI tab renders immediately without
    triggering an OS keyring unlock password prompt on Linux/macOS.
    """
    user_cfg = load_user_ai_config(data_root)
    genai_models = _load_genai_prices_models()
    models_dev_models, models_dev_updated = _load_models_dev_cache(data_root)
    can_probe_keyring = probe_keyring and not is_os_keyring_locked()

    # Sync legacy flat settings into default role if user hasn't configured ai-providers.json yet.
    if settings and not _config_path(data_root).is_file():
        legacy_prov = str(settings.get('ai_provider') or '').strip().lower()
        legacy_model = str(settings.get('ai_model') or '').strip()
        legacy_url = str(settings.get('ai_base_url') or '').strip()
        if legacy_prov:
            user_cfg['roles']['default']['provider'] = legacy_prov
        if legacy_model:
            user_cfg['roles']['default']['model'] = legacy_model
        if legacy_prov and legacy_url:
            user_cfg['providers'].setdefault(legacy_prov, {})['baseUrl'] = legacy_url

    providers_out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    def _build_provider_record(
        pid: str,
        base_spec: Mapping[str, Any],
        user_override: Mapping[str, Any],
        *,
        is_custom: bool,
    ) -> dict[str, Any]:
        env_var = str(user_override.get('envVar') or base_spec.get('envVar') or '')
        if can_probe_keyring:
            secret_val, source, detail = get_provider_secret(
                pid, env_var=env_var, data_root=data_root
            )
            has_key = bool(secret_val)
            masked_key = mask_secret(secret_val) if secret_val else ''
        else:
            has_key, masked_key, source, detail = get_provider_secret_metadata(
                pid, env_var=env_var, data_root=data_root
            )
        genai_key = str(base_spec.get('genaiId') or pid).lower()
        mdev_key = str(base_spec.get('modelsDevId') or pid).lower()
        account_signed_in = (
            (
                has_deepseek_account_token(data_root=data_root)
                if can_probe_keyring
                else has_deepseek_account_cached(data_root=data_root)
            )
            if pid == 'deepseek'
            else False
        )
        raw_auth_mode = str(user_override.get('authMode') or '').strip().lower()
        if pid == 'deepseek':
            if raw_auth_mode in ('account', 'api_key'):
                auth_mode = raw_auth_mode
            else:
                auth_mode = 'account' if (account_signed_in and not has_key) else 'api_key'
        else:
            auth_mode = 'api_key'

        models = _merge_model_lists(
            list(base_spec.get('fallbackModels') or ()),
            list(ACCOUNT_BUILTIN_MODELS) if (pid == 'deepseek' and account_signed_in) else [],
            genai_models.get(genai_key, []),
            models_dev_models.get(mdev_key, []),
            list(user_override.get('remoteModels') or ()),
            list(user_override.get('customModels') or ()),
        )
        protocol = str(
            user_override.get('protocol') or base_spec.get('protocol') or 'openai-completions'
        )
        for m in models:
            tspec = resolve_model_thinking_spec(
                pid,
                protocol,
                m['id'],
                description=str(m.get('description') or ''),
                reasoning_flag=bool(m.get('reasoning')),
            )
            m['thinking'] = tspec
            m['reasoning'] = tspec['mode'] != 'none'
            m['vision'] = _infer_model_vision(
                m['id'],
                str(m.get('name') or ''),
                str(m.get('description') or ''),
                modalities=m.get('modalities') if isinstance(m.get('modalities'), Mapping) else None,
                explicit=m.get('vision') if isinstance(m.get('vision'), bool) else None,
            )
            rdate = _infer_model_release_date(
                m['id'],
                str(m.get('name') or ''),
                m.get('releaseDate'),
            )
            m['releaseDate'] = rdate
            tail_id = str(m.get('id') or '').strip().rsplit('/', 1)[-1]
            m['isRolling'] = bool(_ROLLING_CURRENT_RE.fullmatch(tail_id))
            m['isLegacy'] = _is_legacy_model(m)

        def _model_sort_key(m: Mapping[str, Any]) -> tuple[int, int, str, str]:
            is_leg = 1 if m.get('isLegacy') else 0
            rdate = str(m.get('releaseDate') or '')
            # Sort descending by date via complement digits so newest comes first.
            if rdate:
                inv_date = ''.join(chr(ord('9') - (ord(ch) - ord('0'))) if ch.isdigit() else ch for ch in rdate)
                has_date = 0
            else:
                inv_date = 'z'
                has_date = 1
            return (is_leg, has_date, inv_date, str(m.get('id') or '').lower())

        models.sort(key=_model_sort_key)
        default_model = str(
            user_override.get('defaultModel')
            or base_spec.get('defaultModel')
            or (models[0]['id'] if models else '')
        )
        base_url = str(
            user_override['baseUrl']
            if 'baseUrl' in user_override and user_override['baseUrl'] is not None
            else base_spec.get('baseUrl', '')
        )
        headers = (
            dict(user_override.get('headers'))
            if isinstance(user_override.get('headers'), Mapping)
            else {}
        )
        requires_key = bool(
            user_override.get('requiresApiKey', base_spec.get('requiresApiKey', True))
        )
        env_detected = bool(env_var and os.environ.get(env_var, '').strip())
        return {
            'id': pid,
            'name': str(user_override.get('name') or base_spec.get('name') or pid),
            'protocol': protocol,
            'toolsEnabled': user_override.get('toolsEnabled', True) is not False,
            'baseUrl': base_url,
            'defaultBaseUrl': str(base_spec.get('baseUrl') or ''),
            'envVar': env_var,
            'envDetected': env_detected,
            'icon': str(user_override.get('icon') or base_spec.get('icon') or 'custom'),
            'docsUrl': str(base_spec.get('docsUrl') or ''),
            'defaultModel': default_model,
            'requiresApiKey': requires_key,
            'isCustom': is_custom,
            'headers': headers,
            'hasApiKey': has_key,
            'apiKeyMasked': masked_key,
            'apiKeySource': source,
            'apiKeyDetail': detail,
            'authMode': auth_mode,
            'accountSignedIn': account_signed_in,
            'configured': (
                has_key
                or (pid == 'deepseek' and account_signed_in)
                # A built-in endpoint and fallback models are only suggestions.
                or (
                    not requires_key
                    and bool(base_url.strip())
                    and (
                        bool(user_override)
                        or any(
                            role.get('provider') == pid and role.get('model')
                            for role in user_cfg['roles'].values()
                        )
                    )
                )
            ),
            'models': models,
            'modelCount': len(models),
        }

    for spec in CURATED_PROVIDERS:
        pid = spec['id']
        seen_ids.add(pid)
        override = user_cfg['providers'].get(pid) or {}
        providers_out.append(_build_provider_record(pid, spec, override, is_custom=False))

    # Add user-created / omp-imported custom providers.
    for pid, udata in sorted((user_cfg.get('providers') or {}).items()):
        if pid in seen_ids or not isinstance(udata, Mapping):
            continue
        seen_ids.add(pid)
        providers_out.append(_build_provider_record(pid, {}, udata, is_custom=True))

    return {
        'version': 2,
        'keyring': keyring_status(),
        'modelsDevUpdatedAt': models_dev_updated,
        'genaiPricesCount': sum(len(v) for v in genai_models.values()),
        'roles': user_cfg['roles'],
        'reasoningEffort': user_cfg['reasoningEffort'],
        'temperature': user_cfg['temperature'],
        'maxRetries': user_cfg['maxRetries'],
        'providers': providers_out,
    }


def _opt_nonneg_int(mapping: Mapping[str, Any] | None, key: str) -> int | None:
    if not isinstance(mapping, Mapping) or key not in mapping or mapping[key] is None:
        return None
    raw = mapping[key]
    if isinstance(raw, bool):
        return None
    if isinstance(raw, str) and not raw.strip():
        return None
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return None
    return max(0, val)


def resolve_model_limits(
    provider_id: str,
    model_id: str,
    protocol: str = '',
    *,
    reasoning_effort: str = '',
    data_root: Path | None = None,
    overrides: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return effective context-window, output-token, and usage-limit budgets.

    Looks up ``contextWindow`` and ``maxOutput`` from the unified provider/model
    registry (genai-prices, models.dev, curated presets, remote ``/models``, and
    imported configs) and falls back to safe protocol-aware defaults.

    A ``0`` value for ``requestLimit``, ``toolCallsLimit``, or
    ``totalTokensLimit`` means unlimited (converted to ``None`` for
    ``pydantic_ai.UsageLimits``).
    """
    pid = str(provider_id or '').strip().lower()
    mid = str(model_id or '').strip()
    proto = str(protocol or '').strip().lower()

    spec = resolve_model_thinking_spec(pid, proto, mid)
    effort = str(reasoning_effort or '').strip().lower()
    if effort not in spec['options']:
        effort = spec['default']
    thinking_active = spec['mode'] != 'none' and effort != 'off'

    ctx_win: int | None = None
    max_out: int | None = None
    try:
        entry = get_provider_entry(pid, data_root=data_root)
        if entry:
            want = mid.lower()
            for m in entry.get('models') or ():
                if str(m.get('id') or '').strip().lower() == want:
                    cw = m.get('contextWindow')
                    mo = m.get('maxOutput')
                    if isinstance(cw, (int, float)) and int(cw) >= 4096:
                        ctx_win = int(cw)
                    if isinstance(mo, (int, float)) and int(mo) >= 1024:
                        max_out = int(mo)
                    break
    except Exception:
        pass

    if ctx_win is None:
        if pid in ('ollama', 'lmstudio', 'local'):
            ctx_win = 32_768
        elif 'gemini-2.5' in mid.lower() or 'gemini-3' in mid.lower():
            ctx_win = 1_000_000
        elif 'claude' in mid.lower():
            ctx_win = 200_000
        else:
            ctx_win = 128_000

    # Modern thinking models (DeepSeek V4/R1, Qwen3/4, Claude, Gemini) routinely
    # emit 16k-32k+ reasoning tokens in a single turn before the final JSON.
    default_out = 32_768 if thinking_active else 16_384
    if max_out is None:
        max_out = default_out
    out_cap = 65_536 if thinking_active else 16_384
    effective_max_output = max(
        2048,
        min(max_out, out_cap, ctx_win // 2),
    )

    # Trigger history compaction well before hitting the provider's window.
    per_request_input_limit = max(16_384, min(int(ctx_win * 0.88), 220_000))
    history_budget_tokens = max(12_000, min(int(ctx_win * 0.70), 140_000))
    # Cumulative total tokens across turns can legitimately reach 1M-3M+ with
    # KV/prompt caching on multi-turn tool loops; default to unlimited (0).
    total_tokens_limit = 0
    request_limit = 60
    tool_calls_limit = 120
    max_trial_conversions = 2

    if isinstance(overrides, Mapping):
        ov_req = _opt_nonneg_int(overrides, 'maxRequests')
        if ov_req is None:
            ov_req = _opt_nonneg_int(overrides, 'requestLimit')
        if ov_req is not None:
            request_limit = ov_req

        ov_tools = _opt_nonneg_int(overrides, 'maxToolCalls')
        if ov_tools is None:
            ov_tools = _opt_nonneg_int(overrides, 'toolCallsLimit')
        if ov_tools is not None:
            tool_calls_limit = ov_tools

        ov_tot = _opt_nonneg_int(overrides, 'totalTokensLimit')
        if ov_tot is not None:
            total_tokens_limit = ov_tot

        ov_out = _opt_nonneg_int(overrides, 'maxOutputTokens')
        if ov_out is not None and ov_out > 0:
            effective_max_output = max(2048, min(ov_out, ctx_win))

        ov_hist = _opt_nonneg_int(overrides, 'historyBudgetTokens')
        if ov_hist is not None and ov_hist > 0:
            history_budget_tokens = max(6_000, min(ov_hist, int(ctx_win * 0.90)))

        ov_inp = _opt_nonneg_int(overrides, 'perRequestInputLimit')
        if ov_inp is not None and ov_inp > 0:
            per_request_input_limit = max(8_192, min(ov_inp, ctx_win))

        ov_trial = _opt_nonneg_int(overrides, 'maxTrialConversions')
        if ov_trial is not None:
            max_trial_conversions = min(5, ov_trial)

    return {
        'contextWindow': ctx_win,
        'maxOutput': max_out,
        'effectiveMaxOutput': effective_max_output,
        'thinkingActive': thinking_active,
        'toolsBlockedByReasoning': thinking_active and bool(spec.get('toolsRequireReasoningOff')),
        'historyBudgetTokens': history_budget_tokens,
        'perRequestInputLimit': per_request_input_limit,
        'totalTokensLimit': total_tokens_limit,
        'requestLimit': request_limit,
        'toolCallsLimit': tool_calls_limit,
        'maxTrialConversions': max_trial_conversions,
    }


def resolve_model_supports_vision(
    provider_id: str,
    model_id: str,
    protocol: str = '',
    *,
    data_root: Path | None = None,
) -> bool:
    """Return True when the configured provider/model supports image inputs."""
    pid = str(provider_id or '').strip().lower()
    mid = str(model_id or '').strip()
    try:
        entry = get_provider_entry(pid, data_root=data_root)
        if entry:
            want = mid.lower()
            for m in entry.get('models') or ():
                if str(m.get('id') or '').strip().lower() == want:
                    if isinstance(m.get('vision'), bool):
                        return bool(m['vision'])
                    return _infer_model_vision(
                        mid,
                        str(m.get('name') or ''),
                        str(m.get('description') or ''),
                        modalities=m.get('modalities') if isinstance(m.get('modalities'), Mapping) else None,
                    )
    except Exception:
        pass
    return _infer_model_vision(mid)


def get_provider_entry(
    provider_id: str,
    settings: Mapping[str, Any] | None = None,
    *,
    data_root: Path | None = None,
) -> dict[str, Any] | None:
    state = load_ai_registry_state(settings, data_root=data_root)
    want = str(provider_id or '').strip().lower()
    for prov in state['providers']:
        if prov['id'].lower() == want:
            return prov
    return None


def fetch_remote_models(
    provider_id: str,
    *,
    base_url: str = '',
    protocol: str = '',
    api_key: str = '',
    headers: Mapping[str, str] | None = None,
    data_root: Path | None = None,
    timeout: float = 12.0,
) -> dict[str, Any]:
    """Query the provider's live ``/models`` endpoint and persist discovered models."""
    import urllib.request

    entry = get_provider_entry(provider_id, data_root=data_root) or {}
    if (
        str(provider_id or '').strip().lower() == 'deepseek'
        and not str(api_key or '').strip()
        and entry.get('authMode') == 'account'
        and entry.get('accountSignedIn')
    ):
        acc_res = fetch_deepseek_account_models(data_root=data_root, timeout=timeout)
        if acc_res.get('ok') and acc_res.get('models'):
            cfg = load_user_ai_config(data_root)
            pentry = cfg['providers'].setdefault('deepseek', {})
            pentry['remoteModels'] = list(acc_res['models'])
            save_user_ai_config(cfg, data_root)
        return acc_res

    eff_url = str(base_url or entry.get('baseUrl') or '').strip().rstrip('/')
    eff_proto = str(protocol or entry.get('protocol') or 'openai-completions').strip()
    env_var = str(entry.get('envVar') or '')
    secret, _src, _det = get_provider_secret(
        provider_id, env_var=env_var, raw_override=api_key, data_root=data_root
    )
    eff_headers: dict[str, str] = {'User-Agent': 'Endfield-Studio/1.6'}
    if isinstance(entry.get('headers'), Mapping):
        eff_headers.update({str(k): str(v) for k, v in entry['headers'].items()})
    if isinstance(headers, Mapping):
        eff_headers.update({str(k): str(v) for k, v in headers.items()})

    if eff_proto == 'anthropic-messages':
        url = f'{eff_url or "https://api.anthropic.com"}/v1/models'
        if secret:
            eff_headers['x-api-key'] = secret
        eff_headers.setdefault('anthropic-version', '2023-06-01')
    elif eff_proto == 'google-generative-ai':
        base = eff_url or 'https://generativelanguage.googleapis.com'
        url = f'{base}/v1beta/models?key={secret}' if secret else f'{base}/v1beta/models'
    else:
        if not eff_url:
            return {'ok': False, 'models': [], 'count': 0, 'error': 'Base URL is required'}
        url = f'{eff_url}/models' if not eff_url.endswith('/models') else eff_url
        if secret:
            eff_headers['Authorization'] = f'Bearer {secret}'

    t0 = time.time()
    try:
        req = urllib.request.Request(url, headers=eff_headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode('utf-8'))
        raw_items = (
            payload.get('data')
            if isinstance(payload, dict) and isinstance(payload.get('data'), list)
            else (
                payload.get('models')
                if isinstance(payload, dict) and isinstance(payload.get('models'), list)
                else (payload if isinstance(payload, list) else [])
            )
        )
        discovered: list[dict[str, Any]] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            mid = str(item.get('id') or item.get('name') or '').strip()
            if mid.startswith('models/'):
                mid = mid[len('models/'):]
            if not mid:
                continue
            m_name = str(item.get('display_name') or item.get('displayName') or item.get('name') or mid)
            rdate = _infer_model_release_date(
                mid,
                m_name,
                item.get('created') or item.get('created_at') or item.get('release_date'),
            )
            modalities = item.get('modalities') if isinstance(item.get('modalities'), Mapping) else None
            has_vision = _infer_model_vision(
                mid,
                m_name,
                str(item.get('description') or ''),
                modalities=modalities,
                explicit=item.get('vision') if isinstance(item.get('vision'), bool) else None,
            )
            ctx_raw = item.get('context_length') or item.get('context_window') or item.get('inputTokenLimit')
            out_raw = item.get('outputTokenLimit') or item.get('max_output_tokens')
            discovered.append({
                'id': mid,
                'name': m_name,
                'contextWindow': int(ctx_raw) if isinstance(ctx_raw, (int, float)) else None,
                'maxOutput': int(out_raw) if isinstance(out_raw, (int, float)) else None,
                'releaseDate': rdate,
                'reasoning': bool(item.get('reasoning')) if 'reasoning' in item else None,
                'toolCall': bool(item.get('tool_call', True)),
                'vision': has_vision,
                'source': 'remote',
            })
        discovered.sort(key=lambda m: m['id'])

        # Persist discovered models under user config so they survive restarts.
        cfg = load_user_ai_config(data_root)
        pentry = cfg['providers'].setdefault(provider_id, {})
        pentry['remoteModels'] = discovered
        save_user_ai_config(cfg, data_root)
        return {
            'ok': True,
            'models': discovered,
            'count': len(discovered),
            'latencyMs': int((time.time() - t0) * 1000),
            'error': '',
        }
    except Exception as exc:
        return {
            'ok': False,
            'models': [],
            'count': 0,
            'latencyMs': int((time.time() - t0) * 1000),
            'error': f'{type(exc).__name__}: {exc}',
        }


def _normalize_omp_protocol(api: str) -> str:
    low = str(api or '').strip().lower()
    if 'anthropic' in low:
        return 'anthropic-messages'
    if 'google' in low or 'gemini' in low:
        return 'google-generative-ai'
    if low == 'openai-responses':
        return 'openai-responses'
    return 'openai-completions'


def import_from_omp(
    omp_dir: Path | str | None = None,
    *,
    data_root: Path | None = None,
) -> dict[str, Any]:
    """Import providers, custom models, roles, and env vars from ``~/.omp/agent/``."""
    base = Path(omp_dir).expanduser() if omp_dir else (Path.home() / '.omp' / 'agent')
    cfg = load_user_ai_config(data_root)
    imported_providers: list[str] = []
    imported_models = 0
    detected_envs: list[str] = []
    imported_role = ''

    # 1. Scan environment variables for curated providers.
    for spec in CURATED_PROVIDERS:
        env_var = str(spec.get('envVar') or '')
        if env_var and os.environ.get(env_var, '').strip():
            detected_envs.append(f'{spec["id"]} ({env_var})')

    # 2. Read ~/.omp/agent/models.yml or models.json.
    models_file = None
    for cand in ('models.yml', 'models.yaml', 'models.json'):
        p = base / cand
        if p.is_file():
            models_file = p
            break

    if models_file is not None:
        try:
            text = models_file.read_text(encoding='utf-8-sig')
            if models_file.suffix.lower() == '.json':
                doc = json.loads(text)
            else:
                import yaml

                doc = yaml.safe_load(text)
            raw_providers = doc.get('providers') if isinstance(doc, dict) else None
            if isinstance(raw_providers, dict):
                for pid_raw, pspec in raw_providers.items():
                    if not isinstance(pspec, dict):
                        continue
                    pid = str(pid_raw).strip().lower()
                    if not pid:
                        continue
                    entry = cfg['providers'].setdefault(pid, {})
                    if pid not in _CURATED_BY_ID:
                        entry.setdefault('name', str(pspec.get('name') or pid_raw))
                        entry['custom'] = True
                    if pspec.get('baseUrl'):
                        entry['baseUrl'] = str(pspec['baseUrl']).strip()
                    if pspec.get('api'):
                        entry['protocol'] = _normalize_omp_protocol(str(pspec['api']))
                    if isinstance(pspec.get('headers'), dict):
                        entry['headers'] = {
                            str(k): str(v) for k, v in pspec['headers'].items()
                        }
                    raw_key = str(pspec.get('apiKey') or '').strip()
                    if raw_key and not raw_key.startswith('!'):
                        set_provider_secret(pid, raw_key, data_root=data_root)

                    # Import custom model list.
                    custom_models: list[dict[str, Any]] = list(entry.get('customModels') or ())
                    for m in pspec.get('models') or ():
                        if not isinstance(m, dict) or not m.get('id'):
                            continue
                        cost = m.get('cost') if isinstance(m.get('cost'), dict) else {}
                        custom_models.append({
                            'id': str(m['id']),
                            'name': str(m.get('name') or m['id']),
                            'contextWindow': m.get('contextWindow'),
                            'maxOutput': m.get('maxTokens'),
                            'inputCost': cost.get('input'),
                            'outputCost': cost.get('output'),
                            'reasoning': bool(m.get('reasoning', False)),
                            'toolCall': True,
                            'source': 'omp',
                        })
                        imported_models += 1
                    if custom_models:
                        entry['customModels'] = _merge_model_lists(custom_models)
                    imported_providers.append(pid)
        except Exception as exc:
            return {
                'ok': False,
                'ompDir': str(base),
                'importedProviders': imported_providers,
                'importedModels': imported_models,
                'detectedEnvs': detected_envs,
                'importedRole': '',
                'error': f'Failed to parse {models_file.name}: {exc}',
            }

    # 3. Read ~/.omp/agent/config.yml modelRoles.default (supporting provider/model:effort).
    config_file = base / 'config.yml'
    if config_file.is_file():
        try:
            import yaml

            cdoc = yaml.safe_load(config_file.read_text(encoding='utf-8-sig')) or {}
            roles = cdoc.get('modelRoles') if isinstance(cdoc, dict) else None
            if isinstance(roles, dict) and isinstance(roles.get('default'), str):
                spec_str = roles['default'].strip()
                if '/' in spec_str:
                    p_part, m_part = spec_str.split('/', 1)
                    effort = ''
                    if ':' in m_part and m_part.rsplit(':', 1)[1].lower() in ('off', 'low', 'medium', 'high', 'max'):
                        m_part, effort = m_part.rsplit(':', 1)
                    norm_effort = effort.lower() if effort else ''
                    cfg['roles']['default'] = {
                        'provider': p_part.strip().lower(),
                        'model': m_part.strip(),
                        'effort': norm_effort,
                    }
                    if norm_effort:
                        cfg['reasoningEffort'] = norm_effort
                    imported_role = spec_str
        except Exception:
            pass

    save_user_ai_config(cfg, data_root)
    return {
        'ok': True,
        'ompDir': str(base),
        'modelsFileFound': models_file is not None,
        'importedProviders': imported_providers,
        'importedModels': imported_models,
        'detectedEnvs': detected_envs,
        'importedRole': imported_role,
        'error': '',
    }
