"""EFF runtime framework installation logic."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import time

from studio.deps.constants import EFF_REPO
from studio.deps.progress import emit_progress
from studio.i18n import tr


class RuntimeMixin:
    def fetch_latest_eff_release(self) -> tuple[str, str, str]:
        return self.fetch_latest_github_asset(EFF_REPO, '_dll.zip')
    def install_eff_runtime(self, explicit_game=None) -> tuple[Path, str]:
        game_dir = self.resolve_game_dir(explicit_game)
        emit_progress(stage='eff_runtime', name=tr('deps.progress.query_eff_latest'), percent=5)
        tag, asset_name, url = self.fetch_latest_eff_release()
        self.log(f'latest EFF release: {tag} ({asset_name})')
        archive = self.download(f'EFF {tag}', url, sha256=None)

        staging = (self.downloads / f'eff_runtime_{tag}.extracting').resolve()
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True, exist_ok=True)
        try:
            self.safe_extract(archive, staging, name=f'EFF {tag}')
            eff_dll_hits = [p for p in staging.rglob('eff.dll') if p.is_file()]
            if not eff_dll_hits:
                raise RuntimeError(tr('deps.errors.no_eff_dll', asset=asset_name))
            eff_dll_src = eff_dll_hits[0]
            # Locate package root (parent of plugin/ when structured as plugin/eff.dll)
            pkg_root = eff_dll_src.parent.parent if eff_dll_src.parent.name.lower() == 'plugin' else eff_dll_src.parent

            # Backup original Microsoft d3dcompiler_47.dll (>1 MB) once before replacing with proxy
            orig_d3d = game_dir / 'd3dcompiler_47.dll'
            bak_d3d = game_dir / 'd3dcompiler_47.dll.bak'
            if orig_d3d.is_file() and not bak_d3d.is_file() and orig_d3d.stat().st_size > 1024 * 1024:
                shutil.copy2(orig_d3d, bak_d3d)
                self.log(f'backed up original d3dcompiler_47.dll -> {bak_d3d}')

            emit_progress(stage='eff_runtime', name=tr('deps.progress.deploy_eff', tag=tag), percent=85)
            plugin_dir = game_dir / 'plugin'
            plugin_dir.mkdir(parents=True, exist_ok=True)
            (plugin_dir / 'mods').mkdir(parents=True, exist_ok=True)
            (plugin_dir / 'mod_library').mkdir(parents=True, exist_ok=True)

            copied = []
            for src in pkg_root.rglob('*'):
                if not src.is_file():
                    continue
                rel = src.relative_to(pkg_root)
                dst = game_dir / rel
                # Preserve user's existing eff.ini and mods/state.ini on update
                if rel.as_posix().lower() == 'plugin/eff.ini' and dst.is_file():
                    self.log('preserving existing plugin/eff.ini')
                    continue
                dst.parent.mkdir(parents=True, exist_ok=True)
                try:
                    shutil.copy2(src, dst)
                    copied.append(rel.as_posix())
                except PermissionError as exc:
                    raise RuntimeError(tr('deps.errors.write_file_busy', path=rel.as_posix())) from exc

            # If EFF was previously toggled off via eff.dll.disabled, clean it up so fresh deploy doesn't leave duplicates
            disabled_dll = plugin_dir / 'eff.dll.disabled'
            if disabled_dll.is_file():
                try:
                    disabled_dll.unlink()
                except OSError:
                    pass

            ver_meta = plugin_dir / '.eff-runtime-version.json'
            ver_meta.write_text(json.dumps({
                'tag': tag,
                'asset': asset_name,
                'installed_at': time.strftime('%Y-%m-%d %H:%M:%S'),
                'files': copied,
            }, ensure_ascii=False, indent=2), encoding='utf-8')
            emit_progress(stage='eff_runtime', name=tr('deps.progress.eff_install_complete', tag=tag), percent=100)
            self.log(f'installed EFF {tag} -> {game_dir} ({len(copied)} files)')
            return plugin_dir / 'eff.dll', tag
        finally:
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)
    def uninstall_eff_runtime(self, explicit_game=None) -> bool:
        game_dir = self.resolve_game_dir(explicit_game)
        plugin_dir = game_dir / 'plugin'
        emit_progress(stage='eff_runtime', name=tr('deps.progress.uninstalling_eff_runtime'), percent=50)
        removed = False
        for rel in ('plugin/eff.dll', 'plugin/eff.dll.disabled', 'plugin/package-protocol.json', 'plugin/.eff-runtime-version.json'):
            p = game_dir / rel
            if p.is_file():
                try:
                    p.unlink()
                    removed = True
                except PermissionError as exc:
                    raise RuntimeError(tr('deps.errors.delete_file_busy', path=rel)) from exc
        # Restore original d3dcompiler_47.dll if backup exists
        orig_d3d = game_dir / 'd3dcompiler_47.dll'
        bak_d3d = game_dir / 'd3dcompiler_47.dll.bak'
        if bak_d3d.is_file():
            try:
                if orig_d3d.is_file():
                    orig_d3d.unlink()
                shutil.move(str(bak_d3d), str(orig_d3d))
                removed = True
            except PermissionError as exc:
                raise RuntimeError(tr('deps.errors.restore_d3d_busy')) from exc
        # Remove small proxy vulkan-1.dll if present
        vk = game_dir / 'vulkan-1.dll'
        if vk.is_file() and vk.stat().st_size < 1024 * 1024:
            try:
                vk.unlink()
            except PermissionError:
                pass
        emit_progress(stage='eff_runtime', name=tr('deps.progress.eff_runtime_uninstalled'), percent=100)
        return removed
