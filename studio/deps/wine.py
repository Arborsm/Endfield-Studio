"""Wine runtime status for the prefix the conversion tools run in.

The Windows tools (Blender, AnimeStudio, texconv) execute under Wine. Which
prefix they use matters: AnimeStudio is a ``net10.0-windows`` build and its
``AnimeStudio.CLI.runtimeconfig.json`` asks for the **.NET 10 desktop runtime**,
so a prefix with only .NET Framework 4.x or an older .NET cannot run it. The GUI
therefore exposes a ``wine_prefix`` setting; this module reports what the current
selection resolves to so the dependencies page can show whether a prefix is
usable and whether .NET 10 is present.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from studio import platform_compat as pc
from studio.core.animestudio_runtime import (
    find_native_acl_library,
    host_dotnet_status,
)
from studio.paths import resolve_deps_dir

PREFIX_ENV_KEYS = ('EFMI_WINE_PREFIX', 'WINEPREFIX')
BINARY_ENV_KEYS = ('EFMI_WINE',)

#: AnimeStudio targets net10.0-windows; only a 10.x runtime satisfies it.
REQUIRED_DOTNET_MAJOR = 10
#: Prefix-relative locations that indicate a real .NET Framework installation.
FRAMEWORK_ROOTS = (
    'drive_c/windows/Microsoft.NET/Framework64',
    'drive_c/windows/Microsoft.NET/Framework',
)
MONO_ROOT = 'drive_c/windows/mono'
#: .NET (Core) host installs and the runtime families a desktop app may need.
DOTNET_HOST_ROOTS = (
    'drive_c/Program Files/dotnet',
    'drive_c/Program Files (x86)/dotnet',
)
DOTNET_RUNTIME_FAMILIES = ('Microsoft.NETCore.App', 'Microsoft.WindowsDesktop.App')


def _env_value(keys: tuple[str, ...]) -> str:
    for key in keys:
        value = (os.environ.get(key) or '').strip()
        if value:
            return value
    return ''


def prefix_source() -> str:
    """Where the effective prefix came from: an env var name or ``auto``."""
    for key in PREFIX_ENV_KEYS:
        if (os.environ.get(key) or '').strip():
            return key
    return 'auto'


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r'\d+', version)[:3])


def _framework_versions(prefix: Path) -> list[str]:
    versions: set[str] = set()
    for relative in FRAMEWORK_ROOTS:
        root = prefix.joinpath(*relative.split('/'))
        try:
            children = list(root.iterdir())
        except OSError:
            continue
        for child in children:
            try:
                if child.is_dir() and (child / 'mscorlib.dll').is_file():
                    versions.add(child.name)
            except OSError:
                continue
    return sorted(versions, key=_version_key, reverse=True)


def _dotnet_versions(prefix: Path) -> dict[str, list[str]]:
    """Enumerate installed .NET (Core) runtimes in the prefix.

    Returns ``{'core': [...], 'desktop': [...], 'all': [...]}`` sorted newest
    first. ``Microsoft.WindowsDesktop.App`` is what a ``net10.0-windows`` desktop
    app resolves against; ``Microsoft.NETCore.App`` is enough for console tools.
    """
    families: dict[str, set[str]] = {'core': set(), 'desktop': set()}
    for relative in DOTNET_HOST_ROOTS:
        host = prefix.joinpath(*relative.split('/'))
        for family, key in (
            ('Microsoft.NETCore.App', 'core'),
            ('Microsoft.WindowsDesktop.App', 'desktop'),
        ):
            root = host / 'shared' / family
            try:
                children = list(root.iterdir())
            except OSError:
                continue
            for child in children:
                try:
                    if child.is_dir() and (child / f'{family}.deps.json').is_file():
                        families[key].add(child.name)
                except OSError:
                    continue
    core = sorted(families['core'], key=_version_key, reverse=True)
    desktop = sorted(families['desktop'], key=_version_key, reverse=True)
    return {'core': core, 'desktop': desktop, 'all': sorted(set(core) | set(desktop), key=_version_key, reverse=True)}


def _dotnet_exe(prefix: Path) -> str:
    for relative in DOTNET_HOST_ROOTS:
        candidate = prefix.joinpath(*relative.split('/')) / 'dotnet.exe'
        if candidate.is_file():
            return str(candidate)
    return ''


def wine_status(
    prefix: Path | str | None = None,
    deps_dir: Path | str | None = None,
) -> dict:
    """Describe the effective Wine prefix, Wine .NET runtimes, and Linux host .NET 10 status."""
    resolved = Path(prefix).expanduser() if prefix else pc.wine_prefix()
    try:
        resolved = resolved.resolve()
    except OSError:
        pass
    binary = pc.find_wine()
    valid = (resolved / 'drive_c').is_dir()
    framework_versions = _framework_versions(resolved) if valid else []
    mono = valid and (resolved.joinpath(*MONO_ROOT.split('/'))).is_dir()
    dotnet = _dotnet_versions(resolved) if valid else {'core': [], 'desktop': [], 'all': []}
    dotnet10 = [version for version in dotnet['all']
                if _version_key(version) and _version_key(version)[0] == REQUIRED_DOTNET_MAJOR]
    dotnet10_desktop = [version for version in dotnet['desktop']
                        if _version_key(version) and _version_key(version)[0] == REQUIRED_DOTNET_MAJOR]
    newest_framework = framework_versions[0] if framework_versions else ''

    base_deps = Path(deps_dir) if deps_dir else resolve_deps_dir()
    host_dotnet = host_dotnet_status(deps_dir=base_deps, required_major=REQUIRED_DOTNET_MAJOR)
    native_acl_ready = find_native_acl_library(base_deps / 'animestudio') is not None

    return {
        'prefix': str(resolved),
        'source': prefix_source(),
        'valid': valid,
        'wine': str(binary) if binary else '',
        'wineSource': _env_value(BINARY_ENV_KEYS) or ('path' if binary else ''),
        'dotnetFramework': newest_framework,
        'dotnetFrameworkVersions': framework_versions,
        'dotnetMono': bool(mono),
        'dotnetCore': bool(dotnet['core']),
        'dotnetCoreVersions': dotnet['core'],
        'dotnetDesktopVersions': dotnet['desktop'],
        'dotnetVersions': dotnet['all'],
        'requiredDotnetMajor': REQUIRED_DOTNET_MAJOR,
        'dotnet10': bool(dotnet10),
        'dotnet10Version': dotnet10[0] if dotnet10 else '',
        'dotnet10DesktopVersion': dotnet10_desktop[0] if dotnet10_desktop else '',
        'dotnetExe': _dotnet_exe(resolved) if valid else '',
        'hasDotnet': bool(newest_framework or mono or dotnet['all']),
        'dotnetRecommended': bool(dotnet10),
        'hostDotnet10': bool(host_dotnet['available']),
        'hostDotnet10Version': str(host_dotnet['version'] or ''),
        'hostDotnetRoot': str(host_dotnet['root'] or ''),
        'hostDotnetSource': str(host_dotnet['source'] or ''),
        'hostDotnetVersions': list(host_dotnet['versions'] or []),
        'nativeAclReady': native_acl_ready,
        'localAnimReady': bool(host_dotnet['available'] and native_acl_ready),
        'driveC': str(resolved / 'drive_c') if valid else '',
        'configurable': True,
        'defaultPrefix': str(pc.wine_prefix()),
    }


def describe(status: dict) -> str:
    """One-line human readable summary used in logs/CLI output."""
    prefix = status.get('prefix') or ''
    if not status.get('valid'):
        return f'invalid Wine prefix (drive_c missing): {prefix}'
    parts = [f'Wine prefix {prefix}']
    if status.get('dotnet10'):
        parts.append(f'.NET {status["dotnet10Version"]}')
    elif status.get('dotnetVersions'):
        parts.append(f'no .NET {REQUIRED_DOTNET_MAJOR} (found .NET {status["dotnetVersions"][0]})')
    elif status.get('dotnetFramework'):
        parts.append(f'no .NET {REQUIRED_DOTNET_MAJOR} (only .NET Framework {status["dotnetFramework"]})')
    elif status.get('dotnetMono'):
        parts.append(f'no .NET {REQUIRED_DOTNET_MAJOR} (Wine Mono only)')
    else:
        parts.append(f'no .NET {REQUIRED_DOTNET_MAJOR} detected')
    return ' · '.join(parts)
