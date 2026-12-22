"""Local dependency and game installation detection."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess  # noqa: F401 - Re-exported for tests patching studio.deps.detection.subprocess.run
import threading

from studio import platform_compat as pc
from studio.deps import native_tools
from studio.deps.constants import (
    ANIMESTUDIO_VERSION,
    BLENDER_VERSION,
    EFF_ADDON_INI_SCRIPT_VERSION,
    EFF_ADDON_VERSION,
    EFF_MIN_NATIVE_TOOLS_VERSION,
    EFF_MIN_RUNTIME_VERSION,
)
from studio.i18n import tr
from studio.versioning import is_newer_version


#: ``Player.log`` lines contain paths like ``C:\Games\...\Endfield_Data``.
_PLAYER_LOG_DATA_RE = re.compile(r'([A-Za-z]:[/\\][^:\"\'\r\n<>|]+?)[/\\]Endfield_Data', re.IGNORECASE)

_BLENDER_CHECK_LOCK = threading.Lock()
_BLENDER_CHECK_CACHE: dict = {}
#: Files whose presence/mtime decides a cached validation outcome; the embedded
#: Python interpreter differs between the Windows portable build and a native
#: Linux build, so it is resolved dynamically.
_BLENDER_KEY_FILES = (
    '5.2/scripts/modules/addon_utils.py',
    '5.2/datafiles/fonts/Inter.woff2',
)


def _blender_embedded_python(root: Path) -> Path | None:
    """Locate Blender's bundled Python interpreter inside a portable install."""
    bin_dir = root / '5.2' / 'python' / 'bin'
    for name in ('python.exe', 'python3', 'python'):
        candidate = bin_dir / name
        if candidate.is_file():
            return candidate
    if bin_dir.is_dir():
        matches = sorted(bin_dir.glob('python3.*'))
        for candidate in matches:
            if candidate.is_file() and candidate.suffix not in ('.dll', '.so'):
                return candidate
    return None


def _blender_unicodedata_file(root: Path) -> Path | None:
    """Locate the ``unicodedata`` extension of the embedded Python."""
    direct = (
        root / '5.2' / 'python' / 'DLLs' / 'unicodedata.pyd',
        root / '5.2' / 'python' / 'lib' / 'python3.11' / 'lib-dynload' / 'unicodedata.cpython-311-x86_64-linux-gnu.so',
    )
    for candidate in direct:
        if candidate.is_file():
            return candidate
    lib_dir = root / '5.2' / 'python' / 'lib'
    if lib_dir.is_dir():
        for candidate in sorted(lib_dir.glob('python3.*/lib-dynload/unicodedata*.so')):
            if candidate.is_file():
                return candidate
    return None


def _blender_key_paths(exe: Path) -> list[tuple[str, Path]]:
    """The files whose identity decides whether a validation cache entry holds."""
    root = exe.parent
    entries: list[tuple[str, Path]] = [(exe.name, exe)]
    for rel in _BLENDER_KEY_FILES:
        entries.append((rel, root.joinpath(*rel.split('/'))))
    embedded_python = _blender_embedded_python(root)
    if embedded_python is not None:
        entries.append(('embedded-python', embedded_python))
    unicodedata = _blender_unicodedata_file(root)
    if unicodedata is not None:
        entries.append(('unicodedata', unicodedata))
    return entries


def _blender_fingerprint(path) -> tuple:
    """Fingerprint the files that determine Blender validation outcome."""
    exe = Path(path).expanduser().resolve()
    parts = []
    for rel, target in _blender_key_paths(exe):
        try:
            st = target.stat()
            parts.append((rel, st.st_mtime_ns, st.st_size))
        except OSError:
            parts.append((rel, 0, -1))
    return tuple(parts)


class DetectionMixin:
    @staticmethod
    def valid_blender(path):
        """True for a ``blender.exe`` (portable Windows build) or native ``blender``."""
        if not path:
            return False
        candidate = Path(path)
        return candidate.is_file() and candidate.name.lower() in ('blender.exe', 'blender')
    @staticmethod
    def blender_exe(path):
        """Resolve an explicit ``--blender`` value (file or portable directory)."""
        p = Path(path).expanduser()
        if p.is_dir():
            for name in ('blender.exe', 'blender'):
                if (p / name).is_file():
                    return p / name
            return p / 'blender.exe'
        return p
    def export_capable_blender(self, path):
        """True when this Blender can load the Windows-only EFF author DLLs.

        Native Linux builds cannot: the author addon calls ``ctypes.WinDLL`` and
        ``kernel32``. On Windows every build can; elsewhere the executable must
        be a Windows PE so it can run under Wine.
        """
        return pc.NATIVE_WINDOWS or pc.is_pe(path)
    @staticmethod
    def blender_missing_support_files(path):
        """Return Blender 5.2 support files missing beside the executable.

        ``blender --version`` can still work when a portable install was only
        partially copied, because the root executable/DLLs are present while
        the embedded Python and datafiles trees are not. The conversion path
        needs those support files (notably ``unicodedata``), so version
        detection alone is not a sufficient health check.
        """
        if not path:
            return []
        root = Path(path).expanduser().resolve().parent
        missing = []
        for rel in _BLENDER_KEY_FILES:
            target = root.joinpath(*rel.split('/'))
            try:
                if not target.is_file() or target.stat().st_size <= 0:
                    missing.append(rel)
            except OSError:
                missing.append(rel)
        if _blender_embedded_python(root) is None:
            missing.append('5.2/python/bin/python*')
        if _blender_unicodedata_file(root) is None:
            missing.append('5.2/python/**/unicodedata*')
        return missing
    @staticmethod
    def blender_version(path):
        try:
            cp = pc.run_tool(path, ['--version'], timeout=60, capture=True)
        except (OSError, subprocess.SubprocessError, RuntimeError, ValueError):
            return None
        match = re.search(r'Blender\s+(\d+)\.(\d+)\.(\d+)', cp.stdout or '')
        return tuple(int(x) for x in match.groups()) if match else None
    @staticmethod
    def blender_python_error(path):
        """Return a short error when Blender's embedded Python cannot import unicodedata.

        Prefer the embedded ``python`` over launching the whole Blender UI
        runtime. Both use the same portable Python payload, but the direct
        interpreter check is far faster and dependency probes run whenever
        users navigate between several desktop pages.
        """
        marker = 'EFMI_BLENDER_PY_OK'
        root = Path(path).expanduser().resolve().parent
        embedded_python = _blender_embedded_python(root)
        wine_slowed = pc.requires_wine(embedded_python if embedded_python is not None else path)
        if embedded_python is not None:
            exe = embedded_python
            args = ['-c', f'import unicodedata; print("{marker}")']
            timeout = 30 if wine_slowed else 8
        else:
            exe = Path(path)
            args = ['-b', '--factory-startup', '-noaudio', '--python-expr', f'import unicodedata; print("{marker}")']
            timeout = 90 if wine_slowed else 20
        try:
            cp = pc.run_tool(exe, args, timeout=timeout, capture=True)
        except (OSError, subprocess.SubprocessError, RuntimeError, ValueError) as exc:
            return str(exc)
        output = cp.stdout or ''
        if cp.returncode != 0 or marker not in output:
            tail = ' | '.join(line.strip() for line in output.splitlines() if line.strip())[-500:]
            return f'exit {cp.returncode}: {tail or "embedded Python smoke test produced no output"}'
        return None
    def _blender_disk_cache_path(self) -> Path:
        return self.root / 'work' / 'cache' / 'blender-validation.json'

    @staticmethod
    def _blender_cache_entry_valid(entry: dict, fp: tuple) -> bool:
        try:
            stored = tuple((str(rel), int(mt), int(sz)) for rel, mt, sz in (entry.get('fp') or ()))
        except (TypeError, ValueError):
            return False
        return stored == fp and 'version' in entry

    @staticmethod
    def _blender_cache_entry_public(entry: dict):
        version = entry.get('version')
        return (
            tuple(version) if isinstance(version, (list, tuple)) else None,
            list(entry.get('missing') or []),
            entry.get('python_error'),
        )

    def _blender_disk_cache_read(self) -> dict:
        try:
            path = self._blender_disk_cache_path()
            if path.is_file():
                data = json.loads(path.read_text(encoding='utf-8'))
                return data if isinstance(data, dict) else {}
        except (OSError, ValueError, TypeError):
            pass
        return {}

    def _blender_disk_cache_write(self, key: str, entry: dict) -> None:
        try:
            path = self._blender_disk_cache_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            data = self._blender_disk_cache_read()
            data[key] = {
                'fp': [list(part) for part in entry['fp']],
                'version': list(entry['version']) if entry['version'] else None,
                'missing': list(entry['missing']),
                'python_error': entry['python_error'],
            }
            tmp = path.with_suffix('.tmp')
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
            os.replace(tmp, path)
        except OSError:
            pass

    def validate_blender(self, path):
        """Return ``(version, missing, python_error)`` with persistent caching.

        Desktop pages each trigger dependency probes, and every uncached probe
        spawns ``blender.exe --version`` plus an embedded-Python smoke process.
        Under antivirus scanning those spawns can take seconds apiece and
        occasionally time out, which made the Blender card flip-flop between
        ready/not-ready. Validation outcomes are deterministic for a given
        file tree, so cache them on disk keyed by the fingerprints of every
        file that can affect the result; any reinstall or repair invalidates
        the entry. Persistence across backend restarts is what keeps the home
        page's very first probe fast: the one expensive validation normally
        happens right after installation, while the user is still watching
        the dependency page. Outcomes hinting at transient subprocess failure
        are never cached.
        """
        key = str(Path(path).expanduser().resolve())
        fp = _blender_fingerprint(path)
        with _BLENDER_CHECK_LOCK:
            cached = _BLENDER_CHECK_CACHE.get(key)
            if cached and cached['fp'] == fp:
                return cached['version'], list(cached['missing']), cached['python_error']
            disk_entry = self._blender_disk_cache_read().get(key)
            if isinstance(disk_entry, dict) and self._blender_cache_entry_valid(disk_entry, fp):
                version, missing, python_error = self._blender_cache_entry_public(disk_entry)
                _BLENDER_CHECK_CACHE[key] = {'fp': fp, 'version': version, 'missing': list(missing), 'python_error': python_error}
                return version, missing, python_error
            version = self.blender_version(path)
            missing = self.blender_missing_support_files(path)
            python_error = self.blender_python_error(path) if version and version[:2] == (5, 2) and not missing else None
            transient = version is None or python_error is not None
            if not transient:
                entry = {'fp': fp, 'version': version, 'missing': list(missing), 'python_error': python_error}
                _BLENDER_CHECK_CACHE[key] = entry
                self._blender_disk_cache_write(key, entry)
            return version, missing, python_error

    def usable_blender(self, path):
        if not self.valid_blender(path):
            return False
        version, missing, python_error = self.validate_blender(path)
        if version is None:
            self.log(f'ignoring Blender with unreadable version: {path}')
            return False
        if version[:2] != (5, 2):
            self.log(f'ignoring Blender {version}; need 5.2.x: {path}')
            return False
        if missing:
            self.log(f'ignoring incomplete Blender {path}; missing {", ".join(missing)}')
            return False
        if python_error:
            self.log(f'ignoring Blender with broken embedded Python {path}: {python_error}')
            return False
        return True
    @staticmethod
    def addon_parent(path):
        if not path:
            return None
        p = Path(path).expanduser()
        if p.name.lower() == 'eff_blender':
            p = p.parent
        return p

    @classmethod
    def addon_missing_files(cls, path):
        p = cls.addon_parent(path)
        if not p:
            return ['EFF_Blender/__init__.py']
        addon = p / 'EFF_Blender'
        required = (
            '__init__.py',
            'eiem_format.py',
            'eiem_native_export.py',
            'nativepack/author_source.py',
        )
        return [rel for rel in required if not (addon / rel).is_file()]

    @classmethod
    def addon_version(cls, path):
        p = cls.addon_parent(path)
        if not p:
            return ''
        addon = p / 'EFF_Blender'
        vf = addon / '.version.json'
        if vf.is_file():
            try:
                tag = str(json.loads(vf.read_text(encoding='utf-8-sig')).get('tag') or '').lstrip('v')
                if tag:
                    return tag
            except (OSError, ValueError, TypeError):
                pass
        init_py = addon / '__init__.py'
        if init_py.is_file():
            try:
                m = re.search(
                    r'"version"\s*:\s*\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)',
                    init_py.read_text(encoding='utf-8', errors='ignore')[:2048],
                )
                if m:
                    return f'{m.group(1)}.{m.group(2)}.{m.group(3)}'
            except (OSError, ValueError):
                pass
        return ''

    @classmethod
    def valid_addon_parent(cls, path):
        return not cls.addon_missing_files(path)

    @classmethod
    def addon_meets_minimum(cls, path):
        version = cls.addon_version(path)
        return bool(version) and not is_newer_version(version, EFF_ADDON_VERSION)
    @staticmethod
    def valid_animestudio(path):
        if not path:
            return False
        p = Path(path).expanduser()
        if p.is_dir():
            p = p / 'AnimeStudio.GUI.exe'
        return p.is_file() and p.name.lower() in ('animestudio.gui.exe', 'animestudio.cli.exe')
    @staticmethod
    def animestudio_exe(path):
        p = Path(path).expanduser()
        if p.is_dir():
            for name in ('AnimeStudio.GUI.exe', 'AnimeStudio.CLI.exe'):
                if (p / name).is_file():
                    return (p / name).resolve()
            return (p / 'AnimeStudio.GUI.exe').resolve()
        return p.resolve()
    def eff_resource_root(self):
        configured = os.environ.get('EFF_RESOURCE_ROOT')
        if configured:
            return Path(configured).expanduser().resolve()
        local = pc.local_app_data_dir()
        settings = Path(local) / 'EFF' / 'Resources' / 'settings.json'
        try:
            data = json.loads(settings.read_text(encoding='utf-8-sig'))
            value = data.get('resourceRoot')
            if isinstance(value, str) and value:
                return Path(value).expanduser().resolve()
        except (OSError, ValueError, TypeError):
            pass
        return (self.deps_dir / 'eff-resources').resolve()
    def find_eff_native_tools(self):
        """Locate a usable nativepack, preferring this data root.

        An explicit ``EFF_NATIVE_TOOLS_DIR`` wins, then the tools installed under
        the current ``eff-resources``, then a nativepack that another Studio data
        root on this host already downloaded (the release layout and migrated
        Windows installs otherwise fetch the same ~93 MB package again).
        """
        override = os.environ.get('EFF_NATIVE_TOOLS_DIR')
        if override:
            cand = Path(override).expanduser()
            if native_tools.is_nativepack_dir(cand):
                return cand.resolve()
        root = self.eff_resource_root()
        installed = native_tools.installed_tools(root)
        if installed is not None and native_tools.is_nativepack_dir(installed):
            return Path(installed).resolve()
        # Only scan legacy Studio data roots (~Games / %APPDATA% / %LOCALAPPDATA%)
        # when the active root has no usable nativepack yet.
        for _label, tools_dir in native_tools.legacy_toolchains():
            if tools_dir and native_tools.is_nativepack_dir(tools_dir):
                return Path(tools_dir).resolve()
        return None
    def native_tools_are_reused(self, tools_dir) -> bool:
        """True when *tools_dir* lives outside the active ``eff-resources``."""
        if not tools_dir:
            return False
        try:
            Path(tools_dir).resolve().relative_to((self.eff_resource_root() / 'tools').resolve())
            return False
        except (ValueError, OSError):
            return True
    @staticmethod
    def valid_game_dir(path):
        try:
            return bool(path and (Path(path) / 'Endfield.exe').is_file() and (Path(path) / 'Endfield_Data').is_dir())
        except OSError:
            return False
    @classmethod
    def detect_endfield_game_dirs(cls) -> list[tuple[str, Path]]:
        """Auto-detect Arknights: Endfield (both CN Hypergryph & Global GRYPHLINK/Epic) via
        Unity Player.log, Windows Registry, Epic manifests, and standard launcher paths.
        Returns deduplicated list of (source_label, resolved_game_dir).
        """
        found: list[tuple[str, Path]] = []
        seen: set[str] = set()

        def _add(label: str, cand: Path | str | None) -> None:
            if not cand:
                return
            try:
                p = Path(str(cand).strip().strip('"')).expanduser()
                if cls.valid_game_dir(p):
                    rp = p.resolve()
                    key = str(rp).lower()
                    if key not in seen:
                        seen.add(key)
                        found.append((label, rp))
            except OSError:
                pass

        def _expand_launcher_root(label: str, root_path: Path | str | None) -> None:
            if not root_path:
                return
            try:
                base = Path(str(root_path).strip().strip('"')).expanduser()
            except OSError:
                return
            if base.is_file():
                base = base.parent
            _add(label, base)
            games_dir = base / 'games'
            if games_dir.is_dir():
                for sub_name in ('Arknights Endfield', 'EndField Game', 'Endfield Game'):
                    _add(label, games_dir / sub_name)
                try:
                    for child in games_dir.iterdir():
                        if child.is_dir():
                            _add(label, child)
                except OSError:
                    pass

        # 1. Unity Player.log / Player-prev.log (most accurate: works for ANY custom drive/folder,
        #    sorted by modification time so the most recently played server comes first)
        userprofile = os.environ.get('USERPROFILE')
        if userprofile:
            locallow = Path(userprofile) / 'AppData' / 'LocalLow'
            log_entries: list[tuple[float, str, Path]] = []
            for vendor, region in (('Gryphline', tr('deps.detect.region_global')), ('Hypergryph', tr('deps.detect.region_cn'))):
                for fname in ('Player.log', 'Player-prev.log'):
                    lf = locallow / vendor / 'Endfield' / fname
                    if lf.is_file():
                        try:
                            log_entries.append((lf.stat().st_mtime, f'{region} Player.log', lf))
                        except OSError:
                            pass
            log_entries.sort(key=lambda x: x[0], reverse=True)
            for _mtime, label, lf in log_entries:
                try:
                    head = lf.read_text(encoding='utf-8', errors='ignore')[:16384]
                    for m in _PLAYER_LOG_DATA_RE.finditer(head):
                        _add(label, m.group(1))
                except OSError:
                    pass

        # 2. Windows Registry (both Global GRYPHLINK & CN Hypergryph Launcher + Uninstall entries)
        if os.name == 'nt':
            try:
                import winreg

                def _read_reg_str(hkey, val_name: str) -> str:
                    try:
                        val, _ = winreg.QueryValueEx(hkey, val_name)
                        return str(val).strip() if val else ''
                    except OSError:
                        return ''

                # 2a. HKCU\Software\{GRYPHLINK,Hypergryph}\Launcher\<hash>\install_path
                for vendor, label in (('GRYPHLINK', tr('deps.detect.registry_global_gryphlink')), ('Hypergryph', tr('deps.detect.registry_cn_launcher'))):
                    try:
                        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf'Software\{vendor}\Launcher') as lkey:
                            idx = 0
                            while True:
                                try:
                                    sub_name = winreg.EnumKey(lkey, idx)
                                    idx += 1
                                except OSError:
                                    break
                                try:
                                    with winreg.OpenKey(lkey, sub_name) as skey:
                                        for vn in ('install_path', 'InstallPath', 'game_install_path'):
                                            v = _read_reg_str(skey, vn)
                                            if v:
                                                _expand_launcher_root(label, v)
                                except OSError:
                                    pass
                    except OSError:
                        pass

                # 2b. HKCU\Software\{Hypergryph,Gryphline}\Endfield direct keys
                for vendor, label in (('Hypergryph', tr('deps.detect.registry_cn_endfield')), ('Gryphline', tr('deps.detect.registry_global_endfield'))):
                    try:
                        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf'Software\{vendor}\Endfield') as ekey:
                            for vn in ('install_path', 'game_install_path', 'InstallPath', 'GamePath'):
                                v = _read_reg_str(ekey, vn)
                                if v:
                                    _expand_launcher_root(label, v)
                    except OSError:
                        pass

                # 2c. Standard Windows Uninstall registry entries (HKLM/HKCU, 64-bit & WOW6432Node)
                uninst_roots = [
                    (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall'),
                    (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall'),
                    (winreg.HKEY_CURRENT_USER, r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall'),
                ]
                name_re = re.compile(r'gryphlink|hypergryph|endfield|终末地|鹰角', re.IGNORECASE)
                for hive, sub in uninst_roots:
                    try:
                        with winreg.OpenKey(hive, sub) as ukey:
                            idx = 0
                            while True:
                                try:
                                    child_name = winreg.EnumKey(ukey, idx)
                                    idx += 1
                                except OSError:
                                    break
                                try:
                                    with winreg.OpenKey(ukey, child_name) as ckey:
                                        disp = _read_reg_str(ckey, 'DisplayName')
                                        loc = _read_reg_str(ckey, 'InstallLocation')
                                        if not (name_re.search(disp) or name_re.search(loc)):
                                            continue
                                        lbl = tr('deps.detect.registry_uninstall_entry', name=(disp or child_name))
                                        if loc:
                                            _expand_launcher_root(lbl, loc)
                                        icon = _read_reg_str(ckey, 'DisplayIcon').split(',')[0].strip()
                                        if icon:
                                            _expand_launcher_root(lbl, icon)
                                except OSError:
                                    pass
                    except OSError:
                        pass
            except (ImportError, OSError):
                pass

        # 3. Epic Games Store manifests
        prog_data = os.environ.get('PROGRAMDATA')
        if prog_data:
            manifests = Path(prog_data) / 'Epic' / 'EpicGamesLauncher' / 'Data' / 'Manifests'
            if manifests.is_dir():
                for item in manifests.glob('*.item'):
                    try:
                        mdata = json.loads(item.read_text(encoding='utf-8-sig', errors='ignore'))
                        iloc = mdata.get('InstallLocation')
                        if iloc:
                            _add('Epic Games', iloc)
                    except (OSError, ValueError, TypeError):
                        pass

        # 3b. Wine prefixes (Linux/macOS): the game is a Windows install living
        #     inside a prefix, so the layout heuristics apply to drive_c. The
        #     Player.log of a prefix also records the real install path, which
        #     covers launchers that keep the game outside the defaults.
        if not pc.NATIVE_WINDOWS:
            for label, candidate in pc.detect_wine_game_dirs():
                _add(label, candidate)
            for prefix_label, prefix in pc.wine_prefix_roots():
                try:
                    players = sorted((prefix / 'drive_c' / 'users').glob('*/AppData/LocalLow/*/Endfield/Player*.log'))
                except OSError:
                    players = []
                for log_file in players:
                    try:
                        head = log_file.read_text(encoding='utf-8', errors='ignore')[:16384]
                    except OSError:
                        continue
                    for match in _PLAYER_LOG_DATA_RE.finditer(head):
                        _add(f'{prefix_label}: Player.log', pc.to_host_path(match.group(1), prefix=prefix))

        # 4. Standard default installation folders across drives
        rel_templates = (
            'Program Files/GRYPHLINK/games/Arknights Endfield',
            'Program Files/GRYPHLINK/games/EndField Game',
            'Program Files/Hypergryph Launcher/games/EndField Game',
            'Program Files/Hypergryph Launcher/games/Endfield Game',
            'GRYPHLINK/games/Arknights Endfield',
            'GRYPHLINK/games/EndField Game',
            'Hypergryph Launcher/games/EndField Game',
            'Hypergryph Launcher/games/Endfield Game',
            'Games/GRYPHLINK/games/Arknights Endfield',
            'Games/GRYPHLINK/games/EndField Game',
            'Games/Hypergryph Launcher/games/EndField Game',
            'Games/Hypergryph Launcher/games/Endfield Game',
        )
        for drive in 'CDEFGHIJKLMNOPQRSTUVWXYZ':
            if not Path(f'{drive}:/').exists():
                continue
            for rel in rel_templates:
                _add(tr('deps.detect.common_default_path'), Path(f'{drive}:/{rel}'))

        return found
    def resolve_game_dir(self, explicit=None, configured=None, *, prompt=True):
        """Return the game directory; raise ``RuntimeError`` when it is unknown.

        ``prompt=False`` skips the interactive question: callers that only
        want to know where the game's mod folders are must not interrupt a
        conversion with a path prompt.
        """
        candidates = []
        if explicit:
            candidates.append(('command line', Path(explicit).expanduser()))
        env = os.environ.get('EFMI_GAME')
        if env:
            candidates.append(('EFMI_GAME', Path(env).expanduser()))
        if configured:
            candidates.append(('character config', Path(configured).expanduser()))
        for source, candidate in candidates:
            if self.valid_game_dir(candidate):
                self.log(f'game directory ({source}): {candidate}')
                return Path(candidate).resolve()
        if explicit:
            raise RuntimeError(f'--game is not a valid Arknights Endfield directory: {explicit}')
        for source, candidate in self.detect_endfield_game_dirs():
            self.log(f'game directory ({source}): {candidate}')
            return candidate
        if not prompt:
            raise RuntimeError('game directory not found; pass --game or set EFMI_GAME')
        typed = self.ask_path(tr('deps.prompt.game_dir'))
        if typed and self.valid_game_dir(typed):
            return typed.resolve()
        raise RuntimeError('game directory not found; pass --game or set EFMI_GAME')
    def probe_all(
        self,
        explicit_game=None,
        explicit_blender=None,
        explicit_addon=None,
        explicit_animestudio=None,
        explicit_xxmi=None,
        explicit_bem_dir=None,
        explicit_be_launcher=None,
    ):
        """Fast non-downloading probe of every external dependency & asset index."""
        out = {}

        # Blender 5.2
        b_found = None
        b_ver = None
        b_reject_hint = ''
        for cand in (
            Path(explicit_blender).expanduser() if explicit_blender else None,
            *pc.blender_candidates(self.deps_dir, self.root),
        ):
            if cand and cand.is_dir():
                cand = self.blender_exe(cand)
            if self.valid_blender(cand) and not self.export_capable_blender(cand):
                b_reject_hint = pc.export_backend_error(cand)
                continue
            if self.valid_blender(cand):
                ver, missing, python_error = self.validate_blender(cand)
                if ver and ver[:2] == (5, 2) and not missing and not python_error:
                    b_found = str(cand.resolve())
                    b_ver = '.'.join(map(str, ver))
                    break
                if ver is None:
                    b_reject_hint = tr('deps.hint.blender_version_unknown', path=cand)
                elif ver[:2] != (5, 2):
                    b_reject_hint = tr('deps.hint.blender_wrong_version', path=cand, version='.'.join(map(str, ver)))
                elif missing:
                    b_reject_hint = tr('deps.hint.blender_incomplete', path=cand, missing=', '.join(missing))
                elif python_error:
                    b_reject_hint = tr('deps.hint.blender_broken_python', path=cand, error=python_error)
        out['blender'] = {
            'name': f'Blender {BLENDER_VERSION} Portable',
            'ok': bool(b_found),
            'version': b_ver or '',
            'path': b_found or '',
            'hint': (f'v{b_ver}' if b_ver else (b_reject_hint or tr('deps.hint.blender_missing', version=BLENDER_VERSION))),
            'installable': True,
        }

        # EFF_Blender addon: a bare __init__.py is not enough for Format 3 export;
        # incomplete or outdated copies must not suppress the pinned release install.
        a_found = None
        a_ver = ''
        a_rev = ''
        a_channel = ''
        a_issue = 'missing'
        a_ready = False
        for cand in (
            self.addon_parent(explicit_addon) if explicit_addon else None,
            *pc.addon_parent_candidates(self.deps_dir, self.root),
        ):
            if not cand:
                continue
            ad = (Path(cand) / 'EFF_Blender').resolve()
            if not ad.is_dir():
                continue
            missing = self.addon_missing_files(cand)
            ver = self.addon_version(cand)
            vf = ad / '.version.json'
            rev = ''
            channel = ''
            if vf.is_file():
                try:
                    meta = json.loads(vf.read_text(encoding='utf-8-sig'))
                    rev = str(meta.get('revision') or '')
                    channel = str(meta.get('channel') or '')
                except (OSError, ValueError, TypeError):
                    pass
            build_file = ad / 'eff-build.json'
            if build_file.is_file():
                try:
                    build = json.loads(build_file.read_text(encoding='utf-8-sig'))
                    rev = rev or str(build.get('revision') or '')
                except (OSError, ValueError, TypeError):
                    pass
            if missing:
                issue = 'incomplete'
            elif not ver:
                issue = 'unknown_version'
            elif is_newer_version(ver, EFF_ADDON_VERSION):
                issue = 'outdated'
            else:
                issue = ''
            if not issue:
                a_found, a_ver, a_rev, a_channel = str(ad), ver, rev, channel
                a_issue = ''
                a_ready = True
                break
            if a_found is None:
                a_found, a_ver, a_rev, a_channel, a_issue = str(ad), ver, rev, channel, issue
        if a_ready:
            a_hint = tr('deps.hint.ready_version', version=a_ver)
        elif a_issue == 'incomplete':
            a_hint = tr('deps.hint.addon_incomplete')
        elif a_issue == 'unknown_version':
            a_hint = tr('deps.hint.addon_unknown_version')
        elif a_issue == 'outdated':
            a_hint = tr('deps.hint.addon_outdated', current=a_ver or '?', required=EFF_ADDON_VERSION)
        else:
            a_hint = tr('deps.hint.addon_missing')
        out['eff_addon'] = {
            'name': tr('deps.name.eff_addon_version', version=(a_ver or EFF_ADDON_VERSION)),
            'ok': a_ready,
            'version': a_ver if a_found else '',
            'revision': a_rev if a_found else '',
            'channel': a_channel if a_found else '',
            'path': a_found or '',
            'hint': a_hint,
            'installable': True,
        }

        # EFF Shared Native Tools
        native = self.find_eff_native_tools()
        reused = self.native_tools_are_reused(native)
        nt_release = native_tools.installed_release(native.parent) if native else ''
        nt_sv = native_tools.script_version(native) if native else 0
        # Studio can write script_version up to EFF_ADDON_INI_SCRIPT_VERSION
        # (v2 for material bindings, v3 for surface/dissolve rules) and needs
        # native tools >= EFF_MIN_NATIVE_TOOLS_VERSION (EFFMESH v7 / LZ4 128KiB
        # / binary controls.effres wire-value fix). An unknown script_version
        # (None) or missing/'unknown' release receipt does not falsely block.
        addon_needs_v2 = bool(a_found and a_ver)
        sv_outdated = nt_sv is not None and nt_sv < EFF_ADDON_INI_SCRIPT_VERSION
        rel_outdated = native_tools.release_is_older_than(nt_release, EFF_MIN_NATIVE_TOOLS_VERSION)
        tools_outdated = (addon_needs_v2 and sv_outdated) or rel_outdated
        if native and addon_needs_v2 and sv_outdated:
            hint = tr('deps.hint.shared_tools_outdated', required=EFF_ADDON_INI_SCRIPT_VERSION)
        elif native and rel_outdated:
            hint = tr(
                'deps.hint.shared_tools_release_outdated',
                current=nt_release,
                required=EFF_MIN_NATIVE_TOOLS_VERSION,
            )
        elif native and reused:
            hint = tr('deps.hint.shared_tools_reused', path=str(native.parent.parent))
        elif native:
            hint = tr('deps.hint.shared_tools_ready')
        else:
            hint = tr('deps.hint.shared_tools_missing')
        out['shared_tools'] = {
            'name': 'EFF Shared Native Tools',
            'ok': bool(native) and not tools_outdated,
            'version': nt_release,
            'script_version': nt_sv,
            'path': str(native) if native else '',
            'hint': hint,
            'reused': bool(native) and reused,
            'installable': True,
        }

        # AnimeStudio
        as_found = None
        as_ver = ''
        for cand in (
            self.animestudio_exe(explicit_animestudio) if explicit_animestudio else None,
            *pc.animestudio_candidates(self.deps_dir, self.root, ANIMESTUDIO_VERSION),
        ):
            if self.valid_animestudio(cand):
                exe_p = self.animestudio_exe(cand)
                as_found = str(exe_p)
                vf = exe_p.parent / '.version.json'
                if vf.is_file():
                    try:
                        as_ver = str(json.loads(vf.read_text(encoding='utf-8-sig')).get('tag') or '').lstrip('v')
                    except (OSError, ValueError, TypeError):
                        pass
                if not as_ver:
                    m = re.search(r'v(\d+\.\d+\.\d+)', exe_p.parent.name, re.IGNORECASE)
                    as_ver = m.group(1) if m else ANIMESTUDIO_VERSION
                break
        out['animestudio'] = {
            'name': f'AnimeStudio v{as_ver or ANIMESTUDIO_VERSION}',
            'ok': bool(as_found),
            'version': as_ver if as_found else '',
            'path': as_found or '',
            'hint': tr('deps.hint.animestudio_ready', version=as_ver) if as_found else tr('deps.hint.animestudio_missing'),
            'installable': True,
        }

        # Endfield asset index
        ws = (self.deps_dir / 'animestudio-workspace').resolve()
        idx_file = ws / 'index' / 'endfield_assets.eidx'
        manifest_file = ws / 'index' / 'endfield-index-manifest.json'
        idx_ok = idx_file.is_file()
        idx_mb = round(idx_file.stat().st_size / 1048576, 1) if idx_ok else 0.0
        idx_detail = ''
        if idx_ok and manifest_file.is_file():
            try:
                mf = json.loads(manifest_file.read_text(encoding='utf-8-sig'))
                bundles = int(mf.get('BundleCount') or 0)
                assets = int(mf.get('AssetCount') or 0)
                created = str(mf.get('CreatedUtc') or '')[:10]
                bits = [f'{idx_mb} MB']
                if bundles:
                    bits.append(f'{bundles:,} Bundles')
                if assets:
                    bits.append(tr('deps.hint.index_assets', count=f'{assets:,}'))
                if created:
                    bits.append(tr('deps.hint.index_updated_on', date=created))
                idx_detail = ' · '.join(bits)
            except (OSError, ValueError, TypeError):
                idx_detail = f'{idx_mb} MB'
        out['eff_index'] = {
            'name': tr('deps.name.eff_index'),
            'ok': idx_ok,
            'version': '',
            'path': str(idx_file) if idx_ok else str(ws),
            'hint': tr('deps.hint.index_cached', detail=idx_detail) if idx_ok else tr('deps.hint.index_missing'),
            'installable': True,
        }


        # Official character .eff sources freshness (per-package AnimeStudio version markers)
        try:
            from studio.core.source_versions import scan_source_tree
            scan = scan_source_tree(self.root / 'inputs' / 'eff-character-sources')
        except (OSError, ValueError):
            scan = {'total': 0, 'current': 0, 'stale': 0, 'expected_version': ANIMESTUDIO_VERSION, 'packages': []}
        src_ok = bool(scan['total']) and not scan['stale']
        if not scan['total']:
            src_hint = f"no official .eff sources yet (target AnimeStudio v{scan['expected_version']})"
        elif scan['stale']:
            src_hint = f"{scan['stale']}/{scan['total']} packages stale — regenerated automatically on next conversion or via scripts/batch/export_characters.py"
        else:
            src_hint = f"{scan['current']}/{scan['total']} packages current (AnimeStudio v{scan['expected_version']})"
        out['eff_sources'] = {
            'name': f"Official .eff character sources (v{scan['expected_version']})",
            'ok': src_ok,
            'version': f"{scan['current']}/{scan['total']}" if scan['total'] else '',
            'path': scan.get('root', ''),
            'hint': src_hint,
            'installable': False,
            'stale_count': scan['stale'],
            'packages': scan['packages'],
        }

        # Game directory (explicit -> EFMI_GAME -> Player.log / Registry / Epic / default paths)
        g_found = None
        g_source = ''
        env_g = os.environ.get('EFMI_GAME')
        for lbl, cand in (
            (tr('deps.detect.manual_selection'), Path(explicit_game).expanduser() if explicit_game else None),
            ('EFMI_GAME', Path(env_g).expanduser() if env_g else None),
        ):
            if self.valid_game_dir(cand):
                g_found = str(cand.resolve())
                g_source = lbl
                break
        detected_games = self.detect_endfield_game_dirs()
        if not g_found and detected_games:
            g_source, g_path = detected_games[0]
            g_found = str(g_path)
        extra_cnt = sum(1 for _, p in detected_games if str(p).lower() != (g_found or '').lower())
        if g_found:
            g_hint = tr('deps.hint.game_source', source=g_source) + (tr('deps.hint.game_extra_regions', count=extra_cnt) if extra_cnt else '')
        else:
            g_hint = tr('deps.hint.game_not_found')
        out['game_dir'] = {
            'name': tr('deps.detect.game_dir_name'),
            'ok': bool(g_found),
            'version': '',
            'path': g_found or '',
            'mods_dir': str((Path(g_found) / 'plugin' / 'mods').resolve()) if g_found else '',
            'library_dir': str((Path(g_found) / 'plugin' / 'mod_library').resolve()) if g_found else '',
            'detected_games': [{'source': s, 'path': str(p)} for s, p in detected_games],
            'hint': g_hint,
            'installable': False,
        }

        # EFF Runtime framework (eff.dll or eff.dll.disabled + proxy loader inside game dir)
        eff_installed = False
        eff_disabled = False
        eff_ver = ''
        eff_path = ''
        eff_hint = ''
        if g_found:
            gpath = Path(g_found)
            eff_dll = gpath / 'plugin' / 'eff.dll'
            eff_dll_disabled = gpath / 'plugin' / 'eff.dll.disabled'
            proxy_d3d = gpath / 'd3dcompiler_47.dll'
            ver_file = gpath / 'plugin' / '.eff-runtime-version.json'
            active_dll = eff_dll if eff_dll.is_file() else (eff_dll_disabled if eff_dll_disabled.is_file() else None)
            if active_dll is not None:
                eff_installed = True
                eff_disabled = (active_dll == eff_dll_disabled)
                eff_path = str(active_dll.resolve())
                if ver_file.is_file():
                    try:
                        eff_ver = str(json.loads(ver_file.read_text(encoding='utf-8-sig')).get('tag') or '')
                    except (OSError, ValueError, TypeError):
                        pass
                if not eff_ver:
                    log_f = gpath / 'plugin' / 'eff_log.txt'
                    if log_f.is_file():
                        try:
                            head = log_f.read_text(encoding='utf-8', errors='ignore')[:4096]
                            m = re.search(r'\b(v?\d+\.\d+\.\d+)\b', head)
                            if m:
                                eff_ver = m.group(1) if m.group(1).startswith('v') else 'v' + m.group(1)
                        except (OSError, ValueError):
                            pass
                has_proxy = proxy_d3d.is_file() and proxy_d3d.stat().st_size < 1024 * 1024
                ver_txt = f' {eff_ver}' if eff_ver else ''
                proxy_txt = tr('deps.hint.proxy_ok') if has_proxy else tr('deps.hint.proxy_warning')
                eff_hint = tr('deps.hint.eff_installed', version_text=ver_txt, proxy=proxy_txt)
                # Studio packages use script_version 2/3 (EFF_Blender v0.50.44+
                # assembly_version=1, EFFMESH v7 / LZ4) and require EFF v2.0.37 or later.
                if eff_ver and is_newer_version(eff_ver, EFF_MIN_RUNTIME_VERSION):
                    eff_hint = tr(
                        'deps.hint.eff_too_old',
                        version=eff_ver,
                        required=EFF_MIN_RUNTIME_VERSION,
                        proxy=proxy_txt,
                    )
            else:
                eff_path = str((gpath / 'plugin').resolve())
                eff_hint = tr('deps.hint.eff_missing')
        else:
            eff_hint = tr('deps.hint.eff_need_game_dir')
        out['eff_runtime'] = {
            'name': tr('deps.name.eff_runtime'),
            'ok': eff_installed,
            'installed': eff_installed,
            'disabled': eff_disabled,
            'version': eff_ver,
            'path': eff_path,
            'hint': eff_hint,
            'installable': bool(g_found),
        }

        # Bundled in-game EFF Mod Switcher plugin
        bundled_dll = self.find_bundled_switcher_dll()
        bundled_icons = self.find_bundled_character_icons()
        sw_bundled_version = self.read_switcher_version(bundled_dll) if bundled_dll else ''
        sw_installed_version = ''
        sw_installed = False
        sw_up_to_date = False
        sw_path = ''
        sw_hint = ''
        sw_key = 'END'
        if g_found:
            plugin_dir = Path(g_found) / 'plugin'
            dst_dll = plugin_dir / 'eff_mod_switcher.dll'
            dst_icons = plugin_dir / 'eff_mod_switcher_icons'
            ini_file = plugin_dir / 'eff_mod_switcher.ini'
            if ini_file.is_file():
                try:
                    for raw_line in ini_file.read_text(encoding='utf-8', errors='ignore').splitlines():
                        line = raw_line.strip()
                        if not line or line.startswith((';', '#')):
                            continue
                        if '=' in line:
                            k, v = line.split('=', 1)
                            if k.strip().lower() == 'toggle_key' and v.strip():
                                sw_key = v.strip().upper()
                                break
                except OSError:
                    pass
            icon_cnt = len(list(dst_icons.glob('*.png'))) if dst_icons.is_dir() else 0
            if dst_dll.is_file():
                sw_installed = True
                sw_path = str(dst_dll.resolve())
                sw_installed_version = self.read_switcher_version(dst_dll)
                if bundled_dll:
                    if sw_installed_version and sw_bundled_version:
                        sw_up_to_date = not is_newer_version(sw_installed_version, sw_bundled_version)
                    if sw_up_to_date:
                        sw_hint = tr(
                            'deps.hint.switcher_latest',
                            count=icon_cnt,
                            key=sw_key,
                            version=sw_installed_version,
                            bundled_version=sw_bundled_version,
                        )
                    elif sw_installed_version and sw_bundled_version:
                        sw_hint = tr(
                            'deps.hint.switcher_old',
                            count=icon_cnt,
                            version=sw_installed_version,
                            bundled_version=sw_bundled_version,
                        )
                    else:
                        sw_hint = tr('deps.hint.switcher_unknown_version', count=icon_cnt, key=sw_key)
                elif sw_installed_version:
                    sw_hint = tr('deps.hint.switcher_installed_version', count=icon_cnt, key=sw_key, version=sw_installed_version)
                else:
                    sw_hint = tr('deps.hint.switcher_installed', count=icon_cnt, key=sw_key)
            else:
                sw_path = str(plugin_dir.resolve())
                if bundled_dll:
                    bundled_cnt = len(list(bundled_icons.glob('*.png'))) if bundled_icons else 0
                    sw_hint = tr('deps.hint.switcher_missing', count=bundled_cnt, version=sw_bundled_version)
                else:
                    sw_hint = tr('deps.hint.switcher_bundled_missing')
        else:
            sw_hint = tr('deps.hint.switcher_need_game_dir')
        out['eff_switcher'] = {
            'name': tr('deps.name.eff_switcher'),
            'ok': sw_installed and (sw_up_to_date or not bundled_dll),
            'installed': sw_installed,
            'needs_update': sw_installed and bool(bundled_dll) and not sw_up_to_date,
            'toggle_key': sw_key,
            'version': sw_installed_version if sw_installed else '',
            'bundled_version': sw_bundled_version,
            'path': sw_path,
            'bundled_dll': str(bundled_dll) if bundled_dll else '',
            'hint': sw_hint,
            'installable': bool(bundled_dll and g_found),
        }

        # BEM-Tools (BemConverter.exe + character catalog JSONs for pure-Python BEM conversion)
        bt_exe, bt_cat, bt_ver = self.find_bem_tools()
        bt_ok = bt_cat is not None
        bt_cat_count = len(list(bt_cat.glob('*.json'))) if bt_cat and bt_cat.is_dir() else 0
        out['bem_tools'] = {
            'name': 'BEM-Tools (BemConverter & Catalog)',
            'ok': bt_ok,
            'installed': bt_exe is not None or bt_cat is not None,
            'has_converter_exe': bt_exe is not None,
            'catalog_count': bt_cat_count,
            'version': bt_ver,
            'path': str(bt_exe or bt_cat or self.bem_tools_dir()),
            'hint': (
                f'BemConverter + {bt_cat_count} catalogs ready'
                if bt_exe and bt_cat
                else (f'{bt_cat_count} catalogs available (BemConverter.exe optional)' if bt_cat else 'Install BEM-Tools for BEM conversion')
            ),
            'installable': True,
        }

        # XXMI Launcher (EFMI)
        xxmi_exe, xxmi_ver, xxmi_managed = self.find_xxmi_launcher(explicit_xxmi)
        out['xxmi_launcher'] = {
            'name': 'XXMI Launcher (EFMI)',
            'ok': xxmi_exe is not None,
            'installed': xxmi_exe is not None,
            'managed': xxmi_managed,
            'version': xxmi_ver,
            'path': str(xxmi_exe or self.xxmi_launcher_dir()),
            'hint': (
                f'XXMI Launcher {xxmi_ver} ready'.strip()
                if xxmi_exe
                else 'Install portable XXMI Launcher from GitHub (SpectrumQT/XXMI-Launcher)'
            ),
            'installable': True,
        }

        # Better Endfield Next (BEM runtime app)
        be_path, be_ver, be_installed = self.find_be_runtime(explicit_bem_dir, explicit_be_launcher)
        out['be_runtime'] = {
            'name': 'Better Endfield Next (BEM)',
            'ok': be_installed,
            'installed': be_installed,
            'version': be_ver,
            'path': str(be_path or self.be_meta_dir()),
            'hint': (
                f'Better Endfield Next {be_ver} installed'.strip()
                if be_installed
                else 'Download and launch Better Endfield Next installer (Dr-hydra/Better-Endfield)'
            ),
            'installable': True,
        }
        return out
