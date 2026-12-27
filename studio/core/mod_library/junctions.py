"""Opt-in top-level Windows NTFS directory junction support for EFF v2.0.41+.

Mirrors upstream EFF PR #33 (``[Compatibility] allow_mod_junctions=false`` in
``plugin/eff.ini``):

* Strictly opt-in (off by default).
* Only direct top-level directory junctions under ``plugin/mods/`` are
  permitted; arbitrary symlinks, chained reparse points, and nested reparse
  points inside Mod resources are rejected.
* Removing/deactivating a junction removes ONLY the link itself — never the
  target folder's contents in the external Mod library.
"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

__all__ = [
    'create_mod_junction',
    'is_mod_junction',
    'read_allow_mod_junctions',
    'remove_mod_junction',
    'resolve_mod_junction_target',
    'set_allow_mod_junctions',
]


def _eff_ini_path(plugin_dir: Path) -> Path:
    return Path(plugin_dir).resolve() / 'eff.ini'


def read_allow_mod_junctions(plugin_dir: Path) -> bool:
    """Read ``[Compatibility] allow_mod_junctions`` from ``plugin/eff.ini``."""
    ini_path = _eff_ini_path(plugin_dir)
    if not ini_path.is_file():
        return False
    try:
        text = ini_path.read_text(encoding='utf-8-sig', errors='ignore')
    except OSError:
        return False
    in_compat = False
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith((';', '#')):
            continue
        if line.startswith('[') and line.endswith(']'):
            in_compat = line[1:-1].strip().lower() == 'compatibility'
            continue
        if not in_compat or '=' not in line:
            continue
        k, v = line.split('=', 1)
        if k.strip().lower() == 'allow_mod_junctions':
            val = v.split(';', 1)[0].split('#', 1)[0].strip().lower()
            return val in ('1', 'true', 'yes', 'on')
    return False


def set_allow_mod_junctions(plugin_dir: Path, enabled: bool) -> Path:
    """Persist ``[Compatibility] allow_mod_junctions=true|false`` in ``plugin/eff.ini``."""
    ini_path = _eff_ini_path(plugin_dir)
    ini_path.parent.mkdir(parents=True, exist_ok=True)
    val_str = 'true' if enabled else 'false'

    if not ini_path.is_file():
        ini_path.write_text(
            f'[Compatibility]\nallow_mod_junctions={val_str}\n',
            encoding='utf-8',
        )
        return ini_path

    lines = ini_path.read_text(encoding='utf-8-sig', errors='ignore').splitlines()
    out: list[str] = []
    in_compat = False
    compat_seen = False
    key_written = False

    for raw in lines:
        stripped = raw.strip()
        if stripped.startswith('[') and stripped.endswith(']'):
            if in_compat and not key_written:
                out.append(f'allow_mod_junctions={val_str}')
                key_written = True
            in_compat = stripped[1:-1].strip().lower() == 'compatibility'
            if in_compat:
                compat_seen = True
            out.append(raw)
            continue
        if in_compat and '=' in stripped and not stripped.startswith((';', '#')):
            k = stripped.split('=', 1)[0].strip().lower()
            if k == 'allow_mod_junctions':
                out.append(f'allow_mod_junctions={val_str}')
                key_written = True
                continue
        out.append(raw)

    if in_compat and not key_written:
        out.append(f'allow_mod_junctions={val_str}')
    elif not compat_seen:
        if out and out[-1].strip():
            out.append('')
        out.append('[Compatibility]')
        out.append(f'allow_mod_junctions={val_str}')

    ini_path.write_text('\n'.join(out) + '\n', encoding='utf-8')
    return ini_path


def is_mod_junction(path: Path) -> bool:
    """Return True iff *path* is a Windows NTFS directory junction (not a symlink)."""
    p = Path(path)
    try:
        if hasattr(p, 'is_junction') and p.is_junction():
            return True
    except OSError:
        return False
    return False


def resolve_mod_junction_target(path: Path) -> Path | None:
    """Resolve a top-level junction to its concrete target directory, rejecting chains."""
    p = Path(path)
    if not is_mod_junction(p):
        return None
    try:
        raw_target = os.readlink(p)
        if raw_target.startswith('\\\\?\\'):
            raw_target = raw_target[4:]
        target = Path(raw_target)
        if not target.is_absolute():
            target = (p.parent / target).resolve()
        # Reject chained reparse points / symlinks and non-existent targets (EFF PR #33).
        if target.is_symlink() or is_mod_junction(target):
            return None
        if not target.is_dir():
            return None
        return target
    except OSError:
        return None


def create_mod_junction(link_path: Path, target_dir: Path) -> Path:
    """Create a top-level Windows NTFS directory junction ``link_path -> target_dir``."""
    if sys.platform != 'win32':
        raise NotImplementedError('NTFS directory junctions are only supported on Windows')
    link = Path(link_path)
    target = Path(target_dir).resolve()
    if target.is_symlink() or is_mod_junction(target) or not target.is_dir():
        raise ValueError(f'Junction target must be a real local directory: {target}')
    if link.exists() or link.is_symlink() or is_mod_junction(link):
        raise FileExistsError(f'Destination already exists: {link}')
    link.parent.mkdir(parents=True, exist_ok=True)
    cp = subprocess.run(
        ['cmd', '/c', 'mklink', '/J', str(link), str(target)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding='utf-8',
        errors='replace',
        timeout=15,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
    )
    if cp.returncode != 0 or not is_mod_junction(link):
        raise OSError(f'Failed to create NTFS junction: {(cp.stdout or "").strip()}')
    return link


def remove_mod_junction(link_path: Path) -> bool:
    """Safely remove ONLY the NTFS junction reparse point, preserving target contents."""
    p = Path(link_path)
    if not is_mod_junction(p):
        return False
    os.rmdir(p)
    return True
