"""EFMIv1 shape-key support: continuous sliders driven by float variables.

The EFMIv1 framework applies GPU shape keys from three per-component buffers
(``ShapeKeyBatchConfigs`` / ``ShapeKeyVertexIds`` / ``ShapeKeyVertexOffsets``)
and the mod selects the value slot per draw with::

    $component_id = 3
    $shapekey_id = 0
    $shapekey_value = $Boobsize
    run = CommandListSetShapeKey

EFF has no GPU skinning shader pass, so the same morphs are exported as ordinary
shape channels bound to a ``[Parameter]`` slider (``ui.type=slider``).

Buffer layout (EFMIv1 ``ShapeKeyLoader.hlsl``):
    configs: uint4 records; [0]=quantization scales, [1]=dequantization scales,
             then one batch per 33 records: 1 vertex-offset record + 32 records of
             four shape-slot start offsets (128 slots).
    ids:     flat R32_UINT vertex indices of the packed shapekeyed vertex stream.
    offsets: flat R16_FLOAT deltas, three per entry (x, y, z) at weight 1.0.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import numpy as np

_REF_RE = re.compile(r'^(?:ref|res|reference)\s+', re.IGNORECASE)
_INT_ASSIGN_RE = re.compile(r'^\$component_id\s*=\s*(\d+)\s*$', re.IGNORECASE)
_SHAPE_ID_ASSIGN_RE = re.compile(r'^\$shapekey_id\s*=\s*(\d+)\s*$', re.IGNORECASE)
_SHAPE_VALUE_ASSIGN_RE = re.compile(r'^\$shapekey_value\s*=\s*(.+?)\s*$', re.IGNORECASE)
_SET_SHAPE_RE = re.compile(
    r'^run\s*=\s*CommandList\\?EFMIv1?\\SetShapeKey\s*$', re.IGNORECASE
)
_SET_SHAPE_TAIL_RE = re.compile(r'setshapekey\b', re.IGNORECASE)

__all__ = [
    'collect_shape_key_controls',
    'efmi_v1_draw_shapes',
    'read_shape_key_delta',
]


def collect_shape_key_controls(sections) -> dict[int, dict[int, str]]:
    """Map ``component_id`` -> ``shapekey_id`` -> driving float variable."""
    controls: dict[int, dict[int, str]] = {}
    for section in sections:
        component_id: int | None = None
        shape_id: int | None = None
        value: str = ''
        for raw in getattr(section, 'lines', ()) or ():
            line = raw.partition(';')[0].strip()
            if not line:
                continue
            match = _INT_ASSIGN_RE.match(line)
            if match:
                component_id = int(match.group(1))
                continue
            match = _SHAPE_ID_ASSIGN_RE.match(line)
            if match:
                shape_id = int(match.group(1))
                continue
            match = _SHAPE_VALUE_ASSIGN_RE.match(line)
            if match:
                value = match.group(1).strip()
                continue
            if not (_SET_SHAPE_RE.match(line) or _SET_SHAPE_TAIL_RE.search(line)):
                continue
            variable = ''
            literal = value.lstrip('$')
            if value.startswith('$'):
                variable = value
            if component_id is None or shape_id is None or not variable:
                continue
            controls.setdefault(component_id, {})[shape_id] = variable
    return controls


def _shape_buffers(meshes_dir: Path, component_id: int) -> tuple[bytes, np.ndarray, np.ndarray] | None:
    prefix = meshes_dir / f'Component{component_id}_ShapeKey'
    try:
        configs = Path(f'{prefix}BatchConfigs.buf').read_bytes()
        ids = np.frombuffer(Path(f'{prefix}VertexIds.buf').read_bytes(), dtype='<u4')
        offsets = np.frombuffer(
            Path(f'{prefix}VertexOffsets.buf').read_bytes(), dtype='<f2'
        )
    except OSError:
        return None
    if len(configs) < 35 * 16 or ids.size == 0 or offsets.size == 0:
        return None
    return configs, ids, offsets


def read_shape_key_delta(
    meshes_dir: Path, component_id: int, shape_id: int
) -> np.ndarray | None:
    """Return a dense ``(vertex_count, 3)`` delta array for one shape slot."""
    buffers = _shape_buffers(Path(meshes_dir), component_id)
    if buffers is None:
        return None
    configs, ids, offsets = buffers
    records = len(configs) // 16
    batch_count = max(0, (records - 2) // 33)
    for batch in range(batch_count):
        base = (2 + batch * 33) * 16
        vertex_offset = int(np.frombuffer(configs, dtype='<u4', count=1, offset=base)[0])
        table = np.frombuffer(
            configs, dtype='<u4', count=128, offset=base + 16
        ).astype(np.int64)
        if shape_id + 1 >= len(table):
            continue
        start, end = int(table[shape_id]), int(table[shape_id + 1])
        if end <= start:
            continue
        first = vertex_offset + start
        last = vertex_offset + end
        if last * 3 > offsets.size or last > ids.size:
            continue
        vertex_ids = ids[first:last].astype(np.int64)
        delta = offsets[first * 3:last * 3].astype(np.float32).reshape(-1, 3)
        if vertex_ids.size == 0:
            continue
        dense = np.zeros((int(vertex_ids.max()) + 1, 3), dtype=np.float32)
        dense[vertex_ids] = delta
        return dense
    return None


def efmi_v1_draw_shapes(mod_root: Path, parsed: Any):
    """Yield ``(vb0_path, (key_name, variable, dense_delta))`` for export."""
    mod_root = Path(mod_root)
    sections = getattr(parsed, 'all_sections', None) or getattr(parsed, 'sections', ())
    controls = collect_shape_key_controls(sections)
    if not controls:
        return
    meshes_dir = mod_root / 'Meshes'
    for component_id, shapes in sorted(controls.items()):
        component = (getattr(parsed, 'components', {}) or {}).get(component_id)
        if component is None:
            continue
        vb0 = (getattr(component, 'resources', {}) or {}).get('vb0')
        resource = (getattr(parsed, 'resources', {}) or {}).get(vb0) if vb0 else None
        if resource is None or not resource.normalized_filename:
            continue
        base = (mod_root / resource.normalized_filename).resolve()
        for shape_id, variable in sorted(shapes.items()):
            dense = read_shape_key_delta(meshes_dir, component_id, shape_id)
            if dense is None or dense.size == 0:
                continue
            name = f'{variable.lstrip("$")}_{component_id}_{shape_id}'
            yield base, (name, variable, dense,)
