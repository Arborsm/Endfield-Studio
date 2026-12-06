"""Normalize EFF package INI line endings to plain LF bytes.

The Format-3 native writer emits CRLF.  EFF's in-game panel renders ``label=``
verbatim, so the trailing carriage return shows up as a missing-glyph box on
every switch label (the rest of the keys tolerate it).  Every known-good package
- the 1.0.11 Python writer and hand-maintained mods - is plain LF.

Rewriting as bytes (no text-mode newline translation) also removes the ``\r\r\n``
that a Windows text-mode rewrite of a CRLF file produces.
"""
from __future__ import annotations

import re
from pathlib import Path

_PACKAGE_INIS = ('mod.ini', 'mod.ini.off', 'state.ini')

__all__ = ['normalize_package_ini', 'promote_shape_control_sections']


def _promote_control_text(text: str) -> tuple[str, list[str]]:
    """Rename legacy ``[ControlN]`` shape declarations to ``[ShapeControlN]``.

    EFF's runtime, F9 switcher and Studio viewer all read ``[ShapeControlN]``;
    the native author writer used to emit ``[ControlN]``, which was silently
    ignored (no slider UI and ``EFF_SetModControlValue`` rejected the write).
    Only declarations that carry ``variable=`` and ``min=``/``max=`` inside a
    ``controls=ini`` package are rewritten, so unrelated sections are kept.
    """
    if not re.search(r'(?mi)^controls\s*=\s*ini\s*$', text):
        return text, []
    existing = {
        match.group(1)
        for match in re.finditer(r'(?m)^\[ShapeControl(\d+)\][ \t]*$', text)
    }
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    promoted: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        header = re.match(r'^\[Control(\d+)\][ \t]*$', line.rstrip('\r\n'))
        if header and header.group(1) not in existing:
            body_end = index + 1
            while body_end < len(lines) and not lines[body_end].lstrip().startswith('['):
                body_end += 1
            body = ''.join(lines[index + 1:body_end])
            if (
                re.search(r'(?m)^variable\s*=\s*\S', body)
                and re.search(r'(?m)^(?:min|max)\s*=', body)
            ):
                out.append(line.replace(
                    f'[Control{header.group(1)}]',
                    f'[ShapeControl{header.group(1)}]',
                    1,
                ))
                out.extend(lines[index + 1:body_end])
                promoted.append(f'Control{header.group(1)}')
                index = body_end
                continue
        out.append(line)
        index += 1
    return ''.join(out), promoted


def promote_shape_control_sections(package: Path) -> dict:
    """Rewrite legacy shape-control sections in ``mod.ini``/``mod.ini.off``.

    Returns ``{'promoted': {filename: [old section, ...]}}``.
    """
    package = Path(package)
    promoted: dict[str, list[str]] = {}
    for name in ('mod.ini', 'mod.ini.off'):
        path = package / name
        if not path.is_file():
            continue
        raw = path.read_bytes()
        try:
            text = raw.decode('utf-8')
        except UnicodeDecodeError:
            continue
        fixed, sections = _promote_control_text(text)
        if sections:
            path.write_bytes(fixed.encode('utf-8'))
            promoted[name] = sections
    return {'promoted': promoted}


def normalize_package_ini(package: Path) -> dict:
    """Rewrite ``mod.ini``/``mod.ini.off``/``state.ini`` with LF line endings.

    Args:
        package: Exported EFF package directory.

    Returns:
        ``{'normalized': [names], 'crlf': int}`` with the files that changed.
    """
    package = Path(package)
    normalized: list[str] = []
    crlf_total = 0
    for name in _PACKAGE_INIS:
        path = package / name
        if not path.is_file():
            continue
        raw = path.read_bytes()
        crlf_total += raw.count(b'\r\n') + raw.count(b'\r\r\n')
        fixed = re.sub(rb'\r+\n', b'\n', raw)
        if fixed.endswith(b'\r'):
            fixed = fixed[:-1]
        if fixed != raw:
            path.write_bytes(fixed)
            normalized.append(name)
    return {'normalized': normalized, 'crlf': crlf_total}
