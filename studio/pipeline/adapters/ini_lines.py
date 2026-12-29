"""Where the lines an adapter cites are in the mod's INI files.

``IniSection.lines`` is the body that follows the section header, without the
line numbers.  These helpers map a section onto its file (relative to the mod
root) and its lines onto 1-based file lines, so a report can say
``mod.ini:<Section>:<line>``.
"""
from __future__ import annotations

from collections import OrderedDict
from pathlib import Path
from typing import Any

__all__ = ['code', 'section_line_offsets', 'section_source']

_INI_INDEX_CACHE_MAX = 64
_INI_INDEX_CACHE: OrderedDict[
    tuple[str, int, int], tuple[list[str], dict[str, list[int]]]
] = OrderedDict()


def _index_ini_file(path: Path) -> tuple[list[str], dict[str, list[int]]]:
    """Read and pre-index ``header -> [0-based line numbers]`` for one INI file."""
    lines = path.read_text(encoding='utf-8-sig', errors='replace').splitlines()
    header_to_lines: dict[str, list[int]] = {}
    for number, raw in enumerate(lines):
        stripped = raw.strip()
        if len(stripped) >= 2 and stripped[0] == '[' and stripped[-1] == ']':
            header_to_lines.setdefault(stripped, []).append(number)
    return lines, header_to_lines


def _cached_ini_index(path: Path) -> tuple[list[str], dict[str, list[int]]]:
    """Return a cached ``(lines, header_to_lines)`` keyed by ``(resolved, mtime_ns, size)``."""
    try:
        resolved = path.resolve()
        st = resolved.stat()
    except OSError:
        return _index_ini_file(path)
    key = (str(resolved), st.st_mtime_ns, st.st_size)
    cached = _INI_INDEX_CACHE.get(key)
    if cached is not None:
        _INI_INDEX_CACHE.move_to_end(key)
        return cached
    index = _index_ini_file(resolved)
    _INI_INDEX_CACHE[key] = index
    _INI_INDEX_CACHE.move_to_end(key)
    while len(_INI_INDEX_CACHE) > _INI_INDEX_CACHE_MAX:
        _INI_INDEX_CACHE.popitem(last=False)
    return index


def code(raw: str) -> str:
    """Return ``raw`` without its ``;`` comment and trailing blanks."""
    return raw.partition(';')[0].rstrip()


def section_source(mod_root: Any, section: Any) -> str:
    """Return the INI a section was read from, relative to the mod root."""
    source_ini = getattr(section, 'source_ini', None)
    if source_ini is None:
        return ''
    try:
        return Path(source_ini).relative_to(Path(mod_root)).as_posix()
    except ValueError:
        return Path(source_ini).name


def inactive_lod_sections(context: Any) -> set[tuple[str, str]]:
    """Only raw CrossIB excludes reduced TextureOverrides before draw planning."""
    parsed = context.parsed
    if getattr(parsed, 'parse_path', '') != 'raw_crossib' or not parsed.components:
        return set()
    from studio.pipeline.efmi.raw_crossib import _LOD_NONZERO_RE

    ignored = {
        (section_source(context.mod_root, section), section.name)
        for section in parsed.sections
        if section.name.startswith('TextureOverride') and _LOD_NONZERO_RE.search(section.name)
    }
    if ignored:
        ignored.difference_update((file, section) for comp in parsed.components.values()
                                  for draw in comp.draws for file, section, *_ in draw.handoffs)
    return ignored


def section_line_offsets(mod_root: Any, sections: list[Any]) -> dict[int, int]:
    """Return ``{id(section): line of its header}`` for sections with a source.

    A header counts when the line after it is the section's first body line;
    that tells two sections with the same name apart.
    """
    indices: dict[Path, tuple[list[str], dict[str, list[int]]]] = {}
    offsets: dict[int, int] = {}
    for section in sections:
        source_ini = getattr(section, 'source_ini', None)
        if source_ini is None:
            offsets[id(section)] = 0
            continue
        path = Path(source_ini)
        entry = indices.get(path)
        if entry is None:
            entry = _cached_ini_index(path)
            indices[path] = entry
        lines, header_to_lines = entry
        candidates = header_to_lines.get(f'[{section.name}]')
        if not candidates:
            continue
        first_body = section.lines[:1]
        for number in candidates:
            if lines[number + 1:number + 2] == first_body:
                offsets[id(section)] = number + 1
                break
    return offsets
