"""INI parsing and primary-INI selection helpers."""
from __future__ import annotations

from pathlib import Path
import re

from studio.pipeline.efmi.model import IniSection


def _normalize_ini_key(raw_key: str) -> str:
    """Case-fold non-``$`` INI option keys while preserving ``$variable`` case."""
    cleaned = raw_key.strip()
    return cleaned if cleaned.startswith('$') else cleaned.lower()


def parse_ini(path: Path) -> tuple[dict[str, str], list[IniSection]]:
    """Parse a 3DMigoto/EFMI INI file into pre-header kv pairs and sections."""
    pre_kv: dict[str, str] = {}
    sections: list[IniSection] = []
    current: IniSection | None = None
    namespace = ''
    for number, raw in enumerate(
        path.read_text(encoding='utf-8-sig', errors='replace').splitlines(), start=1
    ):
        if raw.startswith('[') and raw.rstrip().endswith(']'):
            current = IniSection(
                raw.strip()[1:-1], namespace=namespace, source_ini=path,
                source_line=number,
            )
            sections.append(current)
            continue
        if current is not None:
            current.lines.append(raw)
        stripped = raw.strip()
        if not stripped or stripped.startswith(';') or '=' not in stripped:
            continue
        key, value = stripped.split('=', 1)
        norm_key = _normalize_ini_key(key)
        clean_val = value.partition(';')[0].strip() if norm_key != 'data' else value.strip()
        if current is None:
            pre_kv[norm_key] = clean_val
            if norm_key == 'namespace':
                namespace = clean_val.strip('\\')
        else:
            # INI command lists may intentionally repeat keys. Resource sections do not;
            # for repeated keys preserve the first value because draw parsing uses raw lines.
            current.kv.setdefault(norm_key, clean_val)
    return pre_kv, sections


def _choose_primary_ini(root: Path, candidates: list[Path]) -> Path:
    """Select the primary character EFMI/XXMI INI even when helper INIs sit beside it."""
    active = [p for p in candidates if not p.name.lower().startswith('disabled')]
    if not active:
        active = list(candidates)
    if len(active) == 1:
        return active[0]

    helper_tokens = (
        'ibskip',
        'outline',
        'classifier',
        'chestdrag',
        'rabbitfx',
        'deltatime',
        'colorpanel',
        'lenstransparency',
        'oilskin',
        'fresnel',
        'shaderregex',
        'matcap',
        'nofade',
        'draw_image',
        'ps skip',
        'ps_skip',
        'ui_',
        'button_',
        'hideoriginal',
        'hiderequested',
        'detecthover',
        'drawpublic',
        'alphaisolation',
        'cutout',
        'sharedstate',
        'translucency',
        'bug',
        'backup',
    )

    scored: list[tuple[int, int, Path]] = []
    for path in active:
        stem = path.stem.strip().lower()
        try:
            text = path.read_text(encoding='utf-8', errors='replace')
        except OSError:
            text = ''
        low = text.lower()
        score = 0
        if (
            '[textureoverride_entrypoint_component' in low
            or '[textureoverride_entrypoint_lod0.' in low
            or '[textureoverride_component' in low
        ):
            score += 120
        if (
            '[commandlist_draw_component' in low
            or '[commandlist_draw_lod0.' in low
        ):
            score += 80
        if '[commandlistinitializemergedskeleton]' in low:
            score += 50
        if '[textureoverride_ib_' in low:
            score += 80
        if '[textureoverrideentry' in low:
            score += 60
        if '[textureoverride_entrypoint_lod' in low:
            score += 45
        if ('drawindexed' in low) and ('match_index_count' in low):
            score += 45
        if '[textureoverride_lod0.' in low or re.search(
            r'\[textureoverride_[0-9a-f]{8}_\d+', low
        ):
            score += 35
        # The primary ini describes the bulk of the mod; supplementary inis
        # (e.g. 隐藏透明 toggles) carry only a handful of draw calls.
        score += 4 * min(low.count('drawindexed'), 20)
        if 'ibskip' in stem or 'lod' in stem:
            score -= 60
        if any(tok in stem for tok in helper_tokens):
            score -= 55
        if stem in ('mod', 'main'):
            score += 10
        scored.append((score, len(text), path))

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    best_score, best_size, best_path = scored[0]
    second_score, second_size, _ = scored[1]
    if best_score >= 45 and (
        best_score - second_score >= 25 or best_size >= second_size * 2
    ):
        return best_path

    # Fallback to legacy filename filter if content scoring was inconclusive.
    primary = [p for p in active if 'ibskip' not in p.stem.lower()]
    non_lod = [p for p in primary if 'lod' not in p.stem.lower()]
    if len(non_lod) == 1:
        return non_lod[0]
    if len(primary) == 1:
        return primary[0]
    if best_score > second_score and best_score > 0:
        return best_path
    names = ', '.join(p.name for p in candidates)
    guids = _declared_object_guids(active)
    if len(guids) == len(active) and len(set(guids.values())) == len(active):
        # Every INI registers its own EFMI object: these are independent mods
        # shipped in one folder (EF-Sign-10Chars: one eye sign per character),
        # not a primary INI with helpers.  No choice among them is right.
        listed = ', '.join(f'{p.name} ($object_guid={guids[p]})' for p in active)
        raise ValueError(
            f'{root}: cannot choose primary EFMI ini automatically; the folder holds '
            f'{len(active)} independent EFMI mods, each INI declares its own '
            f'$object_guid ({listed}); put each INI in a folder of its own and '
            'convert them one at a time'
        )
    raise ValueError(
        f'{root}: cannot choose primary EFMI ini automatically; found {names}'
    )


_OBJECT_GUID_LINE_RE = re.compile(
    r'^\s*global\s+(?:persist\s+)?\$object_guid\s*=\s*(-?\d+)',
    re.IGNORECASE | re.MULTILINE,
)


def _declared_object_guids(paths: list[Path]) -> dict[Path, int]:
    """Return ``{ini: $object_guid}`` for the INIs that declare one."""
    found: dict[Path, int] = {}
    for path in paths:
        try:
            text = path.read_text(encoding='utf-8', errors='replace')
        except OSError:
            continue
        match = _OBJECT_GUID_LINE_RE.search(text)
        if match:
            found[path] = int(match.group(1))
    return found
