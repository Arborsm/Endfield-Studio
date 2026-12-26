"""Native desktop shell helpers used by ``app.*`` RPC methods.

The GUI is a Tauri webview; file pickers and "reveal in file manager" are
implemented here instead of a GUI toolkit so the protocol backend stays
Qt-free. Windows uses PowerShell's WinForms dialogs, Linux uses the desktop's
native dialog helper (``zenity``, falling back to ``kdialog``) and open/reveal
goes through ``xdg-open`` and the freedesktop ``FileManager1`` D-Bus interface.

Every function is importable and testable without spawning anything: the
``runner`` argument is a ``subprocess.run``-compatible callable.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Sequence

IS_WINDOWS = sys.platform.startswith('win')

Runner = Callable[..., Any]

#: Windows-style filter spec the frontend sends: ``Label (*.ext)|*.ext|...``
DEFAULT_FILTER = 'All files (*.*)|*.*'


# ---------------------------------------------------------------------------
# dialogs
# ---------------------------------------------------------------------------

def parse_filter_spec(spec: str | None) -> list[tuple[str, list[str]]]:
    """Parse ``"Label (*.txt)|*.txt;*.md|All files (*.*)|*.*"`` into pairs."""
    parts = [part for part in str(spec or '').split('|')]
    filters: list[tuple[str, list[str]]] = []
    for index in range(0, len(parts) - 1, 2):
        label = parts[index].strip() or 'Files'
        patterns = [item.strip() for item in parts[index + 1].split(';') if item.strip()]
        if patterns:
            filters.append((label, patterns))
    return filters


def zenity_filter_args(spec: str | None) -> list[str]:
    """Translate a Windows filter spec into ``--file-filter`` arguments."""
    args: list[str] = []
    for label, patterns in parse_filter_spec(spec):
        args.append(f'--file-filter={label} | {" ".join(patterns)}')
    return args


def kdialog_filter_args(spec: str | None) -> list[str]:
    """Translate a Windows filter spec into ``--filter`` arguments."""
    args: list[str] = []
    for label, patterns in parse_filter_spec(spec):
        args.append('--filter')
        args.append(f'{" ".join(patterns)}|{label}')
    return args


def _which(name: str) -> str | None:
    import shutil

    return shutil.which(name)


class DialogUnavailableError(RuntimeError):
    """Raised when no native dialog helper exists on this host."""


def _pick_with_zenity(runner: Runner, args: Sequence[str], timeout: float = 300) -> str:
    cp = runner(
        ['zenity', *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=timeout,
    )
    if cp.returncode != 0:
        return ''
    return (cp.stdout or '').decode('utf-8', errors='replace').strip()


def pick_directory_linux(title: str, initial: Path, runner: Runner | None = None) -> str:
    """Return the chosen directory, or ``''`` when the dialog was cancelled."""
    run = runner or subprocess.run
    if _which('zenity'):
        return _pick_with_zenity(run, [
            '--file-selection', '--directory',
            f'--title={title}',
            f'--filename={initial}{(chr(47) if str(initial) else "")}',
        ])
    if _which('kdialog'):
        cp = run(
            ['kdialog', '--getexistingdirectory', str(initial), '--title', title],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=300,
        )
        return (cp.stdout or b'').decode('utf-8', errors='replace').strip() if cp.returncode == 0 else ''
    raise DialogUnavailableError(
        'no native folder dialog found: install zenity (GNOME) or kdialog (KDE)'
    )


def pick_file_linux(title: str, initial: Path, spec: str | None,
                    multiple: bool = False, runner: Runner | None = None) -> list[str]:
    """Return the chosen file paths (``[]`` when cancelled)."""
    run = runner or subprocess.run
    if _which('zenity'):
        args = ['--file-selection', f'--title={title}']
        if initial:
            args.append(f'--filename={initial}{chr(47)}')
        if multiple:
            args.extend(['--multiple', '--separator=\n'])
        args.extend(zenity_filter_args(spec))
        raw = _pick_with_zenity(run, args)
        return [line for line in raw.splitlines() if line.strip()] if raw else []
    if _which('kdialog'):
        args = ['--getopenfilename', str(initial), *kdialog_filter_args(spec), '--title', title]
        if multiple:
            args = [a if a != '--getopenfilename' else '--getopenfilenames' for a in args]
            args.extend(['--multiple', '--separate-output'])
        cp = run(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=300)
        if cp.returncode != 0:
            return []
        return [
            line for line in (cp.stdout or b'').decode('utf-8', errors='replace').splitlines()
            if line.strip()
        ]
    raise DialogUnavailableError(
        'no native file dialog found: install zenity (GNOME) or kdialog (KDE)'
    )


def pick_save_file_linux(title: str, initial: Path, spec: str | None,
                         default_name: str = '', runner: Runner | None = None) -> str:
    """Return the chosen save path, or ``''`` when cancelled."""
    run = runner or subprocess.run
    target = initial / default_name if default_name else initial
    if _which('zenity'):
        args = ['--file-selection', '--save', '--confirm-overwrite', f'--title={title}']
        if target:
            args.append(f'--filename={target}')
        args.extend(zenity_filter_args(spec))
        return _pick_with_zenity(run, args)
    if _which('kdialog'):
        cp = run(
            ['kdialog', '--getsavefilename', str(target), *kdialog_filter_args(spec), '--title', title],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=300,
        )
        return (cp.stdout or b'').decode('utf-8', errors='replace').strip() if cp.returncode == 0 else ''
    raise DialogUnavailableError(
        'no native save dialog found: install zenity (GNOME) or kdialog (KDE)'
    )


# ---------------------------------------------------------------------------
# open / reveal
# ---------------------------------------------------------------------------

def reveal_linux(target: Path, runner: Runner | None = None) -> None:
    """Open a directory, or reveal a file in the desktop file manager.

    Uses the freedesktop ``FileManager1.ShowItems`` D-Bus interface when a file
    manager implements it and falls back to opening the parent directory.
    """
    run = runner or subprocess.run
    if target.is_dir():
        _spawn_detached(['xdg-open', str(target)])
        return
    uri = target.resolve().as_uri()
    try:
        cp = run(
            [
                'dbus-send', '--session', '--print-reply',
                '--dest=org.freedesktop.FileManager1',
                '/org/freedesktop/FileManager1',
                'org.freedesktop.FileManager1.ShowItems',
                f'array:string:{uri}', 'string:',
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        if cp.returncode == 0:
            return
    except (OSError, subprocess.SubprocessError):
        pass
    _spawn_detached(['xdg-open', str(target.resolve().parent)])


def _spawn_detached(argv: Sequence[str]) -> None:
    from studio.core.procstream import clean_subprocess_env
    subprocess.Popen(
        list(argv),
        env=clean_subprocess_env(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def open_target(target: Path, runner: Runner | None = None) -> None:
    """Open a directory (or reveal a file) with the host desktop's handler."""
    if IS_WINDOWS:
        raise RuntimeError('open_target is only used on non-Windows hosts')
    reveal_linux(target, runner)
