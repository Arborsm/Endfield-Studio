"""Synchronize and verify project version & identity constants from studio/version.py.

Usage:
    python scripts/maintenance/sync_version.py                # Sync all static manifests/files from studio/version.py
    python scripts/maintenance/sync_version.py --bump X.Y.Z   # Update APP_VERSION in studio/version.py, then sync
    python scripts/maintenance/sync_version.py --check        # Verify all static manifests/files match studio/version.py
"""
from __future__ import annotations

import argparse
import ast
from dataclasses import dataclass
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
VERSION_PY = ROOT / 'studio' / 'version.py'

_APP_VERSION_RE = re.compile(r'^\d+\.\d+\.\d+$')
_SWITCHER_VERSION_RE = re.compile(r'^\d+\.\d+\.\d+(?:\.\d+)?$')
_REQUIRED_KEYS = (
    'APP_NAME',
    'PACKAGE_NAME',
    'LEGACY_PACKAGE_NAME',
    'APP_VERSION',
    'SWITCHER_VERSION',
    'GITHUB_REPO',
)


@dataclass(frozen=True)
class Drift:
    path: Path
    line: int
    label: str
    expected: str
    actual: str


@dataclass(frozen=True)
class Target:
    rel_path: str
    label: str
    pattern: re.Pattern[str]
    expected: str
    check_only: bool = False


def load_version_constants(version_py: Path = VERSION_PY) -> dict[str, str]:
    """Safely parse string constants from ``studio/version.py`` via AST."""
    tree = ast.parse(version_py.read_text(encoding='utf-8'), filename=str(version_py))
    values: dict[str, str] = {}
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        ):
            values[node.targets[0].id] = node.value.value
    missing = [k for k in _REQUIRED_KEYS if not values.get(k)]
    if missing:
        raise ValueError(f'Missing constants in {version_py}: {", ".join(missing)}')
    if not _APP_VERSION_RE.fullmatch(values['APP_VERSION']):
        raise ValueError(f'Invalid APP_VERSION: {values["APP_VERSION"]!r}')
    if not _SWITCHER_VERSION_RE.fullmatch(values['SWITCHER_VERSION']):
        raise ValueError(f'Invalid SWITCHER_VERSION: {values["SWITCHER_VERSION"]!r}')
    return values


def _line_number(text: str, offset: int) -> int:
    return text.count('\n', 0, offset) + 1


def _read_text(path: Path) -> tuple[str, str]:
    raw = path.read_bytes()
    eol = '\r\n' if b'\r\n' in raw else '\n'
    return raw.decode('utf-8').replace('\r\n', '\n'), eol


def _write_text(path: Path, text: str, eol: str) -> None:
    payload = text.replace('\n', eol).encode('utf-8')
    path.write_bytes(payload)


def build_targets(constants: dict[str, str]) -> list[Target]:
    app_ver = constants['APP_VERSION']
    sw_ver = constants['SWITCHER_VERSION']
    app_name = constants['APP_NAME']
    pkg_name = constants['PACKAGE_NAME']
    legacy_pkg = constants['LEGACY_PACKAGE_NAME']
    repo = constants['GITHUB_REPO']

    def pat(regex: str) -> re.Pattern[str]:
        return re.compile(regex, re.MULTILINE)

    return [
        Target(
            'pyproject.toml',
            'pyproject.toml [project] version',
            pat(r'(^\[project\][\s\S]*?^version = ")([^"]+)(")'),
            app_ver,
        ),
        # studio-desktop manifests
        Target(
            'apps/studio-desktop/package.json',
            'package.json version',
            pat(r'(^  "version": ")([^"]+)(")'),
            app_ver,
        ),
        Target(
            'apps/studio-desktop/src-tauri/tauri.conf.json',
            'tauri.conf.json productName',
            pat(r'(^    "productName": ")([^"]+)(")'),
            pkg_name,
        ),
        Target(
            'apps/studio-desktop/src-tauri/tauri.conf.json',
            'tauri.conf.json version',
            pat(r'(^    "version": ")([^"]+)(")'),
            app_ver,
        ),
        Target(
            'apps/studio-desktop/src-tauri/tauri.conf.json',
            'tauri.conf.json window title',
            pat(r'(^                "title": ")([^"]+)(")'),
            app_name,
        ),
        Target(
            'apps/studio-desktop/src-tauri/Cargo.toml',
            'Cargo.toml [package] version',
            pat(r'(^\[package\][\s\S]*?^version = ")([^"]+)(")'),
            app_ver,
        ),
        Target(
            'apps/studio-desktop/src-tauri/Cargo.lock',
            'Cargo.lock studio-desktop version',
            pat(r'(^\[\[package\]\]\nname = "studio-desktop"\nversion = ")([^"]+)(")'),
            app_ver,
        ),
        # studio-installer manifests
        Target(
            'apps/studio-installer/package.json',
            'package.json version',
            pat(r'(^  "version": ")([^"]+)(")'),
            app_ver,
        ),
        Target(
            'apps/studio-installer/src-tauri/tauri.conf.json',
            'tauri.conf.json version',
            pat(r'(^  "version": ")([^"]+)(")'),
            app_ver,
        ),
        Target(
            'apps/studio-installer/src-tauri/Cargo.toml',
            'Cargo.toml [package] version',
            pat(r'(^\[package\][\s\S]*?^version = ")([^"]+)(")'),
            app_ver,
        ),
        Target(
            'apps/studio-installer/src-tauri/Cargo.lock',
            'Cargo.lock endfield-studio-installer version',
            pat(r'(^\[\[package\]\]\nname = "endfield-studio-installer"\nversion = ")([^"]+)(")'),
            app_ver,
        ),
        # studio-installer Rust constants
        Target(
            'apps/studio-installer/src-tauri/src/config.rs',
            'config.rs windows binary',
            pat(r'(^    windows: ")([^"]+)(")'),
            f'{pkg_name}.exe',
        ),
        Target(
            'apps/studio-installer/src-tauri/src/config.rs',
            'config.rs macos binary',
            pat(r'(^    macos: ")([^"]+)(")'),
            pkg_name,
        ),
        Target(
            'apps/studio-installer/src-tauri/src/config.rs',
            'config.rs linux binary',
            pat(r'(^    linux: ")([^"]+)(")'),
            pkg_name,
        ),
        Target(
            'apps/studio-installer/src-tauri/src/config.rs',
            'config.rs app_display_name',
            pat(r'(^        app_display_name: ")([^"]+)(")'),
            app_name,
        ),
        Target(
            'apps/studio-installer/src-tauri/src/config.rs',
            'config.rs data_root_dir_name',
            pat(r'(^        data_root_dir_name: ")([^"]+)(")'),
            pkg_name,
        ),
        Target(
            'apps/studio-installer/src-tauri/src/config.rs',
            'config.rs install_subdir_name',
            pat(r'(^        install_subdir_name: ")([^"]+)(")'),
            pkg_name,
        ),
        Target(
            'apps/studio-installer/src-tauri/src/config.rs',
            'config.rs product_name',
            pat(r'(^        product_name: ")([^"]+)(")'),
            pkg_name,
        ),
        Target(
            'apps/studio-installer/src-tauri/src/config.rs',
            'config.rs product_version env',
            pat(r'(^        product_version: )(env!\("[^"]+"\))(,)'),
            'env!("STUDIO_APP_VERSION")',
            check_only=True,
        ),
        Target(
            'apps/studio-installer/src-tauri/src/installer/ui_state.rs',
            'ui_state.rs LEGACY_APP_DATA_DIR',
            pat(r'(^const LEGACY_APP_DATA_DIR: &str = ")([^"]+)(";)'),
            legacy_pkg,
        ),
        # Packaging launcher binary names
        Target(
            'packaging/linux-launcher.sh',
            'linux-launcher.sh APP_BINARY_NAME',
            pat(r'(^readonly APP_BINARY_NAME=")([^"]+)(")'),
            pkg_name,
        ),
        Target(
            'packaging/linux-launcher.sh',
            'linux-launcher.sh LEGACY_BINARY_NAME',
            pat(r'(^readonly LEGACY_BINARY_NAME=")([^"]+)(")'),
            legacy_pkg,
        ),
        # Switcher & README version references
        Target(
            'plugins/eff-mod-switcher/README.md',
            'switcher README version',
            pat(r'(`eff_mod_switcher\.dll` v)([0-9]+(?:\.[0-9]+){2,3})(\))'),
            sw_ver,
        ),
        Target(
            'plugins/eff-mod-switcher/README.md',
            'switcher README repo link',
            pat(r'(https://github\.com/)([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)(\))'),
            repo,
        ),
        Target(
            'README.md',
            'README.md switcher version',
            pat(r'(`eff_mod_switcher\.dll` v)([0-9]+(?:\.[0-9]+){2,3})(\))'),
            sw_ver,
        ),
        Target(
            'README.zh-CN.md',
            'README.zh-CN.md switcher version',
            pat(r'(`eff_mod_switcher\.dll` v)([0-9]+(?:\.[0-9]+){2,3})(）)'),
            sw_ver,
        ),
    ]


def check_all(root: Path = ROOT) -> list[Drift]:
    """Return every version/constant drift relative to ``studio/version.py``."""
    constants = load_version_constants(root / 'studio' / 'version.py')
    drifts: list[Drift] = []
    for target in build_targets(constants):
        path = root / target.rel_path
        if not path.is_file():
            drifts.append(Drift(path, 0, target.label, target.expected, '<missing file>'))
            continue
        text, _ = _read_text(path)
        match = target.pattern.search(text)
        if not match:
            drifts.append(Drift(path, 0, target.label, target.expected, '<pattern not found>'))
            continue
        actual = match.group(2)
        if actual != target.expected:
            line = _line_number(text, match.start(2))
            drifts.append(Drift(path, line, target.label, target.expected, actual))
    return drifts


def sync_all(root: Path = ROOT, bump: str | None = None) -> list[Path]:
    """Sync all static manifests/constants from ``studio/version.py``.

    Returns the list of files whose contents were modified.
    """
    version_py = root / 'studio' / 'version.py'
    changed: list[Path] = []
    if bump is not None:
        if not _APP_VERSION_RE.fullmatch(bump):
            raise ValueError(f'Invalid --bump version (expected X.Y.Z): {bump!r}')
        text, eol = _read_text(version_py)
        pattern = re.compile(r"(^APP_VERSION\s*=\s*['\"])([^'\"]+)(['\"])", re.MULTILINE)
        match = pattern.search(text)
        if not match:
            raise ValueError(f'APP_VERSION assignment not found in {version_py}')
        if match.group(2) != bump:
            updated = pattern.sub(rf'\g<1>{bump}\g<3>', text, count=1)
            _write_text(version_py, updated, eol)
            changed.append(version_py)

    constants = load_version_constants(version_py)
    by_file: dict[Path, list[Target]] = {}
    for target in build_targets(constants):
        if target.check_only:
            continue
        by_file.setdefault(root / target.rel_path, []).append(target)

    for path, targets in by_file.items():
        if not path.is_file():
            raise FileNotFoundError(f'Target file missing: {path}')
        text, eol = _read_text(path)
        updated = text
        for target in targets:
            match = target.pattern.search(updated)
            if not match:
                raise ValueError(f'Pattern not found for {target.label} in {path}')
            if match.group(2) != target.expected:
                updated = (
                    updated[:match.start(2)]
                    + target.expected
                    + updated[match.end(2):]
                )
        if updated != text:
            _write_text(path, updated, eol)
            changed.append(path)
    return changed


def format_drifts(drifts: list[Drift], root: Path = ROOT) -> str:
    lines = ['Version/constant drift detected relative to studio/version.py:']
    for d in drifts:
        try:
            rel = d.path.relative_to(root).as_posix()
        except ValueError:
            rel = str(d.path)
        loc = f'{rel}:{d.line}' if d.line else rel
        lines.append(f'  - {loc} ({d.label}): expected {d.expected!r}, got {d.actual!r}')
    lines.append('Run `python scripts/maintenance/sync_version.py` to update static manifests.')
    return '\n'.join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description='Sync and verify Endfield Studio version & identity constants from studio/version.py.'
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        '--check',
        action='store_true',
        help='Verify every static manifest/constant matches studio/version.py (exit 1 on drift).',
    )
    mode.add_argument(
        '--bump',
        metavar='X.Y.Z',
        help='Update APP_VERSION in studio/version.py and sync all static manifests.',
    )
    args = parser.parse_args(argv)

    if args.check:
        drifts = check_all(ROOT)
        if drifts:
            print(format_drifts(drifts, ROOT), file=sys.stderr)
            return 1
        constants = load_version_constants(VERSION_PY)
        print(
            f'OK: all manifests and constants match studio/version.py '
            f'(APP_VERSION={constants["APP_VERSION"]}, SWITCHER_VERSION={constants["SWITCHER_VERSION"]})'
        )
        return 0

    changed = sync_all(ROOT, bump=args.bump)
    if changed:
        print('Updated:')
        for path in changed:
            print(f'  - {path.relative_to(ROOT).as_posix()}')
    else:
        print('Already in sync.')
    drifts = check_all(ROOT)
    if drifts:
        print(format_drifts(drifts, ROOT), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
