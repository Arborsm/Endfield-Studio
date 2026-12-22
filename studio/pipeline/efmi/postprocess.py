"""Final component post-processing stages for parsed EFMI mods."""
from __future__ import annotations

import json
from pathlib import Path
import re
from collections.abc import Mapping
from typing import Callable

from studio.paths import data_root
from studio.pipeline.efmi.expressions import eval_condition_default
from studio.pipeline.efmi.ini_parser import parse_ini
from studio.pipeline.efmi.model import ComponentDef
from studio.pipeline.efmi.model import IniSection
from studio.pipeline.efmi.model import ResourceDef
from studio.pipeline.efmi.rabbitfx_slots import handoff_kind
from studio.pipeline.efmi.texture_hash import _parse_texture_override_bindings
from studio.pipeline.efmi.texture_hash import is_unmodified_texture_dump
from studio.pipeline.efmi.texture_hash import official_texture_hashes

_NON_COLOR_PASS_RE = re.compile(
    r'(?:\bvs\b|\$\w*pass\b)\s*==\s*20[0145]\b', re.IGNORECASE
)
_COLOR_PASS_RE = re.compile(r'\b20[23]\b')
_TEX_PROP_RE = re.compile(r'^texture\.(\w+)\s*=\s*(\S+)\s*$')
_HASH_IN_FILENAME_RE = re.compile(r'\bt=([0-9a-f]{8})\b', re.IGNORECASE)

_OFFICIAL_HASH_ROLES_CACHE: tuple[
    tuple[tuple[str, int, int], ...], dict[str, set[str]]
] | None = None


def _sources_snapshot(sources_dir: Path) -> tuple[tuple[str, int, int], ...]:
    """Build a cache-key snapshot of official ``.eff`` source package manifests."""
    if not sources_dir.is_dir():
        return ()
    entries: list[tuple[str, int, int]] = []
    for pkg in sorted(sources_dir.iterdir()):
        if not pkg.is_dir():
            continue
        manifest = pkg / 'source' / 'manifest.json'
        cache_file = pkg / 'source' / '.texture-hashes.json'
        probe = manifest if manifest.is_file() else cache_file
        if not probe.is_file():
            continue
        try:
            st = probe.stat()
        except OSError:
            continue
        entries.append((pkg.name, st.st_mtime_ns, st.st_size))
    return tuple(entries)


def _official_hash_shader_roles(
    sources_dir: Path | None = None,
) -> dict[str, set[str]]:
    """Map streamed official 8-hex texture hashes to ``.mat`` shader property names."""
    global _OFFICIAL_HASH_ROLES_CACHE
    use_default = sources_dir is None
    base_dir = (
        (data_root() / 'inputs' / 'eff-character-sources')
        if use_default
        else Path(sources_dir)
    )
    snapshot = _sources_snapshot(base_dir)
    if (
        use_default
        and _OFFICIAL_HASH_ROLES_CACHE is not None
        and _OFFICIAL_HASH_ROLES_CACHE[0] == snapshot
    ):
        return _OFFICIAL_HASH_ROLES_CACHE[1]

    roles: dict[str, set[str]] = {}
    if base_dir.is_dir():
        for pkg in sorted(base_dir.iterdir()):
            if not pkg.is_dir():
                continue
            mat_dir = pkg / 'materials'
            if not mat_dir.is_dir():
                continue
            manifest = pkg / 'source' / 'manifest.json'
            cache_file = pkg / 'source' / '.texture-hashes.json'
            hashes: dict[str, str] = {}
            if manifest.is_file():
                try:
                    hashes = official_texture_hashes(pkg)
                except (OSError, UnicodeError, ValueError, KeyError):
                    hashes = {}
            elif cache_file.is_file():
                try:
                    doc = json.loads(cache_file.read_text(encoding='utf-8'))
                    raw_h = doc.get('hashes') if isinstance(doc, dict) else None
                    if isinstance(raw_h, dict):
                        hashes = {str(k): str(v) for k, v in raw_h.items()}
                except (OSError, UnicodeError, ValueError):
                    hashes = {}
            if not hashes:
                continue
            section_props: dict[str, set[str]] = {}
            for mat_path in sorted(mat_dir.glob('*.mat')):
                try:
                    text = mat_path.read_text(
                        encoding='utf-8', errors='replace'
                    )
                except OSError:
                    continue
                for line in text.splitlines():
                    m = _TEX_PROP_RE.match(line.strip())
                    if m:
                        section_props.setdefault(m.group(2), set()).add(
                            m.group(1)
                        )
            for digest, author_sec in hashes.items():
                props = section_props.get(str(author_sec))
                if props:
                    roles.setdefault(str(digest).lower(), set()).update(props)

    if use_default:
        _OFFICIAL_HASH_ROLES_CACHE = (snapshot, roles)
    return roles


def _authoritative_kind_for_hash(
    digest: str, hash_roles: dict[str, set[str]]
) -> str | None:
    """Return the authoritative kind or ``'NonStandard'`` when ``digest`` is known."""
    if not digest:
        return None
    props = hash_roles.get(digest.lower())
    if not props:
        return None
    if '_BaseMap' in props or '_MainTex' in props:
        return 'Diffuse'
    if '_BumpMap' in props:
        return 'NormalMap'
    if '_MetallicGlossMap' in props:
        return 'LightMap'
    if '_EmissionMap' in props or '_EmissiveTex' in props:
        return 'Emissive'
    if '_HighlightMap' in props:
        return 'HighLightMap'
    if '_EmotionMap' in props:
        return 'EmotionMap'
    return 'NonStandard'


def harvest_fallback_component_textures(
    sections: list[IniSection],
    resources: dict[str, ResourceDef],
    components: dict[int, ComponentDef],
    root: Path,
    infer_texture_kind: Callable[[str], str | None],
    dds_dims: Callable[[Path], tuple[int, int]],
    sample_dds_rgb_stats: Callable[
        [Path], tuple[float, float, float, float] | None
    ],
    defaults: dict[str, int | float] | None = None,
) -> None:
    """Harvest ``[TextureOverride_Texture*]`` hash replacements per component.

    EFMI replaces streamed official textures by 8-hex hash while a component
    draws with the matching renderer.  The vanilla branch of such a selector is
    usually a bit-for-bit dump (and therefore skipped), but its ``Components-<id>``
    file name is the only thing that maps the hash to the components that use it.
    Variant branches (``if $gb_head_hair == 1 / this = ResourceX``) then carry the
    author's replacement texture for exactly those components.
    """
    this_tex_re = re.compile(
        r'^this\s*=\s*(?:(?:ref|res|reference)\s+)?(Resource[^\s;]+)',
        re.IGNORECASE,
    )
    comp_ids_in_name_re = re.compile(r'components-([\d-]+)', re.IGNORECASE)
    hash_roles = _official_hash_shader_roles()

    def component_ids(filename: str) -> tuple[int, ...]:
        match = comp_ids_in_name_re.search(filename or '')
        if not match:
            return ()
        ids = [int(tok) for tok in match.group(1).split('-') if tok.isdigit()]
        return tuple(ids) if ids and len(ids) < 4 else ()

    # Pass 1: learn which components each override hash/section belongs to from
    # every branch (the vanilla dump branch names the components it feeds).
    section_cids: dict[str, set[int]] = {}
    digest_cids: dict[str, set[int]] = {}
    override_sections: list[IniSection] = []
    for section in sections:
        if not section.name.lower().startswith('textureoverride_texture'):
            continue
        override_sections.append(section)
        sec_digest = str(section.kv.get('hash', '')).strip().lower()
        for raw in section.lines:
            tm = this_tex_re.match(raw.partition(';')[0].strip())
            if not tm:
                continue
            res_obj = resources.get(tm.group(1))
            if not res_obj or not res_obj.normalized_filename:
                continue
            ids = component_ids(res_obj.normalized_filename)
            if not ids:
                continue
            section_cids.setdefault(section.name, set()).update(ids)
            if sec_digest:
                digest_cids.setdefault(sec_digest, set()).update(ids)

    fallback_candidates: dict[tuple[int, str], list[tuple[tuple, str]]] = {}
    for section in override_sections:
        sec_digest = str(section.kv.get('hash', '')).strip().lower()
        cids = sorted(
            section_cids.get(section.name) or digest_cids.get(sec_digest) or ()
        )
        if not cids:
            continue
        digest, bindings, _malformed = _parse_texture_override_bindings(
            section, {name.casefold(): res for name, res in resources.items()}, set()
        )
        if not bindings:
            continue
        digest = digest or sec_digest
        for conditions, res_name, res_obj in bindings:
            if res_obj is None or not res_obj.normalized_filename:
                continue
            fpath = root / res_obj.normalized_filename
            if not fpath.is_file():
                continue
            if digest and is_unmodified_texture_dump(fpath, digest):
                continue
            auth_kind = _authoritative_kind_for_hash(digest, hash_roles)
            if auth_kind == 'NonStandard':
                continue
            kind = auth_kind or infer_texture_kind(res_name)
            if kind not in (
                'Diffuse',
                'NormalMap',
                'LightMap',
                'Emissive',
                'EmotionMap',
            ):
                continue
            w, h = dds_dims(fpath)
            area = w * h
            nonzero_ratio = 1.0
            if kind == 'Diffuse' and fpath.suffix.lower() == '.dds':
                stats = sample_dds_rgb_stats(fpath)
                if stats is not None:
                    _, nonzero_ratio, _, _ = stats
            elif kind == 'Emissive' and fpath.suffix.lower() == '.dds':
                stats = sample_dds_rgb_stats(fpath)
                if stats is not None:
                    rgb_mean_max, nonzero_ratio, _, _ = stats
                    # Pure-black zero-emission vanilla dumps carry no custom glow.
                    if rgb_mean_max < 0.001 and nonzero_ratio == 0.0:
                        continue
            elif kind == 'LightMap' and fpath.suffix.lower() == '.dds':
                if area and area < 512 * 512:
                    continue
                stats = sample_dds_rgb_stats(fpath)
                if stats is not None:
                    rgb_mean_max, nonzero_ratio, _, _ = stats
                    if rgb_mean_max < 0.005 and nonzero_ratio < 0.01:
                        continue
            default_match = 1
            if conditions:
                evaluated = eval_condition_default(
                    ' && '.join(f'({cond})' for cond in conditions),
                    defaults or {},
                )
                default_match = 0 if evaluated is False else 1
            branch_ids = component_ids(res_obj.normalized_filename) or tuple(cids)
            auth_bonus = 1 if auth_kind == kind else 0
            score = (
                default_match,
                auth_bonus,
                area,
                round(nonzero_ratio, 3),
                -len(branch_ids),
            )
            for cid in branch_ids:
                if cid in components:
                    fallback_candidates.setdefault((cid, kind), []).append(
                        (score, res_name)
                    )

    for (cid, kind), cand_list in fallback_candidates.items():
        comp = components.get(cid)
        if comp is None:
            continue
        cand_list.sort(key=lambda item: item[0], reverse=True)
        best_res = cand_list[0][1]
        if kind not in comp.texture_refs:
            comp.texture_refs[kind] = best_res
        for d in comp.draws:
            existing_res = d.texture_refs.get(kind)
            existing_ok = bool(
                existing_res
                and existing_res in resources
                and resources[existing_res].normalized_filename
            )
            if not existing_ok and not any(
                kind in branch_tex for branch_tex in d.color_bindings.values()
            ):
                d.texture_refs[kind] = best_res



# The resource name runs to the first whitespace or comment: a name may carry
# a hyphen (``Resource_Body-D``) or start with one after ``Resource``, and
# ``[\w.]+`` stopped at it, looked up the truncated name and found nothing.
_RABBIT_BIND_RE = re.compile(
    r'Resource\\(?:EFMITTL|RabbitFX)\\([A-Za-z0-9_]+)\s*=\s*'
    r'(?:(?:ref|res|reference)\s+)?(null|Resource[^\s;]+)',
    re.IGNORECASE,
)
_MODULE_POOL_SPLIT = re.compile(r'\\')


def _draw_component_sections(sections, cid: int):
    """Yield the draw command list of one component (``CommandList_Draw_ComponentN``)."""
    pattern = re.compile(rf'component{cid}\b', re.IGNORECASE)
    for section in sections:
        name = getattr(section, 'name', '') or ''
        low = name.casefold()
        if 'commandlist' not in low or 'draw' not in low:
            continue
        if pattern.search(name):
            yield section



# Transient / dumped textures must never occupy a material's semantic slots.
# A vanilla dump (``vanilla_t14_*.dds``, the game's own texture of ps-t14
# saved by a mod) and the staging names a mod parks a slot under while it
# borrows it (``*Backup*``, ``*Saved*``, ``SlotEntry*``, ``CutoutSelected``)
# are shader-private data — when one of them already sits in
# ``component.texture_refs`` (collected from a backup/restore branch), the
# correct RabbitFx Diffuse/LightMap/NormalMap binding must override it.
#
# The staging names are the ones ``command_parser`` refuses to bind
# (``_is_backup_or_null_resource``), so both layers agree on what is a
# staging name.  A slot number in a name is NOT one: a mod's extracted
# textures are routinely named after the slot they came from
# (``ResourceTexture_ps-t13_Body_D`` is the body diffuse), so a ``ps-t1\d``
# pattern here would drop every such texture.
_POLLUTED_RESOURCE_RE = re.compile(
    r'(vanilla_t1\d|backup|saved|slotentry|cutoutselected)', re.IGNORECASE
)


def is_polluted_binding(resource_name: str, resources: Mapping[str, Any]) -> bool:
    """True when ``resource_name`` is a vanilla dump or a staging name, not a material texture.

    Decided on the resource name and on the file it loads, so a staging
    alias of a clean file and a clean alias of a dumped file are both caught.
    """
    if _POLLUTED_RESOURCE_RE.search(resource_name or ''):
        return True
    resource = resources.get(resource_name)
    if resource is not None:
        fname = (resource.normalized_filename or resource.filename or '').lower()
        stem = fname.rsplit('.', 1)[0].rsplit('/', 1)[-1].rsplit('\\', 1)[-1]
        if _POLLUTED_RESOURCE_RE.search(stem):
            return True
    return False


def harvest_command_list_default_textures(
    sections,
    resources: dict[str, ResourceDef],
    components: dict[int, ComponentDef],
    defaults: dict[str, int | float] | None = None,
) -> int:
    """Resolve RabbitFX/EFMITTL textures bound only inside switch branches.

    Such mods never bind a texture unconditionally, so the converter kept variant
    arms but no base texture and exported no author material (vanilla hair).  The
    draw command list is replayed at the persisted default switch values and the
    resulting bindings fill the component's missing base kinds.
    """
    from studio.pipeline.efmi.command_parser import BranchTracker
    from studio.pipeline.efmi.expressions import eval_condition_default

    defaults_map = defaults or {}
    filled = 0
    for cid, component in sorted(components.items()):
        if not component.draws:
            continue
        for section in _draw_component_sections(sections, cid):
            tracker = BranchTracker()
            current: dict[str, str] = {}
            for raw in getattr(section, 'lines', ()):
                line = raw.partition(';')[0].strip()
                if not line:
                    continue
                low = line.casefold()
                if low.startswith('if '):
                    tracker.push_if(line[3:].strip())
                    continue
                if low.startswith('elif '):
                    tracker.next_elif(line[5:].strip())
                    continue
                if low.startswith('else if '):
                    tracker.next_elif(line[8:].strip())
                    continue
                if low == 'else':
                    tracker.next_else()
                    continue
                if low == 'endif':
                    tracker.pop_endif()
                    continue
                match = _RABBIT_BIND_RE.search(line)
                if not match:
                    continue
                bindings = [c for c in tracker.conditions if c.strip()]
                verdict = True
                if bindings:
                    verdict = eval_condition_default(
                        ' && '.join(f'({cond})' for cond in bindings), defaults_map
                    )
                if verdict is False:
                    continue
                kind = handoff_kind(match.group(1))
                resource_name = match.group(2)
                if resource_name.casefold() == 'null':
                    current.pop(kind, None)
                    continue
                resource = resources.get(resource_name)
                if resource is None or not resource.normalized_filename:
                    continue
                current[kind] = resource_name
            for kind, resource_name in current.items():
                existing = component.texture_refs.get(kind)
                if existing and not is_polluted_binding(existing, resources):
                    continue
                component.texture_refs[kind] = resource_name
                filled += 1
            if current:
                break

    # Arcane-style mods bind ``Resource\RabbitFx\Diffuse`` directly inside the
    # component's ``[TextureOverride_*]`` section (next to ``run = CommandList\RabbitFx\SetTextures``)
    # instead of a ``CommandList_Draw_ComponentN`` body.  Without these bindings the
    # converter used to fall back to unrelated noise/staging textures and export
    # them as _BaseMap/_BumpMap — the rainbow-artifact regression.
    override_bind_re = _RABBIT_BIND_RE
    for cid, component in sorted(components.items()):
        if not component.hash:
            continue
        hash_tok = str(component.hash).lower()
        for section in sections:
            name = (getattr(section, 'name', '') or '').casefold()
            if not name.startswith('textureoverride'):
                continue
            if hash_tok not in name:
                continue
            tracker = BranchTracker()
            current: dict[str, str] = {}
            for raw in getattr(section, 'lines', ()):
                line = raw.partition(';')[0].strip()
                if not line:
                    continue
                low = line.casefold()
                if low.startswith('if '):
                    tracker.push_if(line[3:].strip())
                    continue
                if low.startswith('elif '):
                    tracker.next_elif(line[5:].strip())
                    continue
                if low.startswith('else if '):
                    tracker.next_elif(line[8:].strip())
                    continue
                if low == 'else':
                    tracker.next_else()
                    continue
                if low == 'endif':
                    tracker.pop_endif()
                    continue
                match = override_bind_re.search(line)
                if not match:
                    continue
                bindings = [c for c in tracker.conditions if c.strip()]
                verdict = True
                if bindings:
                    verdict = eval_condition_default(
                        ' && '.join(f'({cond})' for cond in bindings), defaults_map
                    )
                if verdict is False:
                    continue
                kind = handoff_kind(match.group(1))
                resource_name = match.group(2)
                if resource_name.casefold() == 'null':
                    current.pop(kind, None)
                    continue
                resource = resources.get(resource_name)
                if resource is None or not resource.normalized_filename:
                    continue
                current[kind] = resource_name
            for kind, resource_name in current.items():
                existing = component.texture_refs.get(kind)
                if existing and not is_polluted_binding(existing, resources):
                    continue
                component.texture_refs[kind] = resource_name
                filled += 1
    return filled


def apply_ib_skip_components(
    root: Path,
    ini_path: Path,
    sections: list[IniSection],
    components: dict[int, ComponentDef],
) -> None:
    """Register empty-draw ``handling = skip`` overrides as ``ib_skip_only`` components.

    Such an override *is* the skip, so every component registered here is
    ``taken_over`` as well: the official draw is suppressed and nothing of the
    author's replaces it.
    """
    existing_match_counts = {
        c.match_index_count for c in components.values() if c.match_index_count
    }
    draw_probe_re = re.compile(
        r'(?:drawindexed|run\s*=\s*CommandList_Draw_)', re.IGNORECASE
    )
    skip_section_sources: list[IniSection] = [
        sec
        for sec in sections
        if sec.name.lower().startswith('textureoverride')
        and not any(draw_probe_re.search(raw) for raw in sec.lines)
    ]
    for sib in sorted(root.glob('*.ini')):
        if sib == ini_path or sib.name.lower().startswith('disabled'):
            continue
        stem = sib.stem.lower()
        if 'ibskip' not in stem and 'skip' not in stem:
            continue
        try:
            _, sib_sections = parse_ini(sib)
            skip_section_sources.extend(sib_sections)
        except (OSError, UnicodeError, ValueError):
            continue
    for ssec in skip_section_sources:
        if not ssec.name.lower().startswith('textureoverride'):
            continue
        if any(draw_probe_re.search(raw) for raw in ssec.lines):
            continue
        has_skip = str(ssec.kv.get('handling', '')).strip().lower() == 'skip' or any(
            re.fullmatch(
                r'handling\s*=\s*skip',
                raw.partition(';')[0].strip(),
                re.IGNORECASE,
            )
            for raw in ssec.lines
        )
        if not has_skip:
            # `this = null` (or 0) is the short form used by newer XXMI mods:
            # it replaces the matched resource with nothing, i.e. hides it.
            has_skip = str(ssec.kv.get('this', '')).strip().lower() in ('null', '0') or any(
                re.fullmatch(r'this\s*=\s*(?:null|0)\b', raw.partition(';')[0].strip(), re.IGNORECASE)
                for raw in ssec.lines
            )
        if not has_skip:
            continue
        mc_raw = ssec.kv.get('match_index_count', '')
        if not mc_raw.isdigit():
            m_ib = re.search(r'_([0-9A-Fa-f]{8})_(\d+)_(\d+)$', ssec.name)
            if m_ib:
                mc_raw = m_ib.group(2)
        if not mc_raw.isdigit():
            continue
        mc = int(mc_raw)
        if mc in existing_match_counts:
            continue
        existing_match_counts.add(mc)
        next_cid = (max(components) + 1) if components else 0
        components[next_cid] = ComponentDef(
            next_cid,
            hash=ssec.kv.get('hash'),
            match_index_count=mc,
            match_first_index=(
                int(ssec.kv['match_first_index'])
                if ssec.kv.get('match_first_index', '').isdigit()
                else 0
            ),
            bone_index_offset=next_cid * 4096,
            ib_skip_only=True,
            taken_over=True,
        )


def resolve_skeleton_layout(
    sections: list[IniSection], components: dict[int, ComponentDef]
) -> bool:
    """Assign deterministic disjoint bone offsets when no merged skeleton exists."""
    from studio.pipeline.shared.bone_slots import scan_merged_skeleton_ranges

    has_merged_skeleton = bool(scan_merged_skeleton_ranges(sections))
    if not has_merged_skeleton:
        for cid, comp in components.items():
            comp.bone_index_offset = cid * 4096
    return has_merged_skeleton


def filter_non_color_pass_draws(components: dict[int, ComponentDef]) -> None:
    """Drop VELO CrossIB provider shadow/depth/outline-only draws."""

    def _is_non_color_pass_condition(cond: str) -> bool:
        if '!=' in cond:
            return False
        low = cond.lower()
        if 'pass' not in low and 'vs' not in low:
            return False
        if not _NON_COLOR_PASS_RE.search(cond):
            return False
        if _COLOR_PASS_RE.search(cond):
            return False
        return True

    for comp in components.values():
        if comp.draws:
            comp.draws = [
                d
                for d in comp.draws
                if not any(
                    _is_non_color_pass_condition(c) for c in d.conditions
                )
            ]
