"""Names the exporter gives the Blender objects it copies.

Every copy of an object is named after its source object, a kind suffix and
the copy's index, never after what Blender already holds.  A name that does
not fit ``DERIVED_NAME_LIMIT`` keeps its prefix and suffix whole and replaces
the end of the source name with ``_<sha256(source)[:10]>``: sources that
share a long prefix (庄方宜墨韵 C0 ``…_peishi1``/``…_peishi_s``, a draw and
its own disjunction box ``…__alt1``) still give different names, so Blender
never renames a copy ``.001`` and the exported Part id (a digest of the
object name, ``eiem_native_export.mesh_part_id``) does not depend on which
object was made first.

Copy kinds, in the order the export stage makes them (``entry.py``):

- ``__altN`` (``disjunction_box_name``): a further disjoint box of a draw's
  condition;
- ``__mpassN`` (``material_pass_name``, ``transfer.py``): an extra renderer
  material pass, ``N`` the material slot;
- ``__diffuse_N`` (``diffuse_variant_name``): a TTL diffuse colour state;
- ``__cvarN`` (``colour_cell_name``): a colour-variant cell of a draw or of a
  passthrough official object;
- ``__cutN`` (``cutout_variant_name``): a cutout state group;
- ``C<cid>_vanilla_fallback[_N]_<official>`` (``vanilla_fallback_name``): an
  official object kept for a component's fallback condition;
- ``__ctex_N`` (``conditional_texture_name``): a conditional-texture cell of a
  passthrough official object;
- ``__unculled_src`` (``unculled_source_name``): the uncut source a culled
  cutout variant replaces; it is unlinked, never exported.
"""
from __future__ import annotations

import hashlib

#: Longest Blender object name the exporter derives for a copy of an object.
#: Blender 5.2 stores up to 255 bytes; 60 characters of up to 4 UTF-8 bytes
#: each still leave room for Blender's own ``.001`` repeat suffix.
DERIVED_NAME_LIMIT = 60

#: Hex digits of ``sha256(source)`` that stand in for a cut-off source end.
NAME_DIGEST_LENGTH = 10


def name_digest(text: str) -> str:
    """Return the first ``NAME_DIGEST_LENGTH`` hex digits of ``sha256(text)``."""
    return hashlib.sha256(text.encode('utf-8')).hexdigest()[:NAME_DIGEST_LENGTH]


def derived_name(source: str, suffix: str, prefix: str = '') -> str:
    """Return ``prefix + source + suffix`` kept within ``DERIVED_NAME_LIMIT``.

    The prefix and suffix stay whole; when the name does not fit, the end of
    ``source`` is replaced by ``_<sha256(source)[:10]>``.  The result depends
    on the three arguments only.
    """
    name = prefix + source + suffix
    if len(name) <= DERIVED_NAME_LIMIT:
        return name
    keep = DERIVED_NAME_LIMIT - len(prefix) - len(suffix) - NAME_DIGEST_LENGTH - 1
    return f'{prefix}{source[:keep]}_{name_digest(source)}{suffix}'


def disjunction_box_name(source: str, index: int) -> str:
    """Return the name of disjoint condition box ``index`` (>= 1) of object ``source``."""
    return derived_name(source, f'__alt{index}')


def material_pass_name(source: str, slot: int) -> str:
    """Return the name of the renderer material pass of ``source`` in material slot ``slot``."""
    return derived_name(source, f'__mpass{slot}')


def diffuse_variant_name(source: str, index: int) -> str:
    """Return the name of TTL diffuse colour state ``index`` (>= 1) of object ``source``."""
    return derived_name(source, f'__diffuse_{index}')


def colour_cell_name(source: str, index: int) -> str:
    """Return the name of colour-variant cell ``index`` (>= 1) of object ``source``."""
    return derived_name(source, f'__cvar{index}')


def cutout_variant_name(source: str, index: int) -> str:
    """Return the name of cutout variant ``index`` (>= 1) of object ``source``; variant 0 keeps ``source``."""
    return derived_name(source, f'__cut{index}')


def conditional_texture_name(source: str, index: int) -> str:
    """Return the name of conditional-texture cell ``index`` (>= 0) of object ``source``."""
    return derived_name(source, f'__ctex_{index}')


def native_ib_variant_name(source: str, index: int) -> str:
    """Return the name of conditional native-IB variant ``index`` (>= 0) of object ``source``."""
    return derived_name(source, f'__nib_{index}')


def unculled_source_name(source: str) -> str:
    """Return the name the uncut source of a culled cutout variant is moved to."""
    return derived_name(source, '__unculled_src')


def vanilla_fallback_name(component: int, index: int, official: str) -> str:
    """Return the name of fallback copy ``index`` (>= 0) of official object ``official``."""
    suffix = f'_{index}' if index else ''
    return derived_name(official, '', prefix=f'C{component}_vanilla_fallback{suffix}_')
