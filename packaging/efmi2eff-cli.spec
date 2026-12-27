# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the standalone EFMI-to-EFF conversion CLI.

Builds ``efmi2eff-cli`` / ``efmi2eff-cli.exe`` from ``tools/convert_mod.py`` so
Windows and Linux release scripts share a single freeze definition.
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
    'configparser',
    'dataclasses',
    'json',
    'numpy',
    'PIL',
    'PIL.Image',
    'py7zr',
    'zstandard',
]
try:
    from PyInstaller.utils.hooks import collect_submodules

    _extra_hidden += (
        collect_submodules('studio.cli')
        + collect_submodules('studio.core')
        + collect_submodules('studio.deps')
        + collect_submodules('studio.ecosystems')
        + collect_submodules('studio.i18n')
    )
    if os.path.isdir(os.path.join(ROOT, 'studio', 'viewer')):
        _extra_hidden += collect_submodules('studio.viewer')
except ImportError:
    pass

_cli_datas = []
_native_dir = os.path.join(ROOT, 'studio', 'native')
if os.path.isdir(_native_dir):
    for _fname in os.listdir(_native_dir):
        if _fname.endswith(('.dll', '.so', '.dylib')):
            _cli_datas.append((os.path.join(_native_dir, _fname), os.path.join('studio', 'native')))

a = Analysis(
    [os.path.join(ROOT, 'tools', 'convert_mod.py')],
    pathex=[ROOT],
    binaries=[],
    datas=_cli_datas,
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
    name='efmi2eff-cli',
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
