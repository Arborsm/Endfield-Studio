"""Multi-module update checker for Endfield Studio.

Checks GitHub Releases for:
  1. Endfield Studio itself (Arborsm/Endfield-Studio)
  2. EFF Runtime framework (ssice-a/EFF)
  3. EFF_Blender addon (ssice-a/EFF-blender)
  4. AnimeStudio (ssice-a/AnimeStudio)
  5. Bundled EFF Mod Switcher DLL (embedded version comparison against installed plugin)
  6. BEM-Tools & Better Endfield Next runtime (Dr-hydra/Better-Endfield)
  7. XXMI Launcher (SpectrumQT/XXMI-Launcher)

Uses concurrent requests with short timeouts and a disk cache so network issues
never block the UI or exhaust GitHub unauthenticated rate limits.
"""
from __future__ import annotations

import concurrent.futures
import json
import re
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

from studio.deps.constants import (
    ANIMESTUDIO_REPO,
    BE_RUNTIME_REPO,
    BEM_TOOLS_REPO,
    EFF_ADDON_INI_SCRIPT_VERSION,
    EFF_ADDON_REPO,
    EFF_ADDON_VERSION,
    EFF_MIN_NATIVE_TOOLS_VERSION,
    EFF_REPO,
    XXMI_REPO,
)
from studio.deps.native_tools import release_is_older_than
from studio.deps.resolver import ANIMESTUDIO_VERSION
from studio.i18n import tr
from studio.version import APP_NAME, APP_VERSION, GITHUB_REPO, PACKAGE_NAME, SWITCHER_VERSION
from studio.versioning import is_newer_version, parse_version_tuple  # noqa: F401 - compatibility re-export

CACHE_TTL_SECONDS = 900  # 15 minutes disk cache for automatic checks
_STUDIO_STABLE_TAG_RE = re.compile(r'^v?\d+\.\d+\.\d+$')


def is_stable_studio_release_tag(tag: str) -> bool:
    """True for Studio release tags in the stable ``v1.2.3`` / ``1.2.3`` format."""
    return bool(_STUDIO_STABLE_TAG_RE.fullmatch(str(tag or '').strip()))


def is_newer_stable_studio_version(local_ver: str, remote_tag: str) -> bool:
    """Compare Studio versions without ever treating nightly tags as stable updates."""
    return bool(
        is_stable_studio_release_tag(remote_tag)
        and is_newer_version(local_ver, remote_tag)
    )


def _fetch_latest_github_release(repo: str, timeout: float = 10.0) -> dict[str, Any]:
    url = f'https://api.github.com/repos/{repo}/releases/latest'
    req = urllib.request.Request(
        url,
        headers={
            'User-Agent': f'{PACKAGE_NAME}/{APP_VERSION}',
            'Accept': 'application/vnd.github+json',
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode('utf-8', errors='replace'))
    tag = str(data.get('tag_name') or '').strip()
    html_url = str(data.get('html_url') or f'https://github.com/{repo}/releases/latest').strip()
    body = str(data.get('body') or '').strip()
    pub = str(data.get('published_at') or '')[:10]
    raw_assets = data.get('assets') if isinstance(data.get('assets'), list) else []
    assets: list[dict[str, Any]] = []
    for a in raw_assets:
        if not isinstance(a, dict):
            continue
        assets.append({
            'name': str(a.get('name') or ''),
            'url': str(a.get('browser_download_url') or ''),
            'size': int(a.get('size') or 0),
            'digest': str(a.get('digest') or ''),
        })
    return {
        'ok': bool(tag),
        'repo': repo,
        'tag': tag,
        'url': html_url,
        'prerelease': bool(data.get('prerelease')),
        'draft': bool(data.get('draft')),
        'published_at': pub,
        'notes': body[:6000],
        'assets': assets,
        'error': '',
    }


def pick_studio_installer_asset(
    assets: list[dict[str, Any]] | None,
    platform_name: str | None = None,
) -> dict[str, Any] | None:
    """Select the self-update installer asset from a Studio GitHub Release."""
    plat = platform_name or sys.platform
    items = [a for a in (assets or []) if a.get('name') and a.get('url')]
    if not items:
        return None

    def _extract_sha256(entry: dict[str, Any]) -> str:
        digest = str(entry.get('digest') or '').strip()
        if digest.lower().startswith('sha256:'):
            hex_part = digest.split(':', 1)[1].strip().lower()
            if re.fullmatch(r'[0-9a-f]{64}', hex_part):
                return hex_part
        return ''

    if plat == 'win32':
        exes = [a for a in items if str(a['name']).lower().endswith('.exe')]
        preferred = [
            a for a in exes
            if 'installer' in str(a['name']).lower() or 'setup' in str(a['name']).lower()
        ]
        chosen = (preferred or exes)[0] if (preferred or exes) else None
    else:
        linux_pkgs = [
            a for a in items
            if str(a['name']).lower().endswith(('.appimage', '.tar.gz'))
            and 'linux' in str(a['name']).lower()
        ]
        chosen = linux_pkgs[0] if linux_pkgs else None

    if not chosen:
        return None
    return {
        'name': str(chosen['name']),
        'url': str(chosen['url']),
        'size': int(chosen.get('size') or 0),
        'sha256': _extract_sha256(chosen),
    }


def build_simulated_update_report(env_info: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """Return a deterministic mock update report for end-to-end UI & dry-run updater testing."""
    env = env_info or {}
    rt_local = str((env.get('eff_runtime') or {}).get('version') or 'v2.0.22')
    ad_local = str((env.get('eff_addon') or {}).get('version') or EFF_ADDON_VERSION)
    sim_ver = 'v9.9.0-test'
    modules = [
        {
            'key': 'studio',
            'name': tr('updates.name.studio', app_name=APP_NAME),
            'local_version': f'v{APP_VERSION}',
            'remote_version': sim_ver,
            'has_update': True,
            'can_in_app_update': True,
            'action': 'self-update',
            'url': f'https://github.com/{GITHUB_REPO}/releases',
            'installer_url': '',
            'installer_name': f'{PACKAGE_NAME}-Installer-{sim_ver}-win64.exe',
            'installer_size': 48 * 1024 * 1024,
            'installer_sha256': '',
            'simulated': True,
            'notes': (
                f'### Endfield Studio {sim_ver} (测试演练)\n'
                '- 演示完整自更新链路：检查更新 -> 顶栏提示角标 -> 后台下载进度 -> SHA256 校验。\n'
                '- 测试模式采用本地安全沙盒演练，不会联网下载或覆盖当前程序。'
            ),
            'published_at': time.strftime('%Y-%m-%d'),
            'status_text': tr('updates.status.update_available', version=sim_ver),
            'error': '',
        },
        {
            'key': 'eff_runtime',
            'name': tr('updates.name.eff_runtime'),
            'local_version': rt_local,
            'remote_version': 'v2.9.9-test',
            'has_update': True,
            'can_in_app_update': bool((env.get('game_dir') or {}).get('ok')),
            'action': 'install-eff-runtime',
            'url': f'https://github.com/{EFF_REPO}/releases',
            'notes': 'Simulated runtime update.',
            'published_at': time.strftime('%Y-%m-%d'),
            'status_text': tr('updates.status.update_available', version='v2.9.9-test'),
            'error': '',
        },
        {
            'key': 'eff_addon',
            'name': tr('updates.name.eff_addon'),
            'local_version': f'v{ad_local}',
            'remote_version': 'v0.99.0 (deadbeef)',
            'has_update': True,
            'can_in_app_update': True,
            'action': 'update-addon',
            'url': f'https://github.com/{EFF_ADDON_REPO}/releases',
            'notes': 'Simulated continuous add-on build.',
            'published_at': time.strftime('%Y-%m-%d'),
            'status_text': tr('updates.status.upstream_update_available', version='v0.99.0'),
            'error': '',
        },
    ]
    return {
        'checked_at': time.strftime('%H:%M:%S'),
        'modules': modules,
        'updates': modules,
        'update_count': len(modules),
        'simulated': True,
    }


def _github_json(url: str, timeout: float = 10.0) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={
            'User-Agent': f'{PACKAGE_NAME}/{APP_VERSION}',
            'Accept': 'application/vnd.github+json',
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode('utf-8', errors='replace'))


def _fetch_eff_addon_continuous(repo: str, timeout: float = 10.0) -> dict[str, Any]:
    """Check the upstream continuous-main feed (the addon's default channel)."""
    release = _github_json(f'https://api.github.com/repos/{repo}/releases/tags/continuous', timeout)
    assets = [a for a in release.get('assets') or [] if a.get('name') == 'eff-blender-update.json']
    if release.get('draft') or len(assets) != 1:
        raise RuntimeError('continuous update feed is not ready')
    asset = assets[0]
    feed = _github_json(str(asset.get('browser_download_url') or ''), timeout)
    revision = str(feed.get('revision') or '')
    version = feed.get('version') or []
    if (feed.get('format') != 'EFF_BLENDER_UPDATE/1' or not re.fullmatch(r'[0-9a-f]{40}', revision)
            or len(version) != 3):
        raise RuntimeError('continuous update feed is invalid')
    tag = 'v' + '.'.join(str(int(x)) for x in version)
    return {
        'ok': True,
        'repo': repo,
        'tag': tag,
        'revision': revision,
        'sha256': str(feed.get('sha256') or ''),
        'download_url': str(feed.get('url') or ''),
        'url': f'https://github.com/{repo}/commit/{revision}',
        'published_at': str(asset.get('updated_at') or '')[:10],
        'notes': 'Continuous main-channel build used by the upstream Blender add-on updater.',
        'error': '',
    }


def _compare_revisions(repo: str, base: str, head: str, timeout: float = 8.0) -> str:
    try:
        data = _github_json(f'https://api.github.com/repos/{repo}/compare/{base}...{head}', timeout)
        return str(data.get('status') or '')
    except (OSError, ValueError, KeyError, TypeError):
        return ''


def _load_cache(cache_path: Path) -> dict[str, Any]:
    try:
        if cache_path.is_file():
            return json.loads(cache_path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, TypeError):
        pass
    return {}


def _save_cache(cache_path: Path, data: dict[str, Any]) -> None:
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    except (OSError, TypeError, ValueError):
        pass


def check_all_updates(
    root: Path,
    env_info: dict[str, dict[str, Any]] | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Return structured update report for Studio + EFF runtime + Switcher + EFF_Blender + AnimeStudio."""
    env = env_info or {}
    cache_path = Path(root) / 'work' / 'update-cache.json'
    cached = _load_cache(cache_path)
    now = time.time()

    repos = {
        'studio': GITHUB_REPO,
        'eff_runtime': EFF_REPO,
        'eff_addon': EFF_ADDON_REPO,
        'animestudio': ANIMESTUDIO_REPO,
        'bem_tools': BEM_TOOLS_REPO,
        'xxmi_launcher': XXMI_REPO,
    }

    remote_results: dict[str, dict[str, Any]] = {}
    to_fetch: dict[str, str] = {}
    for key, repo in repos.items():
        c_entry = (cached.get('repos') or {}).get(key)
        cache_usable = bool(
            c_entry
            and c_entry.get('ok')
            and not c_entry.get('stale')
            and not c_entry.get('error')
            and (key != 'eff_addon' or c_entry.get('revision'))
        )
        if not force and cache_usable and (now - float(cached.get('checked_at') or 0)) < CACHE_TTL_SECONDS:
            remote_results[key] = c_entry
        else:
            to_fetch[key] = repo

    if to_fetch:
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
            futs = {
                ex.submit(_fetch_eff_addon_continuous if key == 'eff_addon' else _fetch_latest_github_release, repo): key
                for key, repo in to_fetch.items()
            }
            for fut, key in futs.items():
                try:
                    remote_results[key] = fut.result()
                except Exception as exc:  # noqa: BLE001 - Broad catch: isolate per-repo ThreadPoolExecutor worker failure
                    old = (cached.get('repos') or {}).get(key)
                    if old and old.get('ok'):
                        clean_old = {k: v for k, v in old.items() if k not in ('stale', 'error')}
                        remote_results[key] = dict(clean_old, stale=True, error='')
                    else:
                        remote_results[key] = {
                            'ok': False,
                            'repo': to_fetch[key],
                            'tag': '',
                            'url': f'https://github.com/{to_fetch[key]}/releases',
                            'published_at': '',
                            'notes': '',
                            'error': str(exc),
                        }
        if any(v.get('ok') and not v.get('stale') for v in remote_results.values()):
            to_save = {
                k: {fk: fv for fk, fv in v.items() if fk not in ('stale', 'error')}
                for k, v in remote_results.items()
                if v.get('ok')
            }
            _save_cache(cache_path, {'checked_at': now, 'repos': to_save})

    modules: list[dict[str, Any]] = []

    # 1. Studio itself
    st_rem = remote_results.get('studio') or {}
    st_tag = st_rem.get('tag') or ''
    st_is_stable_remote = bool(
        st_rem.get('ok')
        and not st_rem.get('prerelease')
        and not st_rem.get('draft')
        and is_stable_studio_release_tag(st_tag)
    )
    st_has = bool(
        st_is_stable_remote
        and is_newer_version(APP_VERSION, st_tag)
    )
    st_asset = pick_studio_installer_asset(st_rem.get('assets')) if st_is_stable_remote else None
    modules.append({
        'key': 'studio',
        'name': tr('updates.name.studio', app_name=APP_NAME),
        'local_version': f'v{APP_VERSION}',
        'remote_version': st_tag or tr('updates.status.check_failed'),
        'has_update': st_has,
        'can_in_app_update': bool(st_asset and sys.platform == 'win32'),
        'action': 'self-update' if (st_asset and sys.platform == 'win32') else '',
        'url': st_rem.get('url') or f'https://github.com/{GITHUB_REPO}/releases',
        'installer_url': st_asset['url'] if st_asset else '',
        'installer_name': st_asset['name'] if st_asset else '',
        'installer_size': st_asset['size'] if st_asset else 0,
        'installer_sha256': st_asset['sha256'] if st_asset else '',
        'notes': st_rem.get('notes') or '',
        'published_at': st_rem.get('published_at') or '',
        'status_text': tr('updates.status.update_available', version=st_tag) if st_has else (tr('updates.status.latest') if st_rem.get('ok') else tr('updates.status.network_failed')),
        'error': st_rem.get('error') or '',
    })

    # 2. EFF Runtime (eff.dll)
    rt_info = env.get('eff_runtime') or {}
    rt_local = str(rt_info.get('version') or '')
    rt_installed = bool(rt_info.get('installed'))
    rt_rem = remote_results.get('eff_runtime') or {}
    rt_tag = rt_rem.get('tag') or ''
    rt_has = bool(rt_installed and rt_rem.get('ok') and rt_local and is_newer_version(rt_local, rt_tag))
    if not rt_installed:
        rt_status = tr('updates.status.not_installed_latest', version=rt_tag) if rt_tag else tr('updates.status.not_installed')
    elif rt_has:
        rt_status = tr('updates.status.update_available', version=rt_tag)
    elif not rt_local and rt_tag:
        rt_status = tr('updates.status.installed_remote_latest', version=rt_tag)
    else:
        rt_status = tr('updates.status.latest') if rt_rem.get('ok') else tr('updates.status.network_failed')
    modules.append({
        'key': 'eff_runtime',
        'name': tr('updates.name.eff_runtime'),
        'local_version': rt_local or (tr('updates.status.installed') if rt_installed else tr('updates.status.not_installed')),
        'remote_version': rt_tag or '-',
        'has_update': rt_has,
        'can_in_app_update': bool(env.get('game_dir', {}).get('ok')),
        'action': 'install-eff-runtime',
        'url': rt_rem.get('url') or f'https://github.com/{EFF_REPO}/releases',
        'notes': rt_rem.get('notes') or '',
        'published_at': rt_rem.get('published_at') or '',
        'status_text': rt_status,
        'error': rt_rem.get('error') or '',
    })

    # 3. Bundled EFF Mod Switcher DLL (embedded version comparison)
    sw_info = env.get('eff_switcher') or {}
    sw_installed = bool(sw_info.get('installed'))
    sw_local = str(sw_info.get('version') or '').lstrip('v')
    sw_bundled = str(sw_info.get('bundled_version') or SWITCHER_VERSION).lstrip('v')
    sw_needs = bool(
        sw_installed
        and sw_bundled
        and (not sw_local or is_newer_version(sw_local, sw_bundled))
    )
    modules.append({
        'key': 'eff_switcher',
        'name': tr('updates.name.eff_switcher'),
        'local_version': f'v{sw_local}' if sw_local else (tr('updates.status.unknown_version') if sw_installed else tr('updates.status.not_installed')),
        'remote_version': tr('updates.version.bundled', version=sw_bundled),
        'has_update': sw_needs,
        'can_in_app_update': bool(sw_info.get('installable')),
        'action': 'install-switcher',
        'url': f'https://github.com/{GITHUB_REPO}/releases',
        'notes': tr('updates.notes.switcher_update') if sw_needs else '',
        'published_at': '',
        'status_text': tr('updates.status.bundled_update_available') if sw_needs else (tr('updates.status.bundled_latest') if sw_installed else tr('updates.status.not_installed_game')),
        'error': '',
    })

    # 4. EFF_Blender addon
    ad_info = env.get('eff_addon') or {}
    ad_local = str(ad_info.get('version') or (EFF_ADDON_VERSION if ad_info.get('ok') else ''))
    ad_rem = remote_results.get('eff_addon') or {}
    ad_tag = ad_rem.get('tag') or ''
    ad_revision = str(ad_info.get('revision') or '')
    ad_remote_revision = str(ad_rem.get('revision') or '')
    ad_has = bool(ad_local and ad_rem.get('ok') and is_newer_version(ad_local, ad_tag))
    if ad_local and ad_rem.get('ok') and ad_remote_revision:
        if ad_revision == ad_remote_revision:
            ad_has = False
        elif not re.fullmatch(r'[0-9a-f]{40}', ad_revision):
            ad_has = True
        else:
            relation = _compare_revisions(EFF_ADDON_REPO, ad_revision, ad_remote_revision)
            if relation == 'ahead':
                ad_has = True
            elif relation == 'behind':
                ad_has = False
    ad_local_label = f'v{ad_local}' if ad_local else tr('updates.status.not_installed')
    if ad_local and re.fullmatch(r'[0-9a-f]{40}', ad_revision):
        ad_local_label += f' ({ad_revision[:8]})'
    ad_remote_label = ad_tag or '-'
    if ad_remote_revision:
        ad_remote_label += f' ({ad_remote_revision[:8]})'
    modules.append({
        'key': 'eff_addon',
        'name': tr('updates.name.eff_addon'),
        'local_version': ad_local_label,
        'remote_version': ad_remote_label,
        'has_update': ad_has,
        'can_in_app_update': True,
        'action': 'update-addon',
        'url': ad_rem.get('url') or f'https://github.com/{EFF_ADDON_REPO}/releases',
        'notes': ad_rem.get('notes') or '',
        'published_at': ad_rem.get('published_at') or '',
        'status_text': tr('updates.status.upstream_update_available', version=ad_tag) if ad_has else (tr('updates.status.latest_short') if ad_rem.get('ok') else tr('updates.status.network_failed')),
        'error': ad_rem.get('error') or '',
    })

    # 4b. EFF Shared Native Tools (tracks ssice-a/EFF release + the INI script
    # version & minimum framework floor this pipeline requires)
    nt_info = env.get('shared_tools') or {}
    nt_ok = bool(nt_info.get('ok'))
    nt_local = str(nt_info.get('version') or '')
    nt_installed = bool(nt_ok or nt_info.get('path') or nt_local)
    # The tools must support the INI script version of whatever addon is
    # installed (older addons wrote v1) and meet EFF_MIN_NATIVE_TOOLS_VERSION
    # when a release tag is recorded. Unknown/missing values never falsely block.
    nt_sv_raw = nt_info.get('script_version')
    nt_sv = None if nt_sv_raw is None else int(nt_sv_raw or 0)
    nt_required = (
        EFF_ADDON_INI_SCRIPT_VERSION
        if not ad_local or not is_newer_version(ad_local, EFF_ADDON_VERSION)
        else 1
    )
    nt_needs_sv = bool(nt_installed and nt_sv is not None and nt_sv < nt_required)
    nt_needs_release = bool(nt_installed and release_is_older_than(nt_local, EFF_MIN_NATIVE_TOOLS_VERSION))
    nt_remote_newer = bool(nt_installed and rt_rem.get('ok') and rt_tag and release_is_older_than(nt_local, rt_tag))
    nt_has = bool(
        nt_installed
        and (
            nt_needs_release
            or (rt_rem.get('ok') and rt_tag and (nt_needs_sv or nt_remote_newer))
        )
    )
    if not nt_installed:
        nt_status = tr('updates.status.not_installed_latest', version=rt_tag) if rt_tag else tr('updates.status.not_installed')
    elif nt_has:
        nt_status = tr('updates.status.update_available', version=rt_tag or EFF_MIN_NATIVE_TOOLS_VERSION)
    else:
        nt_status = tr('updates.status.latest_short') if rt_rem.get('ok') else tr('updates.status.network_failed')
    nt_local_display = (
        nt_local
        if nt_local and nt_local.strip().lower() != 'unknown'
        else (
            tr('updates.status.old_version')
            if nt_needs_sv
            else (tr('updates.status.installed') if nt_installed else tr('updates.status.not_installed'))
        )
    )
    modules.append({
        'key': 'shared_tools',
        'name': tr('updates.name.shared_tools'),
        'local_version': nt_local_display,
        'remote_version': rt_tag or '-',
        'has_update': nt_has,
        'can_in_app_update': True,
        'action': 'install-shared-tools',
        'url': rt_rem.get('url') or f'https://github.com/{EFF_REPO}/releases',
        'notes': rt_rem.get('notes') or '',
        'published_at': rt_rem.get('published_at') or '',
        'status_text': nt_status,
        'error': rt_rem.get('error') or '',
    })

    # 5. AnimeStudio
    as_info = env.get('animestudio') or {}
    as_local = str(as_info.get('version') or (ANIMESTUDIO_VERSION if as_info.get('ok') else ''))
    as_rem = remote_results.get('animestudio') or {}
    as_tag = as_rem.get('tag') or ''
    as_has = bool(as_local and as_rem.get('ok') and is_newer_version(as_local, as_tag))
    modules.append({
        'key': 'animestudio',
        'name': tr('updates.name.animestudio'),
        'local_version': f'v{as_local}' if as_local else tr('updates.status.not_installed'),
        'remote_version': as_tag or '-',
        'has_update': as_has,
        'can_in_app_update': True,
        'action': 'update-animestudio',
        'url': as_rem.get('url') or f'https://github.com/{ANIMESTUDIO_REPO}/releases',
        'notes': as_rem.get('notes') or '',
        'published_at': as_rem.get('published_at') or '',
        'status_text': tr('updates.status.upstream_update_available', version=as_tag) if as_has else (tr('updates.status.latest_short') if as_rem.get('ok') else tr('updates.status.network_failed')),
        'error': as_rem.get('error') or '',
    })

    # 6. BEM-Tools (Better Endfield Next)
    bt_info = env.get('bem_tools') or {}
    bt_local = str(bt_info.get('version') or '')
    bt_installed = bool(bt_info.get('installed'))
    bt_rem = remote_results.get('bem_tools') or {}
    bt_tag = bt_rem.get('tag') or ''
    bt_has = bool(bt_installed and bt_local and bt_rem.get('ok') and is_newer_version(bt_local, bt_tag))
    modules.append({
        'key': 'bem_tools',
        'name': 'BEM-Tools (Better Endfield)',
        'local_version': f'v{bt_local.lstrip("v")}' if bt_local else tr('updates.status.not_installed'),
        'remote_version': bt_tag or '-',
        'has_update': bt_has,
        'can_in_app_update': True,
        'action': 'install-bem-tools',
        'url': bt_rem.get('url') or f'https://github.com/{BEM_TOOLS_REPO}/releases',
        'notes': bt_rem.get('notes') or '',
        'published_at': bt_rem.get('published_at') or '',
        'status_text': tr('updates.status.upstream_update_available', version=bt_tag) if bt_has else (tr('updates.status.latest_short') if bt_rem.get('ok') else tr('updates.status.network_failed')),
        'error': bt_rem.get('error') or '',
    })

    # 7. Better Endfield Next (BEM runtime app — shares Dr-hydra/Better-Endfield release)
    be_info = env.get('be_runtime') or {}
    be_local = str(be_info.get('version') or '')
    be_installed = bool(be_info.get('installed'))
    be_tag = bt_tag
    be_has = bool(be_installed and be_local and bt_rem.get('ok') and is_newer_version(be_local, be_tag))
    if not be_installed:
        be_status = tr('updates.status.not_installed_latest', version=be_tag) if be_tag else tr('updates.status.not_installed')
    elif be_has:
        be_status = tr('updates.status.update_available', version=be_tag)
    elif not be_local and be_tag:
        be_status = tr('updates.status.installed_remote_latest', version=be_tag)
    else:
        be_status = tr('updates.status.latest') if bt_rem.get('ok') else tr('updates.status.network_failed')
    modules.append({
        'key': 'be_runtime',
        'name': 'Better Endfield Next (BEM)',
        'local_version': be_local or (tr('updates.status.installed') if be_installed else tr('updates.status.not_installed')),
        'remote_version': be_tag or '-',
        'has_update': be_has,
        'can_in_app_update': True,
        'action': 'install-be-runtime',
        'url': bt_rem.get('url') or f'https://github.com/{BE_RUNTIME_REPO}/releases',
        'notes': bt_rem.get('notes') or '',
        'published_at': bt_rem.get('published_at') or '',
        'status_text': be_status,
        'error': bt_rem.get('error') or '',
    })

    # 8. XXMI Launcher (EFMI)
    xx_info = env.get('xxmi_launcher') or {}
    xx_local = str(xx_info.get('version') or '')
    xx_installed = bool(xx_info.get('installed'))
    xx_rem = remote_results.get('xxmi_launcher') or {}
    xx_tag = xx_rem.get('tag') or ''
    xx_has = bool(xx_installed and xx_local and xx_rem.get('ok') and is_newer_version(xx_local, xx_tag))
    if not xx_installed:
        xx_status = tr('updates.status.not_installed_latest', version=xx_tag) if xx_tag else tr('updates.status.not_installed')
    elif xx_has:
        xx_status = tr('updates.status.update_available', version=xx_tag)
    elif not xx_local and xx_tag:
        xx_status = tr('updates.status.installed_remote_latest', version=xx_tag)
    else:
        xx_status = tr('updates.status.latest') if xx_rem.get('ok') else tr('updates.status.network_failed')
    modules.append({
        'key': 'xxmi_launcher',
        'name': 'XXMI Launcher (EFMI)',
        'local_version': xx_local or (tr('updates.status.installed') if xx_installed else tr('updates.status.not_installed')),
        'remote_version': xx_tag or '-',
        'has_update': xx_has,
        'can_in_app_update': True,
        'action': 'install-xxmi',
        'url': xx_rem.get('url') or f'https://github.com/{XXMI_REPO}/releases',
        'notes': xx_rem.get('notes') or '',
        'published_at': xx_rem.get('published_at') or '',
        'status_text': xx_status,
        'error': xx_rem.get('error') or '',
    })

    updates = [m for m in modules if m['has_update']]
    return {
        'checked_at': time.strftime('%H:%M:%S'),
        'modules': modules,
        'updates': updates,
        'update_count': len(updates),
    }
