"""Dependency resolution facade.

The implementation is split by responsibility into downloads/detection/installer
component modules. This module preserves the public ``DependencyResolver`` API,
version constants, progress helpers, and CLI entry.
"""
from __future__ import annotations

from pathlib import Path

from studio.deps.addon import AddonMixin
from studio.deps.animestudio import AnimeStudioMixin
from studio.deps.bem_tools import BemToolsMixin
from studio.deps.blender import BlenderMixin
from studio.deps.constants import (
    ANIMESTUDIO_SHA256,
    ANIMESTUDIO_URL,
    ANIMESTUDIO_VERSION,
    BLENDER_SHA256,
    BLENDER_URL,
    BLENDER_VERSION,
    EFF_ADDON_SHA256,
    EFF_ADDON_URL,
    EFF_ADDON_VERSION,
)
from studio.deps.detection import DetectionMixin
from studio.deps.dotnet import DotnetMixin
from studio.deps.downloads import DownloadMixin
from studio.deps.eco_installers import EcoInstallersMixin
from studio.deps.index import INDEX_PROGRESS_RE, IndexMixin, run_index_update_streamed
from studio.deps.progress import emit_progress, ensure_utf8_stdio
from studio.deps.runtime import RuntimeMixin
from studio.deps.switcher import SwitcherMixin

_ensure_utf8_stdio = ensure_utf8_stdio


class DependencyResolver(
    DownloadMixin,
    DetectionMixin,
    DotnetMixin,
    BlenderMixin,
    AddonMixin,
    AnimeStudioMixin,
    IndexMixin,
    RuntimeMixin,
    SwitcherMixin,
    BemToolsMixin,
    EcoInstallersMixin,
):
    """Unified dependency probe, downloader, and installer for Studio toolchains."""

    def __init__(
        self,
        root: str | Path,
        interactive: bool = True,
        assume_yes: bool = False,
        allow_download: bool = True,
        resource_root: str | Path | None = None,
    ) -> None:
        self.root = Path(root).resolve()
        from studio.paths import resource_root as default_resource_root, resolve_deps_dir
        self.resource_root = (
            Path(resource_root).resolve()
            if resource_root is not None
            else default_resource_root().resolve()
        )
        self.interactive = interactive
        self.assume_yes = assume_yes
        self.allow_download = allow_download
        self.deps_dir = resolve_deps_dir(self.root)
        self.downloads = self.deps_dir / '_downloads'

    def log(self, message: str) -> None:
        print('[deps]', message, flush=True)

    def confirm(self, message: str, default: bool = False) -> bool:
        if self.assume_yes:
            self.log(message + ' (--yes)')
            return True
        if not self.interactive:
            return False
        suffix = '[Y/n]' if default else '[y/N]'
        try:
            answer = input(f'{message} {suffix} ').strip().lower()
        except EOFError:
            return False
        if not answer:
            return default
        return answer in ('y', 'yes', '是')

    def ask_path(self, message: str) -> Path | None:
        if not self.interactive:
            return None
        try:
            answer = input(message + ' ').strip().strip('"')
        except EOFError:
            return None
        return Path(answer).expanduser() if answer else None


def cli_main(argv: list[str] | None = None) -> int:
    """Invoke the dependency manager CLI."""
    from studio.deps.cli import cli_main as impl
    return impl(argv)


_cli_main = cli_main

__all__ = [
    'ANIMESTUDIO_SHA256',
    'ANIMESTUDIO_URL',
    'ANIMESTUDIO_VERSION',
    'BLENDER_SHA256',
    'BLENDER_URL',
    'BLENDER_VERSION',
    'DependencyResolver',
    'EFF_ADDON_SHA256',
    'EFF_ADDON_URL',
    'EFF_ADDON_VERSION',
    'INDEX_PROGRESS_RE',
    'cli_main',
    'emit_progress',
    'ensure_utf8_stdio',
    'run_index_update_streamed',
]


if __name__ == '__main__':
    raise SystemExit(cli_main())
