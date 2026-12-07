"""Drag-and-drop payload classification and temporary extraction."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import shutil
import tempfile

from studio.core.mod_library.efmi_scan import looks_like_efmi_character_mod
from studio.core.mod_library.efmi_scan import preserve_shared_namespace_assets
from studio.core.mod_library.efmi_scan import scan_efmi_mods_dir
from studio.core.mod_library.importer import discover_eff_packages_in_tree
from studio.core.mod_library.importer import safe_extract_archive

# progress callback signature: (phase, bytes_done, bytes_total)
# phase is 'extract' (archive decompression) or 'stage' (copy into staging);
# bytes_total == 0 means the total is unknown.
DropProgress = Callable[[str, int, int], None]

STAGED_MARKER = '.studio-staged'


def _dir_file_bytes(base: Path) -> tuple[int, int]:
    total_files = 0
    total_bytes = 0
    for p in base.rglob('*'):
        if p.is_file():
            total_files += 1
            try:
                total_bytes += p.stat().st_size
            except OSError:
                pass
    return total_files, total_bytes


def _copy_tree_progress(src: Path, dst: Path, progress: DropProgress | None) -> None:
    """copytree equivalent that reports byte-level progress."""
    files = [p for p in src.rglob('*') if p.is_file()]
    total = 0
    for p in files:
        try:
            total += p.stat().st_size
        except OSError:
            pass
    done = 0
    for p in files:
        rel = p.relative_to(src)
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, target)
        try:
            done += p.stat().st_size
        except OSError:
            pass
        if progress:
            progress('stage', done, total)
    for d in src.rglob('*'):
        if d.is_dir():
            (dst / d.relative_to(src)).mkdir(parents=True, exist_ok=True)


def _needs_shared_namespace_staging(tree_root: Path, mod_dirs: list[Path]) -> bool:
    """Return True if ``tree_root`` has ancestor INIs or cross-mod namespaces outside a sub-mod."""
    if len(mod_dirs) < 1:
        return False
    mod_set = {m.resolve() for m in mod_dirs}
    tree_resolved = tree_root.resolve()
    for ini in tree_resolved.rglob('*.ini'):
        if '_shared_ns' in ini.parts or ini.stem.lower().startswith(('disabled', 'backup')):
            continue
        in_mod = any(m == ini.parent.resolve() or m in ini.parents for m in mod_set)
        if not in_mod:
            return True
    if len(mod_dirs) >= 2:
        for mod_dir in mod_set:
            for ini in mod_dir.rglob('*.ini'):
                try:
                    txt = ini.read_text(encoding='utf-8', errors='ignore')
                except OSError:
                    continue
                if '$\\' in txt or 'CommandList\\' in txt or 'Resource\\' in txt:
                    for line in txt.splitlines():
                        s = line.strip()
                        if s and not s.startswith(';') and not s.startswith('['):
                            break
                    return True
    return False


def classify_and_prepare_drop(
    src_path: Path,
    staging_root: Path,
    progress: DropProgress | None = None,
) -> tuple[str, list[Path], str]:
    """Classify a dropped file, folder, or archive as ``('eff'|'efmi'|'bem'|'bem_bundle'|'unknown', targets, reason_key)``.

    For EFMI archives, extracts directly inside ``staging_root``, preserves
    shared cross-mod ``namespace`` controller INIs into each sub-mod root, and
    writes a ``.studio-staged`` marker so completed conversions can reclaim space.
    """
    from studio.ecosystems.bem.reader import classify_bem_file

    src = Path(src_path).resolve()
    if src.is_file():
        bem_kind = classify_bem_file(src)
        if bem_kind in ('bem', 'bem_zip'):
            return 'bem', [src], ''
        if bem_kind == 'bem_bundle':
            return 'bem_bundle', [src], ''

    if src.is_dir():
        eff_pkgs = discover_eff_packages_in_tree(src)
        if eff_pkgs:
            return 'eff', [src], ''
        bem_files = [p for p in sorted(src.glob('*.bem')) if p.is_file()]
        if bem_files:
            return 'bem', bem_files, ''
        if looks_like_efmi_character_mod(src) is not None:
            return 'efmi', [src], ''
        nested_efmi = scan_efmi_mods_dir(src, include_disabled=True)
        nested_archives = [
            p for p in sorted(src.iterdir(), key=lambda x: x.name.lower())
            if p.is_file() and p.suffix.lower() in ('.zip', '.7z', '.rar')
        ]
        collected_efmi: list[Path] = []
        if nested_efmi:
            nested_paths = [Path(x['path']) for x in nested_efmi]
            if _needs_shared_namespace_staging(src, nested_paths):
                staging_base = Path(staging_root).resolve()
                staging_base.mkdir(parents=True, exist_ok=True)
                dest_root = staging_base / src.name
                if dest_root.exists():
                    shutil.rmtree(dest_root, ignore_errors=True)
                _copy_tree_progress(src, dest_root, progress)
                try:
                    (dest_root / STAGED_MARKER).write_text(str(src), encoding='utf-8')
                except OSError:
                    pass
                staged_found = scan_efmi_mods_dir(dest_root, include_disabled=True)
                staged_paths = [Path(x['path']) for x in staged_found]
                preserve_shared_namespace_assets(dest_root, staged_paths)
                collected_efmi.extend(staged_paths)
            else:
                collected_efmi.extend(nested_paths)
        for arc in nested_archives:
            try:
                arc_kind, arc_targets, _arc_reason = classify_and_prepare_drop(
                    arc, staging_root, progress=progress
                )
            except Exception:  # noqa: BLE001 - isolate bad archive inside directory scan
                continue
            if arc_kind == 'efmi' and arc_targets:
                collected_efmi.extend(arc_targets)
        if collected_efmi:
            return 'efmi', collected_efmi, ''
        return 'unknown', [], 'not_mod_dir'

    if src.is_file() and src.suffix.lower() in ('.zip', '.7z', '.rar'):
        staging_base = Path(staging_root).resolve()
        staging_base.mkdir(parents=True, exist_ok=True)
        probe_dir = Path(tempfile.mkdtemp(prefix='.drop_probe_', dir=staging_base))
        moved = False
        try:
            def extract_progress(done: int, total: int) -> None:
                if progress:
                    progress('extract', done, total)

            safe_extract_archive(src, probe_dir, progress=extract_progress)
            eff_pkgs = discover_eff_packages_in_tree(probe_dir)
            if eff_pkgs:
                return 'eff', [src], ''
            efmi_mods = scan_efmi_mods_dir(probe_dir, include_disabled=True)
            if not efmi_mods and looks_like_efmi_character_mod(probe_dir) is not None:
                efmi_mods = [{'path': str(probe_dir)}]
            if efmi_mods:
                dest_root = staging_base / src.stem
                if dest_root.exists():
                    shutil.rmtree(dest_root, ignore_errors=True)
                try:
                    probe_dir.rename(dest_root)
                    moved = True
                except OSError:
                    dest_root.mkdir(parents=True, exist_ok=True)
                    _copy_tree_progress(probe_dir, dest_root, progress)
                try:
                    (dest_root / STAGED_MARKER).write_text(str(src), encoding='utf-8')
                except OSError:
                    pass
                if looks_like_efmi_character_mod(dest_root) is not None:
                    return 'efmi', [dest_root], ''
                found = scan_efmi_mods_dir(dest_root, include_disabled=True)
                if found:
                    found_paths = [Path(x['path']) for x in found]
                    preserve_shared_namespace_assets(dest_root, found_paths)
                    return 'efmi', found_paths, ''
                return 'unknown', [], 'no_mod_in_archive'
            return 'unknown', [], 'no_mod_in_archive'
        finally:
            if not moved and probe_dir.exists():
                shutil.rmtree(probe_dir, ignore_errors=True)
    return 'unknown', [], 'not_mod_dir' if src.is_dir() else 'unsupported_filetype'
