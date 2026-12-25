"""Compute passes that rewrite a vertex buffer with shape data no extractor claims.

The shape extractors (``deformers.scan_linear_shape_keys``,
``packed_shapes.packed_draw_shapes`` / ``interpolated_draw_shapes`` and
``efmi_v1_shapes.efmi_v1_draw_shapes``) each recognise one binding signature
and stay silent on every other one.  A mod whose morph compute shader uses a
signature of its own therefore loses its shape channels without a word in any
report. This module identifies unconverted INI passes. Dense, packed and interpolated morphs
require a verified HLSL layout; a matching slot signature alone is insufficient.

A pass is *unclaimed* when it dispatches a ``.hlsl`` compute shader that
writes a vertex buffer (a ``cs-uN`` slot bound to a ``bind_flags`` carrying
``vertex_buffer``), reads at least one buffer that is not a vertex buffer of
its own (so a pass that only rewrites indices, blend weights or bone data is
not taken for a morph), and no extractor claims its section.
"""
from __future__ import annotations

import re
from typing import Any

from studio.pipeline.efmi.deformers import LINEAR_SHADER_TOKENS
from studio.pipeline.efmi.dense_morphs import DenseMorphPass, dispatch_bindings, scan_dense_morphs
from studio.pipeline.efmi.indexed_shapes import IndexedShape
from studio.pipeline.efmi.interpolated_morphs import interpolated_pass
from studio.pipeline.efmi.packed_shapes import packed_pass

__all__ = ['unclaimed_shape_passes']


_CS_KEY_RE = re.compile(r'cs-[tu](\d+)$', re.I)
_REF_PREFIX_RE = re.compile(r'^(?:copy|ref|res|reference)\s+', re.I)
_CS_ASSIGN_RE = re.compile(r'^cs\s*=', re.I)


def _resource_name(value: str) -> str:
    return _REF_PREFIX_RE.sub('', value).strip()

def _resource_flags(sections: list[Any]) -> dict[str, str]:
    """Return ``{resource name: bind_flags}`` as declared in the INI.

    ``ResourceDef`` keeps only the fields the extractors decode, so the
    ``bind_flags`` line is read from the ``[Resource*]`` sections themselves.
    """
    return {
        section.name: next(
            (value for key, value in section.kv.items() if key.casefold() == 'bind_flags'),
            '',
        )
        for section in sections
        if section.name.startswith('Resource')
    }


def _linear_shader(section: Any) -> str:
    """The shader path ``scan_linear_shape_keys`` tests: the first ``cs =`` line
    of the whole section, wherever it stands, lower-cased."""
    for raw in section.lines:
        line = raw.partition(';')[0].strip()
        if _CS_ASSIGN_RE.match(line):
            return line.partition('=')[2].strip().lower().replace('\\', '/')
    return ''


def _claimed_by_linear(section: Any) -> bool:
    folded = _linear_shader(section)
    return any(token in folded for token in LINEAR_SHADER_TOKENS)


def _writes_vertex_buffer(binds: dict[str, str], flags: dict[str, str]) -> bool:
    for key, value in binds.items():
        if not (_CS_KEY_RE.fullmatch(key) and key[3] == 'u'):
            continue
        if 'vertex_buffer' in (flags.get(_resource_name(value)) or '').lower():
            return True
    return False


def _reads_shape_data(binds: dict[str, str], resources: dict[str, Any]) -> bool:
    """A bound input that is a file-backed float buffer: a morph delta stream.

    Vertex buffers themselves are ``R32_UINT`` (packed position and normal); the
    base vertex buffer is bound as input too and is not by itself evidence of a
    morph.  What distinguishes a morph stream is a float buffer the pass does
    not itself overwrite.
    """
    outputs = {
        _resource_name(value) for key, value in binds.items()
        if _CS_KEY_RE.fullmatch(key) and key[3] == 'u'
    }
    for key, value in binds.items():
        if not (_CS_KEY_RE.fullmatch(key) and key[3] == 't'):
            continue
        name = _resource_name(value)
        if name in outputs:
            continue
        resource = resources.get(name)
        if (
            resource is not None
            and resource.normalized_filename
            and 'FLOAT' in (resource.format or '').upper()
        ):
            return True
    return False


def unclaimed_shape_passes(
    sections: list[Any], resources: dict[str, Any], *, dense_morphs: list[DenseMorphPass] | None = None,
    indexed_shapes: tuple[IndexedShape, ...] | list[IndexedShape] = (),
) -> list[dict[str, str]]:
    """Return one record per compute pass that morphs a vertex buffer and is converted by nothing.

    Each record names the INI and section, the shader, and the buffers the
    pass reads and overwrites, so the report line can be followed to its
    source without opening the parser.
    """
    if dense_morphs is None:
        dense_morphs = scan_dense_morphs(sections, resources)
    claimed = {id(item.section) for item in dense_morphs}
    claimed.update(id(item.section) for item in indexed_shapes)
    flags = _resource_flags(sections)
    found: list[dict[str, str]] = []
    for section in sections:
        if not section.name.lower().startswith('customshader'):
            continue
        if id(section) in claimed:
            continue
        binds = dispatch_bindings(section)
        shader = (binds.get('cs') or '').strip()
        if not shader.lower().endswith('.hlsl'):
            continue
        if (_claimed_by_linear(section)
                or (section.source_ini and packed_pass(section.source_ini.parent, section, resources))
                or (section.source_ini and interpolated_pass(section.source_ini.parent, section, resources))):
            continue
        if not _writes_vertex_buffer(binds, flags):
            continue
        if not _reads_shape_data(binds, resources):
            continue
        ini = section.source_ini.name if section.source_ini else ''
        where = f'{ini}:{section.name}' if ini else section.name
        reads = sorted(
            resources[_resource_name(value)].normalized_filename
            for key, value in binds.items()
            if _CS_KEY_RE.fullmatch(key) and key[3] == 't'
            and resources.get(_resource_name(value)) is not None
            and resources[_resource_name(value)].normalized_filename
        )
        writes = sorted(
            resources[_resource_name(value)].name
            for key, value in binds.items()
            if _CS_KEY_RE.fullmatch(key) and key[3] == 'u'
            and resources.get(_resource_name(value)) is not None
        )
        found.append({
            'file': ini,
            'section': section.name,
            'shader': shader,
            'where': where,
            'reads': ', '.join(reads),
            'writes': ', '.join(writes),
        })
    return found
