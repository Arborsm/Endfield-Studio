"""Screen static attribute maps at sampled UV0 triangle centers during diagnosis."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from studio.pipeline.efmi.buffers import decode_indices, decode_texcoords
from studio.pipeline.efmi.resources import resource_path


def _local(root, resource):
    path = resource_path(root, resource).resolve()
    if not path.is_relative_to(root) or not path.is_file() or path.stat().st_size > (96 << 20):
        raise ValueError('unsupported diagnostic resource')
    return path


def _centers(root, resources, comp, draw):
    names = {**comp.resources, **draw.resources}
    ib, vb = resources[names['ib']], resources[names['vb1']]
    if (vb.stride or 8) < 8:
        return None
    indices = decode_indices(_local(root, ib), ib)
    end = draw.first + draw.count
    if draw.first < 0 or end > len(indices) or draw.count < 3 or draw.count % 3:
        return None
    triangles = indices[draw.first:end].reshape(-1, 3)
    layout = getattr(vb, 'layout', None)
    uv, _ = decode_texcoords(_local(root, vb), vb.stride or 8,
                             **({'layout': layout} if layout is not None else {}))
    stride = (len(triangles) + 511) // 512
    sample = triangles[::stride]
    points = uv[sample].mean(axis=1)
    return points[((points >= 0) & (points <= 1)).all(axis=1)]


def stripe_evidence(pixels, points):
    """Measure repeated transitions along either axis near distinct UV samples."""
    h, w = pixels.shape[:2]
    if min(h, w) < 32 or points is None or not len(points):
        return []
    origins = np.clip((points * (w, h)).astype(int) - 16, 0, (w - 32, h - 32))
    origins = np.unique(origins, axis=0)
    windows = np.stack([pixels[y:y + 32, x:x + 32] for x, y in origins]).astype(np.int16)
    result = []
    for direction, axis in [('horizontal', 1), ('vertical', 2)]:
        steps = np.abs(np.diff(windows, axis=axis)).mean(axis=3 - axis)
        across = steps.mean(axis=1)
        along = np.abs(np.diff(windows, axis=3 - axis)).mean(axis=(1, 2))
        hits = (across >= 8) & (across >= 4 * along) & ((steps >= 6).sum(axis=1) >= 12)
        for i, channel in enumerate('RGBA'):
            matched = hits[:, i]
            count = int(matched.sum())
            if count < max(2, len(origins) * .05):
                continue
            result.append(dict(channel=channel, direction=direction, matches=count, samples=len(origins),
                               mean_u8=round(float(windows[matched, :, :, i].mean())),
                               across=round(float(across[matched, i].mean()), 2),
                               along=round(float(along[matched, i].mean()), 2)))
    return result


def _inspect(path: Path):
    from PIL import Image
    with Image.open(path, formats=('DDS', 'PNG', 'TGA')) as image:
        if image.width * image.height <= 4096**2:
            return np.asarray(image.convert('RGBA'))
    return None


def mor_candidates(root: Path, parsed: Any) -> list[dict[str, Any]]:
    grouped = {}
    for cid, comp in parsed.components.items():
        for idx, draw in enumerate(comp.draws):
            name = draw.texture_refs.get('LightMap')
            if not draw.mesh_name or not name or name not in parsed.resources:
                continue
            if any('LightMap' in arm for arm in draw.color_bindings.values()):
                continue
            grouped.setdefault(name, []).append((cid, idx, comp, draw))
    found = []
    budget = 64
    for name, draws in list(grouped.items())[:8]:
        try:
            pixels = _inspect(_local(root, parsed.resources[name]))
        except Exception:
            # A malformed optional image must not block INI diagnosis.
            continue
        if pixels is None:
            continue
        for cid, idx, comp, draw in draws:
            if budget == 0:
                return found
            budget -= 1
            try:
                points = _centers(root, parsed.resources, comp, draw)
            except (KeyError, IndexError, OSError, ValueError, RuntimeError):
                continue
            for evidence in stripe_evidence(pixels, points):
                found.append({
                    'uv0_windows': evidence,
                    'material_decision': {
                        'component': cid, 'source_index': idx,
                        'lightmap_channel': {'mesh_name': draw.mesh_name, 'resource': name,
                                             'channel': evidence['channel'], 'value': evidence['mean_u8']},
                    },
                })
                if len(found) == 12:
                    return found
    return found
