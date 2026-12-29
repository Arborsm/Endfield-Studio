"""Explicit material selection against local official EFF sources."""
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from studio.core.official_sources import iter_official_source_dirs
from studio.pipeline.efmi.ini_parser import parse_ini
from studio.textures.manifest import child, identifier, render


def slots(data, target):
    for package in iter_official_source_dirs(data):
        ini = package/'mod.ini'
        if not ini.is_file() or target.casefold() not in ini.read_text('utf-8-sig', errors='replace').casefold():
            continue
        sections = parse_ini(ini)[1]
        textures = {s.name: s.kv['path'] for s in sections if s.name.startswith('Texture')
                    and s.kv.get('source', '').casefold() == target.casefold() and 'path' in s.kv}
        for section in sections:
            if not section.name.startswith('Material') or 'path' not in section.kv:
                continue
            mat = child(package, section.kv['path'])
            if not mat.is_file():
                continue
            for line in mat.read_text('utf-8-sig', errors='replace').splitlines():
                key, _, value = line.partition('=')
                if key.startswith('texture.') and value.strip() in textures:
                    yield package, dict(model=package.name, material=mat.stem, slot=key[8:].strip(),
                                        texture=resources_path(textures[value.strip()]))


def resources_path(value):
    return value.replace('\\', '/')


def export_material(data, root, target, selection, frame, output):
    matches = [(package, slot) for package, slot in slots(data, target) if slot == selection]
    if len(matches) != 1:
        raise ValueError('Select an unambiguous official material slot')
    package, slot = matches[0]
    source = child(package, slot['texture'])
    if source.suffix.lower() != '.png':
        raise ValueError('Expected an official PNG texture')
    dest = output/(identifier(root.name)+'-eff')
    if dest.exists() or output.resolve().is_relative_to(package.resolve()):
        raise FileExistsError(dest)
    for item in package.rglob('*'):
        if item.is_symlink() or item.is_junction():
            raise ValueError('Linked official source')
    with TemporaryDirectory(dir=output) as tmp:
        stage = Path(tmp)/'model'
        shutil.copytree(package, stage, ignore=shutil.ignore_patterns('.eff-source-info.json'))
        size = render(source).size
        image = render(child(root, frame['source']), size, frame.get('fit','contain'), frame.get('region'))
        image.save(child(stage, slot['texture']))
        stage.rename(dest)
    return dict(path=str(dest), **slot)
