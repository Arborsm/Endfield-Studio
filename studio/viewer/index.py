"""Local AnimeStudio prefab catalog and on-demand EFF packages."""
from __future__ import annotations

from functools import lru_cache
import json
import mmap
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Lock

from studio.core.official_sources import (
    canonical_package_path,
    is_character_source_prefab,
    is_valid_official_package,
    legacy_hashed_package_path,
)
from studio.paths import resolve_deps_dir

_PREFIX = 'assets/beyond/dynamicassets/gameplay/'
_GROUPS = {
    'actors/postmodels/characters/': 'operator',
    'actors/postmodels/npc/': 'npc',
    'npc/generated/': 'generic',
    'prefabs/weapons/': 'weapon',
    'actors/postmodels/enemies/': 'enemy',
}
_export_lock = Lock()

FACILITY_ORDER = {
    name: index
    for index, name in enumerate(
        """
miner_1 miner_2 miner_3 miner_4 pump_1 pump_2 gas_pump_1 log_conditioner log_splitter
log_connector log_converger log_pipe_conditioner log_pipe_splitter log_pipe_connector
log_pipe_converger storager_1 loader_1 unloader_1 liquid_storager_1 log_hongs_bus
log_hongs_bus_source udpipe_loader_1 udpipe_loader_2 udpipe_unloader_1 udpipe_unloader_2
gas_storager_1 wonder_supply_port_1 furnance_1 grinder_1 component_mc_1 shaper_1 planter_1
seedcollector_1 liquid_cleaner_1 magic_spawner_1 magic_spawner_2 winder_1 filling_powder_mc_1
tools_assebling_mc_1 thickener_1 mix_pool_1 mix_pool_2 xiranite_oven_1 liquid_purifier_1
dismantler_1 transmuter_1 transmuter_2 vaporizer_1 gas_reactor_1 magic_balancer_1
power_diffuser_1 power_diffuser_2 power_pole_2 power_pole_3 power_station_1 carrier_1 marker_1
travel_pole_1 travel_pole_2 squirter_1 dumper_1 battle_turret_1 battle_medic_1 battle_cannon_1
battle_frost_1 battle_turret_2 battle_shockwave_1 battle_laser_1 battle_lightning_1
battle_sniper_1 battle_cannon_2 battle_fog_1 battle_jet_1 battle_trap_1 battle_laser_2
battle_debuff_1 battle_rocket_1 battle_turret_3 battle_lightning_2 air_dancer_1
chubby_lung_stone_1 pear_blossom_bonsai_1 chubby_lung_balloon_1 jail_1 photo_frame_1
signboard_1 cat_tree_1 microphone_1 display_stand_1 doll_1 barbecue_1 crystal_ball_1 burger_1
horse_1 ugly_paint_1 stock_board_1 biscuitmountain_1 dg017oven_1 mushman_1
""".split()
    )
}

PROP_ORDER = {
    actor: index
    for index, actor in enumerate(
        """
wpn_misc_0004 wpn_misc_0002 wpn_misc_0003 wpn_misc_0011 wpn_misc_0013
weapon_aurora_shield weapon_aurora_snowboard weapon_aurora_bear wpn_misc_0016
wpn_misc_0022 wpn_misc_0023 wpn_misc_0034 wpn_misc_0036 wpn_misc_0039 wpn_misc_0037
wpn_misc_0032 wpn_misc_0046 wpn_misc_0050 wpn_misc_0053 wpn_misc_0035 wpn_misc_0033
wpn_misc_0033_2 wpn_misc_0044 wpn_misc_0049 weapon_mifu_beverage_can_closed
weapon_mifu_beverage_can wpn_misc_0047 weapon_lizhiyan_bamboo wpn_misc_0057
wpn_misc_0055 wpn_misc_0051 wpn_misc_0054_01 wpn_misc_0054_02 wpn_misc_0051_02
wpn_misc_0070 wpn_misc_0064 wpn_misc_0065 wpn_misc_0068 wpn_misc_0066 wpn_misc_0067
wpn_misc_0071 wpn_misc_0058 wpn_misc_0059 wpn_misc_0063 wpn_misc_0072
""".split()
    )
}

# Reference display sequence; package contents and portraits resolve locally.
OPERATOR_ORDER = {
    actor: index
    for index, actor in enumerate(
        (
            'chr_0002_endminm',
            'chr_0003_endminf',
            'chr_0004_pelica',
            'chr_0005_chen',
            'chr_0006_wolfgd',
            'chr_0007_ikut',
            'chr_0009_azrila',
            'chr_0011_seraph',
            'chr_0012_avywen',
            'chr_0013_aglina',
            'chr_0014_aurora',
            'chr_0015_lifeng',
            'chr_0016_laevat',
            'chr_0017_yvonne',
            'chr_0018_dapan',
            'chr_0019_karin',
            'chr_0020_meurs',
            'chr_0021_whiten',
            'chr_0022_bounda',
            'chr_0023_antal',
            'chr_0024_deepfin',
            'chr_0025_ardelia',
            'chr_0026_lastrite',
            'chr_0029_pograni',
            'chr_0027_tangtang',
            'chr_0028_wulfa',
            'chr_0030_zhuangfy',
            'chr_0031_mifu',
            'chr_0032_lizhiyan',
            'chr_0033_camille',
            'chr_0034_typhoea',
            'chr_0038_purrche',
            'chr_0035_liino',
            'chr_0036_jsspsi',
            'chr_0037_minghe',
            'chr_0039_mimino',
            'chr_0040_sweetpie',
        )
    )
}

# Major story appearances that have a standalone character postmodel locally.
# The generic NPC directory also contains doubles for normal playable operators.
MAJOR_POSTMODELS = {
    'chr_0037_chenpast_postmodel': (4, '陈千语（幼年）', 'Chen Qianyu (Past)'),
    'chr_0003_endminfunmasked_postmodel': (5, '无面具管理员 (F)', 'Endministrator (F, Unmasked)'),
    'chr_0002_endminmunmasked_postmodel': (6, '无面具管理员 (M)', 'Endministrator (M, Unmasked)'),
    'chr_0037_minghe_postmodel': (18, '夜明河', 'Ye Minghe'),
    'chr_0037_minghe02_postmodel': (19, '夜明河（负伤1）', 'Ye Minghe (Injured 1)'),
    'chr_0037_minghe03_postmodel': (20, '夜明河（负伤2）', 'Ye Minghe (Injured 2)'),
}

# Presentation order. Models, localized names and images resolve from local assets.
_WEAPON_ROWS = (
    ('claym', '0017 0014 0010 0004 0012 0006 0003 0018 0013 0019 0015 0016 0009 0011 0008 0007'),
    ('lance', '0008 0007 0014 0015 0004 0006 0016 0011 0012 0013 0009 0003 0018 0017 0010'),
    ('pistol', '0010 0011 0009 0007 0002 0003 0005 0012 0006 0001 0004 0008'),
    (
        'sword',
        '0015 0024 0023 0013 0026 0020 0006 0007 0017 0021 0025 0022 0016 0019 '
        '0008 0011 0005 0003 0012 0018 0010 0009 0014',
    ),
    (
        'funnel',
        '0010 0011 0008 0013 0017 0003 0012 0001 0002 0018 0015 0007 0014 0009 '
        '0006 0005 0020 0016 0019 0004',
    ),
)
WEAPON_ORDER = {
    key: index
    for index, key in enumerate(
        f'wpn_{family}_{number}' for family, numbers in _WEAPON_ROWS for number in numbers.split()
    )
}

_OPERATOR_STEM_RE = re.compile(r'^chr_(?!9\d{3})(\d{4})_([a-z]+)$')
_OPERATOR_VARIANT_SUFFIXES = ('_ult', 'ink', 'unmasked', 'past')
_WEAPON_STEM_RE = re.compile(r'^wpn_(?:claym|lance|pistol|sword|funnel)_(\d{4})$')


def is_playable_operator(stem: str) -> bool:
    """Return True for playable operator postmodels discovered from game data.

    ``OPERATOR_ORDER`` only pins the preferred display order; newly patched
    ``chr_<NNNN>_<name>_postmodel`` operators are included automatically
    without maintaining a manual whitelist.
    """
    low = stem.casefold()
    if not low.endswith('_postmodel'):
        return False
    base = low[: -len('_postmodel')]
    if base in OPERATOR_ORDER:
        return True
    if not _OPERATOR_STEM_RE.fullmatch(base):
        return False
    return not base.endswith(_OPERATOR_VARIANT_SUFFIXES)


def operator_sort_order(stem: str) -> int:
    base = stem.casefold().removesuffix('_postmodel')
    if base in OPERATOR_ORDER:
        return OPERATOR_ORDER[base]
    m = _OPERATOR_STEM_RE.fullmatch(base)
    return 10_000 + int(m.group(1)) if m else 99_999


def is_catalog_weapon(stem: str) -> bool:
    """Return True for base weapon prefabs, auto-including newly patched weapons."""
    low = stem.casefold()
    return low in WEAPON_ORDER or bool(_WEAPON_STEM_RE.fullmatch(low))


def weapon_sort_order(stem: str) -> int:
    low = stem.casefold()
    if low in WEAPON_ORDER:
        return WEAPON_ORDER[low]
    m = _WEAPON_STEM_RE.fullmatch(low)
    return len(WEAPON_ORDER) + (int(m.group(1)) if m else 9999)


@lru_cache(maxsize=3)
def _paths(index: Path, mtime: int, size: int) -> dict[str, str]:
    del mtime, size
    categories = {prefix.encode('ascii'): category for prefix, category in _GROUPS.items()}
    prefixes = b'|'.join(re.escape(prefix) for prefix in categories)
    # Check the catalog directory before matching the original bounded relative path.
    pattern = re.compile(
        re.escape(_PREFIX.encode())
        + rb'(?=('
        + prefixes
        + rb'))'
        + rb'([a-z0-9_/.-]{1,300}\.prefab)\x0aGameObject'
    )
    paths = {}
    seen = set()
    with index.open('rb') as stream, mmap.mmap(
        stream.fileno(), 0, access=mmap.ACCESS_READ
    ) as data:
        if not data[:25].startswith(
            (
                b'\x13EFF_END_FIELD_INDEX\x03\x00\x00\x00',
                b'\x14EIEM_END_FIELD_INDEX\x03\x00\x00\x00',
            )
        ):
            raise ValueError('Unsupported AnimeStudio index')
        for match in pattern.finditer(data):
            raw_path = match[2]
            if raw_path in seen:
                continue
            seen.add(raw_path)
            relative = raw_path.decode('ascii')
            category = categories[match[1]]
            if category == 'weapon' and Path(relative).stem in PROP_ORDER:
                category = 'prop'
            paths[_PREFIX + relative] = category
    from studio.viewer.facilities import building_configs
    for name, config in building_configs(index).items():
        if name in FACILITY_ORDER:
            paths[config.path] = 'facility'
    return paths


_CATALOG_CACHE_VERSION = 1


def _catalog_cache_path(root: Path) -> Path:
    return Path(root) / 'work' / 'cache' / 'prefab-catalog.json'


def _read_catalog_cache(
    root: Path,
    index: Path,
    mtime: int,
    size: int,
) -> dict[str, str] | None:
    cache_file = _catalog_cache_path(root)
    if not cache_file.is_file():
        return None
    try:
        doc = json.loads(cache_file.read_text(encoding='utf-8'))
        if (
            isinstance(doc, dict)
            and doc.get('version') == _CATALOG_CACHE_VERSION
            and doc.get('index') == str(index.resolve())
            and doc.get('mtime') == mtime
            and doc.get('size') == size
            and isinstance(doc.get('paths'), dict)
        ):
            return {str(k): str(v) for k, v in doc['paths'].items()}
    except (OSError, ValueError, TypeError):
        return None
    return None


def _write_catalog_cache(
    root: Path,
    index: Path,
    mtime: int,
    size: int,
    paths: dict[str, str],
) -> None:
    cache_file = _catalog_cache_path(root)
    try:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_file.with_suffix('.tmp')
        tmp.write_text(
            json.dumps(
                {
                    'version': _CATALOG_CACHE_VERSION,
                    'index': str(index.resolve()),
                    'mtime': mtime,
                    'size': size,
                    'paths': paths,
                },
                ensure_ascii=False,
            ),
            encoding='utf-8',
        )
        tmp.replace(cache_file)
    except OSError:
        pass


@lru_cache(maxsize=3)
def _paths_cached(root: str, index: Path, mtime: int, size: int) -> dict[str, str]:
    cached = _read_catalog_cache(Path(root), index, mtime, size)
    if cached is not None:
        return cached
    paths = _paths(index, mtime, size)
    _write_catalog_cache(Path(root), index, mtime, size, paths)
    return paths


def prefab_catalog(root: Path) -> dict[str, str]:
    index = resolve_deps_dir(root) / 'animestudio-workspace/index/endfield_assets.eidx'
    if not index.is_file():
        return {}
    stat = index.stat()
    return _paths_cached(str(Path(root).resolve()), index, stat.st_mtime_ns, stat.st_size)


def package_path(root: Path, prefab: str) -> Path:
    return canonical_package_path(root, prefab)


def _adopt_legacy_package(root: Path, prefab: str, target: Path) -> bool:
    """Reuse or migrate a character package unpacked under work/viewer-official/<hash>."""
    if is_valid_official_package(target):
        return True
    legacy = legacy_hashed_package_path(root, prefab)
    if legacy == target or not is_valid_official_package(legacy):
        return False
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            shutil.move(str(legacy), str(target))
            try:
                if legacy.parent.is_dir() and not any(legacy.parent.iterdir()):
                    legacy.parent.rmdir()
            except OSError:
                pass
            return is_valid_official_package(target)
    except OSError:
        return False
    return False


def export_package(
    root: Path,
    prefab: str,
    configured_game: str | None,
    on_stage=None,
) -> Path:
    if prefab not in prefab_catalog(root):
        raise ValueError('Prefab is absent from the local AnimeStudio index')
    target = package_path(root, prefab)
    if is_valid_official_package(target):
        return target
    stem = Path(prefab).stem.removesuffix('_postmodel')
    with _export_lock:
        if _adopt_legacy_package(root, prefab, target):
            return target
        legacy = legacy_hashed_package_path(root, prefab)
        if legacy != target and is_valid_official_package(legacy):
            return legacy
        from studio.deps.resolver import DependencyResolver
        resolver = DependencyResolver(root, interactive=False, allow_download=False)

        def log_dependency_resolution(message: str) -> None:
            try:
                print(message, file=sys.stderr, flush=True)
            except OSError:
                pass

        resolver.log = log_dependency_resolution
        exe = resolver.resolve_animestudio()
        game = resolver.resolve_game_dir(configured=configured_game)
        workspace = resolve_deps_dir(root) / 'animestudio-workspace'
        target.parent.mkdir(parents=True, exist_ok=True)
        if prefab_catalog(root)[prefab] == 'facility':
            if on_stage:
                on_stage('unpack', stem)
            from studio.viewer.facilities import building_configs, export_facility
            config = building_configs(workspace / 'index/endfield_assets.eidx')[Path(prefab).stem]
            with TemporaryDirectory(dir=target.parent) as publish:
                ready = Path(publish) / 'package'
                export_facility(ready, config, Path(exe), Path(game), workspace)
                ready.rename(target)
            return target
        with TemporaryDirectory(prefix='eff-', ignore_cleanup_errors=True) as tmp, TemporaryDirectory(
            dir=target.parent, ignore_cleanup_errors=True
        ) as publish:
            from studio import platform_compat as pc
            if pc.NATIVE_WINDOWS:
                result = Path(tmp) / 'pkg'
                from studio.core.endfield_exporter import endfield_exporter, is_exporter_cached
                if on_stage and not is_exporter_cached(Path(exe).parent, Path(game), workspace):
                    on_stage('vfs', stem)
                exporter = endfield_exporter(Path(exe).parent, Path(game), workspace)
                if on_stage:
                    on_stage('unpack', stem)
                result.mkdir(parents=True, exist_ok=True)
                exporter.export_prefab_package(prefab, result)
            else:
                result = Path(tmp) / Path(prefab).with_suffix('.eff')
                if on_stage:
                    on_stage('unpack', stem)
                command, child_env = pc.tool_command(
                    exe,
                    ['--export-eff-prefab', game, workspace, prefab, tmp],
                    needs_display=True,
                )
                subprocess.run(
                    command,
                    check=True,
                    env=child_env,
                    stdout=subprocess.DEVNULL,
                    timeout=600,
                )
            if not (result / 'mod.ini').is_file():
                raise ValueError(f'AnimeStudio produced no EFF package for {prefab}')
            ready = Path(publish) / 'package'
            shutil.copytree(result, ready)
            ready.rename(target)
            if is_character_source_prefab(prefab):
                try:
                    from studio.core.source_versions import write_source_info
                    write_source_info(target, prefab)
                except OSError:
                    pass
    return target
