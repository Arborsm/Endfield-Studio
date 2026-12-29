"""Final component post-processing stages for parsed EFMI mods."""
from __future__ import annotations

import json
from pathlib import Path
import re
import tempfile
from collections.abc import Mapping
from dataclasses import replace
from typing import Any
from typing import Callable

from studio.paths import Work, data_root
from studio.pipeline.efmi.expressions import eval_condition_default
from studio.pipeline.efmi.ini_parser import parse_ini
from studio.pipeline.efmi.material_setters import _split_conjunction
from studio.pipeline.efmi.material_setters import _strip_outer_parens
from studio.pipeline.efmi.model import ComponentDef
from studio.pipeline.efmi.model import DrawRange
from studio.pipeline.efmi.model import IniSection
from studio.pipeline.efmi.model import NativeIbOverride
from studio.pipeline.efmi.model import ResourceDef
from studio.pipeline.efmi.pass_eval import is_non_main_pass_condition
from studio.pipeline.efmi.rabbitfx_slots import handoff_kind
from studio.pipeline.efmi.texture_hash import _parse_texture_override_bindings
from studio.pipeline.efmi.texture_hash import is_unmodified_texture_dump
from studio.pipeline.efmi.texture_hash import official_texture_hashes

_TEX_PROP_RE = re.compile(r'^texture\.(\w+)\s*=\s*(\S+)\s*$')
_HASH_IN_FILENAME_RE = re.compile(r'\bt=([0-9a-f]{8})\b', re.IGNORECASE)

_OFFICIAL_HASH_ROLES_CACHE: tuple[
    tuple[tuple[str, int, int], ...], dict[str, set[str]]
] | None = None
_OFFICIAL_HASH_ROLES_DISK_VERSION = 1


def _official_hash_roles_cache_path() -> Path:
    return data_root() / Work.CACHE / 'textures' / 'official-hash-roles-v1.json'


def _load_disk_hash_roles(
    cache_path: Path, snapshot: tuple[tuple[str, int, int], ...]
) -> dict[str, set[str]] | None:
    try:
        doc = json.loads(cache_path.read_text(encoding='utf-8'))
    except (OSError, UnicodeError, ValueError):
        return None
    if not isinstance(doc, dict):
        return None
    if doc.get('version') != _OFFICIAL_HASH_ROLES_DISK_VERSION:
        return None
    raw_snap = doc.get('snapshot')
    if not isinstance(raw_snap, list):
        return None
    try:
        snap_tuple = tuple((str(item[0]), int(item[1]), int(item[2])) for item in raw_snap)
    except (TypeError, ValueError, IndexError):
        return None
    if snap_tuple != snapshot:
        return None
    raw_roles = doc.get('roles')
    if not isinstance(raw_roles, dict):
        return None
    roles: dict[str, set[str]] = {}
    for digest, props in raw_roles.items():
        if isinstance(props, list):
            roles[str(digest)] = {str(p) for p in props}
    return roles


def _save_disk_hash_roles(
    cache_path: Path,
    snapshot: tuple[tuple[str, int, int], ...],
    roles: dict[str, set[str]],
) -> None:
    tmp: Path | None = None
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {
                'version': _OFFICIAL_HASH_ROLES_DISK_VERSION,
                'snapshot': [list(entry) for entry in snapshot],
                'roles': {k: sorted(v) for k, v in sorted(roles.items())},
            },
            separators=(',', ':'),
        )
        with tempfile.NamedTemporaryFile(
            mode='w', encoding='utf-8', dir=cache_path.parent, delete=False, suffix='.tmp'
        ) as stream:
            tmp = Path(stream.name)
            stream.write(payload)
        tmp.replace(cache_path)
    except OSError:
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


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

    cache_path = _official_hash_roles_cache_path() if use_default else None
    if cache_path is not None:
        disk_roles = _load_disk_hash_roles(cache_path, snapshot)
        if disk_roles is not None:
            _OFFICIAL_HASH_ROLES_CACHE = (snapshot, disk_roles)
            return disk_roles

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
        if cache_path is not None:
            _save_disk_hash_roles(cache_path, snapshot, roles)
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
    """Drop non-main-colour-pass draws via the unified pass partial evaluator."""
    for comp in components.values():
        if comp.draws:
            comp.draws = [
                d
                for d in comp.draws
                if not any(is_non_main_pass_condition(c) for c in d.conditions)
            ]


_VAR_REF_RE = re.compile(r'\$[\\\w]+')
_VAR_EQ_01_RE = re.compile(r'^(\$[\\\w]+)\s*==\s*([01])$')


def _effective_file_textures(
    draw: DrawRange, resources: Mapping[str, ResourceDef]
) -> dict[str, str]:
    """Return ``{kind: res_name}`` keeping only file-backed texture bindings."""
    out: dict[str, str] = {}
    for kind, res_name in (draw.texture_refs or {}).items():
        res = resources.get(res_name)
        if res is not None and res.normalized_filename:
            out[kind] = res_name
    return out


def _effective_material_signature(
    draw: DrawRange, resources: Mapping[str, ResourceDef]
) -> tuple[Any, ...]:
    """Return the file-backed material signature of ``draw``."""
    eff_tex = tuple(sorted(_effective_file_textures(draw, resources).items()))
    eff_cutout = tuple(sorted((tuple(c), r) for c, r in draw.cutout_refs))
    eff_cb = tuple(
        sorted(
            (str(k), tuple(sorted(v.items())))
            for k, v in draw.color_bindings.items()
        )
    )
    return (eff_tex, eff_cutout, eff_cb)


def _normalized_conjuncts(predicates: list[str]) -> frozenset[str]:
    items: list[str] = []
    stack = list(predicates)
    while stack:
        raw = stack.pop()
        for tok in _split_conjunction(raw):
            inner = _strip_outer_parens(tok)
            if not inner:
                continue
            sub = _split_conjunction(inner)
            if len(sub) > 1:
                stack.extend(sub)
            else:
                items.append(inner)
    return frozenset(items)


def _unwrap_negation(expr: str) -> str | None:
    inner = _strip_outer_parens(expr)
    if inner.startswith('!') and not inner.startswith('!='):
        atom = _strip_outer_parens(inner[1:])
        return atom or None
    return None


def _are_complementary_conditions(
    a: str, b: str, binary_auto_vars: set[str]
) -> bool:
    na = _unwrap_negation(a)
    if na is not None and _strip_outer_parens(b) == na:
        return True
    nb = _unwrap_negation(b)
    if nb is not None and _strip_outer_parens(a) == nb:
        return True
    ma = _VAR_EQ_01_RE.match(_strip_outer_parens(a))
    mb = _VAR_EQ_01_RE.match(_strip_outer_parens(b))
    if ma and mb and ma.group(1).casefold() == mb.group(1).casefold():
        if (
            ma.group(1).casefold() in binary_auto_vars
            and {ma.group(2), mb.group(2)} == {'0', '1'}
        ):
            return True
    return False


def _collect_draw_referenced_vars(
    components: Mapping[int, ComponentDef]
) -> set[str]:
    vars_found: set[str] = set()
    for comp in components.values():
        for draw in comp.draws:
            for cond in draw.conditions:
                vars_found.update(_VAR_REF_RE.findall(cond))
            for cb_cond in draw.color_bindings:
                vars_found.update(_VAR_REF_RE.findall(str(cb_cond)))
            for cutout_conds, _res in draw.cutout_refs:
                for cc in cutout_conds:
                    vars_found.update(_VAR_REF_RE.findall(cc))
            if draw.ttl_alpha_expr:
                vars_found.update(_VAR_REF_RE.findall(draw.ttl_alpha_expr))
    return vars_found


def _collapse_material_variant_subgroup(
    subgroup: list[DrawRange],
    resources: Mapping[str, ResourceDef],
) -> DrawRange | None:
    """Fold a complete ``material_variant`` subgroup back to its geometry draw if equivalent."""
    if len(subgroup) < 2:
        return None
    geom_conds = list(subgroup[0].geometry_conditions or ())
    if any(
        d.conditions[: len(geom_conds)] != geom_conds for d in subgroup
    ):
        return None

    sigs = [_effective_material_signature(d, resources) for d in subgroup]
    # All draws must share identical cutout_refs and color_bindings.
    if any(s[1:] != sigs[0][1:] for s in sigs[1:]):
        return None

    # Find a unique !(guard) fallback branch when present.
    fallbacks = [
        d
        for d in subgroup
        if len(d.conditions[len(geom_conds) :]) == 1
        and _unwrap_negation(d.conditions[len(geom_conds)]) is not None
    ]

    # Case A: identical effective material signature across the entire subgroup.
    if all(s[0] == sigs[0][0] for s in sigs[1:]):
        if len(fallbacks) == 1:
            fb_guard = _unwrap_negation(fallbacks[0].conditions[len(geom_conds)])
            fb_guard_conj = _normalized_conjuncts([fb_guard]) if fb_guard else frozenset()
            has_narrowed_branch = any(
                _normalized_conjuncts(d.conditions[len(geom_conds) :]) != fb_guard_conj
                for d in subgroup
                if d is not fallbacks[0]
            )
        else:
            has_narrowed_branch = False
        if not has_narrowed_branch:
            rep = fallbacks[0] if fallbacks else subgroup[0]
            return replace(
                rep,
                conditions=list(geom_conds),
                material_variant=False,
                geometry_conditions=None,
                texture_refs=_effective_file_textures(rep, resources),
            )

    # Case A2: every differing branch under `guard` matches `color_bindings`
    # overlaid onto the `!(guard)` fallback's file-backed textures.
    color_bindings = subgroup[0].color_bindings
    if not color_bindings or len(fallbacks) != 1:
        return None

    fb = fallbacks[0]
    guard = _unwrap_negation(fb.conditions[len(geom_conds)])
    if not guard:
        return None
    guard_conjuncts = _normalized_conjuncts([guard])
    if not guard_conjuncts:
        return None
    base_tex = _effective_file_textures(fb, resources)

    cb_arms: list[tuple[frozenset[str], dict[str, str], dict[str, str]]] = []
    for arm_cond, arm_tex in color_bindings.items():
        arm_conj = _normalized_conjuncts([str(arm_cond)])
        if not arm_conj:
            return None
        arm_eff = {
            k: v
            for k, v in arm_tex.items()
            if (r := resources.get(v)) is not None and r.normalized_filename
        }
        cb_arms.append((arm_conj, arm_eff, dict(arm_tex)))

    covered_arms: set[int] = set()
    for d in subgroup:
        if d is fb:
            continue
        extra = d.conditions[len(geom_conds) :]
        conj = _normalized_conjuncts(extra)
        if not guard_conjuncts.issubset(conj):
            return None
        d_tex = _effective_file_textures(d, resources)
        implied = [
            idx
            for idx, (arm_conj, _arm_eff, _raw) in enumerate(cb_arms)
            if arm_conj.issubset(conj)
        ]
        if not implied:
            if d_tex != base_tex:
                return None
        else:
            merged = dict(base_tex)
            for idx in implied:
                _arm_conj, arm_eff, raw_arm = cb_arms[idx]
                if len(arm_eff) != len(raw_arm):
                    return None
                merged.update(arm_eff)
                covered_arms.add(idx)
            if d_tex != merged:
                return None

    if covered_arms != set(range(len(cb_arms))):
        return None

    return replace(
        fb,
        conditions=list(geom_conds),
        material_variant=False,
        geometry_conditions=None,
        texture_refs=base_tex,
    )


def _collapse_complementary_pair(
    a: DrawRange,
    b: DrawRange,
    resources: Mapping[str, ResourceDef],
    binary_auto_vars: set[str],
) -> DrawRange | None:
    """Fold two draws sharing effective material signature and differing by a complementary guard."""
    if _effective_material_signature(a, resources) != _effective_material_signature(b, resources):
        return None
    if len(a.conditions) != len(b.conditions) or not a.conditions:
        return None
    diff_indices = [
        idx
        for idx, (ca, cb) in enumerate(zip(a.conditions, b.conditions))
        if ca != cb
    ]
    if len(diff_indices) == 1:
        diff_idx = diff_indices[0]
        ca, cb = a.conditions[diff_idx], b.conditions[diff_idx]
        common = [c for idx, c in enumerate(a.conditions) if idx != diff_idx]
    else:
        # Handle identical condition sets in different order.
        rem_a = list(a.conditions)
        rem_b = list(b.conditions)
        common = []
        for cond in list(rem_a):
            if cond in rem_b:
                common.append(cond)
                rem_a.remove(cond)
                rem_b.remove(cond)
        if len(rem_a) != 1 or len(rem_b) != 1:
            return None
        ca, cb = rem_a[0], rem_b[0]

    if not _are_complementary_conditions(ca, cb, binary_auto_vars):
        return None

    clear_mv = a.material_variant and b.material_variant and not common
    return replace(
        a,
        conditions=common,
        material_variant=False if clear_mv else a.material_variant,
        geometry_conditions=None if clear_mv else a.geometry_conditions,
        texture_refs=_effective_file_textures(a, resources),
    )


def collapse_uav_only_material_variants(
    components: dict[int, ComponentDef],
    resources: Mapping[str, ResourceDef],
    key_swaps: dict[str, dict[str, Any]] | None = None,
    defaults: dict[str, int | float] | None = None,
) -> dict[str, Any]:
    """Fold material-variant draw splits whose only difference is runtime UAV state.

    Preserves every draw with distinct file-backed textures, cutouts,
    ``color_bindings``, TTL opacity, or geometry visibility.  After collapsing,
    removes any auto-synthesized ``key_swaps`` entry (no ``key`` and no
    ``section``) that was referenced before collapsing and is no longer
    referenced by any remaining draw.
    """
    del defaults  # reserved for callers passing full parse state
    before_vars_cf = {v.casefold() for v in _collect_draw_referenced_vars(components)}

    binary_auto_vars: set[str] = set()
    if key_swaps:
        for var_name, info in key_swaps.items():
            if info.get('key') or info.get('source_key'):
                continue
            vals = info.get('values')
            if vals and set(vals) == {0, 1}:
                binary_auto_vars.add(var_name.casefold())

    collapsed_draws = 0
    for comp in components.values():
        if len(comp.draws) < 2:
            continue

        # Preserve original relative ordering by grouping indices.
        # Draws with different index/vertex buffer bindings (e.g. an alternate
        # StockingBody IB sharing the same first/count) represent distinct
        # geometry and must never be folded together.
        groups: dict[tuple[Any, ...], list[int]] = {}
        for idx, draw in enumerate(comp.draws):
            gkey = (
                draw.first,
                draw.count,
                draw.mesh_name,
                tuple(sorted(draw.resources.items())),
                draw.ttl,
                draw.ttl_alpha,
                draw.ttl_alpha_expr,
                draw.ttl_mask_channel,
                draw.ttl_source,
                draw.inverse_atlas_uv,
            )
            groups.setdefault(gkey, []).append(idx)

        replacements: dict[int, DrawRange] = {}
        removed: set[int] = set()

        for indices in groups.values():
            if len(indices) < 2:
                continue

            # Phase 1: collapse complete material_variant=True subgroups
            # sharing identical geometry_conditions.
            mv_by_gcond: dict[tuple[str, ...], list[int]] = {}
            for idx in indices:
                d = comp.draws[idx]
                if d.material_variant and d.geometry_conditions is not None:
                    mv_by_gcond.setdefault(
                        tuple(d.geometry_conditions), []
                    ).append(idx)

            for mv_indices in mv_by_gcond.values():
                if len(mv_indices) < 2:
                    continue
                subgroup = [comp.draws[idx] for idx in mv_indices]
                collapsed = _collapse_material_variant_subgroup(
                    subgroup, resources
                )
                if collapsed is not None:
                    replacements[mv_indices[0]] = collapsed
                    for idx in mv_indices[1:]:
                        removed.add(idx)
                    collapsed_draws += len(mv_indices) - 1

            # Phase 2: fold complementary pairs among remaining draws in group.
            active = [idx for idx in indices if idx not in removed]
            changed = True
            while changed and len(active) >= 2:
                changed = False
                for pos_i in range(len(active)):
                    idx_i = active[pos_i]
                    di = replacements.get(idx_i, comp.draws[idx_i])
                    for pos_j in range(pos_i + 1, len(active)):
                        idx_j = active[pos_j]
                        dj = replacements.get(idx_j, comp.draws[idx_j])
                        merged = _collapse_complementary_pair(
                            di, dj, resources, binary_auto_vars
                        )
                        if merged is not None:
                            replacements[idx_i] = merged
                            removed.add(idx_j)
                            replacements.pop(idx_j, None)
                            active.pop(pos_j)
                            collapsed_draws += 1
                            changed = True
                            break
                    if changed:
                        break

        if removed:
            comp.draws = [
                replacements.get(idx, draw)
                for idx, draw in enumerate(comp.draws)
                if idx not in removed
            ]

    after_vars_cf = {v.casefold() for v in _collect_draw_referenced_vars(components)}
    dropped_variables: list[str] = []
    if key_swaps is not None:
        for var_name in sorted(list(key_swaps)):
            info = key_swaps[var_name]
            if info.get('key') or info.get('section'):
                continue
            low = var_name.casefold()
            if low in before_vars_cf and low not in after_vars_cf:
                del key_swaps[var_name]
                dropped_variables.append(var_name)

    return {
        'collapsed_draws': collapsed_draws,
        'dropped_variables': dropped_variables,
    }


_THIS_ASSIGN_RE = re.compile(r'^this\s*=\s*(?:ref\s+|res\s+|reference\s+)?(\S+)\s*$', re.I)


def collect_native_ib_overrides(
    sections: list[IniSection],
    resources: Mapping[str, ResourceDef],
    components: Mapping[int, ComponentDef],
) -> list[NativeIbOverride]:
    """Collect ``[TextureOverride*]`` sections that swap a native IB via ``this = <Resource>``.

    Targets mods such as ``Tail_Toggle.ini`` that keep native vertex buffers,
    skeleton, and materials untouched and conditionally replace only the index
    buffer with a degenerate-culled subset IB (e.g. ``KeepNativeParts.buf``).
    Sections already claimed by draw-carrying components or ``this = null``
    skips are ignored.
    """
    claimed_hashes = {
        (comp.hash or '').strip().lower()
        for comp in components.values()
        if comp.hash and (comp.draws or comp.ib_skip_only)
    }
    res_by_cf = {k.casefold(): v for k, v in resources.items()}
    overrides: list[NativeIbOverride] = []
    seen: set[tuple[str, int, str, tuple[str, ...]]] = set()

    for sec in sections:
        if not sec.name.lower().startswith('textureoverride'):
            continue
        sec_hash = (sec.kv.get('hash') or '').strip().lower()
        ic_raw = (sec.kv.get('match_index_count') or '').strip()
        if not sec_hash or not ic_raw or sec_hash in claimed_hashes:
            continue
        try:
            ic_val = int(ic_raw)
        except ValueError:
            continue
        if ic_val <= 0:
            continue
        try:
            first_val = int((sec.kv.get('match_first_index') or '0').strip() or 0)
        except ValueError:
            first_val = 0

        # Skip sections that do custom draw calls or explicit handling = skip.
        low_lines = [ln.strip().lower() for ln in sec.lines]
        if any(
            ln.startswith(('drawindexed', 'draw ='))
            or re.match(r'^handling\s*=\s*skip\b', ln)
            for ln in low_lines
        ):
            continue

        # Walk simple if / elif / else / endif condition stack.
        stack: list[tuple[list[str], str | None]] = []

        def _active_conds() -> tuple[str, ...]:
            out: list[str] = []
            for prior, current in stack:
                for p in prior:
                    out.append(f'!({p})')
                if current:
                    out.append(current)
            return tuple(out)

        for raw_line in sec.lines:
            line = raw_line.split(';', 1)[0].strip()
            if not line:
                continue
            low = line.lower()
            if low.startswith(('if ', 'if\t', 'if(')):
                cond = line[2:].strip()
                stack.append(([], cond))
                continue
            if low.startswith(('elif ', 'elif\t', 'elif(')) or low.startswith(('else if ', 'else if(')):
                if stack:
                    prior, prev = stack[-1]
                    if prev:
                        prior = [*prior, prev]
                    cond = line[4:].strip() if low.startswith('elif') else line[7:].strip()
                    stack[-1] = (prior, cond)
                continue
            if low == 'else':
                if stack:
                    prior, prev = stack[-1]
                    if prev:
                        prior = [*prior, prev]
                    stack[-1] = (prior, None)
                continue
            if low == 'endif':
                if stack:
                    stack.pop()
                continue
            m = _THIS_ASSIGN_RE.match(line)
            if not m:
                continue
            res_name = m.group(1).strip()
            if res_name.lower() == 'null':
                continue
            rdef = resources.get(res_name) or res_by_cf.get(res_name.casefold())
            if rdef is None or not rdef.normalized_filename:
                continue
            fmt = (rdef.format or '').strip().upper()
            fname = rdef.normalized_filename
            if fmt not in ('R32_UINT', 'R16_UINT') and not fname.lower().endswith(('.buf', '.ib')):
                continue
            ib_fmt = 'R16_UINT' if fmt == 'R16_UINT' else 'R32_UINT'
            conds = _active_conds()
            key = (sec_hash, ic_val, fname, conds)
            if key in seen:
                continue
            seen.add(key)
            overrides.append(
                NativeIbOverride(
                    section=sec.name,
                    hash=sec_hash,
                    match_first_index=first_val,
                    match_index_count=ic_val,
                    conditions=conds,
                    ib_resource=rdef.name,
                    ib_filename=fname,
                    ib_format=ib_fmt,
                )
            )
    return overrides
