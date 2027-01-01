"""Catalog of optional local AI auto-rigging / auto-skinning models and mirror sources."""
from __future__ import annotations

from typing import Any

# Mainstream mirror endpoints: Hugging Face official + hf-mirror (China) + ModelScope fallback.
MIRROR_PROFILES: dict[str, dict[str, Any]] = {
    'auto': {
        'id': 'auto',
        'label': '自动优选（官方 / 国内镜像自动切换）',
        'hfEndpoints': [
            'https://hf-mirror.com',
            'https://huggingface.co',
        ],
        'pypiIndexes': [
            'https://pypi.tuna.tsinghua.edu.cn/simple',
            'https://pypi.org/simple',
        ],
    },
    'hf_mirror': {
        'id': 'hf_mirror',
        'label': '国内镜像（hf-mirror + 清华源）',
        'hfEndpoints': [
            'https://hf-mirror.com',
            'https://huggingface.co',
        ],
        'pypiIndexes': [
            'https://pypi.tuna.tsinghua.edu.cn/simple',
            'https://pypi.org/simple',
        ],
    },
    'official': {
        'id': 'official',
        'label': '海外官方源（Hugging Face + PyPI）',
        'hfEndpoints': [
            'https://huggingface.co',
            'https://hf-mirror.com',
        ],
        'pypiIndexes': [
            'https://pypi.org/simple',
            'https://pypi.tuna.tsinghua.edu.cn/simple',
        ],
    },
}

PYTORCH_WHEEL_INDEXES: dict[str, list[str]] = {
    'cuda128': [
        'https://download.pytorch.org/whl/cu128',
        'https://mirrors.nju.edu.cn/pytorch/whl/cu128',
    ],
    'cuda124': [
        'https://download.pytorch.org/whl/cu124',
        'https://mirrors.nju.edu.cn/pytorch/whl/cu124',
    ],
    'directml': [
        'https://pypi.tuna.tsinghua.edu.cn/simple',
        'https://pypi.org/simple',
    ],
    'cpu': [
        'https://download.pytorch.org/whl/cpu',
        'https://mirrors.nju.edu.cn/pytorch/whl/cpu',
    ],
}

AI_RIGGING_MODELS: list[dict[str, Any]] = [
    {
        'id': 'unirig-skin-v1',
        'name': 'UniRig Skinning (自动权重)',
        'family': 'unirig',
        'mode': 'skinning',
        'version': '1.0.0',
        'paper': 'SIGGRAPH 2025 · One Model to Rig Them All (VAST-AI / Tsinghua)',
        'repo': 'ChrisColeTech/unirig',
        'license': 'MIT',
        'minVramGb': 4,
        'recommendedVramGb': 8,
        'approxSizeMb': 1390,
        'description': '官方 VAST-AI/UniRig Articulation-XL 蒙皮神经网络（纯推理 Safetensors，PTv3 + Michelangelo + Bone-Point Cross-Attention），配合程序化骨链预测逐顶点蒙皮权重。',
        'files': [
            {
                'filename': 'skin.safetensors',
                'hfPath': 'skin.safetensors',
                'sha256': '',
                'minBytes': 100_000_000,
            },
        ],
    },
]


def get_model_spec(model_id: str) -> dict[str, Any] | None:
    clean = str(model_id or '').strip()
    return next((m for m in AI_RIGGING_MODELS if m['id'] == clean), None)


def resolve_model_file_urls(
    model_spec: dict[str, Any],
    file_spec: dict[str, Any],
    mirror: str = 'auto',
) -> list[str]:
    """Return ordered candidate download URLs across official and mirror endpoints."""
    profile = MIRROR_PROFILES.get(mirror) or MIRROR_PROFILES['auto']
    repo = str(model_spec.get('repo') or '').strip()
    hf_path = str(file_spec.get('hfPath') or file_spec.get('filename') or '').lstrip('/')
    urls: list[str] = []
    if repo and hf_path:
        for base in profile['hfEndpoints']:
            urls.append(f'{base.rstrip("/")}/{repo}/resolve/main/{hf_path}')
    for extra in file_spec.get('urls') or []:
        if extra not in urls:
            urls.append(str(extra))
    return urls
