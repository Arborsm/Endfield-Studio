"""The one table of what RabbitFX 2.8 reads, and which key spells which kind.

Three spellings of one hand-off exist and used to be listed apart, with key
sets that drifted:

* ``LIBRARY_SLOTS``: the library's own, a texture name and the pixel-shader
  slot its ``SetTextures`` / ``Run`` command lists bind it to.
* ``HANDOFF_KINDS``: the keys the parser, ``postprocess`` and the raw
  CrossIB path recognise after ``Resource\\(EFMITTL|RabbitFX|RabbitFx)\\`` and
  the semantic kind each one is recorded as.  It is the union of the parser's
  key set (``HighLightMap`` / ``Mask`` are EFMITTL panel keys no RabbitFX
  shader reads, but the parser has always bound them) and the library's, so no
  spelling that was bound before stops being bound.
* ``LIBRARY_SLOT_KINDS``: for a binding written straight against a library
  slot (``ps-t70 = ...``), the kind it is recorded as.  A namespace hand-off
  spells the same textures differently: ``Resource\\RabbitFX\\GlowMap`` is
  recorded as ``Emissive`` (see ``HANDOFF_KINDS``), while a direct ``ps-t60``
  binding keeps the library's own ``GlowMap`` name, matching what the parser
  did before the tables were unified.

The key set is the one the ``rabbitfx_textures`` adapter shipped with: the
RabbitFX library INI itself is not in ``reference/upstream`` (only the
Better-Endfield compatibility note that quotes the author's published
interface: Diffuse, Lightmap, Normalmap, Discardmap, Rainmap, GlowMap).  No
corpus mod binds ``Mask`` or ``Rainmap`` in the namespace, so nothing rests on
their spelling; ``RainMap`` is the adapter's and is kept.
"""
from __future__ import annotations

import re

__all__ = [
    'LIBRARY_SLOTS',
    'LIBRARY_SLOT_KINDS',
    'HANDOFF_KINDS',
    'HANDOFF_KEYS',
    'handoff_kind',
    'is_library_slot',
    'slot_restore_lines',
]

#: Texture name -> pixel-shader slot, as the library's command lists bind them.
LIBRARY_SLOTS: dict[str, str] = {
    'Diffuse': 'ps-t70',
    'LightMap': 'ps-t71',
    'NormalMap': 'ps-t72',
    'DiscardMap': 'ps-t73',
    'RainMap': 'ps-t74',
    'GlowMap': 'ps-t60',
    'FXMap': 'ps-t61',
}

#: Library slot -> the semantic kind a binding on it is recorded as.
LIBRARY_SLOT_KINDS: dict[str, str] = {
    'ps-t70': 'Diffuse', 'ps-t71': 'LightMap', 'ps-t72': 'NormalMap',
    'ps-t73': 'DiscardMap', 'ps-t74': 'RainMap', 'ps-t60': 'GlowMap',
    'ps-t61': 'FXMap',
}

#: Hand-off key spelled in the ``Resource\\...\\<Key>`` namespace -> the kind
#: it is recorded as.  Keys are compared case-insensitively; the ones here
#: are the spellings the report shows.
HANDOFF_KINDS: dict[str, str] = {
    'Diffuse': 'Diffuse',
    'LightMap': 'LightMap',
    'HighLightMap': 'HighLightMap',
    'NormalMap': 'NormalMap',
    'GlowMap': 'Emissive',
    'Emissive': 'Emissive',
    'DiscardMap': 'DiscardMap',
    'DissolveMap': 'DissolveMap',
    'RainMap': 'RainMap',
    'Mask': 'Mask',
    'FXMap': 'FXMap',
}

#: The hand-off keys as a capture-group alternation, longest spelling first so
#: one key is never cut short by a shorter key it starts with.
HANDOFF_KEYS: tuple[str, ...] = tuple(sorted(HANDOFF_KINDS, key=len, reverse=True))
_HANDOFF_BY_LOWER: dict[str, str] = {
    key.casefold(): kind for key, kind in HANDOFF_KINDS.items()
}


def handoff_kind(key: str) -> str:
    """Return the kind the hand-off ``key`` is recorded as.

    An unknown key is returned as written: the parser keeps an unrecognised
    spelling as its own kind rather than dropping the binding.
    """
    return _HANDOFF_BY_LOWER.get(key.casefold(), key)


_SLOT_COPY = re.compile(
    r'(resource[^\s=;]+|ps-t\d+)\s*=\s*(?:(?:ref|res|reference)\s+)?(\S+)$', re.I,
)


def slot_restore_lines(lines: list[str]) -> set[int]:
    """Find same-slot PS restores, not textures named 'Saved' or 'Backup'.

    Only a copy from that exact slot in the same branch, with an intervening
    draw/run and no reassignment of the snapshot, proves a restore.
    """
    saved = {}
    restores = set()
    branch = []
    last_draw = -1
    for index, raw in enumerate(lines):
        text = raw.partition(';')[0].strip().casefold()
        if text.startswith('if '):
            branch.append(index)
        elif branch and (text.startswith('elif ') or text.startswith('else')):
            branch[-1] = index
        elif branch and text == 'endif':
            branch.pop()
        elif text.startswith(('draw', 'run')) and '=' in text:
            last_draw = index
        elif text.startswith(('resource', 'ps-t')):
            match = _SLOT_COPY.fullmatch(text)
            if not match:
                saved.pop(text.partition('=')[0].strip(), None)
                continue
            dst, src = match.groups()
            if dst.startswith('resource'):
                if src in LIBRARY_SLOT_KINDS:
                    saved[dst] = (src, tuple(branch), index)
                else:
                    saved.pop(dst, None)
            elif src in saved:
                slot, scope, start = saved[src]
                if dst == slot and scope == tuple(branch) and start < last_draw:
                    restores.add(index)
    return restores


def is_library_slot(slot_tok: str) -> bool:
    """True when the ``ps-t*`` token ``slot_tok`` is one RabbitFX owns."""
    return slot_tok in LIBRARY_SLOT_KINDS
