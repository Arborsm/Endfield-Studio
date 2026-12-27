"""In-process AnimeStudio/.NET interop for local Endfield asset extraction."""
from __future__ import annotations

import ctypes
import importlib.util
import os
from pathlib import Path
import re
import shutil
import struct
import sys
import threading

from studio import platform_compat as pc
from studio.paths import Work, data_root, resolve_deps_dir, resource_root as default_resource_root

_RUNTIME = None
_RUNTIME_LOCK = threading.RLock()
_PYTHONNET_SPEC_CACHE: bool | None = None

REQUIRED_DOTNET_MAJOR = 10


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r'\d+', version)[:3])


def _hostfxr_name() -> str:
    if pc.IS_WINDOWS:
        return 'hostfxr.dll'
    if pc.IS_MACOS:
        return 'libhostfxr.dylib'
    return 'libhostfxr.so'


def _has_hostfxr(root: Path) -> bool:
    fxr_root = root / 'host' / 'fxr'
    if not fxr_root.is_dir():
        return False
    target = _hostfxr_name()
    try:
        for child in fxr_root.iterdir():
            if child.is_dir() and (child / target).is_file():
                return True
    except OSError:
        return False
    return False


def _netcore_versions(root: Path) -> list[str]:
    shared = root / 'shared' / 'Microsoft.NETCore.App'
    if not shared.is_dir():
        return []
    found: set[str] = set()
    try:
        for child in shared.iterdir():
            if child.is_dir() and (child / 'Microsoft.NETCore.App.deps.json').is_file():
                found.add(child.name)
    except OSError:
        return []
    return sorted(found, key=_version_key, reverse=True)


def _iter_host_dotnet_candidates(deps_dir: Path | None = None) -> list[tuple[Path, str]]:
    """Return candidate host .NET installation roots in priority order."""
    out: list[tuple[Path, str]] = []
    seen: set[str] = set()

    def _add(cand: Path | None, source: str) -> None:
        if cand is None:
            return
        try:
            resolved = cand.expanduser().resolve()
        except OSError:
            return
        key = str(resolved)
        if key in seen:
            return
        seen.add(key)
        out.append((resolved, source))

    env_root = (os.environ.get('DOTNET_ROOT') or '').strip()
    if env_root:
        _add(Path(env_root), 'DOTNET_ROOT')

    base_deps = Path(deps_dir) if deps_dir else resolve_deps_dir()
    _add(base_deps / 'dotnet', 'managed')

    which_dotnet = shutil.which('dotnet')
    if which_dotnet:
        try:
            _add(Path(which_dotnet).resolve().parent, 'path')
        except OSError:
            pass

    if pc.IS_WINDOWS:
        pf = os.environ.get('ProgramFiles')
        if pf:
            _add(Path(pf) / 'dotnet', 'system')
        _add(Path('C:/Program Files/dotnet'), 'system')
    else:
        _add(Path.home() / '.dotnet', 'home')
        for sys_root in (
            Path('/usr/share/dotnet'),
            Path('/usr/lib/dotnet'),
            Path('/usr/local/share/dotnet'),
            Path('/opt/dotnet'),
        ):
            _add(sys_root, 'system')

    return out


def host_dotnet_status(
    deps_dir: Path | None = None,
    required_major: int = REQUIRED_DOTNET_MAJOR,
) -> dict:
    """Inspect the host OS .NET runtime available for in-process CoreCLR."""
    base_deps = Path(deps_dir) if deps_dir else resolve_deps_dir()
    managed_root = (base_deps / 'dotnet').resolve()
    all_versions: set[str] = set()
    best_root: Path | None = None
    best_version = ''
    best_source = ''

    for cand, source in _iter_host_dotnet_candidates(base_deps):
        if not cand.is_dir() or not _has_hostfxr(cand):
            continue
        versions = _netcore_versions(cand)
        all_versions.update(versions)
        matching = [
            v for v in versions
            if _version_key(v) and _version_key(v)[0] == required_major
        ]
        if matching and best_root is None:
            best_root = cand
            best_version = matching[0]
            best_source = source

    return {
        'available': best_root is not None,
        'version': best_version,
        'root': str(best_root) if best_root is not None else '',
        'source': best_source,
        'versions': sorted(all_versions, key=_version_key, reverse=True),
        'requiredMajor': required_major,
        'managedRoot': str(managed_root),
    }


def find_host_dotnet_root(
    deps_dir: Path | None = None,
    required_major: int = REQUIRED_DOTNET_MAJOR,
) -> Path | None:
    """Locate a host .NET root providing ``Microsoft.NETCore.App`` *required_major*."""
    info = host_dotnet_status(deps_dir=deps_dir, required_major=required_major)
    return Path(info['root']) if info['available'] and info['root'] else None


def find_native_acl_library(
    tool_dir: Path | None = None,
    resource_root: Path | None = None,
) -> Path | None:
    """Locate the platform-native ``AnimeStudio.ACL.DB`` shared library."""
    candidates: list[Path] = []
    if pc.IS_WINDOWS:
        if tool_dir is not None:
            td = Path(tool_dir)
            candidates.extend([
                td / 'bin' / 'AnimeStudio.ACL.DB.dll',
                td / 'AnimeStudio.ACL.DB.dll',
                td.parent / 'bin' / 'AnimeStudio.ACL.DB.dll',
            ])
        for base in _native_search_roots(resource_root):
            candidates.append(base / 'AnimeStudio.ACL.DB.dll')
    else:
        lib_name = (
            'libAnimeStudio.ACL.DB.dylib'
            if pc.IS_MACOS
            else 'libAnimeStudio.ACL.DB.so'
        )
        if tool_dir is not None:
            td = Path(tool_dir)
            candidates.extend([
                td / 'bin' / lib_name,
                td / lib_name,
                td.parent / 'bin' / lib_name,
            ])
        for base in _native_search_roots(resource_root):
            candidates.append(base / lib_name)

    for cand in candidates:
        if not cand.is_file():
            continue
        if (not pc.IS_WINDOWS) and pc.is_pe(cand):
            continue
        return cand.resolve()
    return None


def _native_search_roots(resource_root: Path | None = None) -> list[Path]:
    roots: list[Path] = []
    if resource_root is not None:
        roots.append(Path(resource_root) / 'studio' / 'native')
    roots.append(default_resource_root() / 'studio' / 'native')
    meipass = getattr(sys, '_MEIPASS', None)
    if meipass:
        roots.append(Path(meipass) / 'studio' / 'native')
    roots.append(Path(__file__).resolve().parents[2] / 'studio' / 'native')
    return roots


def _pythonnet_available() -> bool:
    global _PYTHONNET_SPEC_CACHE
    if _PYTHONNET_SPEC_CACHE is not None:
        return _PYTHONNET_SPEC_CACHE
    try:
        _PYTHONNET_SPEC_CACHE = importlib.util.find_spec('pythonnet') is not None
    except (ImportError, ValueError):
        _PYTHONNET_SPEC_CACHE = False
    return _PYTHONNET_SPEC_CACHE


def is_animestudio_runtime_ready(
    tool_dir: Path,
    deps_dir: Path | None = None,
    resource_root: Path | None = None,
) -> tuple[bool, str]:
    """Return ``(ready, reason)`` describing whether in-process AnimeStudio CLR + ACL can run."""
    if not _pythonnet_available():
        return False, 'pythonnet is not installed'
    td = Path(tool_dir)
    bin_dir = td / 'bin'
    if not bin_dir.is_dir() and (td.parent / 'bin').is_dir():
        bin_dir = td.parent / 'bin'
    if not (bin_dir / 'AnimeStudio.CLI.runtimeconfig.json').is_file():
        return False, f'missing AnimeStudio.CLI.runtimeconfig.json in {bin_dir}'
    if find_native_acl_library(td, resource_root=resource_root) is None:
        if pc.IS_WINDOWS:
            return False, f'missing AnimeStudio.ACL.DB.dll in {bin_dir}'
        return False, 'missing native libAnimeStudio.ACL.DB.so (run scripts/build/build_acl_db_linux.sh)'
    if not pc.IS_WINDOWS:
        if find_host_dotnet_root(deps_dir=deps_dir) is None:
            return (
                False,
                f'host .NET {REQUIRED_DOTNET_MAJOR} runtime not found '
                '(install host .NET 10 in Settings or set DOTNET_ROOT)',
            )
    return True, ''


class DecodedClip(ctypes.Structure):
    _fields_ = [
        ('values', ctypes.POINTER(ctypes.c_float)),
        ('values_count', ctypes.c_int),
        ('times', ctypes.POINTER(ctypes.c_float)),
        ('times_count', ctypes.c_int),
    ]


class AnimeStudioRuntime:
    """Lazy singleton wrapping pythonnet coreclr and the native ACL library."""

    def __init__(self, tool_dir: Path) -> None:
        self.tool_dir = Path(tool_dir)
        self.bin_dir = self.tool_dir / 'bin'
        if not self.bin_dir.is_dir() and (self.tool_dir.parent / 'bin').is_dir():
            self.bin_dir = self.tool_dir.parent / 'bin'
        runtime_config = self.bin_dir / 'AnimeStudio.CLI.runtimeconfig.json'
        if not runtime_config.is_file():
            raise FileNotFoundError(f'missing AnimeStudio runtimeconfig: {runtime_config}')
        acl_path = find_native_acl_library(self.tool_dir)
        if acl_path is None:
            raise FileNotFoundError(
                'missing native AnimeStudio ACL library for this platform'
            )

        from pythonnet import load

        load_kwargs: dict[str, str] = {
            'runtime': 'coreclr',
            'runtime_config': str(runtime_config),
        }
        deps_guess = (
            self.tool_dir.parent
            if self.tool_dir.name.lower() == 'animestudio'
            else None
        )
        host_dotnet = find_host_dotnet_root(deps_dir=deps_guess)
        if host_dotnet is not None:
            load_kwargs['dotnet_root'] = str(host_dotnet)
        elif not pc.IS_WINDOWS:
            raise RuntimeError(
                f'host .NET {REQUIRED_DOTNET_MAJOR} runtime not found; '
                'install it from Settings -> Dependencies or set DOTNET_ROOT'
            )
        load(**load_kwargs)
        from System import AppContext, Enum
        from System.Reflection import Assembly

        # AnimeStudio stores CNKeys.json relative to the hosted CLR's base directory.
        private_dir = data_root() / Work.PRIVATE
        private_dir.mkdir(parents=True, exist_ok=True)
        AppContext.SetData('APP_CONTEXT_BASE_DIRECTORY', str(private_dir) + os.sep)
        self.Assembly = Assembly
        self.Enum = Enum
        self.core_assembly = Assembly.LoadFrom(str(self.bin_dir / 'AnimeStudio.dll'))
        self.gui_assembly = Assembly.LoadFrom(str(self.bin_dir / 'AnimeStudio.GUI.dll'))
        import AnimeStudio
        self.AnimeStudio = AnimeStudio
        self.archive_type = self.gui_assembly.GetType('AnimeStudio.GUI.EndfieldVfsArchive', True)
        self.acl_path = acl_path
        self.acl = ctypes.CDLL(str(acl_path))
        self.acl.DecompressTracks.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.POINTER(DecodedClip),
        ]
        self.acl.DecompressTracks.restype = None
        self.acl.Dispose.argtypes = [ctypes.POINTER(DecodedClip)]
        self.acl.Dispose.restype = None

    def open_vfs(self, game_dir: Path):
        return self.archive_type.GetMethod('Open').Invoke(None, [str(game_dir)])

    def new_assets_manager(self):
        manager = self.AnimeStudio.AssetsManager()
        manager.Game = self.AnimeStudio.Game(
            self.AnimeStudio.GameType.ArknightsEndfield,
            'ArknightsEndfield',
            self.Enum.ToObject(self.AnimeStudio.GameCategory, 0),
        )
        manager.Silent = True
        return manager

    def load_files(self, manager, paths: list[str]) -> None:
        from System import Array, String
        manager.LoadFiles(Array[String](list(paths)))


def animestudio_runtime(tool_dir: Path) -> AnimeStudioRuntime:
    global _RUNTIME
    with _RUNTIME_LOCK:
        if _RUNTIME is None:
            _RUNTIME = AnimeStudioRuntime(tool_dir)
        return _RUNTIME


def _aligned_buffer(data: bytes) -> tuple[ctypes.Array, int]:
    buf = ctypes.create_string_buffer(len(data) + 16)
    aligned = (ctypes.addressof(buf) + 15) & ~15
    if data:
        ctypes.memmove(aligned, data, len(data))
    return buf, aligned


def decompress_acl_tracks(
    runtime: AnimeStudioRuntime,
    data: bytes,
) -> tuple[list[float], list[float]]:
    """Decode one raw ACL compressed-tracks buffer through the shipped native DB library."""
    data_buf, data_ptr = _aligned_buffer(data)
    db_buf, db_ptr = _aligned_buffer(b'\0')
    try:
        decoded = DecodedClip()
        runtime.acl.DecompressTracks(data_ptr, db_ptr, None, ctypes.byref(decoded))
        if decoded.values_count <= 0 or decoded.times_count <= 0:
            raise ValueError('ACL decode produced no values')
        value_bytes = ctypes.string_at(
            ctypes.cast(decoded.values, ctypes.c_void_p),
            decoded.values_count * 4,
        )
        time_bytes = ctypes.string_at(
            ctypes.cast(decoded.times, ctypes.c_void_p),
            decoded.times_count * 4,
        )
        values = list(struct.unpack(f'<{decoded.values_count}f', value_bytes))
        times = list(struct.unpack(f'<{decoded.times_count}f', time_bytes))
        runtime.acl.Dispose(ctypes.byref(decoded))
        return values, times
    finally:
        # ctypes buffers must remain alive until the native call has completed.
        data_buf = db_buf = None
