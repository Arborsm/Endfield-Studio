"""Compact provably uniform DDS axes without changing texture IDs, UVs or samplers."""
from __future__ import annotations

import re
import shutil
import stat
import tempfile
from collections import defaultdict
from pathlib import Path, PurePosixPath

from studio.ecosystems.eff.texture_symmetry import compact_dds, inspect_dds
from studio.pipeline.efmi.vanilla_base import _kv, _read_ini

# Only ordinary normalized-UV material inputs. A LUT, effect, attachment,
# array, or custom consumer can depend on the original texture dimensions.
_NORMALIZED_SLOTS = frozenset({
    'texture._BaseMap', 'texture._BumpMap', 'texture._MetallicGlossMap',
    'texture._LineMap', 'texture._EmissionMap',
})


def _regular_texture(root: Path, rel: str) -> Path | None:
    if '\\' in rel or ':' in rel or any(part in ('', '.', '..') for part in rel.split('/')):
        return None
    parts = PurePosixPath(rel).parts
    if len(parts) < 2 or parts[0] != 'textures' or not rel.lower().endswith('.dds'):
        return None
    path = root
    for part in parts:
        path /= part
        try:
            info = path.lstat()
        except OSError:
            return None
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            return None
    return path if stat.S_ISREG(info.st_mode) and info.st_nlink == 1 else None


def package_exact_textures(
    root: Path, ini_path: Path, *, apply: bool = False, backup_root: Path | None = None,
    allowed_paths: set[str] | None = None,
    mirror: bool = False,
    precomputed_rows: list[dict] | None = None,
) -> dict:
    """Inspect declared DDS files; rewrite only independently safe material inputs."""
    _, sections, _ = _read_ini(ini_path)
    mod = next((section for section in sections if section.name == 'Mod'), None)
    if mod is None or _kv(mod, 'format') != '3':
        return {'textures': [], 'optimized': 0, 'savedBytes': 0}

    paths = defaultdict(list)
    texture_paths = {}
    for section in sections:
        if section.name.startswith('Texture') and (rel := _kv(section, 'dds')):
            paths[rel.casefold()].append((rel, section))
            texture_paths[section.name] = rel.casefold()
    consumers = defaultdict(set)
    # All aliases of a file must be safe. Non-material ID references, including
    # Rules and effect declarations, are not proof of normalized UV sampling.
    id_pattern = re.compile(r'[A-Za-z_][A-Za-z0-9_.-]*')
    for section in sections:
        for line in section.lines:
            if line.lstrip().startswith((';', '#')):
                continue
            key, _, value = line.partition('=')
            key, value = key.strip(), value.strip()
            for name in id_pattern.findall(value):
                ident = texture_paths.get(name)
                if ident is not None:
                    consumers[ident].add(key if section.name.startswith('Material') and value == name else '')
    runtime_custom = any(
        _kv(mod, key) for key in ('gui_script', 'lua_script', 'requires', 'type')
    ) or _kv(mod, 'controls') == 'resource' or any(
        section.name.startswith(('ResourceControls', 'ResourceEffect', 'AttachEffect', 'ReplaceEffect'))
        or _kv(section, 'type') in ('effect-attachment', 'effect-author')
        for section in sections
    )

    precomputed_by_path = (
        {str(row['path']).casefold(): row for row in precomputed_rows}
        if precomputed_rows is not None
        else None
    )
    rows = []
    count = saved = 0
    for folded, entries in paths.items():
        if allowed_paths is not None and folded not in allowed_paths:
            continue
        rel = entries[0][0]
        path = _regular_texture(root, rel)
        if path is None:
            continue
        source = any(_kv(section, 'source.path') for _, section in entries)
        cached = precomputed_by_path.get(folded) if precomputed_by_path is not None else None
        if cached is not None and cached.get('preserveLongest', False) == bool(source):
            info = cached
        else:
            info = inspect_dds(path, mirror=mirror, preserve_longest=source)
        slots = consumers[folded]
        safe = bool(slots) and slots <= _NORMALIZED_SLOTS and not runtime_custom and all(
            ref == rel and not _kv(section, 'path')
            and (_kv(section, 'filter') or '1') in ('0', '1')
            and (_kv(section, 'aniso') or '1') in ('0', '1')
            and (_kv(section, 'wrap') or '0') in ('0', '1', '2')
            and (_kv(section, 'mip_bias') or '0') in ('0', '0.0')
            for ref, section in entries
        )
        eligible = int(info['savedBytes']) if safe else 0
        if apply and eligible:
            created = None
            if backup_root is not None:
                backup = backup_root / rel
                for parent in (backup, *backup.parents):
                    if parent == root:
                        break
                    if parent.is_symlink() or parent.is_junction():
                        raise ValueError(f'Linked texture backup path: {parent}')
                if not backup.exists():
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    with tempfile.TemporaryDirectory(dir=backup.parent) as temp_dir:
                        staged = Path(temp_dir) / 'original.dds'
                        shutil.copy2(path, staged)
                        staged.replace(backup)
                    created = backup
                elif not backup.is_file():
                    raise ValueError(f'Invalid texture backup: {backup}')
            written = compact_dds(path, info)
            if written:
                count += 1
                saved += written
            elif created is not None:
                created.unlink()
        if not apply or eligible:
            rows.append({'path': rel, **info, 'eligibleBytes': eligible})
    return {'textures': rows, 'optimized': count, 'savedBytes': saved}
