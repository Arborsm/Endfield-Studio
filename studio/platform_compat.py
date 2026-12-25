"""Host-platform bridge for driving the Windows-only conversion toolchain.

The EFMI -> EFF conversion needs three Windows programs:

* Blender, because the EFF_Blender author addon loads ``eff_author_assets.dll``
  and ``eff_author_core.dll`` through ``ctypes.WinDLL`` and touches
  ``kernel32``;
* AnimeStudio, published as a ``net10.0-windows`` build only;
* texconv.exe, shipped in the EFF native tools package.

On Windows they simply run. On Linux the orchestrator stays native while the
three tools run under Wine, so the only real problem is the boundary: a Wine
process sees ``Z:\\home\\...`` where the host sees ``/home/...``. This module
owns that boundary:

* PE (Windows executable) detection;
* Wine discovery, per-prefix drive maps and host <-> Windows path translation;
* child-process environment construction (``WINEPREFIX``, ``WINEFSYNC``, and
  the path-valued env vars the pipeline exports to Blender);
* command construction for Windows tools, including an ``xvfb-run`` wrapper for
  headless GUI-subsystem programs;
* :class:`BlenderBridge`, which knows the Blender CLI contract well enough to
  translate script arguments and JSON job files.

Everything here is import-safe on Windows and is a no-op there, so the same
call sites serve both hosts.
"""
from __future__ import annotations

import functools
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

IS_WINDOWS = os.name == 'nt'
IS_LINUX = sys.platform.startswith('linux')
IS_MACOS = sys.platform == 'darwin'

#: True when the host runs Windows binaries without a translation layer.
NATIVE_WINDOWS = IS_WINDOWS

#: Override the Wine binary (default: ``wine`` from ``PATH``).
WINE_ENV = 'EFMI_WINE'
#: Override the Wine prefix (default: ``WINEPREFIX``, else ``~/.wine``).
WINE_PREFIX_ENV = 'EFMI_WINE_PREFIX'
#: Set to ``1`` to keep Wine's fsync/ntsync synchronisation primitives.
WINE_FSYNC_ENV = 'EFMI_WINEFSYNC'
#: Set to ``0`` to disable the automatic ``xvfb-run`` wrapper.
WINE_XVFB_ENV = 'EFMI_WINE_XVFB'

#: Environment variables whose values are host paths that a Wine child must see
#: in Windows form. These are exactly the vars the pipeline exports for Blender
#: scripts (see ``cli/convert.py`` and ``deps/detection.py``).
WINE_PATH_ENV_KEYS = (
    'EFF_ADDON_DIR',
    'EFF_ADDON',
    'BLENDER_USER_SCRIPTS',
    'EFF_RESOURCE_ROOT',
    'EFF_NATIVE_TOOLS_DIR',
    'EFMI2EFF_DATA_ROOT',
)

_DRIVE_PATH_RE = re.compile(r'^[A-Za-z]:(?:[\\/].*)?$')
_DRIVE_ENTRY_RE = re.compile(r'^([A-Za-z]):$')

_DRIVE_MAP_CACHE: dict[str, tuple[tuple[str, Path], ...]] = {}


class WineUnavailableError(RuntimeError):
    """Raised when a Windows PE must run but no Wine binary is available."""


class WindowsBackendError(RuntimeError):
    """Raised when a native host Blender cannot load the Windows author DLLs."""


# ---------------------------------------------------------------------------
# executable inspection
# ---------------------------------------------------------------------------

@functools.lru_cache(maxsize=256)
def _is_pe_cached(path_str: str, _mtime_ns: int, _size: int) -> bool:
    try:
        with open(path_str, 'rb') as fh:
            head = fh.read(0x40)
            if len(head) < 0x40 or head[:2] != b'MZ':
                return False
            offset = int.from_bytes(head[0x3C:0x40], 'little')
            if offset < 0x40 or offset > 0x10000:
                return False
            fh.seek(offset)
            return fh.read(4) == b'PE\0\0'
    except OSError:
        return False


def is_pe(path: os.PathLike | str | None) -> bool:
    """Return True when *path* is a Windows PE executable (``MZ``/``PE`` header)."""
    if not path:
        return False
    p = Path(path).expanduser()
    try:
        st = p.stat()
    except OSError:
        return False
    if not p.is_file() or st.st_size < 0x40:
        return False
    return _is_pe_cached(str(p.resolve()), st.st_mtime_ns, st.st_size)


def is_windows_binary(path: os.PathLike | str | None) -> bool:
    """Alias kept for readability at call sites that only care about Windows-ness."""
    return is_pe(path)


def requires_wine(path: os.PathLike | str | None) -> bool:
    """True when running *path* on this host needs Wine (PE on a non-Windows host)."""
    return (not NATIVE_WINDOWS) and is_pe(path)


# ---------------------------------------------------------------------------
# Wine discovery / environment
# ---------------------------------------------------------------------------

def find_wine() -> Path | None:
    """Locate a Wine binary: ``EFMI_WINE``, then ``wine``/``wine64`` on ``PATH``."""
    override = (os.environ.get(WINE_ENV) or '').strip()
    if override:
        candidate = Path(override).expanduser()
        if candidate.is_file():
            return candidate.resolve()
        found = shutil.which(override)
        return Path(found).resolve() if found else None
    for name in ('wine', 'wine64'):
        found = shutil.which(name)
        if found:
            return Path(found).resolve()
    return None


@functools.lru_cache(maxsize=1)
def _fallback_wine_prefix() -> Path:
    """Pick a prefix when neither ``EFMI_WINE_PREFIX`` nor ``WINEPREFIX`` is set.

    Reusing an existing prefix matters: a freshly created one needs ``wineboot``
    initialisation, which can fail on a headless host and would otherwise make a
    perfectly working game-prefix setup look broken.
    """
    default = (Path.home() / '.wine').resolve()
    if (default / 'drive_c').is_dir():
        return default
    for base in (Path.home() / 'Games', Path.home() / 'games'):
        if not base.is_dir():
            continue
        try:
            candidates = sorted(base.iterdir())
        except OSError:
            continue
        for candidate in candidates:
            if (candidate / 'drive_c').is_dir():
                return candidate.resolve()
    return default


def wine_prefix(prefix: os.PathLike | str | None = None) -> Path:
    """Resolve the Wine prefix used for tool processes."""
    if prefix:
        return Path(prefix).expanduser().resolve()
    raw = (os.environ.get(WINE_PREFIX_ENV) or os.environ.get('WINEPREFIX') or '').strip()
    if raw:
        return Path(raw).expanduser().resolve()
    return _fallback_wine_prefix()


def _env_flag(name: str, default: bool = False) -> bool:
    raw = (os.environ.get(name) or '').strip().lower()
    if not raw:
        return default
    return raw in ('1', 'true', 'yes', 'on')


def wine_environment(prefix: os.PathLike | str | None = None,
                     base: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return an environment for a Wine child process.

    ``WINEPREFIX`` is pinned so tool runs never inherit an unrelated prefix and
    ``WINEDEBUG`` is quietened. ``WINEFSYNC=0`` disables Wine's fsync/ntsync
    primitives, which deadlock some .NET tools on several kernels; set
    ``EFMI_WINEFSYNC=1`` to keep Wine's default (or export ``WINEFSYNC``
    explicitly, which always wins).
    """
    env = dict(base if base is not None else os.environ)
    env['WINEPREFIX'] = str(wine_prefix(prefix))
    env.setdefault('WINEDEBUG', '-all')
    if 'WINEFSYNC' not in env:
        env['WINEFSYNC'] = '1' if _env_flag(WINE_FSYNC_ENV) else '0'
    return env


def _display_wrapper() -> list[str] | None:
    """Wrap GUI-subsystem Wine programs in ``xvfb-run`` on headless hosts."""
    if NATIVE_WINDOWS:
        return None
    if os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY'):
        return None
    if not _env_flag(WINE_XVFB_ENV, default=True):
        return None
    xvfb = shutil.which('xvfb-run')
    return [xvfb, '-a'] if xvfb else None


# ---------------------------------------------------------------------------
# path translation
# ---------------------------------------------------------------------------

def drive_map(prefix: os.PathLike | str | None = None) -> tuple[tuple[str, Path], ...]:
    """Return ``(letter, host_target)`` pairs for a prefix, longest target first.

    The map is built from ``dosdevices`` symlinks (which is how Wine exposes
    every drive, including ``z:`` -> ``/`` and user-added letters for mounted
    drives) plus ``C:`` -> ``drive_c`` for prefixes whose ``dosdevices`` link is
    missing or broken.
    """
    base = wine_prefix(prefix)
    dosdevices = base / 'dosdevices'
    try:
        stamp = dosdevices.stat().st_mtime_ns
    except OSError:
        stamp = 0
    key = f'{base}|{stamp}'
    cached = _DRIVE_MAP_CACHE.get(key)
    if cached is not None:
        return cached
    entries: dict[str, Path] = {}
    if dosdevices.is_dir():
        try:
            children = sorted(dosdevices.iterdir())
        except OSError:
            children = []
        for child in children:
            match = _DRIVE_ENTRY_RE.match(child.name)
            if not match:
                continue
            letter = match.group(1).lower()
            if letter == 'c':
                drive_c = base / 'drive_c'
                if drive_c.is_dir():
                    entries['c:'] = drive_c.resolve()
                continue
            try:
                target = child.resolve(strict=True)
            except OSError:
                continue
            entries[f'{letter}:'] = target
    if 'c:' not in entries and (base / 'drive_c').is_dir():
        entries['c:'] = (base / 'drive_c').resolve()
    ordered = tuple(sorted(entries.items(), key=lambda item: len(str(item[1])), reverse=True))
    _DRIVE_MAP_CACHE[key] = ordered
    return ordered


def clear_caches() -> None:
    """Drop cached drive maps and PE probes (tests and prefix changes)."""
    _DRIVE_MAP_CACHE.clear()
    _is_pe_cached.cache_clear()
    _fallback_wine_prefix.cache_clear()


def to_windows_path(value: os.PathLike | str | None,
                    prefix: os.PathLike | str | None = None) -> str | None:
    """Translate a host path into the Windows path a Wine process understands.

    Values that already are Windows paths (``C:\\...``, ``Z:/...``) are
    normalised instead of being resolved, so a caller may pass either form.
    """
    if value is None:
        return None
    raw = str(value)
    if not raw:
        return ''
    if _DRIVE_PATH_RE.match(raw):
        return raw.replace('/', '\\')
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = Path.cwd() / path
    try:
        path = path.resolve()
    except OSError:
        path = Path(os.path.abspath(str(path)))
    if NATIVE_WINDOWS:
        return str(path)
    for letter, target in drive_map(prefix):
        if target == Path('/'):
            continue
        try:
            relative = path.relative_to(target)
        except ValueError:
            continue
        tail = '' if relative == Path('.') else relative.as_posix().replace('/', '\\')
        drive = letter[:-1].upper() + ':'
        return f'{drive}\\{tail}' if tail else f'{drive}\\'
    return 'Z:\\' + path.as_posix().lstrip('/').replace('/', '\\')


def is_windows_drive_path(value: os.PathLike | str | None) -> bool:
    """Return True when *value* begins with a Windows drive prefix (``C:\\`` or ``C:/``)."""
    if value is None:
        return False
    return bool(_DRIVE_PATH_RE.match(str(value).strip()))


def to_host_path(value: os.PathLike | str | None,
                 prefix: os.PathLike | str | None = None) -> Path | None:
    """Translate a Windows path (``Z:\\home\\x``) back into a host path."""
    if value is None:
        return None
    raw = str(value)
    if not raw:
        return None
    match = re.match(r'^([A-Za-z]):(?:[\\/](.*))?$', raw)
    if not match:
        return Path(raw).expanduser()
    letter = match.group(1).lower()
    tail = (match.group(2) or '').replace('\\', '/')
    if letter == 'z':
        return Path('/' + tail.lstrip('/')).resolve() if tail else Path('/')
    for mapped_letter, target in drive_map(prefix):
        if mapped_letter == f'{letter}:':
            return (target / tail).resolve() if tail else target
    if letter == 'c':
        return (wine_prefix(prefix) / 'drive_c' / tail).resolve()
    return Path(raw)


def resolve_host_path(
    value: os.PathLike | str | None,
    *,
    fallback_roots: Iterable[os.PathLike | str] = (),
    prefix: os.PathLike | str | None = None,
) -> Path | None:
    """Resolve a host or Windows drive path into a usable local path.

    On native Windows this simply returns ``Path(value).expanduser()``.
    On Linux/macOS, Windows drive paths (e.g. from a ``gui-settings.json``
    shared with Windows on a dual-boot NTFS partition) are translated via
    Wine's drive map first, and otherwise matched against ancestor mount roots
    of *fallback_roots* (such as ``cwd``, ``data_root`` or ``game_dir``).
    Returns ``None`` if a Windows drive path cannot be mapped on this host.
    """
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    if NATIVE_WINDOWS or not is_windows_drive_path(raw):
        return Path(raw).expanduser()
    mapped = to_host_path(raw, prefix=prefix)
    if mapped is not None and mapped.is_absolute():
        return mapped
    match = re.match(r'^[A-Za-z]:[\\/](.+)$', raw)
    if not match:
        return None
    tail = Path(match.group(1).replace('\\', '/').lstrip('/'))
    seen_ancestors: set[Path] = set()
    for root in fallback_roots:
        if not root:
            continue
        try:
            base = Path(root).expanduser().resolve()
        except OSError:
            continue
        for anc in (base, *base.parents):
            if anc in seen_ancestors or anc == anc.parent:
                continue
            seen_ancestors.add(anc)
            candidate = anc / tail
            try:
                if candidate.exists():
                    return candidate.resolve()
                if tail.parent != Path('.') and candidate.parent.is_dir():
                    return candidate.resolve()
            except OSError:
                continue
    return None


def translate_arg(value: Any, prefix: os.PathLike | str | None = None,
                  cwd: os.PathLike | str | None = None) -> str:
    """Translate one command-line argument if it is a host path.

    Flags (``-b``, ``--update-eff-index``), numbers, ``--`` and VFS-relative
    asset paths are left untouched: only absolute host paths and Windows drive
    paths are rewritten.
    """
    raw = str(value)
    if NATIVE_WINDOWS or not raw:
        return raw
    if _DRIVE_PATH_RE.match(raw):
        return raw.replace('/', '\\')
    if not (raw.startswith('/') or raw.startswith('~')):
        return raw
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = (Path(cwd) if cwd else Path.cwd()) / path
    return to_windows_path(path, prefix=prefix) or raw


# ---------------------------------------------------------------------------
# command construction / execution
# ---------------------------------------------------------------------------

def tool_command(exe: os.PathLike | str, args: Sequence[Any] = (), *,
                 prefix: os.PathLike | str | None = None,
                 env: Mapping[str, str] | None = None,
                 cwd: os.PathLike | str | None = None,
                 needs_display: bool = False) -> tuple[list[str], dict[str, str]]:
    """Build ``(argv, env)`` for running *exe* on this host.

    Native executables (and every executable on Windows) run directly. PE files
    on a non-Windows host are launched through Wine with translated arguments
    and a prefix-pinned environment.
    """
    exe_path = Path(exe).expanduser()
    argv_args = [translate_arg(arg, prefix=prefix, cwd=cwd) for arg in args]
    base_env = dict(env if env is not None else os.environ)
    if not requires_wine(exe_path):
        return [str(exe_path), *argv_args], base_env
    wine = find_wine()
    if wine is None:
        raise WineUnavailableError(
            f'cannot run the Windows tool {exe_path} on this host: Wine was not found.\n'
            f'Install Wine (for example "sudo apt install wine64") or point {WINE_ENV} at a Wine binary.'
        )
    argv = [str(wine), to_windows_path(exe_path, prefix=prefix) or str(exe_path), *argv_args]
    if needs_display:
        wrapper = _display_wrapper()
        if wrapper:
            argv = [*wrapper, *argv]
    return argv, wine_environment(prefix, base_env)


def run_tool(exe: os.PathLike | str, args: Sequence[Any] = (), *,
             cwd: os.PathLike | str | None = None,
             prefix: os.PathLike | str | None = None,
             env: Mapping[str, str] | None = None,
             timeout: float | None = None,
             capture: bool = True,
             needs_display: bool = False) -> subprocess.CompletedProcess:
    """Run a (possibly Windows) tool and return its ``CompletedProcess``."""
    argv, child_env = tool_command(
        exe, args, prefix=prefix, env=env, cwd=cwd, needs_display=needs_display,
    )
    kwargs: dict[str, Any] = {}
    if capture:
        kwargs.update(stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                      text=True, encoding='utf-8', errors='replace')
    if NATIVE_WINDOWS:
        kwargs['creationflags'] = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    return subprocess.run(
        argv,
        cwd=str(cwd) if cwd else None,
        env=child_env,
        timeout=timeout,
        **kwargs,
    )


# ---------------------------------------------------------------------------
# Blender bridge
# ---------------------------------------------------------------------------

def _is_path_string(value: str) -> bool:
    if not value or '\n' in value or len(value) > 4096:
        return False
    if _DRIVE_PATH_RE.match(value):
        return True
    return value.startswith('/') or value.startswith('~')


def _translate_payload(value: Any, prefix: os.PathLike | str | None) -> Any:
    if isinstance(value, str):
        return translate_arg(value, prefix=prefix) if _is_path_string(value) else value
    if isinstance(value, dict):
        return {key: _translate_payload(item, prefix) for key, item in value.items()}
    if isinstance(value, list):
        return [_translate_payload(item, prefix) for item in value]
    if isinstance(value, tuple):
        return tuple(_translate_payload(item, prefix) for item in value)
    return value


class BlenderBridge:
    """Blender CLI adapter that hides the host/Wine boundary from callers.

    ``command`` builds the argv for ``blender -b [--factory-startup|blend]
    -noaudio --python script -- args`` with paths translated; ``environment``
    returns a Wine-capable environment with the pipeline's path-valued export
    vars translated; ``write_job_file``/``copy_json_for_blender`` produce JSON
    payloads whose paths a Wine Blender can open.
    """

    def __init__(self, blender: os.PathLike | str, prefix: os.PathLike | str | None = None):
        self.blender = Path(blender).expanduser()
        self.prefix = prefix

    # -- capability -----------------------------------------------------
    @property
    def uses_wine(self) -> bool:
        return requires_wine(self.blender)

    @property
    def export_capable(self) -> bool:
        """True when this Blender can load the Windows-only EFF author DLLs."""
        return NATIVE_WINDOWS or is_pe(self.blender)

    # -- process --------------------------------------------------------
    def command(self, script: os.PathLike | str, args: Sequence[Any] = (), *,
                blend: os.PathLike | str | None = None,
                factory: bool = False,
                cwd: os.PathLike | str | None = None) -> tuple[list[str], dict[str, str]]:
        tail: list[Any] = ['-b']
        if factory:
            tail.append('--factory-startup')
        elif blend is not None:
            tail.append(Path(blend).expanduser())
        tail.extend(['-noaudio', '--python', Path(script).expanduser(), '--'])
        tail.extend(args)
        return tool_command(
            self.blender, tail, prefix=self.prefix, env=self.environment(), cwd=cwd, needs_display=True,
        )

    def environment(self, base: Mapping[str, str] | None = None) -> dict[str, str]:
        env = wine_environment(self.prefix, base) if self.uses_wine else dict(base or os.environ)
        if self.uses_wine:
            for key in WINE_PATH_ENV_KEYS:
                value = env.get(key)
                if value:
                    translated = to_windows_path(value, prefix=self.prefix)
                    if translated:
                        env[key] = translated
        return env

    # -- job files ------------------------------------------------------
    def translate_payload(self, payload: Any) -> Any:
        if not self.uses_wine:
            return payload
        return _translate_payload(payload, self.prefix)

    def write_job_file(self, path: os.PathLike | str, payload: Any) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        data = self.translate_payload(payload)
        target.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        return target

    def copy_json_for_blender(self, source: os.PathLike | str,
                              target: os.PathLike | str) -> Path:
        """Write a translated copy of a host-authored JSON file for Blender.

        The host original stays untouched (the GUI reads host paths from it),
        while the copy handed to a Wine Blender carries Windows paths.
        """
        source_path = Path(source)
        try:
            data = json.loads(source_path.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError):
            return source_path
        return self.write_job_file(target, data)

    # -- diagnostics ----------------------------------------------------
    def describe(self) -> str:
        if self.uses_wine:
            wine = find_wine()
            return f'{self.blender} (Windows PE via {wine or "missing Wine"}, prefix {wine_prefix(self.prefix)})'
        return str(self.blender)


def export_backend_error(blender: os.PathLike | str) -> str:
    """Explain why a native Blender cannot run the EFF export stage."""
    return (
        f'{blender} is a native host build; the EFF_Blender author addon loads Windows-only '
        'DLLs (eff_author_assets.dll, eff_author_core.dll) through ctypes, so package export '
        'must run in a Windows Blender. Install the Windows portable Blender into the '
        'dependencies directory (studio deps page or --blender) and run it through Wine.'
    )


# ---------------------------------------------------------------------------
# default tool locations and game discovery
# ---------------------------------------------------------------------------

def blender_candidates(deps_dir: os.PathLike | str | None = None,
                       root: os.PathLike | str | None = None) -> list[Path]:
    """Candidate Blender executables, most specific first.

    Both the Windows portable layout (``blender/blender.exe``) and a
    distro-provided native Blender (``blender`` in ``PATH``) are considered;
    :class:`BlenderBridge` decides which ones can actually export.
    """
    candidates: list[Path] = []
    seen: set[str] = set()

    def add(value: Any) -> None:
        if not value:
            return
        candidate = Path(value).expanduser()
        key = str(candidate)
        if key in seen:
            return
        seen.add(key)
        candidates.append(candidate)

    add((os.environ.get('EFMI_BLENDER') or '').strip() or None)
    for base in (deps_dir, root):
        if not base:
            continue
        base_path = Path(base)
        add(base_path / 'blender' / 'blender.exe')
        add(base_path / 'blender-win' / 'blender.exe')
        add(base_path / 'blender' / 'blender')
        add(base_path / 'blender.exe')
    add(shutil.which('blender'))
    if NATIVE_WINDOWS:
        add('C:/Program Files/Blender Foundation/Blender 5.2/blender.exe')
    return candidates


def animestudio_candidates(deps_dir: os.PathLike | str | None = None,
                           root: os.PathLike | str | None = None,
                           version: str = '') -> list[Path]:
    """Candidate ``AnimeStudio.GUI.exe`` paths (AnimeStudio is Windows-only)."""
    candidates: list[Path] = []
    seen: set[str] = set()

    def add(value: Any) -> None:
        if not value:
            return
        candidate = Path(value).expanduser()
        key = str(candidate)
        if key in seen:
            return
        seen.add(key)
        candidates.append(candidate)

    add((os.environ.get('EFMI_ANIMESTUDIO') or '').strip() or None)
    for base in (deps_dir, root):
        if not base:
            continue
        add(Path(base) / 'animestudio' / 'AnimeStudio.GUI.exe')
        add(Path(base) / 'animestudio' / 'AnimeStudio.CLI.exe')
    if version:
        add(Path(root or '.') / 'reference' / f'AnimeStudio_v{version}_net10.0-windows' / 'AnimeStudio.GUI.exe')
    return candidates


def user_blender_scripts_dir(version: str = '5.2') -> Path:
    """Blender's per-user scripts directory for this host.

    ``APPDATA`` wins whenever it is set (native Windows and Wine shells exported
    from one); otherwise the XDG config location is used.
    """
    roaming = (os.environ.get('APPDATA') or '').strip()
    if roaming:
        return Path(roaming) / 'Blender Foundation' / 'Blender' / version / 'scripts'
    if NATIVE_WINDOWS:
        return Path.home() / 'AppData' / 'Roaming' / 'Blender Foundation' / 'Blender' / version / 'scripts'
    config_home = os.environ.get('XDG_CONFIG_HOME') or str(Path.home() / '.config')
    return Path(config_home) / 'blender' / version / 'scripts'


def addon_parent_candidates(deps_dir: os.PathLike | str | None = None,
                            root: os.PathLike | str | None = None,
                            version: str = '5.2') -> list[Path]:
    """Candidate ``addons`` directories that may contain ``EFF_Blender``."""
    candidates: list[Path] = []
    seen: set[str] = set()

    def add(value: Any) -> None:
        if not value:
            return
        candidate = Path(value).expanduser()
        key = str(candidate)
        if key in seen:
            return
        seen.add(key)
        candidates.append(candidate)

    raw_env = (os.environ.get('EFMI_EFF_ADDON') or '').strip()
    if raw_env:
        env_path = Path(raw_env).expanduser()
        add(env_path.parent if env_path.name.lower() == 'eff_blender' else env_path)
    for base in (deps_dir, root):
        if not base:
            continue
        add(Path(base) / 'addon-scripts' / 'addons')
    add(user_blender_scripts_dir(version) / 'addons')
    # An add-on manually copied into a portable Blender install (either the
    # user-add-on dir or Blender's bundled ``addons_core``) is a valid source
    # for the pure-Python modules that export, Auto-LOD and atlas repacking read.
    for blender_exe in blender_candidates(deps_dir, root):
        scripts = Path(blender_exe).expanduser().parent / version / 'scripts'
        add(scripts / 'addons')
        add(scripts / 'addons_core')
    return candidates


def eff_addon_dir_candidates(deps_dir: os.PathLike | str | None = None,
                             root: os.PathLike | str | None = None,
                             version: str = '5.2') -> list[Path]:
    """Every ``EFF_Blender`` directory Studio may read, most specific first.

    Single lookup for every consumer that loads the add-on's pure-Python
    modules (export, Auto-LOD, atlas repacking, audits): the ``EFMI_EFF_ADDON``
    override, a custom path saved in the dependency page, the Studio-managed
    install, an add-on manually copied into a Blender install, and Blender's
    per-user add-on dir. Entries are not filtered by existence so callers can
    report the paths they tried.
    """
    candidates: list[Path] = []
    seen: set[str] = set()

    def add(value: Any) -> None:
        if not value:
            return
        candidate = Path(value).expanduser()
        if candidate.name.lower() != 'eff_blender':
            candidate = candidate / 'EFF_Blender'
        key = str(candidate)
        if key in seen:
            return
        seen.add(key)
        candidates.append(candidate)

    for env_key in ('EFF_ADDON_DIR', 'EFMI_EFF_ADDON', 'EFF_ADDON'):
        add((os.environ.get(env_key) or '').strip() or None)
    try:
        from studio.core.settings import load_settings

        add((str(load_settings().get('eff_addon_path') or '').strip() or None))
    except (ImportError, OSError, TypeError, ValueError):
        pass
    bus = (os.environ.get('BLENDER_USER_SCRIPTS') or '').strip()
    if bus:
        add(Path(bus) / 'addons')
    for parent in addon_parent_candidates(deps_dir, root, version):
        add(parent)
    return candidates


def roaming_app_data_dir() -> Path:
    """Roaming application data directory (``%APPDATA%`` / XDG config)."""
    raw = (os.environ.get('APPDATA') or '').strip()
    if raw:
        return Path(raw)
    if NATIVE_WINDOWS:
        return Path.home() / 'AppData' / 'Roaming'
    raw = (os.environ.get('XDG_CONFIG_HOME') or '').strip()
    return Path(raw) if raw else (Path.home() / '.config')


def local_app_data_dir() -> Path:
    """Host-local application data directory (``%LOCALAPPDATA%`` / XDG data)."""
    raw = (os.environ.get('LOCALAPPDATA') or '').strip()
    if raw:
        return Path(raw)
    if NATIVE_WINDOWS:
        return Path.home() / 'AppData' / 'Local'
    raw = (os.environ.get('XDG_DATA_HOME') or '').strip()
    return Path(raw) if raw else (Path.home() / '.local' / 'share')


from studio.version import LEGACY_PACKAGE_NAME


def launcher_config_path(app_dir: str = LEGACY_PACKAGE_NAME,
                         name: str = 'install.json') -> Path:
    """Launcher config location for this host."""
    roaming = (os.environ.get('APPDATA') or '').strip()
    if roaming:
        return Path(roaming) / app_dir / name
    if NATIVE_WINDOWS:
        return Path.home() / 'AppData' / 'Roaming' / app_dir / name
    config_home = (os.environ.get('XDG_CONFIG_HOME') or '').strip()
    base = Path(config_home) if config_home else (Path.home() / '.config')
    return base / app_dir / name


_GAME_RELATIVE_DIRS = (
    'Program Files/Hypergryph Launcher/games/Endfield Game',
    'Program Files/Hypergryph Launcher/games/EndField Game',
    'Program Files/GRYPHLINK/games/Arknights Endfield',
    'Program Files/GRYPHLINK/games/EndField Game',
    'Program Files (x86)/Hypergryph Launcher/games/Endfield Game',
    'Program Files (x86)/GRYPHLINK/games/Arknights Endfield',
    'Hypergryph Launcher/games/Endfield Game',
    'Hypergryph Launcher/games/EndField Game',
    'GRYPHLINK/games/Arknights Endfield',
    'GRYPHLINK/games/EndField Game',
    'Games/Hypergryph Launcher/games/Endfield Game',
    'Games/GRYPHLINK/games/Arknights Endfield',
)

_GAME_GLOB_PATTERNS = (
    '*/games/*',
    '*/Games/*',
    'Program Files/*/games/*',
    'Program Files/*/Games/*',
    'Program Files (x86)/*/games/*',
    'Games/*',
    'games/*',
)

#: Bound the directory walk so a huge prefix cannot stall a dependency probe.
_GAME_GLOB_LIMIT = 400


def looks_like_game_dir(path: os.PathLike | str | None) -> bool:
    """True when *path* is an Endfield install root (``Endfield.exe`` + data dir)."""
    if not path:
        return False
    try:
        candidate = Path(path)
        return (candidate / 'Endfield.exe').is_file() and (candidate / 'Endfield_Data').is_dir()
    except OSError:
        return False


def _wine_prefix_roots() -> list[tuple[str, Path]]:
    """Wine prefixes worth scanning, each with a human-readable source label."""
    roots: list[tuple[str, Path]] = []
    seen: set[str] = set()

    def add(label: str, value: Any) -> None:
        if not value:
            return
        try:
            candidate = Path(value).expanduser().resolve()
        except OSError:
            return
        key = str(candidate)
        if key in seen or not (candidate / 'drive_c').is_dir():
            return
        seen.add(key)
        roots.append((label, candidate))

    add('EFMI_WINE_PREFIX', os.environ.get(WINE_PREFIX_ENV))
    add('WINEPREFIX', os.environ.get('WINEPREFIX'))
    add('default Wine prefix', Path.home() / '.wine')
    for base in (Path.home() / 'Games', Path.home() / 'games'):
        if not base.is_dir():
            continue
        try:
            children = sorted(base.iterdir())
        except OSError:
            continue
        for child in children:
            add('Wine prefix', child)
    for steam in (Path.home() / '.local' / 'share' / 'Steam', Path.home() / '.steam' / 'steam'):
        compatdata = steam / 'steamapps' / 'compatdata'
        if not compatdata.is_dir():
            continue
        try:
            prefixes = sorted(compatdata.glob('*/pfx'))[:_GAME_GLOB_LIMIT]
        except OSError:
            prefixes = []
        for prefix in prefixes:
            add('Steam Proton prefix', prefix)
    return roots


def wine_prefix_roots() -> list[tuple[str, Path]]:
    """Public view of the prefixes :func:`detect_wine_game_dirs` scans."""
    return _wine_prefix_roots()


def detect_wine_game_dirs() -> list[tuple[str, Path]]:
    """Find Endfield installs inside Wine prefixes (Linux counterpart of drive scan)."""
    found: list[tuple[str, Path]] = []
    seen: set[str] = set()

    def add(label: str, value: Any) -> None:
        if not looks_like_game_dir(value):
            return
        try:
            resolved = Path(value).resolve()
        except OSError:
            return
        key = str(resolved)
        if key in seen:
            return
        seen.add(key)
        found.append((label, resolved))

    for prefix_label, prefix in _wine_prefix_roots():
        drive_c = prefix / 'drive_c'
        for relative in _GAME_RELATIVE_DIRS:
            add(f'{prefix_label}: {prefix}', drive_c.joinpath(*relative.split('/')))
        scanned = 0
        for pattern in _GAME_GLOB_PATTERNS:
            if scanned >= _GAME_GLOB_LIMIT:
                break
            try:
                matches = drive_c.glob(pattern)
            except (OSError, ValueError):
                continue
            for match in matches:
                scanned += 1
                if scanned > _GAME_GLOB_LIMIT:
                    break
                add(f'{prefix_label}: {prefix}', match)
    return found
