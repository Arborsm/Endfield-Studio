"""Runtime installation-layout helpers shared by source and frozen builds.

Three kinds of roots exist:

- ``resource_root()``: read-only program resources (``studio/`` scripts,
  ``locales/``, ``config/``, ``assets/``, bundled docs and plugin files).
- ``data_root()``: writable user data (``dependencies/``, ``inputs/``,
  ``outputs/``, ``work/``). Large download caches live here.
- game plugin directories: resolved from user settings/game detection and
  never derived here.

In a checkout resources live at the repository root and data under data/. Frozen builds keep
resources next to the executable, but writable data is fixed to the per-user
application-data directory (``%APPDATA%`` on Windows). Environment/CLI
overrides remain internal development and child-process propagation hooks;
they are not a user-facing data-root migration mechanism.

Cross-process propagation: every entry point that spawns children (CLI, GUI,
backend) must export ``EFMI2EFF_DATA_ROOT`` before spawning, because Python
interpreters embedded in Blender cannot re-derive the frozen layout.
"""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

from studio import platform_compat as _host
from studio.version import LEGACY_PACKAGE_NAME, PACKAGE_NAME

DATA_ROOT_ENV = 'EFMI2EFF_DATA_ROOT'
ALT_DATA_ROOT_ENV = 'ENDFIELD_STUDIO_DATA_ROOT'

_APP_DATA_DIR = PACKAGE_NAME
_LEGACY_APP_DATA_DIR = LEGACY_PACKAGE_NAME
DATA_ROOT_POINTER_FILE = 'data-root.json'
_MIGRATABLE_DATA_DIRS = ('dependencies', 'inputs', 'outputs', 'work')


class Work:
    """Data-root-relative locations. Join to the selected data root, never the executable."""

    ROOT = Path('work')
    CONFIG = ROOT / 'config'
    JOBS = ROOT / 'jobs'
    CACHE = ROOT / 'cache'
    DOWNLOADS = ROOT / 'downloads'
    CORPUS = ROOT / 'corpus'
    ARCHIVE = ROOT / 'archive'
    LIBRARY_TRASH = ARCHIVE / 'trash' / 'library'
    EFMI_SOURCE_ARCHIVE = ARCHIVE / 'efmi-sources'
    SCRATCH = ROOT / 'scratch'
    RESEARCH = ROOT / 'research'

    PRIVATE = CONFIG / 'private'
    SETTINGS = CONFIG / 'gui-settings.json'
    MOD_PROFILES = CONFIG / 'mod-profiles'
    LOADOUTS = CONFIG / 'mod-loadouts.json'
    WALLPAPER = CONFIG / 'wallpaper'
    AI_PROVIDERS = CONFIG / 'ai/ai-providers.json'
    AI_CREDENTIALS = CONFIG / 'ai/ai-credentials.meta.json'
    AI_VAULT = CONFIG / 'ai/ai-credentials.vault.json'
    AI_USAGE = CONFIG / 'ai/ai-usage.json'
    LIBRARY_PREFS = CONFIG / 'library-prefs.json'
    LIBRARY_META = CONFIG / 'library-meta.json'
    TEXTURE_PROJECTS = CONFIG / 'texture-projects'
    TEXTURE_CACHE = CACHE / 'ui-textures'

    CLIPS = CACHE / 'animations/local-clips'
    WARFARIN = CACHE / 'animations/warfarin'
    VIEWER_OFFICIAL = CACHE / 'viewer/official'
    PREVIEWS = CACHE / 'viewer/previews'
    VIEWER_MESHES = CACHE / 'viewer/meshes'
    OLD_TEXTURES = CACHE / 'textures/viewer-tex'
    TEXTURES = CACHE / 'textures/viewer-tex-v2'
    UV_ANALYSIS = CACHE / 'textures/uv-analysis'
    EFMI_PROBES = CACHE / 'textures/efmi-probes-v1'
    BLENDS = CACHE / 'blender/official'
    AI_CATALOG = CACHE / 'ai/catalog'
    AI_ACCOUNT = CACHE / 'ai/deepseek-account-cache.json'
    UPDATE_CACHE = CACHE / 'updates/update-cache.json'
    BLENDER_VALIDATION = CACHE / 'blender/validation.json'
    PREFAB_CATALOG = CACHE / 'viewer/prefab-catalog.json'
    THUMBNAILS = CACHE / 'viewer/thumbnails'

    CONVERT = JOBS / 'convert'
    RECONVERT = JOBS / 'reconvert'
    RECONVERT_INPUTS = JOBS / 'reconvert-inputs'
    DROPPED = JOBS / 'dropped-efmi'
    DIAGNOSE = JOBS / 'ai-diagnose'
    AUTO_RIG_JOBS = JOBS / 'auto-rig'
    MCP_CONVERSIONS = JOBS / 'mcp-conversions'
    MCP_PROFILE = JOBS / 'mcp-profile'
    SOURCE_JOB = JOBS / 'official-source'
    SOURCE_LOGS = SOURCE_JOB / 'logs'

    GAMEBANANA = DOWNLOADS / 'gamebanana'
    UPDATES = DOWNLOADS / 'updates'
    AI_RIGGING_DOWNLOADS = DOWNLOADS / 'ai-rigging'

    TELEGRAM = CORPUS / 'telegram'
    SAMPLES = CORPUS / 'sample-library'
    MANIFEST = CORPUS / 'manifests/corpus_manifest.json'
    PRESCAN = CORPUS / 'manifests/corpus_prescan_report.md'
    CORPUS_PROGRESS = CORPUS / 'manifests/corpus_progress.json'
    EVALUATION = CORPUS / 'manifests/corpus_eval_report.md'
    FULL_CORPUS = CORPUS / 'full-corpus'

    CONTACT_SHEETS = SCRATCH / 'contact-sheets'
    TEXTURE_PREVIEWS = SCRATCH / 'texture-previews'

    BEM_CHECKOUT = RESEARCH / 'better-endfield'


# Old locations are only used at the upgrade boundary. Unknown user files stay put.
_LEGACY_WORK = {
    Path('trash/library'): Work.LIBRARY_TRASH,
    Path('work/gui-settings.json'): Work.SETTINGS,
    Path('work/mod-profiles'): Work.MOD_PROFILES,
    Path('work/mod-loadouts.json'): Work.LOADOUTS,
    Path('work/wallpaper'): Work.WALLPAPER,
    Path('work/ai-providers.json'): Work.AI_PROVIDERS,
    Path('work/ai-credentials.meta.json'): Work.AI_CREDENTIALS,
    Path('work/ai-credentials.vault.json'): Work.AI_VAULT,
    Path('work/ai-usage.json'): Work.AI_USAGE,
    Path('work/local-clips'): Work.CLIPS,
    Path('work/warfarin-cache'): Work.WARFARIN,
    Path('work/viewer-official'): Work.VIEWER_OFFICIAL,
    Path('work/viewer-previews'): Work.PREVIEWS,
    Path('work/viewer-cache'): Work.VIEWER_MESHES,
    Path('work/viewer-tex'): Work.OLD_TEXTURES,
    Path('work/viewer-tex-v2'): Work.TEXTURES,
    Path('work/eff-optimize-uv-cache'): Work.UV_ANALYSIS,
    Path('work/official-blend-cache'): Work.BLENDS,
    Path('work/ai-catalog'): Work.AI_CATALOG,
    Path('work/deepseek-account-cache.json'): Work.AI_ACCOUNT,
    Path('work/update-cache.json'): Work.UPDATE_CACHE,
    Path('work/convert'): Work.CONVERT,
    Path('work/reconvert'): Work.RECONVERT,
    Path('work/reconvert-inputs'): Work.RECONVERT_INPUTS,
    Path('work/dropped-efmi'): Work.DROPPED,
    Path('work/ai-diagnose'): Work.DIAGNOSE,
    Path('work/mcp-conversions'): Work.MCP_CONVERSIONS,
    Path('work/mcp-profile'): Work.MCP_PROFILE,
    Path('work/logs'): Work.SOURCE_LOGS,
    Path('work/gb-downloads'): Work.GAMEBANANA,
    Path('work/_updates'): Work.UPDATES,
    Path('work/corpus-telegram'): Work.TELEGRAM,
    Path('work/sample-library-full'): Work.SAMPLES,
    Path('work/corpus_manifest.json'): Work.MANIFEST,
    Path('work/corpus_prescan_report.md'): Work.PRESCAN,
    Path('work/corpus_progress.json'): Work.CORPUS_PROGRESS,
    Path('work/corpus_eval_report.md'): Work.EVALUATION,
    Path('work/full-corpus'): Work.FULL_CORPUS,
    Path('work/better-endfield'): Work.BEM_CHECKOUT,
    Path('work/contact-sheets'): Work.CONTACT_SHEETS,
    Path('work/texture-previews'): Work.TEXTURE_PREVIEWS,
    Path('work/cache/blender-validation.json'): Work.BLENDER_VALIDATION,
    Path('work/cache/prefab-catalog.json'): Work.PREFAB_CATALOG,
    Path('cache/thumbnails'): Work.THUMBNAILS,
    Path('library-prefs.json'): Work.LIBRARY_PREFS,
}


@contextmanager
def _migration_lock(root: Path):
    # The GUI, CLI and Blender workers can all start against the same data root.
    directory = root / Work.CONFIG
    _check_destination(root, directory)
    directory.mkdir(parents=True, exist_ok=True)
    lock_path = directory / '.layout.lock'
    _check_destination(root, lock_path)
    with lock_path.open('a+b') as lock:
        if os.name == 'nt':
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        yield  # Closing the handle releases the lock even on failure.


def _check_destination(root: Path, path: Path) -> None:
    if not path.is_relative_to(root) or path.resolve() != path:
        raise ValueError(f'Work migration cannot follow a filesystem link: {path}')


def _merge_legacy(src: Path, dst: Path, root: Path) -> None:
    """Rename whole trees where possible; merge partial upgrades without replacing files."""
    _check_destination(root, dst)
    if not os.path.lexists(dst):
        dst.parent.mkdir(parents=True, exist_ok=True)
        src.rename(dst)
        return
    if src.is_dir() and dst.is_dir() and not src.is_symlink() and not src.is_junction():
        for entry in list(src.iterdir()):
            _merge_legacy(entry, dst / entry.name, root)
        src.rmdir()
        return
    # Do not silently lose either version (including credentials and per-mod profiles).
    backup = root / Work.ARCHIVE / 'legacy-conflicts' / src.relative_to(root)
    _check_destination(root, backup)
    backup.parent.mkdir(parents=True, exist_ok=True)
    candidate = backup
    index = 0
    while os.path.lexists(candidate):
        index += 1
        candidate = backup.with_name(f'{backup.name}.{index}')
    src.rename(candidate)


def migrate_work_layout(data_dir: Path) -> None:
    """Upgrade only known Studio paths on the same volume. Safe to resume after interruption."""
    root = Path(data_dir).resolve()
    pending = [(root / old, root / new) for old, new in _LEGACY_WORK.items()
               if os.path.lexists(root / old)]
    if not pending:
        return
    with _migration_lock(root):
        for src, dst in pending:
            if os.path.lexists(src):
                _check_destination(root, src)
                _merge_legacy(src, dst, root)


def migrated_work_path(path: Path, root: Path) -> Path:
    """Resolve an old absolute path recorded in a job under this data root."""
    if not path.is_relative_to(root):
        return path
    relative = path.relative_to(root)
    for size in (2, 3):
        prefix = Path(*relative.parts[:size])
        if prefix in _LEGACY_WORK:
            return root / _LEGACY_WORK[prefix] / relative.relative_to(prefix)
    return path


def _source_root() -> Path:
    return Path(__file__).resolve().parents[1]


def is_frozen() -> bool:
    return getattr(sys, 'frozen', False)


def resource_root() -> Path:
    """Return the read-only program resource root for the current layout."""
    if is_frozen():
        exe_dir = Path(sys.executable).resolve().parent
        for candidate in (exe_dir, exe_dir / '_internal'):
            if (candidate / 'studio' / 'pipeline' / 'blender' / 'bone_slots.py').is_file():
                return candidate
        return exe_dir
    return _source_root()


def app_root() -> Path:
    """Backwards-compatible alias for :func:`resource_root`.

    New code must pick ``resource_root()`` or ``data_root()`` explicitly;
    this alias only survives so legacy resource lookups keep working during
    the migration.
    """
    return resource_root()



DEPS_DIR_ENV = 'EFMI2EFF_DEPS_DIR'
ALT_DEPS_DIR_ENV = 'ENDFIELD_STUDIO_DEPS_DIR'


def resolve_deps_dir(fallback_root: Path | None = None) -> Path:
    """Effective dependencies directory (blender/animestudio/addon/index caches).

    Resolution order: ``ENDFIELD_STUDIO_DEPS_DIR`` / ``EFMI2EFF_DEPS_DIR``
    non-persistent environment override, then ``<fallback_root or data_root>/dependencies``.
    Per-component paths are configured separately in the persistent settings;
    there is no persisted whole-dependencies-directory override.
    """
    raw = os.environ.get(ALT_DEPS_DIR_ENV) or os.environ.get(DEPS_DIR_ENV)
    if raw and raw.strip():
        return Path(raw.strip()).expanduser().resolve()
    base = Path(fallback_root).resolve() if fallback_root else data_root()
    return (base / 'dependencies').resolve()



def _default_data_base() -> Path:
    """Per-user application-data base used by fresh frozen installations."""
    roaming = (os.environ.get('APPDATA') or '').strip()
    if roaming:
        return Path(roaming)
    if _host.NATIVE_WINDOWS:
        return Path.home() / 'AppData' / 'Roaming'
    # There is no roaming-profile concept on Linux; XDG data is the closest
    # user-owned application-data location.
    return _host.local_app_data_dir()


def default_data_root() -> Path:
    """Return the default writable user-data directory for frozen builds."""
    return (_default_data_base() / _APP_DATA_DIR / 'data').resolve()


def legacy_data_root() -> Path:
    """Return the legacy ``Endfield-EFF-Studio`` roaming data directory."""
    return (_default_data_base() / _LEGACY_APP_DATA_DIR / 'data').resolve()


def data_root_pointer_path() -> Path:
    """Pointer file storing a user-configured custom data root."""
    return (_default_data_base() / _APP_DATA_DIR / DATA_ROOT_POINTER_FILE).resolve()


def read_configured_data_root() -> Path | None:
    """Read the persisted custom data root from ``data-root.json``, if any."""
    pointer = data_root_pointer_path()
    if not pointer.is_file():
        return None
    try:
        raw = json.loads(pointer.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(raw, dict):
        return None
    val = str(raw.get('data_root') or raw.get('dataRoot') or '').strip()
    if not val:
        return None
    return Path(val).expanduser().resolve()


def write_configured_data_root(path: Path | str | None) -> Path:
    """Persist a custom data root (or clear the pointer when reset to default)."""
    pointer = data_root_pointer_path()
    default_root = default_data_root()
    if path is None or not str(path).strip():
        try:
            pointer.unlink(missing_ok=True)
        except OSError:
            pass
        return default_root

    target = Path(str(path).strip()).expanduser().resolve()
    if target == default_root:
        try:
            pointer.unlink(missing_ok=True)
        except OSError:
            pass
        return default_root

    pointer.parent.mkdir(parents=True, exist_ok=True)
    tmp = pointer.with_suffix('.json.tmp')
    tmp.write_text(
        json.dumps({'data_root': str(target)}, ensure_ascii=False, indent=2) + '\n',
        encoding='utf-8',
    )
    os.replace(tmp, pointer)
    return target


def _same_path(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return str(a).casefold() == str(b).casefold()


def migrate_data_root(source: Path, target: Path) -> dict[str, Any]:
    """Non-destructively copy-merge Studio user data from ``source`` into ``target``.

    Existing files in ``target`` are never overwritten so newer settings or
    freshly installed assets stay intact.
    """
    src = Path(source).expanduser().resolve()
    dst = Path(target).expanduser().resolve()
    report: dict[str, Any] = {
        'source': str(src),
        'target': str(dst),
        'copiedFiles': 0,
        'skippedFiles': 0,
        'errors': [],
    }
    if not src.is_dir() or _same_path(src, dst):
        return report
    # Prevent copying a directory into its own descendant.
    try:
        dst.relative_to(src)
        report['errors'].append('target is inside source directory')
        return report
    except ValueError:
        pass

    if any(src.is_relative_to(dst / sub) for sub in _MIGRATABLE_DATA_DIRS):
        report['errors'].append('source is inside a target data directory')
        return report
    dst.mkdir(parents=True, exist_ok=True)
    migrate_work_layout(dst)

    def copy_missing(file_src: Path, file_dst: Path) -> None:
        if os.path.lexists(file_dst):
            report['skippedFiles'] += 1
            return
        try:
            shutil.copy2(file_src, file_dst)
            report['copiedFiles'] += 1
        except (OSError, ValueError) as exc:
            report['errors'].append(f'{file_src}: {exc}')

    def copy_tree(sub_src: Path, sub_dst: Path) -> None:
        for dirpath, dirs, filenames in os.walk(sub_src):
            folder = Path(dirpath)
            if folder.is_relative_to(src / Work.ROOT):
                rel = folder.relative_to(src)
                dirs[:] = [name for name in dirs if rel / name not in _LEGACY_WORK]
            out_dir = sub_dst / folder.relative_to(sub_src)
            try:
                _check_destination(dst, out_dir)
                out_dir.mkdir(parents=True, exist_ok=True)
            except (OSError, ValueError) as exc:
                report['errors'].append(f'{out_dir}: {exc}')
                dirs.clear()
                continue
            for name in filenames:
                relative = (folder / name).relative_to(src)
                if relative in _LEGACY_WORK or relative == Work.CONFIG / '.layout.lock':
                    continue
                copy_missing(folder / name, out_dir / name)

    # Prefer the current layout if the source contains both versions of a file.
    for sub in _MIGRATABLE_DATA_DIRS:
        if (src / sub).is_dir():
            copy_tree(src / sub, dst / sub)
    for old, new in _LEGACY_WORK.items():
        entry = src / old
        if entry.is_file():
            _check_destination(dst, (dst / new).parent)
            (dst / new).parent.mkdir(parents=True, exist_ok=True)
            copy_missing(entry, dst / new)
        elif entry.is_dir():
            copy_tree(entry, dst / new)
    return report


def data_root() -> Path:
    """Return the writable user-data root.

    Resolution order:

    1. ``EFMI2EFF_DATA_ROOT`` environment variable (also set by ``--data-root``).
       This is retained for development, tests and child-process propagation.
    2. Source checkout: ``<repository>/data`` (separate from resources).
    3. Configured custom data root in ``%APPDATA%/Endfield-Studio/data-root.json``
       (set via the installer or Studio Preferences).
    4. Default frozen layout: ``%APPDATA%/Endfield-Studio/data`` on Windows
       (XDG data elsewhere).
    5. If the fresh location does not exist yet, inherit the legacy roaming
       ``Endfield-EFF-Studio`` data directory.
    """
    override = (os.environ.get(ALT_DATA_ROOT_ENV) or os.environ.get(DATA_ROOT_ENV, '')).strip()
    if override:
        return Path(override).expanduser().resolve()
    if not is_frozen():
        return _source_root() / 'data'

    configured = read_configured_data_root()
    if configured is not None:
        return configured

    preferred = default_data_root()
    legacy = legacy_data_root()
    if not preferred.exists() and legacy.exists():
        return legacy
    return preferred


def resource_file(*parts: str) -> Path:
    """Return a file inside the read-only resource tree."""
    return resource_root().joinpath(*parts)


def data_file(*parts: str) -> Path:
    """Return a file inside the writable data tree."""
    return data_root().joinpath(*parts)


def runtime_file(*parts: str) -> Path:
    """Legacy alias for :func:`resource_file`."""
    return resource_file(*parts)


def export_data_root_env(explicit: str | Path | None = None) -> Path:
    """Resolve the data root and export it for child processes.

    Blender/CLI children cannot always re-derive the frozen layout, so every
    entry point must call this before spawning them.
    """
    root = Path(explicit).expanduser().resolve() if explicit else data_root()
    migrate_work_layout(root)
    os.environ[DATA_ROOT_ENV] = str(root)
    if explicit and ALT_DATA_ROOT_ENV in os.environ:
        os.environ[ALT_DATA_ROOT_ENV] = str(root)
    return root
