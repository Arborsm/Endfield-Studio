"""Evidence for possible BaseMap alpha rejection, independent of switch visibility."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from studio.core.effres import read_material_resource


def material_values(path: Path) -> dict[str, str]:
    try:
        text = read_material_resource(path).effmat_text
    except (ValueError, OSError):
        return {}
    return {k.strip(): v.strip() for line in text.splitlines()
            if '=' in line and not line.startswith((';', '#'))
            for k, v in [line.split('=', 1)]}


def alpha_settings(values):
    try:
        return {
            'enabled': float(values['float._EnableAlphaTest']) > 0.5,
            'threshold': float(values.get('float._AlphaClipThreshold', '0.5')),
        }
    except (KeyError, ValueError):
        return None


def alpha_samples(path: Path, points, threshold: float):
    """Point samples, not a shader simulation. Ignore UVs requiring unknown wrapping."""
    if points is None or not len(points) or not 0 <= threshold <= 1:
        return None
    points = points[((points >= 0) & (points <= 1)).all(axis=1)]
    if not len(points):
        return None
    try:
        from PIL import Image
    except ImportError:
        return None
    try:
        with Image.open(path, formats=('DDS', 'PNG', 'TGA')) as image:
            if image.width * image.height > 4096**2 or 'A' not in image.getbands():
                return None
            x, y = np.minimum((points * image.size).astype(int), np.array(image.size) - 1).T
            samples = np.asarray(image.getchannel('A'))[y, x]
    except (Image.DecompressionBombError, OSError, ValueError, NotImplementedError):
        return None
    return {'samples': len(samples), 'below': int(np.count_nonzero(samples < threshold * 255)),
            'min_u8': int(samples.min()), 'max_u8': int(samples.max())}


def official_materials(source):
    if not source:
        return {}
    return {p.stem.casefold(): p for p in (source / 'materials').glob('*.mat')}


def check_alpha_visibility(pkg_dir, export, source):
    """Resolve the final Part → material → BaseMap, including inherited cutout settings."""
    official = official_materials(source)
    sections = export['ini']['sections']
    meshes = {m['part']: m for m in export['meshes'] if m.get('uv0') is not None}
    rows = []
    root = pkg_dir.resolve()
    for part in export['parts']:
        mesh = meshes.get(part['part'])
        section = sections.get(part['material'], {})
        texture = sections.get(section.get('texture._BaseMap'), {}).get('dds')
        if not texture or not section.get('path') or not mesh:
            continue
        mat = (root / section['path']).resolve()
        image = (root / texture).resolve()
        if not mat.is_relative_to(root) or not image.is_relative_to(root):
            continue
        props = material_values(mat)
        donor = official.get(Path(props.get('source', '')).stem.casefold())
        if donor and props.get('overrides') == 'true':
            props = material_values(donor) | props
        settings = alpha_settings(props)
        if not settings or not settings['enabled']:
            continue
        indices = mesh['indices']
        uv = mesh['uv0']
        if not indices.size or indices.size % 3 or indices.min() < 0 or indices.max() >= len(uv):
            continue
        triangles = indices.reshape(-1, 3)
        points = uv[triangles[::(len(triangles) + 4095) // 4096]].mean(axis=1)
        sample = alpha_samples(image, points, settings['threshold'])
        if sample:
            rows.append({'part': part['part'], 'material': part['material'], 'texture': image.name,
                         'threshold': settings['threshold'], **sample})
    risks = [row for row in rows if row['below'] >= .98 * row['samples']]
    return {'status': 'warn' if risks else 'ok' if rows else 'skip',
            'sampled_parts': len(rows), 'near_total_clip': risks[:24]}
