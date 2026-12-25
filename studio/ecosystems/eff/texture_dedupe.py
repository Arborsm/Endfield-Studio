"""Share byte-identical DDS files in a freshly exported EFF Format 3 package.

Only ``[Texture…].dds`` is writable. In particular, the runtime keys texture
aliases by source identity and sampler as well as DDS path, so sharing storage
must not merge texture IDs or change settings. Native Texture2D scaffolds have
additional path ownership constraints and are not candidates.
"""
from __future__ import annotations

import hashlib
import html
import os
import re
import shutil
import stat
import tempfile
from collections import defaultdict
from dataclasses import dataclass, field
from itertools import chain, pairwise
from pathlib import Path
from urllib.parse import unquote

__all__ = ['dedupe_texture_files']

_CHUNK = 1024 * 1024
_IDENTIFIER = r'[a-zA-Z0-9_.-]+'
_SECTION = re.compile(rf'\[({_IDENTIFIER})\]')
_UNSAFE_DDS_PATH = re.compile(r'[\\:\x00-\x1f]')
_SAFE_DDS_NAME = re.compile(rf'{_IDENTIFIER}\.dds', re.IGNORECASE | re.ASCII)
_TRIM = ' \t\r\v\f'
_RESTORE_MARKERS = {
    '.auto-lod-backup.ini', '.orig_textures_backup', '.studio-tex-backup',
    '.studio-workshop-backup', '_studio_backups',
}
_LIBRARY_FOLDERS = {'mod_library', 'disabled_mods'}
_EXCLUDED_ANCESTORS = _RESTORE_MARKERS | _LIBRARY_FOLDERS
_SIGNATURE_NAME = re.compile(
    r'(?:^|[._-])(?:sig|signatures?|signed|minisig|sigstore|asc|p7s|p7m|checksums?|'
    r'sha(?:1|256|512))(?:$|[._-])', re.IGNORECASE,
)
_SIGNATURE_FIELD = re.compile(
    r'(?<!\w)(?:sig|signed|signatures?|sigstore|checksums?|sha(?:1|256|512))\s*["\']?\s*[:=]'
    r'|-----BEGIN (?:PGP|SSH) SIGNATURE-----', re.IGNORECASE,
)
_UNICODE_ESCAPE = re.compile(r'\\u([0-9a-fA-F]{4})')
_TEXT_SUFFIXES = {'.ini', '.off', '.json', '.partial', '.txt', '.cfg', '.mat', '.xml',
                  '.yaml', '.yml', '.toml', '.csv'}
# Native exports and inert media. Arbitrary opaque containers or scripts could
# have compressed or computed references that a literal scan cannot exclude.
_BINARY_SUFFIXES = {'.effres', '.effanim', '.skeleton', '.png', '.jpg', '.jpeg', '.webp'}


class _UnsafePackage(ValueError):
    """No changes can be safely applied to this package."""


@dataclass(frozen=True)
class _Field:
    value: str
    row: int
    start: int
    end: int


@dataclass
class _TextureFile:
    relative: str
    size: int
    fields: list[_Field] = field(default_factory=list)
    pinned: bool = False


def _is_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _inventory(root: Path) -> dict[str, os.stat_result]:
    def on_error(error: OSError) -> None:
        raise error

    inventory = {}
    folded_paths: set[str] = set()
    for directory, dirs, files in root.walk(on_error=on_error):
        for name in chain(dirs, files):
            path = directory / name
            relative = path.relative_to(root).as_posix()
            info = path.lstat()
            folded = relative.casefold()
            if _is_link(info) or folded in folded_paths:
                raise _UnsafePackage(f'Linked or case-ambiguous package path: {relative}')
            folded_paths.add(folded)
            if name.casefold() in _RESTORE_MARKERS:
                raise _UnsafePackage(f'Package has restore data: {relative}')
            if _SIGNATURE_NAME.search(name):
                raise _UnsafePackage(f'Package may be signed: {relative}')
            if name.casefold() in {'mod.ini', 'mod.ini.off'} and relative != 'mod.ini':
                raise _UnsafePackage(f'Package has another manifest: {relative}')
            if stat.S_ISREG(info.st_mode):
                inventory[relative] = info
            elif not stat.S_ISDIR(info.st_mode):
                raise _UnsafePackage(f'Unsupported package entry: {relative}')
    return inventory


def _manifest_fields(lines: list[str]) -> dict[str, dict[str, _Field]]:
    current = ''
    sections: dict[str, dict[str, _Field]] = {}
    for row, raw in enumerate(lines):
        line = raw.strip(_TRIM)
        if not line or line.startswith(('#', ';')):
            continue
        if line.startswith('[') and line.endswith(']'):
            match = _SECTION.fullmatch(line)
            if not match or match[1] in sections:
                raise _UnsafePackage(f'Invalid or duplicate manifest section on line {row + 1}')
            current = match[1]
            if current.casefold() in {'signed', 'signature', 'signatures', 'checksums'}:
                raise _UnsafePackage('Manifest may be signed')
            sections[current] = {}
            continue
        if _SIGNATURE_FIELD.search(line):
            raise _UnsafePackage('Manifest may be signed')
        if current != 'Mod' and not current.startswith('Texture'):
            continue
        key, sep, rhs = raw.partition('=')
        key = key.strip(_TRIM)
        fields = sections[current]
        if not sep or not key or key in fields:
            raise _UnsafePackage(f'Invalid or duplicate setting on line {row + 1}')
        left = rhs.lstrip(_TRIM)
        value = left.rstrip(_TRIM)
        start = len(raw) - len(left)
        fields[key] = _Field(value, row, start, start + len(value))
    return sections


def _texture_files(
    sections: dict[str, dict[str, _Field]], inventory: dict[str, os.stat_result],
) -> dict[str, _TextureFile]:
    textures: dict[str, _TextureFile] = {}
    for name, fields in sections.items():
        if not name.startswith('Texture') or 'dds' not in fields:
            continue
        dds = fields['dds']
        relative = dds.value
        info = inventory.get(relative)
        # Require exact, in-package paths. The runtime's Relative() disallows
        # backslashes, colons and dot components even on Windows.
        if (
            info is None or not relative.lower().endswith('.dds')
            or _UNSAFE_DDS_PATH.search(relative)
            or any(part.endswith((' ', '.')) for part in relative.split('/'))
        ):
            raise _UnsafePackage(f'Unsupported or missing DDS for [{name}]: {relative!r}')
        texture = textures.setdefault(relative, _TextureFile(relative, info.st_size))
        texture.fields.append(dds)
        if 'path' in fields or info.st_nlink != 1:
            texture.pinned = True
    return textures


def _duplicate_groups(root: Path, textures: dict[str, _TextureFile]) -> list[list[_TextureFile]]:
    by_size = defaultdict(list)
    for texture in textures.values():
        # A name outside this alphabet can have encoding/case aliases we do
        # not attempt to recognize when inspecting sidecars.
        if not texture.pinned and _SAFE_DDS_NAME.fullmatch(Path(texture.relative).name):
            by_size[texture.size].append(texture)
    groups = []
    for files in by_size.values():
        if len(files) < 2:
            continue
        by_digest = defaultdict(list)
        for texture in files:
            with (root / texture.relative).open('rb') as stream:
                if texture.size < 128 or stream.read(4) != b'DDS ':
                    raise _UnsafePackage(f'Invalid DDS header: {texture.relative}')
                stream.seek(0)
                by_digest[hashlib.file_digest(stream, 'sha256').digest()].append(texture)
        groups.extend(group for group in by_digest.values() if len(group) > 1)
    return groups


def _referenced_basenames(
    root: Path, inventory: dict[str, os.stat_result], lines: list[str],
    textures: dict[str, _TextureFile], groups: list[list[_TextureFile]],
) -> set[str]:
    names = {Path(tex.relative).name.lower() for group in groups for tex in group}
    # Match the basename too: explicit consumers may use a path relative to
    # their own directory, escaped separators, or a Windows-style path.
    encoded = {name.encode('ascii'): name for name in names}
    sizes = {len(name) for name in encoded}
    max_size = max(sizes)
    extensions = re.compile(rb'\.dds', re.IGNORECASE)
    referenced: set[str] = set()

    def inspect_bytes(data: bytes) -> None:
        for match in extensions.finditer(data):
            end = match.end()
            window = data[max(0, end - max_size):end].lower()
            for size in sizes:
                if name := encoded.get(window[-size:]):
                    referenced.add(name)

    def inspect_text(text: str) -> None:
        text = unquote(html.unescape(_UNICODE_ESCAPE.sub(lambda m: chr(int(m[1], 16)), text)))
        if _SIGNATURE_FIELD.search(text):
            raise _UnsafePackage('Package sidecar may contain a signature or checksum')
        inspect_bytes(text.casefold().encode('utf-8', errors='surrogatepass'))

    writable = {field.row for tex in textures.values() for field in tex.fields}
    inspect_text('\n'.join(line for i, line in enumerate(lines) if i not in writable
                           and not line.lstrip().startswith(('#', ';'))))
    for relative in inventory:
        if relative == 'mod.ini':
            continue
        path = root / relative
        suffix = path.suffix.lower()
        if suffix == '.dds':
            continue
        if suffix in _TEXT_SUFFIXES:
            data = path.read_bytes()
            encoding = 'utf-16' if data.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig'
            inspect_text(data.decode(encoding))
        elif suffix in _BINARY_SUFFIXES:
            # EFF author metadata and edits hold literal UTF-8 strings. Do
            # not modify their independently checksummed envelopes/payloads.
            tail = b''
            with path.open('rb') as stream:
                while chunk := stream.read(_CHUNK):
                    data = tail + chunk
                    inspect_bytes(data)
                    tail = data[1 - max_size:]
        else:
            raise _UnsafePackage(f'Cannot rule out other DDS consumers in {relative}')
    return referenced


def _same_bytes(a: Path, b: Path) -> bool:
    with a.open('rb') as first, b.open('rb') as second:
        while chunk := first.read(_CHUNK):
            if chunk != second.read(len(chunk)):
                return False
        return not second.read(1)


def _commit(
    root: Path, ini_info: os.stat_result, new_ini: bytes, replacements: dict[str, str],
) -> str:
    # Stage by renaming, not copying gigabyte-scale textures. Keep the
    # original manifest live until every move succeeds, then atomically swap.
    # Keeping staging inside the package guarantees the manifest replacement
    # stays on its filesystem, including when the export root is a mount point.
    # This runs only against a conversion output not being used by the runtime.
    staging = Path(tempfile.mkdtemp(prefix='.studio-dds-dedupe-', dir=root))
    moved: list[tuple[Path, Path]] = []
    try:
        manifest = staging / 'manifest'
        manifest.write_bytes(new_ini)
        manifest.chmod(stat.S_IMODE(ini_info.st_mode))
        for index, relative in enumerate(replacements):
            original, staged = root / relative, staging / str(index)
            original.replace(staged)
            moved.append((original, staged))
        manifest.replace(root / 'mod.ini')
    except BaseException:
        try:
            for original, staged in reversed(moved):
                staged.replace(original)
        except OSError as exc:
            raise RuntimeError(f'DDS rollback failed; original files are staged at {staging}') from exc
        shutil.rmtree(staging, ignore_errors=True)
        raise
    try:
        shutil.rmtree(staging)
    except OSError as exc:
        # The package is committed. Retain the location for explicit cleanup
        # rather than reporting a failed transaction after the commit point.
        return f'Could not remove staged files at {staging}: {exc}'
    return ''


def dedupe_texture_files(root: Path, *, apply: bool = False) -> dict:
    """Plan or apply exact DDS sharing to an exclusively owned export output.

    ``candidateFiles`` and ``savedBytes`` describe the plan in dry-run and
    apply mode; ``files`` counts committed removals. Unsupported packages
    remain untouched. Commit errors are raised after rolling back file moves.
    """
    result = {
        'applied': False, 'files': 0, 'candidateFiles': 0, 'savedBytes': 0,
        'rewrittenReferences': 0, 'replacements': {}, 'skippedReason': '',
    }
    try:
        root = Path(root)
        info = root.lstat()
        if _is_link(info) or not stat.S_ISDIR(info.st_mode):
            raise _UnsafePackage('Expected a regular package directory')
        root = root.resolve(strict=True)
        parts = tuple(part.casefold() for part in root.parts)
        if _EXCLUDED_ANCESTORS.intersection(parts) or ('plugin', 'mods') in pairwise(parts):
            raise _UnsafePackage('Package is in an installed, library, or restore directory')
        inventory = _inventory(root)
        ini_info = inventory.get('mod.ini')
        if ini_info is None or ini_info.st_nlink != 1:
            raise _UnsafePackage('Expected a regular, unlinked mod.ini')
        raw = (root / 'mod.ini').read_bytes()
        text = raw.decode('utf-8-sig')
        if '\x00' in text:
            raise _UnsafePackage('Manifest contains NUL bytes')
        lines = text.split('\n')
        sections = _manifest_fields(lines)
        mod = sections.get('Mod', {})
        if (
            'format' not in mod or mod['format'].value != '3'
            or 'id' not in mod or not re.fullmatch(_IDENTIFIER, mod['id'].value)
        ):
            raise _UnsafePackage('Expected an EFF Format 3 mod.ini')
        if any(key in mod for key in ('gui_script', 'lua_script', 'requires')):
            raise _UnsafePackage('Package uses scripts or has external dependencies')
        textures = _texture_files(sections, inventory)
        groups = _duplicate_groups(root, textures)
        if not groups:
            return result
        referenced = _referenced_basenames(root, inventory, lines, textures, groups)
        replacements: dict[str, str] = {}
        saved = rewritten = 0
        for group in groups:
            # Prefer a path that must stay; otherwise choose the first
            # portable lexical name, independent of enumeration order.
            group.sort(key=lambda tex: (Path(tex.relative).name.lower() not in referenced,
                                        tex.relative.casefold()))
            keep = group[0].relative
            for tex in group[1:]:
                if Path(tex.relative).name.lower() in referenced:
                    continue
                if not _same_bytes(root / keep, root / tex.relative):
                    raise _UnsafePackage(f'DDS content changed during comparison: {tex.relative}')
                for dds in tex.fields:
                    line = lines[dds.row]
                    lines[dds.row] = line[:dds.start] + keep + line[dds.end:]
                    rewritten += 1
                replacements[tex.relative] = keep
                saved += tex.size
    except (OSError, UnicodeError, _UnsafePackage) as exc:
        result['skippedReason'] = str(exc)
        return result

    result.update(
        candidateFiles=len(replacements), savedBytes=saved,
        rewrittenReferences=rewritten, replacements=replacements,
    )
    if apply and replacements:
        encoding = 'utf-8-sig' if raw.startswith(b'\xef\xbb\xbf') else 'utf-8'
        cleanup_error = _commit(root, ini_info, '\n'.join(lines).encode(encoding), replacements)
        result.update(applied=True, files=len(replacements))
        if cleanup_error:
            result['cleanupError'] = cleanup_error
    return result
