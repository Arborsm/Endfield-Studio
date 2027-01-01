"""Export ids of Material resources that depend on what they are, not on export order.

The EFF Blender exporter names a Material ``Material<eiem_section>``
(``eiem_native_export.material_id``).  Every clone the converter makes of a
material (colour cells, cutouts, conditional textures, the per-component
``_EFMI_C`` overrides) inherits its source's ``eiem_section``, so the clones
share an id; the exporter then appends ``sha256(source | material.name)`` to
all but one, and its public-INI pass (``author_format3._readable_public_ini``)
strips that digest again and numbers the results ``_2``, ``_3`` ... in the
order it meets them.  Clone names carry Blender's ``.001`` repeats, so both
the digest and the order follow which object was made first.

``stable_material_ids`` gives each material of such a group the id
``<shared id>_<sha256(content)[:10]>`` instead; the caller stores it in
``eiem_native_id``, which ``material_id`` reads first.  The content is the
material's ``eiem_*`` / ``eff_*`` properties, with every file they name
replaced by the digest of its bytes and every directory by its name (the
importer records the official package's absolute directory in
``eiem_author_package``; where the cache was built is not content); two
materials of one group with the same content are told apart by the Parts that
use them.  Ten hex digits stay below
the 12-digit run the public-INI pass strips, so the id is published as it is.
A material whose id no other shares keeps it.

Author Textures have a second order-dependent value: the logical source
template (``source.path``/``source.asset``), the game Texture2D the runtime
clones and fills with the DDS (``eiem_texture_input_builder.h``).  The writer
takes it from the native slot of the material that binds the image, and an
image bound to slots of several official materials keeps the template of the
material it met last (``collect_material``: ``textures[tid] = record``).
``least_texture_template_patch`` keeps the least ``(path, asset)`` of every
binding instead, which no traversal order changes.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from collections.abc import Iterable
from collections.abc import Iterator
from collections.abc import Mapping
from collections.abc import MutableMapping
import contextlib
import functools
import hashlib
import json
from pathlib import Path
import re
from typing import Any

#: Hex digits of the content digest appended to a shared Material id.
ID_DIGEST_LENGTH = 10

#: A run of hex digits this long is a generated suffix the EFF public-INI
#: pass strips and renumbers (``author_format3._readable_public_ini``).
_STRIPPED_HEX_RE = re.compile(r'(?:_?[0-9a-fA-F]{12,})+')
_REPEAT_SUFFIX_RE = re.compile(r'\.\d{3}$')

#: Material properties that hold export bookkeeping, not content.
_VOLATILE_KEYS = frozenset({'eiem_native_id'})


def material_content_items(
    props: Mapping[str, Any], path_identity: Callable[[str], str | None],
) -> list[tuple[str, str]]:
    """Return the sorted ``(key, value)`` pairs that define what a material exports.

    Only ``eiem_*`` and ``eff_*`` properties are read (the EFF exporter reads
    no others).  A string value ``path_identity`` recognises as a path on this
    machine is replaced by what it returns (``file:<digest of the bytes>``,
    ``dir:<name>``), and so is every such string inside a JSON value (the
    importer's ``eff_material_import`` names the official ``.eff`` and each
    imported texture file by absolute path), so the same content gives the
    same item wherever the repository and the official cache are.
    """
    def plain(value: Any) -> Any:
        if isinstance(value, str):
            return path_identity(value) or value
        if isinstance(value, Mapping):
            return {str(k): plain(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [plain(v) for v in value]
        return value

    items = []
    for key in sorted(props):
        if not key.startswith(('eiem_', 'eff_')) or key in _VOLATILE_KEYS:
            continue
        value = props[key]
        if isinstance(value, str) and value[:1] in ('{', '['):
            try:
                value = json.loads(value)
            except ValueError:
                pass
        if isinstance(value, str):
            items.append((key, plain(value)))
        else:
            items.append((key, json.dumps(plain(value), sort_keys=True, default=str)))
    return items


def local_path_identity(value: str, file_digest: Callable[[Path], str]) -> str | None:
    """Return what an absolute path on this machine stands for in a material's content.

    A file is its bytes (``file:<file_digest>``), a directory its name
    (``dir:<name>``); anything else, a relative or missing path included, is
    ``None`` and kept as written.
    """
    try:
        path = Path(value)
        if not path.is_absolute():
            return None
        if path.is_file():
            return 'file:' + file_digest(path)
        if path.is_dir():
            return 'dir:' + path.name
    except (OSError, ValueError):
        pass
    return None


def _digest(parts: Iterable[str]) -> str:
    return hashlib.sha256('\0'.join(parts).encode('utf-8')).hexdigest()[:ID_DIGEST_LENGTH]


def stable_material_ids(
    rows: Mapping[Any, tuple[str, list[tuple[str, str]], list[str], bool]],
) -> dict[Any, str]:
    """Return ``{material key: export id}`` for the materials whose default id is not theirs alone.

    ``rows`` maps a material key to ``(default id, content items, users,
    name_derived)``: the id the EFF exporter would give it, its
    ``material_content_items``, the ``<object>#<slot>`` names of the Parts
    that use it, and whether the default id comes from a Blender name rather
    than an ``eiem_section`` (it may then carry a creation-order ``.001``).
    A material that shares its default id (case-folded, as the exporter
    compares) with another, or whose id is name-derived, gets
    ``<default id without generated hex>_<content digest>``; when two of a
    group have the same content, the digest also covers their users.
    """
    groups: dict[str, list[Any]] = {}
    for key, (default, _items, _users, _derived) in rows.items():
        groups.setdefault(default.casefold(), []).append(key)
    result: dict[Any, str] = {}
    for members in groups.values():
        if len(members) == 1 and not rows[members[0]][3]:
            continue
        content = {key: _digest(f'{k}={v}' for k, v in rows[key][1]) for key in members}
        repeated = {digest for digest, count in Counter(content.values()).items() if count > 1}
        for key in members:
            default, _items, users, _derived = rows[key]
            base = _STRIPPED_HEX_RE.sub('', _REPEAT_SUFFIX_RE.sub('', default)).rstrip('_.-')
            digest = content[key]
            if digest in repeated:
                digest = _digest([digest, *sorted(users)])
            result[key] = f'{base or "Material"}_{digest}'
    taken: set[str] = set()
    for key, (default, *_rest) in rows.items():
        export_id = result.get(key, default)
        if export_id.casefold() in taken:
            raise ValueError(f'two materials get the export id {export_id}')
        taken.add(export_id.casefold())
    return result


def texture_template(record: Mapping[str, Any]) -> tuple[str, str]:
    """Return the ``(sourcePath, sourceAsset)`` template of a collected author Texture."""
    return str(record.get('sourcePath', '')), str(record.get('sourceAsset', ''))


def keep_least_texture_templates(
    textures: MutableMapping[str, dict[str, Any]], before: Mapping[str, tuple[str, str]],
) -> None:
    """Give every Texture of ``before`` back its template where the new one is greater."""
    for tid, template in before.items():
        record = textures.get(tid)
        if record is not None and texture_template(record) > template:
            record['sourcePath'], record['sourceAsset'] = template


@contextlib.contextmanager
def least_texture_template_patch(native_export: Any) -> Iterator[None]:
    """Make ``native_export.collect_material`` keep each Texture's least template.

    ``collect_material(addon, source, mat, images, textures, ...)`` stores
    each author Texture of ``mat`` in ``textures`` under an id that does not
    cover the template, replacing the record an earlier material stored.
    After every call the templates it replaced are compared and the least
    stays, so the template is the least over all the image's bindings.
    """
    original = native_export.collect_material

    @functools.wraps(original)
    def collect(addon, source, mat, images, textures, *args, **kwargs):
        before = {tid: texture_template(record) for tid, record in textures.items()}
        try:
            return original(addon, source, mat, images, textures, *args, **kwargs)
        finally:
            keep_least_texture_templates(textures, before)

    native_export.collect_material = collect
    try:
        yield
    finally:
        native_export.collect_material = original


def _preload_texture_template_is_valid(source: Any, resource: Mapping[str, Any]) -> bool:
    """Validate a Texture2D manifest row owned via an AssetBundle ``m_PreloadTable``.

    Weapon EFFSOURCE packages embed their Texture2Ds inside the prefab's own
    serialized bundle rather than giving each texture a standalone
    ``m_Container`` entry.  C++ ``EiemAuthorMeshBundle::TemplateIdentity`` and
    ``EiemDemandTextureBuild::Build`` accept preload-owned Texture2D assets,
    whereas ``EFF_Blender``'s ``_texture_template_identity_is_valid`` only
    checks direct ``m_Container`` pointers.
    """
    if not hasattr(source, 'file'):
        return True
    try:
        native = resource.get('native') or {}
        if int(native.get('classId', 0)) != 28:
            return False
        expected_path = str(resource.get('logicalPath', '')).replace('\\', '/').casefold()
        expected_asset = str(resource.get('name', ''))
        expected_id = int(native['pathId'])
        serialized = source.file(resource)
        target = serialized.objects.get(expected_id)
        if target is None or int(target.get('classId', 0)) != 28:
            return False
        target_tree = serialized.tree(expected_id)
        if str(target_tree.data['m_Name'].data) != expected_asset:
            return False
        if 'm_PlatformBlob' in target_tree.data:
            blob = target_tree.data['m_PlatformBlob'].data
            if isinstance(blob, dict) and 'Array' in blob and len(blob['Array'].data) != 0:
                return False
        if 'm_ImageCount' in target_tree.data and int(target_tree.data['m_ImageCount'].data) != 1:
            return False
        if (
            'm_TextureDimension' in target_tree.data
            and int(target_tree.data['m_TextureDimension'].data) != 2
        ):
            return False

        for path_id, row in serialized.objects.items():
            if int(row.get('classId', 0)) != 142:
                continue
            bundle = serialized.tree(path_id)
            container = bundle.data['m_Container'].data['Array'].data
            preloads = bundle.data['m_PreloadTable'].data['Array'].data
            for pair in container:
                fields = pair.data
                path = str(fields['first'].data).replace('\\', '/').casefold()
                if path != expected_path:
                    continue
                info = fields['second'].data
                pointer = info['asset'].data
                if (
                    int(pointer['m_FileID'].data) == 0
                    and int(pointer['m_PathID'].data) == expected_id
                ):
                    return True
                start = int(info['preloadIndex'].data)
                count = int(info['preloadSize'].data)
                if start < 0 or count < 0 or start + count > len(preloads):
                    continue
                for idx in range(start, start + count):
                    pref = preloads[idx].data
                    if (
                        int(pref['m_FileID'].data) == 0
                        and int(pref['m_PathID'].data) == expected_id
                    ):
                        return True
        return False
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


@contextlib.contextmanager
def preload_texture_template_patch(native_export: Any) -> Iterator[None]:
    """Fall back to ``m_PreloadTable``-owned Texture2D templates when direct ones are absent.

    Runs upstream ``author_format3.resolve_templates`` unchanged first so
    packages with standalone Texture2D container entries keep identical output.
    Only when ``include_texture=True`` fails with
    ``Texture2D author template is absent from EFFSOURCE`` (e.g. weapon prefab
    EFFSOURCE packages whose textures live in the prefab's ``m_PreloadTable``)
    does it retry with preload-ownership validation enabled.
    """
    pack_modules = getattr(native_export, 'pack_modules', None)
    if pack_modules is None:
        yield
        return
    try:
        modules, _dll = pack_modules()
        author_format3 = modules.get('author_format3') if isinstance(modules, Mapping) else None
    except Exception:
        yield
        return
    if author_format3 is None:
        yield
        return
    original_resolve = getattr(author_format3, 'resolve_templates', None)
    original_valid = getattr(author_format3, '_texture_template_identity_is_valid', None)
    if original_resolve is None or original_valid is None:
        yield
        return

    @functools.wraps(original_resolve)
    def resolve_with_preload_fallback(*args, **kwargs):
        try:
            return original_resolve(*args, **kwargs)
        except ValueError as exc:
            if (
                not kwargs.get('include_texture')
                or 'Texture2D author template is absent from EFFSOURCE' not in str(exc)
            ):
                raise
            author_format3._texture_template_identity_is_valid = _preload_texture_template_is_valid
            try:
                return original_resolve(*args, **kwargs)
            finally:
                author_format3._texture_template_identity_is_valid = original_valid

    author_format3.resolve_templates = resolve_with_preload_fallback
    try:
        yield
    finally:
        author_format3.resolve_templates = original_resolve
        author_format3._texture_template_identity_is_valid = original_valid
