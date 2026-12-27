# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the Studio JSON-RPC backend sidecar.

Builds ``studio_backend`` / ``studio_backend.exe``: the Qt-free RPC host that
the Tauri desktop shell spawns. It must stay PySide-free so no GUI stack loads
inside the protocol process. ``numpy`` and ``Pillow`` ship inside because
``efmi.inspect`` and viewer helpers parse geometry and textures in-process.
"""

import os
import sys

ROOT = os.path.abspath(os.path.join(SPECPATH, '..'))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
_py_path = os.environ.get('PYTHONPATH', '')
if ROOT not in _py_path.split(os.pathsep):
    os.environ['PYTHONPATH'] = (
        f'{ROOT}{os.pathsep}{_py_path}' if _py_path else ROOT
    )

_extra_hidden = [
    'ast',
    'cffi',
    'clr',
    'clr_loader',
    'clr_loader.hostfxr',
    'clr_loader.netfx',
    'clr_loader.netfx_loader',
    'clr_loader.util',
    'clr_loader.util.find',
    'configparser',
    'dataclasses',
    'json',
    'numpy',
    'PIL',
    'PIL.Image',
    'py7zr',
    'pythonnet',
    'yaml',
    'zstandard',
    'studio.core.animestudio_runtime',
    'studio.core.cache_manager',
    'studio.core.endfield_exporter',
    'studio.core.local_anim_glb',
    'studio.core.local_anim_index',
    'studio.core.local_animations',
    'studio.core.local_face_rig',
    'studio.core.mod_profiles',
    'studio.core.official_sources',
]
_extra_datas = []
_changelog_file = os.path.join(ROOT, 'CHANGELOG.md')
if os.path.isfile(_changelog_file):
    _extra_datas.append((_changelog_file, '.'))
_native_dir = os.path.join(ROOT, 'studio', 'native')
if os.path.isdir(_native_dir):
    for _fname in os.listdir(_native_dir):
        if _fname.endswith(('.dll', '.so', '.dylib')):
            _extra_datas.append((os.path.join(_native_dir, _fname), os.path.join('studio', 'native')))
try:
    from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

    _extra_hidden += (
        collect_submodules('clr_loader')
        + collect_submodules('pythonnet')
        + collect_submodules('studio.ai')
        + collect_submodules('studio.core')
        + collect_submodules('studio.ecosystems')
        + collect_submodules('studio.server.methods')
        + collect_submodules('keyring')
        + collect_submodules('genai_prices')
        + collect_submodules('pydantic_ai')
        + collect_submodules('pydantic_graph')
        + collect_submodules('pydantic')
        + collect_submodules('openai')
        + collect_submodules('anthropic')
        + collect_submodules('google.genai')
    )
    if os.path.isdir(os.path.join(ROOT, 'studio', 'viewer')):
        _extra_hidden += collect_submodules('studio.viewer')
    _extra_datas += (
        collect_data_files('pythonnet')
        + collect_data_files('clr_loader')
        + collect_data_files('genai_prices')
        + collect_data_files('pydantic_ai')
    )
    # Package metadata (.dist-info) required at runtime by importlib.metadata.version()
    # and entry_points() (e.g. genai_prices, pydantic_ai_slim, keyring backends).
    for _meta_pkg in (
        'genai-prices',
        'pydantic-ai-slim',
        'pydantic-graph',
        'pydantic',
        'pydantic-core',
        'keyring',
        'anyio',
        'httpx',
        'openai',
        'anthropic',
        'google-genai',
        'opentelemetry-api',
    ):
        try:
            _extra_datas += copy_metadata(_meta_pkg)
        except Exception:
            pass
except ImportError:
    pass

a = Analysis(
    [os.path.join(ROOT, 'studio', 'server', '__main__.py')],
    pathex=[ROOT],
    binaries=[],
    datas=_extra_datas,
    hiddenimports=sorted(set(_extra_hidden)),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'PySide6',
        'PyQt5',
        'PyQt6',
        'shiboken6',
        'tkinter',
        'matplotlib',
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

_win_manifest = (
    os.path.join(SPECPATH, 'windows-longpath.manifest')
    if sys.platform == 'win32'
    else None
)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='studio_backend',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    manifest=_win_manifest,
)
