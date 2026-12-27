"""In-app AI diagnostic and supplementary parsing assistant (Pydantic AI)."""
from __future__ import annotations

import os

# Keep stdout clean for the JSON-RPC sidecar protocol (no ANSI banners/version checks).
os.environ.setdefault('PYDANTIC_AI_NO_BANNER', '1')
os.environ.setdefault('PYDANTIC_AI_NO_VERSION_CHECK', '1')

from studio.ai.providers import PROVIDER_PRESETS, LlmConfig, list_provider_presets

__all__ = ['LlmConfig', 'PROVIDER_PRESETS', 'list_provider_presets']
