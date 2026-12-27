"""Better Endfield Next (BEM) runtime probing, xinput1_4 proxy safety, and runtime.ini I/O.

Layout verified against upstream ``work/research/better-endfield/native/modules/custom_model/``:
- Custom model root: ``<be_catalog>/custom-model/`` (or user-configured ``settings.bem_dir``)
- Package storage: ``<custom_model_root>/packages/*.bem``
- Config file: ``<custom_model_root>/runtime.ini`` with ``[Mod.<package_id>]`` sections:
    enabled=true|false
    package=packages/<file>.bem
    appearance=<id>             (BEM 1.0)
    options=<k:v&...>           (BEM 1.1+)
    parameters_saved=<k:v&...>  (BEM 1.3+)
    driver_hotkeys=<k:v&...>    (BEM 1.5+)
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from studio.ecosystems.base import RuntimeStatus, resolve_game_dir


def detect_bem_roots(ctx: Any | None = None, explicit: str | None = None) -> list[Path]:
    """Return candidate BE Next ``custom-model`` directories (existing first)."""
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    if ctx is not None:
        cfg_val = str(ctx.settings().get('bem_dir') or '').strip()
        if cfg_val:
            candidates.append(Path(cfg_val).expanduser())
    env_dir = os.environ.get('BEM_CUSTOM_MODEL_DIR') or os.environ.get('BETTER_ENDFIELD_DIR')
    if env_dir:
        candidates.append(Path(env_dir).expanduser())

    local = os.environ.get('LOCALAPPDATA')
    if local:
        candidates.extend([
            Path(local) / 'BetterEndfieldNext' / 'catalog' / 'custom-model',
            Path(local) / 'BetterEndfield' / 'catalog' / 'custom-model',
            Path(local) / 'BetterEndfieldNext' / 'custom-model',
        ])

    for drv in 'CDEFGHIJKLMNOPQRSTUVWXYZ':
        if not Path(f'{drv}:/').exists():
            continue
        for rel in (
            'Better Endfield/catalog/custom-model',
            'BetterEndfieldNext/catalog/custom-model',
            'Games/Better Endfield/catalog/custom-model',
            'Software/Better Endfield/catalog/custom-model',
        ):
            candidates.append(Path(f'{drv}:/{rel}'))

    normalized: list[Path] = []
    seen: set[str] = set()
    for raw in candidates:
        # Accept either the BE root, catalog/, or custom-model/ itself.
        for probe in (raw, raw / 'custom-model', raw / 'catalog' / 'custom-model'):
            try:
                if (probe / 'runtime.ini').is_file() or (probe / 'packages').is_dir():
                    rp = probe.resolve()
                    key = str(rp).lower()
                    if key not in seen:
                        seen.add(key)
                        normalized.append(rp)
            except OSError:
                pass
    return normalized


def resolve_bem_root(ctx: Any, *, explicit: str | None = None, create_local_fallback: bool = False) -> tuple[Path | None, bool]:
    """Return ``(custom_model_root, is_live_be_dir)``.

    When Better Endfield Next is not installed locally and ``create_local_fallback``
    is True, falls back to ``<data_root>/outputs/bem-library`` so users can build,
    manage, and preview ``.bem`` packages before installing BE Next.
    """
    if explicit:
        p = Path(explicit).expanduser().resolve()
        if p.is_dir():
            if (p / 'catalog' / 'custom-model').is_dir():
                return (p / 'catalog' / 'custom-model').resolve(), True
            if (p / 'custom-model').is_dir():
                return (p / 'custom-model').resolve(), True
            return p, True
    cfg_val = str(ctx.settings().get('bem_dir') or '').strip()
    if cfg_val:
        p = Path(cfg_val).expanduser()
        if (p / 'catalog' / 'custom-model').is_dir():
            return (p / 'catalog' / 'custom-model').resolve(), True
        if (p / 'custom-model').is_dir():
            return (p / 'custom-model').resolve(), True
        if p.is_dir() or create_local_fallback:
            p.mkdir(parents=True, exist_ok=True)
            return p.resolve(), True

    detected = detect_bem_roots(ctx)
    if detected:
        return detected[0], True

    if create_local_fallback:
        fallback = (ctx.data_root / 'outputs' / 'bem-library').resolve()
        (fallback / 'packages').mkdir(parents=True, exist_ok=True)
        return fallback, False
    local_existing = (ctx.data_root / 'outputs' / 'bem-library').resolve()
    if local_existing.is_dir():
        return local_existing, False
    return None, False


def detect_be_launcher(ctx: Any | None = None) -> Path | None:
    candidates: list[Path] = []
    if ctx is not None:
        cfg_val = str(ctx.settings().get('be_launcher_path') or '').strip()
        if cfg_val:
            candidates.append(Path(cfg_val).expanduser())
    exe_names = ('BetterEndfieldNext.exe', 'BetterEndfield.exe', 'Better Endfield.exe')
    local = os.environ.get('LOCALAPPDATA')
    if local:
        for folder in (
            Path(local) / 'Programs' / 'Better Endfield Next',
            Path(local) / 'Programs' / 'BetterEndfieldNext',
            Path(local) / 'Programs' / 'Better Endfield',
            Path(local) / 'BetterEndfieldNext',
            Path(local) / 'Better Endfield Next',
        ):
            for exe in exe_names:
                candidates.append(folder / exe)
    for env_key in ('ProgramFiles', 'ProgramFiles(x86)'):
        pf = os.environ.get(env_key)
        if not pf:
            continue
        for folder_name in ('Better Endfield Next', 'BetterEndfieldNext', 'Better Endfield'):
            for exe in exe_names:
                candidates.append(Path(pf) / folder_name / exe)
    for drv in 'CDEFGHIJKLMNOPQRSTUVWXYZ':
        if not Path(f'{drv}:/').exists():
            continue
        for rel in (
            'Better Endfield Next/BetterEndfieldNext.exe',
            'Better Endfield/BetterEndfieldNext.exe',
            'Better Endfield/BetterEndfield.exe',
            'BetterEndfieldNext/BetterEndfieldNext.exe',
        ):
            candidates.append(Path(f'{drv}:/{rel}'))
    for c in candidates:
        try:
            if c.is_file():
                return c.resolve()
        except OSError:
            pass
    # Fallback: query Windows Uninstall registry (handles arbitrary custom install locations).
    try:
        from studio.deps.eco_installers import query_windows_uninstall_app
        reg_loc, _ = query_windows_uninstall_app(('better endfield', 'betterendfield'))
        if reg_loc and reg_loc.is_dir():
            for exe in exe_names:
                cand = reg_loc / exe
                if cand.is_file():
                    return cand.resolve()
    except OSError:
        pass
    return None


def inspect_xinput_proxy(game_dir: Path | None) -> dict[str, Any]:
    """Check whether ``<game_dir>/xinput1_4.dll`` exists and looks owned by Better Endfield."""
    if game_dir is None:
        return {'present': False, 'owner': 'none', 'path': ''}
    dll = game_dir / 'xinput1_4.dll'
    disabled = game_dir / 'xinput1_4.dll.disabled'
    target = dll if dll.is_file() else (disabled if disabled.is_file() else None)
    if target is None:
        return {'present': False, 'enabled': False, 'owner': 'none', 'path': str(dll)}

    # Check BE ownership markers: sibling receipt or embedded ASCII marker.
    owner = 'unknown'
    for marker_name in ('BetterEndfield.proxy.json', 'BetterEndfieldNext.proxy.json', 'be-proxy-owner.json'):
        if (game_dir / marker_name).is_file():
            owner = 'better_endfield'
            break
    if owner == 'unknown':
        try:
            blob = target.read_bytes()[:2 * 1024 * 1024]
            if b'BetterEndfield' in blob or b'Better Endfield' in blob:
                owner = 'better_endfield'
        except OSError:
            pass
    return {
        'present': True,
        'enabled': dll.is_file(),
        'owner': owner,
        'path': str(target),
    }


def probe_bem_runtime(ctx: Any) -> RuntimeStatus:
    settings = ctx.settings() if ctx is not None else {}
    be_root, is_live = resolve_bem_root(ctx, create_local_fallback=False)
    launcher = detect_be_launcher(ctx)
    game_dir = resolve_game_dir(ctx)
    proxy = inspect_xinput_proxy(game_dir)

    # Probe BEM-Tools and Better Endfield Next directly (same source of truth as DepsPage,
    # without triggering a full Blender/AnimeStudio probe_all).
    bem_tools_ok = False
    bem_tools_ver = ''
    bem_tools_path = ''
    be_ver = ''
    be_installed_dep = False
    try:
        from studio.deps.resolver import DependencyResolver
        resolver = DependencyResolver(ctx.data_root, interactive=False, assume_yes=False, allow_download=False)
        bt_exe, bt_cat, bt_ver = resolver.find_bem_tools()
        bem_tools_ok = bool(bt_cat)
        bem_tools_ver = str(bt_ver or '')
        bem_tools_path = str(bt_cat or bt_exe or '')
        be_path, be_ver, be_installed_dep = resolver.find_be_runtime(
            explicit_bem_dir=settings.get('bem_dir') or None,
            explicit_launcher=settings.get('be_launcher_path') or None,
        )
        if launcher is None and be_path is not None and be_path.is_file():
            launcher = be_path
    except OSError:
        pass

    installed = bool(
        is_live
        or launcher is not None
        or be_installed_dep
        or (proxy.get('present') and proxy.get('owner') == 'better_endfield')
    )
    ini_path = (be_root / 'runtime.ini') if be_root else None
    ini_sections = read_runtime_ini(ini_path) if (ini_path and ini_path.is_file()) else {}
    cm_sec = ini_sections.get('CustomModel') or {}
    cm_enabled = str(cm_sec.get('enabled', 'true')).strip().lower() not in ('0', 'false', 'no', 'off')
    enabled = bool(installed and cm_enabled and (proxy.get('enabled') if proxy.get('owner') == 'better_endfield' else True))

    warnings: list[str] = []
    if not installed:
        warnings.append('be_not_installed_using_local_library')
    if not bem_tools_ok:
        warnings.append('bem_tools_missing')
    if proxy.get('present') and proxy.get('owner') == 'unknown':
        warnings.append('foreign_xinput_proxy_detected')

    return RuntimeStatus(
        ecosystem='bem',
        installed=installed,
        enabled=enabled,
        toggle_mode='proxy_and_ini',
        version=be_ver or bem_tools_ver,
        root_path=str(be_root or (launcher.parent if launcher else '')),
        restart_required=True,
        warnings=warnings,
        details={
            'bemRoot': str(be_root or ''),
            'isLiveBeDir': is_live,
            'runtimeIni': str(ini_path) if ini_path else '',
            'launcherExe': str(launcher) if launcher else '',
            'beVersion': be_ver,
            'proxy': proxy,
            'bemToolsOk': bem_tools_ok,
            'bemToolsVersion': bem_tools_ver,
            'bemToolsPath': bem_tools_path,
            'customModelEnabled': cm_enabled,
        },
    )


def toggle_bem_runtime(ctx: Any, enabled: bool) -> RuntimeStatus:
    """Safely toggle BEM CustomModel in ``runtime.ini`` and BE-owned ``xinput1_4.dll`` if present."""
    be_root, _ = resolve_bem_root(ctx, create_local_fallback=True)
    assert be_root is not None
    ini_path = be_root / 'runtime.ini'
    patch_runtime_ini(ini_path, {'CustomModel': {'enabled': 'true' if enabled else 'false'}})

    game_dir = resolve_game_dir(ctx)
    proxy = inspect_xinput_proxy(game_dir)
    if game_dir is not None and proxy.get('present') and proxy.get('owner') == 'better_endfield':
        live = game_dir / 'xinput1_4.dll'
        disabled = game_dir / 'xinput1_4.dll.disabled'
        try:
            if enabled and disabled.is_file() and not live.is_file():
                disabled.replace(live)
            elif not enabled and live.is_file():
                live.replace(disabled)
        except PermissionError as exc:
            raise RuntimeError('Cannot toggle Better Endfield xinput1_4.dll while the game is running.') from exc
    return probe_bem_runtime(ctx)


# ---- Comment-preserving runtime.ini reader / writer ------------------------

_SECTION_RE = re.compile(r'^\s*\[([^\]]+)\]\s*$')


def read_runtime_ini(path: Path | None) -> dict[str, dict[str, str]]:
    """Parse ``runtime.ini`` preserving exact section/key casing."""
    if path is None or not path.is_file():
        return {}
    sections: dict[str, dict[str, str]] = {}
    cur: str | None = None
    for raw in path.read_text(encoding='utf-8-sig', errors='replace').splitlines():
        s = raw.strip()
        if not s or s.startswith((';', '#')):
            continue
        m = _SECTION_RE.match(s)
        if m:
            cur = m.group(1).strip()
            sections.setdefault(cur, {})
            continue
        if cur is not None and '=' in raw:
            k, v = raw.split('=', 1)
            sections[cur][k.strip()] = v.strip()
    return sections


def patch_runtime_ini(
    path: Path,
    updates: dict[str, dict[str, str | None]],
    *,
    remove_sections: set[str] | None = None,
) -> Path:
    """Atomically patch ``runtime.ini`` while preserving comments and untouched sections."""
    path.parent.mkdir(parents=True, exist_ok=True)
    remove_sections = remove_sections or set()
    lines = path.read_text(encoding='utf-8-sig', errors='replace').splitlines() if path.is_file() else []

    out_lines: list[str] = []
    pending = {sec: dict(kv) for sec, kv in updates.items()}
    cur_sec: str | None = None
    skip_section = False

    def flush_missing_keys(sec_name: str | None) -> None:
        if sec_name and sec_name in pending:
            rem = pending.pop(sec_name)
            for k, v in rem.items():
                if v is not None:
                    out_lines.append(f'{k}={v}')

    for raw in lines:
        m = _SECTION_RE.match(raw.strip())
        if m:
            if not skip_section:
                flush_missing_keys(cur_sec)
            cur_sec = m.group(1).strip()
            skip_section = cur_sec in remove_sections
            if not skip_section:
                out_lines.append(raw)
            continue

        if skip_section:
            continue

        stripped = raw.strip()
        if cur_sec in pending and stripped and not stripped.startswith((';', '#')) and '=' in raw:
            key = raw.split('=', 1)[0].strip()
            if key in pending[cur_sec]:
                new_val = pending[cur_sec].pop(key)
                if new_val is not None:
                    out_lines.append(f'{key}={new_val}')
                continue
        out_lines.append(raw)

    if not skip_section:
        flush_missing_keys(cur_sec)

    for sec_name, kv in pending.items():
        if sec_name in remove_sections:
            continue
        non_null = [(k, v) for k, v in kv.items() if v is not None]
        if not non_null:
            continue
        if out_lines and out_lines[-1].strip() != '':
            out_lines.append('')
        out_lines.append(f'[{sec_name}]')
        for k, v in non_null:
            out_lines.append(f'{k}={v}')

    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text('\n'.join(out_lines) + ('\n' if out_lines else ''), encoding='utf-8')
    os.replace(tmp, path)
    return path
