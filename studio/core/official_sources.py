"""Single source of truth for unpacked official EFF character, companion, and weapon packages.

Canonical layout:
- Character postmodels and character ability entities (e.g. ``chr_*``,
  ``abilityentity_*``, or any prefab under ``actors/postmodels/characters/`` or
  ``actors/postmodels/abilityentities/``, plus ``eny_0134_jsspsi_postmodel``)
  live under ``<data_root>/inputs/eff-character-sources/<stem>.eff``.
- Non-character prefabs (weapons, props, generic enemies, facilities) live
  under ``<data_root>/work/cache/viewer/official/<sha256[:20]>/<stem>.eff``.

Lookups check explicit ``official_source_dir`` / ``official_package`` overrides,
the canonical directory, ``work/cache/viewer/official/<hash>/<stem>.eff``, and legacy
``inputs/eff-source/**/<stem>.eff`` trees so previously unpacked assets are
reused immediately without redundant AnimeStudio runs.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from studio.paths import Work

CHARACTER_PREFAB_PREFIXES = (
    'assets/beyond/dynamicassets/gameplay/actors/postmodels/characters/',
    'assets/beyond/dynamicassets/gameplay/actors/postmodels/abilityentities/',
)
CHARACTER_ENEMY_STEMS = frozenset({'eny_0134_jsspsi_postmodel'})

_NON_COMPANION_ABILITY_TOKENS = (
    '_low_postmodel',
    '_ult_',
    '_ult_postmodel',
    '_ultimate_',
    '_skill',
    '_combskill',
    '_combo',
    '_attack',
    '_arrow',
    '_rune',
    '_sword',
    '_ink',
    '_phantom',
    '_missile',
    '_placeholder',
    '_test',
    # Enemy ability entities share the character's actor token (e.g. Si's
    # abilityentity_eny_0134_jsspsi_kirin/lion) but are not companions.
    'abilityentity_eny_',
    '_monster_',
    # Interactive props such as map machines are not persistent companions.
    '_wpn_misc_',
)


def is_companion_ability_stem(stem: str) -> bool:
    """Return True when an ``abilityentity_*`` stem is a persistent character companion."""
    low = str(stem or '').strip().lower()
    if low.endswith('.eff'):
        low = low[:-4]
    if not low.startswith('abilityentity_') or not low.endswith('_postmodel'):
        return False
    return not any(tok in low for tok in _NON_COMPANION_ABILITY_TOKENS)


def _is_effect_only_package(path: Path) -> bool:
    """Return True for packages whose renderers are all ``S_item_effect_*`` assets.

    Ability entities such as Si's ``ayao`` inkbiter are skill/item effects, not
    persistent companions; attaching them adds a stray creature to the viewer.
    """
    try:
        text = (path / 'mod.ini').read_text(encoding='utf-8', errors='replace')
    except OSError:
        return False
    assets = [
        line.split('=', 1)[1].strip()
        for line in text.splitlines()
        if line.strip().startswith('asset=') and '=' in line
    ]
    return bool(assets) and all(asset.lower().startswith('s_item_effect_') for asset in assets)


def legacy_hashed_package_path(root: Path, prefab: str) -> Path:
    """Return the hashed ``work/cache/viewer/official`` path for ``prefab``."""
    digest = hashlib.sha256(prefab.encode('utf-8')).hexdigest()[:20]
    return Path(root) / Work.VIEWER_OFFICIAL / digest / (Path(prefab).stem + '.eff')


def is_character_source_prefab(prefab: str) -> bool:
    """Return True if ``prefab`` belongs in ``inputs/eff-character-sources``."""
    norm = str(prefab or '').replace('\\', '/').lower()
    stem = Path(norm).stem
    if norm.startswith(CHARACTER_PREFAB_PREFIXES):
        return True
    if stem.startswith(('chr_', 'abilityentity_')) or stem in CHARACTER_ENEMY_STEMS:
        return True
    return False


def canonical_package_path(root: Path, prefab: str) -> Path:
    """Return the unified disk location for an unpacked official prefab."""
    root = Path(root)
    stem = Path(prefab).stem
    if is_character_source_prefab(prefab):
        return root / 'inputs' / 'eff-character-sources' / f'{stem}.eff'
    return legacy_hashed_package_path(root, prefab)


def is_valid_official_package(path: Path | None) -> bool:
    """Return True if ``path`` is an unpacked official EFF directory with ``mod.ini``."""
    return bool(path and path.is_dir() and (path / 'mod.ini').is_file())


def _distinct_roots(data_root: Path, resource_root: Path | None = None) -> list[Path]:
    roots = [Path(data_root)]
    if resource_root is not None:
        try:
            if Path(resource_root).resolve() != Path(data_root).resolve():
                roots.append(Path(resource_root))
        except OSError:
            roots.append(Path(resource_root))
    return roots


def iter_official_source_dirs(
    data_root: Path,
    resource_root: Path | None = None,
) -> list[Path]:
    """Yield unique existing official ``*.eff`` directories across canonical and legacy caches."""
    found: list[Path] = []
    seen: set[str] = set()

    def _add(candidate: Path) -> None:
        if not is_valid_official_package(candidate):
            return
        resolved = candidate.resolve()
        key = str(resolved).casefold()
        if key not in seen:
            seen.add(key)
            found.append(resolved)

    all_roots = _distinct_roots(data_root, resource_root)

    for r in all_roots:
        for sub in ('inputs/eff-character-sources', 'inputs/eff-weapon-sources'):
            base = r / sub
            if not base.is_dir():
                continue
            try:
                children = sorted(base.iterdir(), key=lambda p: p.name.lower())
            except OSError:
                continue
            for child in children:
                if child.is_dir() and child.name.lower().endswith('.eff'):
                    _add(child)

    for r in all_roots:
        legacy_root = r / Work.VIEWER_OFFICIAL
        if not legacy_root.is_dir():
            continue
        try:
            buckets = sorted(legacy_root.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            buckets = []
        for bucket in buckets:
            if not bucket.is_dir():
                continue
            try:
                for child in sorted(bucket.iterdir(), key=lambda p: p.name.lower()):
                    if child.is_dir() and child.name.lower().endswith('.eff'):
                        _add(child)
            except OSError:
                continue

    for r in all_roots:
        eff_src = r / 'inputs' / 'eff-source'
        if not eff_src.is_dir():
            continue
        try:
            for child in sorted(eff_src.iterdir(), key=lambda p: p.name.lower()):
                if child.is_dir():
                    _add(child)
            assets_tree = eff_src / 'assets'
            if assets_tree.is_dir():
                for ini in sorted(assets_tree.rglob('mod.ini')):
                    if ini.parent.name.lower().endswith('.eff'):
                        _add(ini.parent)
        except OSError:
            continue

    return found


def find_official_character_source(
    data_root: Path,
    *,
    internal: str = '',
    actor: str = '',
    resource_root: Path | None = None,
    require_textures: bool = False,
    configured_dir: str | Path | None = None,
    prefab: str = '',
) -> Path | None:
    """Locate an unpacked official character, companion, or weapon package."""
    internal_clean = str(internal or '').strip()
    actor_clean = str(actor or '').strip().lower()
    prefab_clean = str(prefab or '').strip().replace('\\', '/')
    all_roots = _distinct_roots(data_root, resource_root)

    def _ok(path: Path) -> bool:
        if require_textures:
            return path.is_dir() and (path / 'textures').is_dir() and (path / 'mod.ini').is_file()
        return is_valid_official_package(path)

    # 0. Explicit configured directory (e.g. CharacterRecord.official_source_dir).
    if configured_dir:
        raw_cfg = Path(str(configured_dir).strip())
        cfg_cands = [raw_cfg] if raw_cfg.is_absolute() else [r / raw_cfg for r in all_roots]
        for cand in cfg_cands:
            if _ok(cand):
                return cand.resolve()

    # Build candidate stems (supports chr_*_postmodel, eny_*_postmodel, and wpn_*).
    stems: list[str] = []
    if prefab_clean:
        p_stem = Path(prefab_clean).stem
        if p_stem and p_stem not in stems:
            stems.append(p_stem)
    if internal_clean:
        if not internal_clean.lower().startswith('wpn_'):
            post_stem = (
                internal_clean
                if internal_clean.endswith('_postmodel')
                else f'{internal_clean}_postmodel'
            )
            if post_stem not in stems:
                stems.append(post_stem)
        if internal_clean not in stems:
            stems.append(internal_clean)

    # 1. Exact stem match in canonical directories.
    for r in all_roots:
        for sub in ('inputs/eff-character-sources', 'inputs/eff-weapon-sources'):
            base = r / sub
            if not base.is_dir():
                continue
            for stem in stems:
                cand = base / f'{stem}.eff'
                if _ok(cand):
                    return cand.resolve()

    # 2. Hashed viewer-official path (O(1) when prefab is known, then glob fallback).
    if prefab_clean:
        for r in all_roots:
            hashed = legacy_hashed_package_path(r, prefab_clean)
            if _ok(hashed):
                return hashed.resolve()
    for r in all_roots:
        legacy_root = r / Work.VIEWER_OFFICIAL
        if legacy_root.is_dir() and stems:
            for stem in stems:
                for cand in sorted(legacy_root.glob(f'*/{stem}.eff')):
                    if _ok(cand):
                        return cand.resolve()

    # 3. Legacy inputs/eff-source trees (both direct folders and unpacked VFS paths).
    for r in all_roots:
        eff_src = r / 'inputs' / 'eff-source'
        if not eff_src.is_dir():
            continue
        if prefab_clean:
            vfs_cand = eff_src / Path(prefab_clean.lstrip('/')).with_suffix('.eff')
            if _ok(vfs_cand):
                return vfs_cand.resolve()
        for stem in stems:
            for direct in (eff_src / f'{stem}.eff', eff_src / stem):
                if _ok(direct):
                    return direct.resolve()
        if actor_clean:
            for direct in (eff_src / f'{actor_clean}-official', eff_src / actor_clean):
                if _ok(direct):
                    return direct.resolve()
        assets_tree = eff_src / 'assets'
        if assets_tree.is_dir() and stems:
            wanted_names = {f'{s.lower()}.eff' for s in stems}
            for ini in sorted(assets_tree.rglob('mod.ini')):
                if ini.parent.name.lower() in wanted_names and _ok(ini.parent):
                    return ini.parent.resolve()

    # 4. Actor glob fallback across canonical and legacy viewer directories.
    if actor_clean:
        patterns = (
            f'chr_*_{actor_clean}_postmodel.eff',
            f'chr_*_{actor_clean}*_postmodel.eff',
            f'chr_*_{actor_clean}*.eff',
            f'{actor_clean}.eff',
        )
        for r in all_roots:
            base = r / 'inputs' / 'eff-character-sources'
            if base.is_dir():
                for pat in patterns:
                    for cand in sorted(base.glob(pat)):
                        if _ok(cand):
                            return cand.resolve()
            legacy_root = r / Work.VIEWER_OFFICIAL
            if legacy_root.is_dir():
                for pat in patterns:
                    for cand in sorted(legacy_root.glob(f'*/{pat}')):
                        if _ok(cand):
                            return cand.resolve()

    return None


def find_official_companions(
    data_root: Path,
    actor: str,
    *,
    resource_root: Path | None = None,
) -> list[Path]:
    """Find ability-entity companion packages across canonical and legacy caches."""
    actor_clean = str(actor or '').strip().lower()
    if not actor_clean:
        return []
    patterns = (
        f'abilityentity_chr_*_{actor_clean}_*_postmodel.eff',
        f'abilityentity_*_{actor_clean}_*_postmodel.eff',
    )
    all_roots = _distinct_roots(data_root, resource_root)

    results: list[Path] = []
    seen_names: set[str] = set()
    for r in all_roots:
        base = r / 'inputs' / 'eff-character-sources'
        if not base.is_dir():
            continue
        for pat in patterns:
            for cand in sorted(base.glob(pat)):
                if (
                    is_valid_official_package(cand)
                    and is_companion_ability_stem(cand.stem)
                    and not _is_effect_only_package(cand)
                    and cand.name.casefold() not in seen_names
                ):
                    seen_names.add(cand.name.casefold())
                    results.append(cand.resolve())

    for r in all_roots:
        legacy_root = r / Work.VIEWER_OFFICIAL
        if not legacy_root.is_dir():
            continue
        for pat in patterns:
            for cand in sorted(legacy_root.glob(f'*/{pat}')):
                if (
                    is_valid_official_package(cand)
                    and is_companion_ability_stem(cand.stem)
                    and not _is_effect_only_package(cand)
                    and cand.name.casefold() not in seen_names
                ):
                    seen_names.add(cand.name.casefold())
                    results.append(cand.resolve())
    return results
