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


_TRANSPARENCY_KEYS = (
    '_SurfaceType',
    '_BlendMode',
    '_SrcBlend',
    '_DstBlend',
    '_ZWrite',
    '_AlphaPremultiply',
    '_AlphaSrcBlend',
    '_AlphaDstBlend',
    '_Cull',
    '_EnableAlphaTest',
    '_QueueOffset',
)

_TRANSPARENT_MAT_CACHE: dict[str, dict[str, str]] = {}

_FULL_MAT_CACHE: dict[str, dict[str, dict[str, str]]] = {}

# Runtime-whitelisted scalar/vector edit kinds (see runtime EFFMAT parser):
# float/int/value4/color/keyword are safe to inject; texture binds are not
# inherited because official texture references are not shipped in mod packages.
_INHERIT_KINDS = ('float', 'int', 'color', 'value4')


def _parse_official_mat_full(path: Path) -> dict[str, dict[str, str]]:
    """Extract every scalar/vector param and keyword from an official ``.mat``.

    Returns ``{'float': {...}, 'int': {...}, 'color': {...}, 'value4': {...},
    'keyword': {...}}`` keyed by bare parameter name (no kind prefix).
    """
    key = str(path)
    if key in _FULL_MAT_CACHE:
        return _FULL_MAT_CACHE[key]
    tables: dict[str, dict[str, str]] = {kind: {} for kind in _INHERIT_KINDS}
    tables['keyword'] = {}
    try:
        text = path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        _FULL_MAT_CACHE[key] = tables
        return tables
    for match in re.finditer(
        r'(?m)^(float|int|color|value4|keyword)\.(\S+?)\s*=\s*(\S.*?)\s*$',
        text,
    ):
        kind, name, value = match.group(1), match.group(2), match.group(3)
        tables[kind].setdefault(name, value)
    _FULL_MAT_CACHE[key] = tables
    return tables



def _parse_official_mat_params(path: Path) -> dict[str, str]:
    """Extract transparency-relevant float params from an official ``.mat``."""
    key = str(path)
    if key in _TRANSPARENT_MAT_CACHE:
        return _TRANSPARENT_MAT_CACHE[key]
    params: dict[str, str] = {}
    try:
        text = path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        _TRANSPARENT_MAT_CACHE[key] = params
        return params
    pattern = (
        r'(?m)^\s*(?:float\.)?('
        + '|'.join(_TRANSPARENCY_KEYS)
        + r')\s*[=:]\s*(-?[\d.]+)'
    )
    for match in re.finditer(pattern, text):
        params[match.group(1)] = match.group(2)
    _TRANSPARENT_MAT_CACHE[key] = params
    return params


def _official_mat_tables(sources_root: Path, characters: set[str]) -> dict[str, Path]:
    tables: dict[str, Path] = {}
    for character in characters:
        for candidate in sources_root.glob(f'*{character}*_postmodel.eff'):
            if candidate.is_dir():
                for mat in candidate.rglob('*.mat'):
                    tables.setdefault(mat.stem, mat)
    return tables


def inherit_official_material_params(package: Path, sources_root: Path) -> dict:
    """Copy ALL missing scalar params from official donor materials into overrides.

    The runtime sparse material-override merge does not reliably carry shader
    keywords or float params: stockings lose the entire ``_SilkStockings*``
    dye system (legs render mismatched/muddy), translucent cloth loses blend
    state, cutout cloth loses alpha-test thresholds.  For every ``[Material*]``
    section whose ``source.asset`` resolves to an official material, copy every
    missing ``float/int/color/value4`` param and shader keyword explicitly.
    Textures are NOT inherited: official texture assets are not shipped inside
    mod packages, and the merge handles those references fine.

    Returns ``{'patched': N, 'injected': M}``.
    """
    package = Path(package)
    sources_root = Path(sources_root)
    ini_path = package / 'mod.ini'
    if not ini_path.is_file() or not sources_root.is_dir():
        return {'patched': 0, 'injected': 0}
    try:
        text = ini_path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return {'patched': 0, 'injected': 0}
    characters = set(re.findall(r'actor/(?:girl|boy)/(\w+)/', text))
    if not characters:
        return {'patched': 0, 'injected': 0}
    tables = _official_mat_tables(sources_root, characters)
    if not tables:
        return {'patched': 0, 'injected': 0}
    patched = 0
    injected = 0

    def _patch_section(match: re.Match) -> str:
        nonlocal patched, injected
        body = match.group(0)
        asset = re.search(r'(?m)^source\.asset=(\w+)', body)
        if not asset:
            return body
        official = tables.get(asset.group(1))
        if official is None:
            return body
        params = _parse_official_mat_full(official)
        inject: list[str] = []
        for kind in _INHERIT_KINDS:
            prefix = f'{kind}.'
            for name, value in params[kind].items():
                if f'{prefix}{name}=' not in body:
                    inject.append(f'{prefix}{name}={value}')
        for name, value in params['keyword'].items():
            if f'keyword.{name}=' not in body:
                inject.append(f'keyword.{name}={value}')
        if not inject:
            return body
        patched += 1
        injected += len(inject)
        lines = body.rstrip(chr(10)).splitlines()
        lines.extend(inject)
        return chr(10).join(lines) + chr(10)

    out = re.sub(r'\[Material[^\]]+\](?:[^\[]|\[(?![A-Za-z]))+', _patch_section, text)
    if patched:
        ini_path.write_text(out, encoding='utf-8')
    return {'patched': patched, 'injected': injected}


def inherit_official_transparency(package: Path, sources_root: Path) -> dict:
    """Copy transparency params from official donor materials into overrides.

    The runtime merges material overrides sparsely, but shader keywords such as
    ``_ALPHABLEND_ON`` do not reliably survive the merge in either the runtime
    or the offline viewer: sleeves meant to use the official translucent cloth
    (``_SurfaceType=1``) fall back to alpha-clip/opaque shading and only look
    translucent at grazing mip levels.  For every ``[Material*]`` section whose
    ``source.asset`` resolves to an official transparent material, copy the
    transparency floats and the alpha-blend keyword explicitly when absent.
    """
    package = Path(package)
    sources_root = Path(sources_root)
    ini_path = package / 'mod.ini'
    if not ini_path.is_file() or not sources_root.is_dir():
        return {'patched': 0}
    try:
        text = ini_path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return {'patched': 0}
    characters = set(re.findall(r'actor/(?:girl|boy)/(\w+)/', text))
    if not characters:
        return {'patched': 0}
    tables = _official_mat_tables(sources_root, characters)
    if not tables:
        return {'patched': 0}
    patched = 0

    def _patch_section(match: re.Match) -> str:
        nonlocal patched
        body = match.group(0)
        asset = re.search(r'(?m)^source\.asset=(\w+)', body)
        if not asset:
            return body
        official = tables.get(asset.group(1))
        if official is None:
            return body
        params = _parse_official_mat_params(official)
        if params.get('_SurfaceType') != '1':
            return body
        inject: list[str] = []
        for key, value in params.items():
            if f'float.{key}=' not in body:
                inject.append(f'float.{key}={value}')
        if 'keyword._ALPHABLEND_ON' not in body:
            inject.append('keyword._ALPHABLEND_ON=1')
        if not inject:
            return body
        patched += 1
        lines = body.rstrip('\n').splitlines()
        lines.extend(inject)
        return '\n'.join(lines) + '\n'

    out = re.sub(r'\[Material[^\]]+\](?:[^\[]|\[(?![A-Za-z]))+', _patch_section, text)
    if patched:
        ini_path.write_text(out, encoding='utf-8')
    return {'patched': patched}
