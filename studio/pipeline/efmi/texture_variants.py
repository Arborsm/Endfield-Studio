"""Turn EFMI texture-resource selectors into EFF material/part variants.

Some EFMI mods bind a whole texture per key-swap value:

    [TextureOverride_Texture2]
    hash = 7b37ece8
    if $acc == 0
    this = Resource_Texture2
    elif $acc == 1
    this = Resource_Texture2_2
    ...
    endif

EFF has no global texture replacement, so the equivalent is: one material
clone (and one Part clone) per selector value, gated by the exported switch.
The texture selectors are resolved before the Blender export
(``texture_hash.resolve_texture_sections``); this module edits the finished
``mod.ini`` because the Blender-side material override path only carries one
image per property.
"""
from __future__ import annotations

import base64
import hashlib
import re
import shutil
import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path

from studio.core.effkeys import validate_eff_key
from studio.pipeline.efmi.keymap import normalize_key_token, split_key_chord

_ENVELOPE = struct.Struct('<16sIIQQ32s')
_ENVELOPE_MAGIC = b'EFF_AUTHOR_FILE3'
_ENVELOPE_VERSION = 3
_KIND_MATERIAL = 2
_MATERIAL_MARKER = 'EFF_AUTHOR_MATERIAL_EDITS/1'

RESERVED_KEYS = {
    'F9', 'F10', 'F11', 'F12', 'INSERT', 'INS', 'HOME', 'END', 'ESCAPE', 'ESC',
    'PRINTSCREEN', 'ALT+F4',
}
FALLBACK_KEYS = (
    [f'CTRL+SHIFT+{i}' for i in range(1, 10)]
    + [f'CTRL+ALT+{i}' for i in range(1, 10)]
    + [f'CTRL+SHIFT+{c}' for c in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ']
    + [f'CTRL+ALT+{c}' for c in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ']
    + [f'ALT+{i}' for i in range(1, 10)]
    + [f'F{i}' for i in range(4, 9)]
)


@dataclass
class Section:
    name: str
    lines: list[str] = field(default_factory=list)


def _read_sections(path: Path) -> tuple[list[str], list[Section]]:
    header: list[str] = []
    sections: list[Section] = []
    current: Section | None = None
    for raw in path.read_text(encoding='utf-8-sig').splitlines():
        match = re.fullmatch(r'\[([^\]]+)\]', raw.strip())
        if match:
            current = Section(match.group(1))
            sections.append(current)
        elif current is None:
            header.append(raw)
        else:
            current.lines.append(raw)
    return header, sections


def _write_sections(path: Path, header: list[str], sections: list[Section]) -> None:
    out = list(header)
    for section in sections:
        out.append(f'[{section.name}]')
        out.extend(section.lines)
    text = '\n'.join(out).rstrip('\n') + '\n'
    # Binary write: text mode would translate LF to CRLF on Windows and leak a
    # stray CR into every ``label=`` value that the in-game panel renders.
    path.write_bytes(text.encode('utf-8'))


def _section(sections: list[Section], name: str) -> Section | None:
    for section in sections:
        if section.name == name:
            return section
    return None


def _kv(section: Section, key: str) -> str | None:
    for line in section.lines:
        match = re.fullmatch(re.escape(key) + r'\s*=\s*(.*)', line.strip())
        if match:
            return match.group(1).strip()
    return None


def _set_kv(section: Section, key: str, value: str) -> None:
    pattern = re.compile(r'^' + re.escape(key) + r'\s*=')
    for index, line in enumerate(section.lines):
        if pattern.match(line.strip()):
            section.lines[index] = f'{key}={value}'
            return
    section.lines.append(f'{key}={value}')


def _official_texture_sources(package: Path) -> dict[str, dict[str, str]]:
    """Map official Texture section -> its game logical source + sampling."""
    result: dict[str, dict[str, str]] = {}
    ini = package / 'mod.ini'
    if not ini.is_file():
        return result
    try:
        _header, sections = _read_sections(ini)
    except OSError:
        return result
    for section in sections:
        if not section.name.startswith('Texture'):
            continue
        source = _kv(section, 'source') or _kv(section, 'source.path')
        asset = _kv(section, 'name') or _kv(section, 'source.asset')
        if not source or not asset:
            continue
        result[section.name] = {
            'source': source, 'asset': asset,
            'linear': _kv(section, 'linear') or 'false',
            'filter': _kv(section, 'filter') or '1',
            'wrap': _kv(section, 'wrap') or '0',
            'aniso': _kv(section, 'aniso') or '1',
            'mip_bias': _kv(section, 'mip_bias') or '0.0',
        }
    return result


def _official_material_textures(package: Path) -> dict[str, dict[str, str]]:
    """material name -> {texture property: texture section}"""
    result: dict[str, dict[str, str]] = {}
    materials = package / 'materials'
    if not materials.is_dir():
        return result
    for path in sorted(materials.glob('*.mat')):
        name = ''
        props: dict[str, str] = {}
        try:
            text = path.read_text(encoding='utf-8-sig')
        except OSError:
            continue
        for line in text.splitlines():
            if line.startswith('name='):
                name = line.split('=', 1)[1].strip()
            elif line.startswith('texture.') and '=' in line:
                prop, value = line.split('=', 1)
                props[prop.strip()] = value.strip()
        if name:
            result[name] = props
    return result


def _section_asset(section_name: str) -> str:
    """``TextureT_actor_azrila_cloth_01_D_4`` -> ``T_actor_azrila_cloth_01_D``."""
    asset = section_name[7:] if section_name.lower().startswith('texture') else section_name
    return re.sub(r'_\d+$', '', asset)


def _sanitize(text: str) -> str:
    cleaned = re.sub(r'[^A-Za-z0-9_]+', '_', text).strip('_')
    return cleaned or 'Variant'


def _unique_name(base: str, used: set[str], limit: int = 60) -> str:
    """Truncate to ``limit`` characters and disambiguate against ``used``."""
    candidate = base[:limit]
    serial = 2
    while candidate in used:
        suffix = f'__{serial}'
        candidate = base[:limit - len(suffix)] + suffix
        serial += 1
    used.add(candidate)
    return candidate


def _read_material_envelope(data: bytes) -> tuple[list[str], bytes] | None:
    """Decode the EFF author envelope of a ``materials/*.effres`` file.

    Returns the five metadata strings (marker, id, file, source.path,
    source.asset) and the raw EFFMAT payload.  The stored payload hash is
    verified so a corrupt or foreign file is never copied.
    """
    if len(data) < _ENVELOPE.size:
        return None
    magic, version, kind, meta_len, payload_len, digest = _ENVELOPE.unpack_from(data, 0)
    if (magic != _ENVELOPE_MAGIC or version != _ENVELOPE_VERSION or kind != _KIND_MATERIAL
            or meta_len + payload_len + _ENVELOPE.size != len(data)):
        return None
    meta = data[_ENVELOPE.size:_ENVELOPE.size + meta_len]
    payload = data[_ENVELOPE.size + meta_len:_ENVELOPE.size + meta_len + payload_len]
    if hashlib.sha256(meta).digest() != digest:
        return None
    values: list[str] = []
    pos = 0
    for _ in range(5):
        if pos + 8 > len(meta):
            return None
        size = struct.unpack_from('<Q', meta, pos)[0]
        pos += 8
        if size > len(meta) - pos:
            return None
        values.append(meta[pos:pos + size].decode('utf-8', 'replace'))
        pos += size
    if pos + 8 > len(meta) or values[0] != _MATERIAL_MARKER:
        return None
    author_bytes = struct.unpack_from('<Q', meta, pos)[0]
    pos += 8
    if pos + 8 > len(meta):
        return None
    size = struct.unpack_from('<Q', meta, pos)[0]
    pos += 8
    if size != 64 or size > len(meta) - pos:
        return None
    stored_hash = meta[pos:pos + size].decode('ascii', 'replace')
    if author_bytes != len(payload) or stored_hash.upper() != hashlib.sha256(payload).hexdigest().upper():
        return None
    return values, payload


def _build_material_envelope(values: list[str], payload: bytes) -> bytes:
    meta = bytearray()

    def push_string(text: str) -> None:
        raw = text.encode('utf-8')
        meta.extend(struct.pack('<Q', len(raw)))
        meta.extend(raw)

    for value in values[:5]:
        push_string(value)
    # ``authorBytes`` sits between source.asset and the payload hash.
    meta.extend(struct.pack('<Q', len(payload)))
    push_string(hashlib.sha256(payload).hexdigest().upper())
    header = _ENVELOPE.pack(_ENVELOPE_MAGIC, _ENVELOPE_VERSION, _KIND_MATERIAL,
                            len(meta), len(payload), hashlib.sha256(meta).digest())
    return header + bytes(meta) + payload


def _material_clone_file(package: Path, clone_name: str, section: Section) -> str | None:
    """Give an INI Material clone its own ``materials/*.effres`` resource.

    EFF validates the resource's embedded Material id against the INI section
    name (``OpenMaterial``: ``described.id == declaration.id``).  Cloning a
    Material section but reusing the original file therefore fails with
    ``author Material edit metadata differs from mod.ini``; the prefab group is
    then left on the original game model.  A per-clone copy keeps the payload
    byte-identical but rewrites id/file/source metadata to the clone.
    """
    rel = _kv(section, 'path') or ''
    if not rel.lower().startswith('materials/'):
        return None
    source = package / rel
    if not source.is_file():
        return None
    decoded = _read_material_envelope(source.read_bytes())
    if decoded is None:
        return None
    values, payload = decoded
    if values[1] == clone_name:
        return rel
    source_path = _kv(section, 'source.path') or values[3]
    source_asset = _kv(section, 'source.asset') or values[4]
    if source_path != values[3] or source_asset != values[4]:
        return None
    slug = re.sub(r'[^A-Za-z0-9_.-]+', '_', clone_name)
    clone_rel = f'materials/{slug}.effres'
    (package / clone_rel).write_bytes(_build_material_envelope(
        [_MATERIAL_MARKER, clone_name, clone_rel, values[3], values[4]], payload))
    return clone_rel


def _package_ini(package: Path) -> Path | None:
    """Return the active or disabled INI of a package."""
    for name in ('mod.ini', 'mod.ini.off'):
        path = package / name
        if path.is_file():
            return path
    return None


def repair_material_clone_files(package: Path) -> int:
    """Rewrite clone Material resources so each one carries its own id.

    Returns the number of sections repaired.  Safe to run on an installed
    package: sections whose file already names them are left untouched.  Also
    handles packages parked in ``mod_library`` with ``mod.ini.off``.
    """
    mod_ini = _package_ini(package)
    if mod_ini is None:
        return 0
    header, sections = _read_sections(mod_ini)
    repaired = 0
    for section in sections:
        if not section.name.startswith('Material') or not _kv(section, 'path'):
            continue
        rel = _kv(section, 'path') or ''
        source = package / rel
        if not source.is_file():
            continue
        decoded = _read_material_envelope(source.read_bytes())
        if decoded is None or decoded[0][1] == section.name:
            continue
        clone_rel = _material_clone_file(package, section.name, section)
        if clone_rel:
            _set_kv(section, 'path', clone_rel)
            repaired += 1
    if repaired:
        _write_sections(mod_ini, header, sections)
    return repaired


def _repair_hair_material_payload(payload: bytes) -> bytes | None:
    """Keep the brow mask that covers the back of the hair, without clipping bangs.

    The official ``_HairBrowMask`` is required for custom hair to keep its back
    coverage, but the source threshold (``0.34``) also cuts the front bangs on
    the custom UVs.  Lowering the threshold to ``0`` keeps the mask's coverage
    contribution while leaving the bangs intact.  ``_LineMap`` is not needed for
    custom hair and is dropped by the INI repair below.
    """
    try:
        text = payload.decode('utf-8')
    except UnicodeDecodeError:
        return None
    lines = text.splitlines()
    line = 'float._HairBrowMaskThreshold=0.0'
    found = False
    changed = False
    out: list[str] = []
    for raw in lines:
        if raw.strip().startswith('float._HairBrowMaskThreshold='):
            found = True
            if raw.strip() != line:
                out.append(line)
                changed = True
            else:
                out.append(raw)
            continue
        out.append(raw)
    if not found:
        insert_at = next((i + 1 for i, raw in enumerate(out)
                          if raw.strip().startswith('float._DrawUnderBrow=')), None)
        if insert_at is None:
            insert_at = next((i for i, raw in enumerate(out)
                              if raw.strip().startswith('render_queue=')), len(out))
        out.insert(insert_at, line)
        changed = True
    if not changed:
        return None
    return ('\n'.join(out) + '\n').encode('utf-8')


def _payload_has_hair_brow_mask(payload: bytes) -> bool:
    """Return True when the EFFMAT payload or its embedded import record names ``_HairBrowMask``."""
    if b'_HairBrowMask' in payload:
        return True
    for line in payload.splitlines():
        if line.startswith(b';EFF_MATERIAL_IMPORT_ZLIB='):
            encoded = line.split(b'=', 1)[1].strip()
            try:
                raw = zlib.decompress(base64.b64decode(encoded, validate=True))
            except (ValueError, zlib.error):
                continue
            if b'_HairBrowMask' in raw:
                return True
    return False


def repair_hair_materials(package: Path) -> dict[str, int]:
    """Clamp custom hair brow masks and drop the unusable ``_LineMap`` override.

    A fresh conversion binds both ``_HairBrowMask`` and ``_LineMap``.  The mask
    is what keeps the back of the hair covered, but its default threshold cuts
    the custom bangs; the line map adds nothing and can be stale.  Any hair
    material ``.effres`` carrying ``_HairBrowMask`` (in plaintext or inside an
    embedded ``;EFF_MATERIAL_IMPORT_ZLIB=`` record) inherits that mask even
    when its INI section only overrides ``_BaseMap``, ``_EmissionMap``, or
    other non-mask properties.  Non-hair materials are left unchanged.
    """
    mod_ini = _package_ini(package)
    if mod_ini is None:
        return {'sections': 0, 'materials': 0}
    header, sections = _read_sections(mod_ini)
    sections_changed = 0
    repaired_files: set[Path] = set()
    for section in sections:
        if not section.name.startswith('Material'):
            continue
        binds_mask = bool(_kv(section, 'texture._HairBrowMask'))
        if binds_mask:
            kept = [
                line
                for line in section.lines
                if not line.strip().startswith('texture._LineMap=')
            ]
            if len(kept) != len(section.lines):
                section.lines = kept
                sections_changed += 1
        rel = _kv(section, 'path') or ''
        if not rel.lower().startswith('materials/'):
            continue
        material_path = package / rel
        if material_path in repaired_files or not material_path.is_file():
            continue
        decoded = _read_material_envelope(material_path.read_bytes())
        if decoded is None:
            continue
        values, payload = decoded
        # Confirm the payload (or its embedded import snapshot) actually
        # carries _HairBrowMask before touching any material section.
        if not binds_mask and not _payload_has_hair_brow_mask(payload):
            continue
        repaired_payload = _repair_hair_material_payload(payload)
        if repaired_payload is None:
            continue
        material_path.write_bytes(_build_material_envelope(values, repaired_payload))
        repaired_files.add(material_path)
    if sections_changed:
        _write_sections(mod_ini, header, sections)
    return {'sections': sections_changed, 'materials': len(repaired_files)}


def repair_package_materials(package: Path) -> dict[str, object]:
    """Apply the post-export author-resource repairs to one package.

    Covers both Material clones that need their own ``.effres`` and custom-hair
    brow-mask thresholds.  Safe to call on an already-repaired package; used
    after export and when a library package is activated.
    """
    return {
        'clone_files': repair_material_clone_files(package),
        'hair_materials': repair_hair_materials(package),
    }


def _visible_expression(current: str, switch: str, value: int) -> str:
    term = f'(${switch} == {value})'
    current = (current or '').strip()
    if not current or current == '1':
        return term
    return f'(({current}) && {term})'


def _allocate_key(raw_key: str, used: set[str]) -> str:
    modifiers, key = split_key_chord(raw_key)
    candidate = '+'.join(modifiers + [key]) if key else ''
    valid = validate_eff_key(candidate) if candidate else None
    if valid and valid not in used and valid.upper() not in RESERVED_KEYS:
        used.add(valid)
        return valid
    for fallback in FALLBACK_KEYS:
        if fallback not in used and fallback.upper() not in RESERVED_KEYS:
            used.add(fallback)
            return fallback
    raise RuntimeError('no available EFF fallback switch key')


def apply_texture_variants(package: Path, variants: list[dict], official_package: Path,
                           mod_root: Path) -> list[dict]:
    """Clone materials/parts in ``package/mod.ini`` for every texture selector."""
    if not variants:
        return []
    mod_ini = package / 'mod.ini'
    if not mod_ini.is_file():
        return []
    header, sections = _read_sections(mod_ini)
    official = _official_material_textures(official_package)
    official_textures = _official_texture_sources(official_package)
    if not official:
        return []
    textures_dir = package / 'textures'
    textures_dir.mkdir(exist_ok=True)

    used_switches: set[str] = set()
    for section in sections:
        for line in section.lines:
            match = re.search(r'\$switch(?:_(\d+))?', line)
            if match:
                used_switches.add(match.group(1) or '1')
    numbers = [1] + [int(n) for n in used_switches if n.isdigit()]
    next_number = max(numbers) + 1
    used_keys = {str(_kv(section, 'key') or '').strip() for section in sections
                 if section.name.startswith('Key')} - {''}
    used_sections = {section.name for section in sections}
    replacements = [section for section in sections if section.name.startswith('Replace')]
    mod_section = _section(sections, 'Mod')
    script_version = str(_kv(mod_section, 'script_version') or '').strip() if mod_section else ''
    constants = _section(sections, 'Constants')
    reports: list[dict] = []

    for variant in variants:
        section_name = str(variant.get('section') or '')
        variable = str(variant.get('variable') or '')
        values = [int(v) for v in (variant.get('values') or [])]
        default = int(variant.get('default', values[0] if values else 0))
        choices = {int(k): str(v) for k, v in (variant.get('choices') or {}).items()}
        if len(values) < 2:
            continue
        affected = [(name, props) for name, props in official.items()
                    if any(value == section_name for value in props.values())]
        if not affected:
            continue
        switch = '$switch' if next_number == 1 else f'$switch_{next_number}'
        next_number += 1
        key = _allocate_key(str(variant.get('key') or ''), used_keys)
        label = variable.lstrip('$')
        # Existing materials using a candidate official material.
        candidates = {}
        for material in sections:
            if not material.name.startswith('Material') or '__' in material.name:
                continue
            asset = _kv(material, 'source.asset') or ''
            for official_name, props in affected:
                if asset == official_name:
                    prop = next((name for name, value in props.items() if value == section_name), None)
                    if prop:
                        candidates[material.name] = (prop, material)
        if not candidates:
            continue
        texture_sections: dict[int, str] = {}
        fallback_rel = str(variant.get('fallback') or '')
        for value in values:
            rel = choices.get(value)
            if not rel and value not in choices:
                # The EFMI `else` branch is the vanilla texture; expose it as its
                # own value so the selector keeps both states instead of silently
                # collapsing to a single always-on texture.
                rel = fallback_rel
            if not rel:
                continue
            source = (mod_root / rel).resolve()
            if not source.is_file():
                reports.append({'variable': variable, 'value': value, 'warning': f'missing texture {rel}'})
                continue
            target_name = f'Texture{_sanitize(Path(rel).stem)}'
            shutil.copyfile(source, textures_dir / f'{_sanitize(Path(rel).stem)}.dds')
            template = official_textures.get(section_name) or {}
            if _section(sections, target_name) is None:
                lines = [f'dds=textures/{_sanitize(Path(rel).stem)}.dds']
                if template:
                    lines += [f"source.path={template['source']}", f"source.asset={template['asset']}",
                              f"linear={template['linear']}", f"filter={template['filter']}",
                              f"wrap={template['wrap']}", f"aniso={template['aniso']}",
                              f"mip_bias={template['mip_bias']}"]
                sections.append(Section(target_name, lines))
            texture_sections[value] = target_name
        if len(texture_sections) < 2:
            # A single reachable texture is not a selector: mutating the base parts
            # here would reference a switch that never gets a KeySwitch.
            continue
        value_materials: dict[tuple[str, int], str] = {}
        for value, texture_section in sorted(texture_sections.items()):
            for material_name, (prop, material) in candidates.items():
                clone_name = _unique_name(f'{material_name}__{_sanitize(label)}{value}', used_sections, 60)
                clone = Section(clone_name, list(material.lines))
                _set_kv(clone, prop, texture_section)
                clone_rel = _material_clone_file(package, clone_name, clone)
                if clone_rel:
                    _set_kv(clone, 'path', clone_rel)
                sections.append(clone)
                value_materials[(material_name, value)] = clone_name
        # Clone parts that reference a candidate material.
        additions: dict[str, list[str]] = {}
        for part in [s for s in sections if s.name.startswith('Part')]:
            material = _kv(part, 'material') or ''
            if material not in candidates:
                continue
            original_visible = _kv(part, 'visible') or '1'
            base = next((v for v in sorted(texture_sections) if v == default), None)
            if base is None:
                base = sorted(texture_sections)[0]
            _set_kv(part, 'material', value_materials.get((material, base), material))
            _set_kv(part, 'visible', _visible_expression(original_visible, switch.lstrip('$'), base))
            for value in sorted(texture_sections):
                if value == base:
                    continue
                clone_name = _unique_name(f'{part.name}__{_sanitize(label)}{value}', used_sections, 60)
                clone = Section(clone_name, list(part.lines))
                _set_kv(clone, 'material', value_materials[(material, value)])
                _set_kv(clone, 'visible', _visible_expression(original_visible, switch.lstrip('$'), value))
                sections.append(clone)
                additions.setdefault(part.name, []).append(clone_name)
        if not additions:
            continue
        # Register the new parts on the Replace that owns the base parts.
        for replace in replacements:
            parts = _kv(replace, 'parts') or ''
            names = [item.strip() for item in parts.split(',') if item.strip()]
            extra = [name for base, clones in additions.items() if base in names for name in clones]
            if extra:
                _set_kv(replace, 'parts', ','.join(names + extra))
        # KeySwitch + Parameter (INI script v1+) or Constants (legacy).
        ordered = [default] + [value for value in sorted(texture_sections) if value != default]
        indices = [int(m.group(1)) for s in sections if s.name.startswith('KeySwitch')
                   for m in [re.fullmatch(r'KeySwitch(\d+)', s.name)] if m]
        sections.append(Section(f'KeySwitch{max(indices or [0]) + 1}', [
            f'key={key}', 'type=cycle', f'{switch}={",".join(str(v) for v in ordered)}',
            f'label={label}',
        ]))
        try:
            parameter_sections = int(script_version) >= 1
        except ValueError:
            parameter_sections = False
        if parameter_sections:
            param_name = f'Parameter_{switch.lstrip("$")}'
            if param_name in used_sections:
                suffix = 2
                while f'{param_name}_{suffix}' in used_sections:
                    suffix += 1
                param_name = f'{param_name}_{suffix}'
            used_sections.add(param_name)
            sections.append(Section(param_name, [
                f'variable={switch}',
                'type=int',
                f'default={default}',
                f'min={min(ordered)}',
                f'max={max(ordered)}',
                'persist=true',
            ]))
        else:
            if constants is None:
                constants = Section('Constants', [])
                sections.append(constants)
            constants.lines.append(f'persist {switch}={default}')
        reports.append({'variable': variable, 'switch': switch, 'key': key,
                        'materials': len(candidates), 'parts': sum(len(v) for v in additions.values()),
                        'values': sorted(texture_sections)})
    if not reports:
        return []
    _write_sections(mod_ini, header, sections)
    return reports
