"""Extract billboard emitters and their embedded image from the potential manifest."""
from __future__ import annotations

import json
from pathlib import Path
import re
import struct

from studio.paths import Work
from studio.viewer.warfarin_clips import (
    fetch_and_cache_data_json,
    http_get,
    load_catalog,
    resolve_character_key,
    write_cached,
)


def potential_emitters(data_root: Path, character: str) -> tuple[list[dict], Path | None]:
    cache = data_root / Work.WARFARIN
    catalog, version = load_catalog(cache)
    key = resolve_character_key(character, catalog.get('models', {}))
    source = catalog.get('models', {}).get(key, {}).get('potential')
    if not source or not key:
        return [], None
    directory = cache / key / 'potential'
    manifest = fetch_and_cache_data_json(directory / 'manifest.json', source, version, cache) or {}
    menu = manifest.get('menu') or {}
    emitters = []
    for item in menu.get('items', []):
        fx = menu.get('effects', {}).get(item.get('effect'), {})
        model, particles = fx.get('model', ''), fx.get('particles', '')
        if (
            not re.fullmatch(r'[0-9a-f]+\.bin', model)
            or not re.fullmatch(r'[0-9a-f]+\.json', particles)
        ):
            continue
        particle_data = (
            fetch_and_cache_data_json(directory / particles, particles, version, cache) or {}
        )
        dest = directory / model
        if not dest.is_file():
            write_cached(
                dest,
                http_get(f'https://assets.warfarin.wiki/studio/{version}/effects/{model}'),
            )
        raw = dest.read_bytes()
        n = struct.unpack_from('<I', raw, 12)[0]
        gltf = json.loads(raw[20 : 20 + n])
        images = [im for im in gltf.get('images', []) if 'bufferView' in im]
        image = next(
            (im for im in images if 'star' in im.get('name', '').lower()),
            images[-1] if images else None,
        )
        sprite = None
        if image:
            view = gltf['bufferViews'][image['bufferView']]
            offset = 28 + n + view.get('byteOffset', 0)
            sprite = model[:-4] + '.webp'
            if not (directory / sprite).exists():
                write_cached(directory / sprite, raw[offset : offset + view['byteLength']])
        for sys_entry in particle_data.get('systems', []):
            node = gltf['nodes'][sys_entry['node']]
            mods = sys_entry.get('modules', {})
            init = sys_entry.get('initial', {})
            life = init.get('Q3n9', {})
            emitters.append(
                {
                    'mount': item.get('mountPoint'),
                    'position': node.get('translation', [0, 0, 0]),
                    'rotation': node.get('rotation', [0, 0, 0, 1]),
                    'rate': mods.get('Q334', {}).get('Qrse', {}).get('c', 1),
                    'lifetime': [
                        life.get('min', life.get('c', 1)),
                        life.get('max', life.get('c', 1)),
                    ],
                    'radius': mods.get('Q3ft', {}).get('radius', {}).get('value', 0.05),
                    'size': init.get('Q9ld', {}).get('min', 0.01),
                    'sprite': sprite,
                    'alpha': mods.get('Q57w', {}).get('gradient', {}).get('max', {}).get('a', []),
                    'scale': mods.get('Qt08', {}).get('curve', {}),
                }
            )
    return emitters, directory
