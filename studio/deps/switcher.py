"""EFF Mod Switcher installation logic."""
from __future__ import annotations

from pathlib import Path
import re
import shutil

from studio.deps.progress import emit_progress
from studio.i18n import tr


_SWITCHER_VERSION_RE = re.compile(rb'EFF_MOD_SWITCHER_VERSION=([0-9]+(?:\.[0-9]+){2,3})')


class SwitcherMixin:
    @staticmethod
    def read_switcher_version(path: Path | None) -> str:
        """Read the version marker embedded in ``eff_mod_switcher.dll``."""
        if not path:
            return ''
        try:
            data = Path(path).read_bytes()
        except OSError:
            return ''
        match = _SWITCHER_VERSION_RE.search(data)
        return match.group(1).decode('ascii') if match else ''
    def _bundled_resource_roots(self) -> list[Path]:
        roots: list[Path] = [self.root]
        res_root = getattr(self, 'resource_root', None)
        if res_root is not None:
            resolved = Path(res_root).resolve()
            if resolved not in roots:
                roots.append(resolved)
        return roots

    def find_bundled_switcher_dll(self) -> Path | None:
        for base in self._bundled_resource_roots():
            for cand in (
                base / 'plugins' / 'eff-mod-switcher' / 'bin' / 'eff_mod_switcher.dll',
                base / 'plugins' / 'eff-mod-switcher' / 'eff_mod_switcher.dll',
                base / 'plugins' / 'eff_mod_switcher.dll',
            ):
                if cand.is_file():
                    return cand.resolve()
        return None
    def find_bundled_character_icons(self) -> Path | None:
        for base in self._bundled_resource_roots():
            for cand in (
                base / 'assets' / 'character_icons',
                base / 'plugins' / 'eff-mod-switcher' / 'icons',
            ):
                if cand.is_dir() and any(cand.glob('*.png')):
                    return cand.resolve()
        return None
    def install_eff_switcher(self, explicit_game=None) -> Path:
        bundled_dll = self.find_bundled_switcher_dll()
        if not bundled_dll:
            raise RuntimeError(tr('deps.errors.switcher_dll_missing'))
        game_dir = self.resolve_game_dir(explicit_game)
        plugin_dir = (game_dir / 'plugin').resolve()
        plugin_dir.mkdir(parents=True, exist_ok=True)
        (plugin_dir / 'mods').mkdir(parents=True, exist_ok=True)
        (plugin_dir / 'mod_library').mkdir(parents=True, exist_ok=True)

        emit_progress(stage='switcher', name=tr('deps.progress.installing_switcher'), percent=25)
        dst_dll = plugin_dir / 'eff_mod_switcher.dll'
        try:
            shutil.copy2(bundled_dll, dst_dll)
        except PermissionError as exc:
            raise RuntimeError(tr('deps.errors.switcher_overwrite_busy')) from exc

        icons_src = self.find_bundled_character_icons()
        copied_icons = 0
        if icons_src:
            emit_progress(stage='switcher', name=tr('deps.progress.syncing_character_icons'), percent=65)
            icons_dst = plugin_dir / 'eff_mod_switcher_icons'
            icons_dst.mkdir(parents=True, exist_ok=True)
            for png in icons_src.glob('*.png'):
                shutil.copy2(png, icons_dst / png.name)
                copied_icons += 1

        ini_dst = plugin_dir / 'eff_mod_switcher.ini'
        if not ini_dst.is_file():
            ini_dst.write_text(
                tr('deps.switcher.config_template'),
                encoding='utf-8',
            )

        emit_progress(stage='switcher', name=tr('deps.progress.switcher_install_complete', count=copied_icons), percent=100)
        self.log(f'installed eff_mod_switcher.dll -> {dst_dll} (icons={copied_icons})')
        return dst_dll
    def uninstall_eff_switcher(self, explicit_game=None) -> bool:
        game_dir = self.resolve_game_dir(explicit_game)
        plugin_dir = (game_dir / 'plugin').resolve()
        dst_dll = plugin_dir / 'eff_mod_switcher.dll'
        emit_progress(stage='switcher', name=tr('deps.progress.uninstalling_switcher'), percent=50)
        if dst_dll.is_file():
            try:
                dst_dll.unlink()
            except PermissionError as exc:
                raise RuntimeError(tr('deps.errors.switcher_delete_busy')) from exc
            self.log(f'uninstalled {dst_dll} (mods/ and mod_library/ preserved)')
            emit_progress(stage='switcher', name=tr('deps.progress.switcher_uninstalled'), percent=100)
            return True
        emit_progress(stage='switcher', name=tr('deps.progress.switcher_not_installed'), percent=100)
        return False
