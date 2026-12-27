"""chars.* methods: character roster and auto-detection."""
from __future__ import annotations

from pathlib import Path
import threading
import time
from typing import Any

from studio.core.characters import auto_detect_character, character_variant_info, list_characters
from studio.i18n import current_language
from studio.paths import Work
from studio.server.context import ServerContext
from studio.server.rpc import invalid_params

_ROSTER_CACHE_LOCK = threading.Lock()
_ROSTER_CACHE: dict[tuple[str, str, str], tuple[float, list[dict[str, Any]]]] = {}
_ROSTER_TTL_SECONDS = 8.0


def _resolve_weapon_icons_dir(ctx: ServerContext) -> Path | None:
    for base in (ctx.data_root, ctx.resource_root):
        cand = Path(base) / Work.PREVIEWS / 'weapon-icons'
        if cand.is_dir():
            return cand
    return None


def _build_roster(ctx: ServerContext) -> list[dict[str, Any]]:
    roster = list_characters(None)
    char_icons_dir = Path(ctx.resource_root) / 'assets' / 'character_icons'
    available_char_icons: set[str] = set()
    if char_icons_dir.is_dir():
        try:
            available_char_icons = {p.stem.lower() for p in char_icons_dir.glob('*.png')}
        except OSError:
            available_char_icons = set()

    wpn_icons_dir = _resolve_weapon_icons_dir(ctx)
    wpn_icon_root: str | None = None
    available_wpn_icons: set[str] = set()
    if wpn_icons_dir is not None:
        wpn_icon_root = ctx.register_dynamic_root('weapon-icons', wpn_icons_dir)
        try:
            available_wpn_icons = {p.stem.lower() for p in wpn_icons_dir.glob('*.png')}
        except OSError:
            available_wpn_icons = set()

    known_ids = {str(e.get('id') or '').lower() for e in roster}
    for entry in roster:
        cid = str(entry.get('id') or '').lower()
        kind = str(entry.get('kind') or ('weapon' if cid.startswith('wpn_') else 'character'))
        entry['kind'] = kind
        icon_ref: dict[str, str] | None = None

        if kind == 'weapon':
            if wpn_icon_root and cid in available_wpn_icons:
                icon_ref = {'rootId': wpn_icon_root, 'relativePath': f'{cid}.png'}
        else:
            if cid in available_char_icons:
                icon_ref = ctx.roots.ref('resource', 'assets', 'character_icons', f'{cid}.png')
            else:
                base_id = str(entry.get('base_id') or '').lower()
                if not base_id:
                    vinfo = character_variant_info(cid, known_ids)
                    if vinfo is not None:
                        base_id, entry['variant_kind'] = vinfo
                        entry['base_id'] = base_id
                if base_id and base_id in available_char_icons:
                    icon_ref = ctx.roots.ref(
                        'resource', 'assets', 'character_icons', f'{base_id}.png'
                    )
        entry['icon'] = icon_ref
    return roster


def register(registry: dict) -> None:

    def chars_list(ctx: ServerContext, params):
        force = bool(isinstance(params, dict) and params.get('force'))
        cache_key = (str(ctx.resource_root), str(ctx.data_root), current_language())
        now = time.monotonic()
        if not force:
            with _ROSTER_CACHE_LOCK:
                hit = _ROSTER_CACHE.get(cache_key)
                if hit is not None and (now - hit[0]) < _ROSTER_TTL_SECONDS:
                    return {'characters': [dict(e) for e in hit[1]]}
        roster = _build_roster(ctx)
        with _ROSTER_CACHE_LOCK:
            _ROSTER_CACHE[cache_key] = (now, [dict(e) for e in roster])
        return {'characters': roster}

    def chars_detect(ctx: ServerContext, params):
        mod_dir = (params or {}).get('modDir') if isinstance(params, dict) else None
        if not mod_dir:
            raise invalid_params('chars.detect requires "modDir"')
        detected, reason = auto_detect_character(None, Path(str(mod_dir)))
        return {'character': detected, 'reason': reason}

    registry['chars.list'] = chars_list
    registry['chars.detect'] = chars_detect
