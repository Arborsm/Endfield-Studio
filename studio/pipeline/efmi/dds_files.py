"""Facts about a mod's texture files that do not need their pixels.

Standard library only: the reconstruct stage, the exporter running inside
Blender, the parser and ``analyze`` all read these the same way.
"""
from __future__ import annotations

from pathlib import Path

__all__ = ['dds_dxgi_format', 'resolve_case_folded']


def dds_dxgi_format(path: Path) -> int | None:
    """The DXGI format the DDS at ``path`` declares, or ``None``.

    A DX10 header names it directly.  Of the legacy FourCC headers only the
    unambiguous BC4/BC5 codes map to one (``ATI1``/``BC4U`` -> BC4_UNORM,
    ``ATI2``/``BC5U`` -> BC5_UNORM); ``DXT1``..``DXT5`` say nothing about the
    colour space, so they give ``None`` like an unreadable file.
    """
    try:
        with Path(path).open('rb') as stream:
            header = stream.read(148)
    except OSError:
        return None
    if len(header) < 128 or header[:4] != b'DDS ':
        return None
    fourcc = header[84:88]
    if fourcc == b'DX10':
        return int.from_bytes(header[128:132], 'little') if len(header) >= 148 else None
    if fourcc in (b'ATI2', b'BC5U'):
        return 83
    if fourcc in (b'ATI1', b'BC4U'):
        return 80
    return None


def resolve_case_folded(path: Path) -> Path | None:
    """``path`` if it is a file, else the one sibling whose name folds to it.

    The INI spells a file one way (``_n.dds``), the disk another (``_N.dds``);
    3DMigoto on a case-insensitive filesystem loads either.  Two or more
    candidates, or none, give ``None``.
    """
    path = Path(path)
    if path.is_file():
        return path
    parent = path.parent
    if not parent.is_dir():
        return None
    target = path.name.casefold()
    folded = [c for c in parent.iterdir() if c.name.casefold() == target and c.is_file()]
    return folded[0] if len(folded) == 1 else None
