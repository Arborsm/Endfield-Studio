"""Guard for the export output directory, which the exporter deletes before writing.

``entry.py`` removes ``<output_dir>`` with ``shutil.rmtree`` and recreates it.
``out`` comes from the command line, so a wrong path must be refused before any
export work starts, not after.  The check is pure Python: the exporter calls
``check_output_dir`` with the resolved paths it already has, and tests build
real directory trees.
"""
from __future__ import annotations

from pathlib import Path

from studio.core.export_manifest import EXPORT_MANIFEST_NAME, EXPORT_PARTIAL_NAME

__all__ = [
    'EXPORT_MARKERS',
    'OutputDirError',
    'check_output_dir',
    'installed_roots_for',
    'installed_roots_from_game',
]

#: Files that mark a directory as written by this exporter.  The conversion
#: report (``<stem>-conversion-report.json``) lives in the reports directory,
#: not in the package, so the export manifest is the marker found in the
#: package itself.  The partial marker is written right after the directory is
#: emptied, so an export that failed before the manifest was written can be
#: rerun into the same directory.
EXPORT_MARKERS = (EXPORT_MANIFEST_NAME, EXPORT_PARTIAL_NAME)


class OutputDirError(ValueError):
    """The output directory is not safe to delete; the message says why."""


def _covers(ancestor: Path, path: Path) -> bool:
    """Return whether ``ancestor`` is ``path`` itself or one of its parents."""
    return ancestor == path or ancestor in path.parents

#: A disabled mod INI.  ``install_exported_package`` renames every
#: ``mod.ini`` to ``mod.ini.off`` when it installs a package into the game's
#: ``mod_library``, and the studio's library does the same when it parks a
#: mod there.  An export never writes one, so a directory that holds it is
#: an installed package whose manifest only says where the package came from.
INSTALLED_PACKAGE_INI = 'mod.ini.off'


def check_output_dir(
    out: Path,
    mod_root: Path | None,
    repo_root: Path | None,
    *,
    force: bool = False,
    home: Path | None = None,
    markers: tuple[str, ...] = EXPORT_MARKERS,
    installed_roots: tuple[Path, ...] = (),
) -> Path:
    """Refuse ``out`` paths that must never be deleted; return the resolved path.

    ``out``, ``mod_root`` and ``repo_root`` may be unresolved; symlinks are
    followed first, so a link to the mod root is treated as the mod root.
    Rejected: the source mod root or anything above it; the repository root or
    anything above it; the filesystem root; the home directory or anything
    above it; an existing path that is not a directory.  An existing non-empty
    directory is deleted only when it carries an export marker (a previous
    export, finished or interrupted) or `force` is set.  An empty or missing
    directory is always fine.  A directory holding a ``mod.ini.off`` is an
    installed package: its manifest does not count as the marker, so only
    `force` replaces it.

    ``installed_roots`` are the game's mod folders (``plugin/mods`` and
    ``plugin/mod_library``), when the caller knows them.  Those folders and
    anything above them are rejected like the mod root.  Below them, every
    non-empty directory is an installed package whatever it holds, so only
    `force` replaces it: a package installed into ``mods`` keeps a live
    ``mod.ini`` and the export manifest, which would otherwise pass as a
    previous export.
    """
    resolved = out.resolve()
    home = (home or Path.home()).resolve()
    installed = tuple(Path(root).resolve() for root in installed_roots)
    if resolved == Path(resolved.anchor):
        raise OutputDirError(f'output directory is the filesystem root: {resolved}')
    if _covers(resolved, home):
        raise OutputDirError(
            f'output directory is the home directory or above it: {resolved}'
        )
    protected_roots: list[tuple[str, Path | None]] = [
        ('mod root', mod_root),
        ('repository root', repo_root),
    ]
    protected_roots.extend(('installed mods folder', root) for root in installed)
    for label, protected in protected_roots:
        if protected is not None and _covers(resolved, protected.resolve()):
            raise OutputDirError(
                f'output directory is the {label} or above it: {resolved}'
            )
    if resolved.exists():
        if not resolved.is_dir():
            raise OutputDirError(f'output path exists and is not a directory: {resolved}')
        has_content = any(resolved.iterdir())
        if has_content and not force and any(root in resolved.parents for root in installed):
            raise OutputDirError(
                f'output directory is inside an installed mods folder, so it may be an '
                f'installed package; pass --force-out to replace it: {resolved}'
            )
        # An installed package keeps the export manifest it was installed
        # with, which would otherwise stand for the marker; its content is
        # the game's and the user's (switches, preview), not a stale export.
        if has_content and not force and (resolved / INSTALLED_PACKAGE_INI).is_file():
            raise OutputDirError(
                f'output directory is an installed package ({INSTALLED_PACKAGE_INI}); '
                f'pass --force-out to replace it: {resolved}'
            )
        if has_content and not force:
            if not any((resolved / marker).is_file() for marker in markers):
                raise OutputDirError(
                    f'output directory is not empty and has no export marker '
                f'({", ".join(markers)}); pass --force-out to replace it: {resolved}'
            )
    return resolved


def installed_roots_for(install_root: Path) -> tuple[Path, ...]:
    """Return the installed mod folders when ``install_root`` is one of them.

    ``--install`` names either ``<game>/plugin/mods`` or
    ``<game>/plugin/mod_library``.  The packages in both are installed ones,
    whichever of the two the export is installed into, so the guard protects
    both.  Any other directory says nothing about where the game's packages
    live, so nothing is protected.
    """
    resolved = Path(install_root).resolve()
    if resolved.name.lower() not in ('mods', 'mod_library'):
        return ()
    plugin = resolved.parent
    return (plugin / 'mods', plugin / 'mod_library')


def installed_roots_from_game(game: Path | None) -> tuple[Path, ...]:
    """Return the game's mod folders when ``game`` is its install directory.

    A conversion run without ``--install`` still writes into a directory the
    exporter deletes first, and a wrong ``--out`` may point at a package the
    game already loads.  ``--install`` is not the only way to learn where those
    packages live: the game directory is.  Only folders that exist are
    returned — a missing folder holds no package to protect.
    """
    if game is None:
        return ()
    plugin = Path(game).resolve() / 'plugin'
    return tuple(
        folder for folder in (plugin / 'mods', plugin / 'mod_library') if folder.is_dir()
    )
