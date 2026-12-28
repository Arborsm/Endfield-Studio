"""Shared discovery for EFMI package scans, fingerprinting and conversion."""
from pathlib import Path


def modular_inis(root: Path) -> tuple[list[Path], list[Path]]:
    """Return active Core and outfit files, excluding the merged mirror."""
    folders = {p.name.casefold(): p for p in root.iterdir() if p.is_dir()}
    if not {'core', 'modules'} <= folders.keys():
        return [], []
    resolved = root.resolve()

    def active(kind: str) -> list[Path]:
        result = []
        folder = folders[kind]
        for path in sorted(folder.rglob('*.ini')):
            parts = path.relative_to(folder).parts
            if any(p.casefold().startswith(('disabled', 'backup')) for p in parts):
                continue
            if kind == 'core' and parts[0].casefold() in ('merged', 'merged.ini'):
                continue
            if path.is_file() and path.resolve().is_relative_to(resolved):
                result.append(path)
        return result

    return active('core'), active('modules')
