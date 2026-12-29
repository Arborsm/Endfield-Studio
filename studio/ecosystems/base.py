"""Shared contracts and helpers for EFMI, EFF, and BEM ecosystem adapters."""
from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

from studio.paths import Work

EcosystemId = Literal['efmi', 'eff', 'bem']
RuntimeToggleMode = Literal['launch_mode', 'dll_rename', 'proxy_and_ini']
ALL_ECOSYSTEMS: tuple[EcosystemId, ...] = ('efmi', 'eff', 'bem')


@dataclass(frozen=True)
class EcosystemCapabilities:
    can_convert: bool
    requires_blender: bool
    supports_keybinds: bool
    supports_texture_optimize: bool
    supports_options_presets: bool
    supports_direct_launch: bool
    runtime_toggle_mode: RuntimeToggleMode

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class RuntimeStatus:
    ecosystem: EcosystemId
    installed: bool
    enabled: bool
    toggle_mode: RuntimeToggleMode
    version: str = ''
    root_path: str = ''
    restart_required: bool = False
    warnings: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ModRecord:
    id: str
    ecosystem: EcosystemId
    name: str
    path: str
    enabled: bool
    char_id: str = ''
    char_display: str = ''
    size_mb: float = 0.0
    preview: dict[str, str] | None = None
    preview_full: dict[str, str] | None = None
    switch_count: int = 0
    managed: bool = True
    in_active_dir: bool = True
    imported_at: float = 0.0
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class EcosystemAdapter(Protocol):
    id: EcosystemId
    display_name: str

    def capabilities(self) -> EcosystemCapabilities: ...
    def probe_runtime(self, ctx: Any) -> RuntimeStatus: ...
    def toggle_runtime(self, ctx: Any, enabled: bool) -> RuntimeStatus: ...
    def scan_mods(self, ctx: Any, *, force: bool = False) -> dict[str, Any]: ...
    def set_mod_enabled(self, ctx: Any, mod_id: str, enabled: bool, *, in_active_dir: bool = True) -> dict[str, Any]: ...
    def delete_mod(self, ctx: Any, mod_id: str, *, in_active_dir: bool = True) -> dict[str, Any]: ...
    def import_mod(self, ctx: Any, source_path: Path, *, overwrite: bool = False) -> dict[str, Any]: ...
    def build_convert_command(self, ctx: Any, opts: dict[str, Any]) -> list[str] | None: ...
    def describe_for_viewer(self, ctx: Any, target: dict[str, Any]) -> dict[str, Any]: ...


def resolve_game_dir(ctx: Any, explicit: str | None = None) -> Path | None:
    """Resolve the Endfield game directory from explicit arg, settings, or auto-probe."""
    raw = str(explicit or ctx.settings().get('game_dir') or '').strip()
    if raw:
        p = Path(raw).expanduser()
        if p.is_dir():
            return p.resolve()
    try:
        from studio.deps.resolver import DependencyResolver
        probe = DependencyResolver(ctx.data_root, interactive=False, assume_yes=False, allow_download=False).probe_all()
        detected = probe.get('game_dir') or {}
        if detected.get('ok') and detected.get('path'):
            p = Path(str(detected['path']))
            if p.is_dir():
                return p.resolve()
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def make_thumbnail(ctx: Any, src: Path) -> Path | None:
    """Create or fetch a cached 720px JPEG thumbnail under data_root/work/cache/viewer/thumbnails."""
    if not src.is_file():
        return None
    try:
        from PIL import Image, ImageOps
    except ImportError:
        return None
    cache_dir = ctx.data_root / Work.THUMBNAILS
    cache_dir.mkdir(parents=True, exist_ok=True)
    try:
        stat = src.stat()
    except OSError:
        return None
    digest = hashlib.md5(str(src).encode('utf-8'), usedforsecurity=False).hexdigest()[:16]
    dest = cache_dir / f'{digest}_{int(stat.st_mtime)}_{stat.st_size}_720.jpg'
    if dest.is_file():
        return dest
    try:
        with Image.open(src) as opened:
            img = ImageOps.exif_transpose(opened)
            img.thumbnail((720, 720), Image.Resampling.LANCZOS)
            img.convert('RGB').save(dest, 'JPEG', quality=90, optimize=True)
        return dest
    except (OSError, ValueError, RuntimeError):
        return None


def make_thumbnail_from_bytes(ctx: Any, cache_key: str, raw_bytes: bytes) -> Path | None:
    """Create or fetch a cached 720px JPEG thumbnail from in-memory image bytes (e.g. BEM embedded PNG)."""
    if not raw_bytes:
        return None
    try:
        from io import BytesIO
        from PIL import Image, ImageOps
    except ImportError:
        return None
    cache_dir = ctx.data_root / Work.THUMBNAILS
    cache_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.md5(cache_key.encode('utf-8'), usedforsecurity=False).hexdigest()[:20]
    dest = cache_dir / f'mem_{digest}_720.jpg'
    if dest.is_file():
        return dest
    try:
        with Image.open(BytesIO(raw_bytes)) as opened:
            img = ImageOps.exif_transpose(opened)
            img.thumbnail((720, 720), Image.Resampling.LANCZOS)
            img.convert('RGB').save(dest, 'JPEG', quality=90, optimize=True)
        return dest
    except (OSError, ValueError, RuntimeError):
        return None
