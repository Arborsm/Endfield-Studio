"""EFMI/XXMI source-mod directory discovery, scanning, and shared-namespace preservation."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
from typing import Any

from studio import platform_compat as pc
from studio.core.characters import clean_efmi_folder_name
from studio.core.characters import is_generic_or_numeric_mod_leaf
from studio.core.characters import meaningful_efmi_mod_name
from studio.core.mod_library.scanner import SKIP_INI_TOKENS

_DISABLED_PART_RE = re.compile(r'^disabled(?:$|[\s_\-].*)', re.IGNORECASE)
_EXACT_SKIP_SCAN_DIRS = frozenset({
    'shaderfixes',
    'rabbitfx',
    'efmittl',
    'orfix',
    'texfx',
    'buffervalues',
    'crossib',
    'hairlineskip',
    'ibskip',
    'core',
    'libs',
    'lib',
    'utils',
    'tools',
    'backups',
    'backup',
    'textures',
    'meshes',
    'buffers',
    'shaders',
    'gui',
    '_shared_ns',
    '__pycache__',
})

_NAMESPACE_DECL_RE = re.compile(r'^\s*namespace\s*=\s*([^\s;#]+)', re.IGNORECASE)
_CROSS_NS_REF_RE = re.compile(
    r'(?:^|[^A-Za-z0-9_])(?:\$|CommandList|Resource|CustomShader)\\([A-Za-z0-9_.\-]+)\\([A-Za-z0-9_.]+)',
    re.IGNORECASE,
)
_ASSET_KV_RE = re.compile(
    r'^\s*(?:filename|vs|ps|cs|gs|hs|ds)\s*=\s*([^;\r\n]+)',
    re.IGNORECASE | re.MULTILINE,
)
_GLOBAL_VAR_DECL_RE = re.compile(
    r'^\s*global\s+(?:(?:persist|locked)\s+)*(\$[A-Za-z_]\w*)(?:\s*=\s*[^;\r\n]*)?\s*(?:;.*)?$',
    re.IGNORECASE,
)
_IDENTITY_RUNTIME_VARS = frozenset({
    '$object_guid',
    '$mesh_vertex_count',
    '$component_count',
    '$bones_count',
    '$max_instance_count',
    '$mod_id',
    '$mod_enabled',
    '$object_detected',
    '$lod_level',
    '$lod_detected',
    '$mesh_lod',
    '$merged_skeleton_initialized',
    '$required_efmi_version',
})


def is_disabled_rel_path(rel: Path) -> bool:
    """Return True if any path segment in ``rel`` carries a ``DISABLED`` marker."""
    return any(bool(_DISABLED_PART_RE.match(part)) for part in rel.parts)


def _wine_xxmi_mod_dirs() -> list[Path]:
    """XXMI/EFMI mod directories inside Wine prefixes (Linux/macOS hosts)."""
    results: list[Path] = []
    for _label, prefix in pc.wine_prefix_roots():
        users = prefix / 'drive_c' / 'users'
        try:
            user_dirs = sorted(child for child in users.iterdir() if child.is_dir())
        except OSError:
            continue
        for user in user_dirs:
            if user.name.lower() in ('public', 'default', 'default user', 'all users'):
                continue
            for appdata in (user / 'AppData' / 'Roaming', user / 'AppData' / 'Local'):
                for launcher in (appdata / 'XXMI Launcher', appdata / 'XXMI', appdata / 'EFMI'):
                    results.extend([
                        launcher / 'EFMI' / 'Mods',
                        launcher / 'Mods',
                        launcher / 'Resources' / 'Packages' / 'EFMI' / 'Mods',
                    ])
                    config_file = launcher / 'XXMI Launcher Config.json'
                    if not config_file.is_file():
                        continue
                    try:
                        config = json.loads(
                            config_file.read_text(encoding='utf-8-sig', errors='ignore')
                        )
                        importer = (
                            ((config.get('Importers') or {}).get('EFMI') or {}).get('Importer')
                            or {}
                        )
                        configured = str(importer.get('importer_folder') or '').strip()
                    except (OSError, ValueError, TypeError):
                        continue
                    if not configured:
                        continue
                    translated = pc.to_host_path(configured, prefix=prefix)
                    if translated is not None:
                        results.append(translated / 'Mods')
    return results


def detect_efmi_mods_dirs(root: Path | None = None) -> list[str]:
    """Auto-detect common EFMI / XXMI Launcher Mods directories."""
    cands: list[Path] = []
    env_dir = os.environ.get('EFMI_MODS_DIR')
    if env_dir:
        cands.append(Path(env_dir).expanduser())

    xxmi_roots: list[Path] = []
    for env_base in ('APPDATA', 'LOCALAPPDATA', 'USERPROFILE'):
        val = os.environ.get(env_base)
        if val:
            xxmi_roots.extend([
                Path(val) / 'XXMI Launcher',
                Path(val) / 'XXMI',
            ])
    if not pc.NATIVE_WINDOWS:
        cands.extend(_wine_xxmi_mod_dirs())
    if os.name == 'nt':
        try:
            import winreg
            for hive, sub in (
                (winreg.HKEY_CURRENT_USER, r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall'),
                (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall'),
                (
                    winreg.HKEY_LOCAL_MACHINE,
                    r'SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall',
                ),
            ):
                try:
                    with winreg.OpenKey(hive, sub) as ukey:
                        idx = 0
                        while True:
                            try:
                                cn = winreg.EnumKey(ukey, idx)
                                idx += 1
                            except OSError:
                                break
                            try:
                                with winreg.OpenKey(ukey, cn) as ckey:
                                    disp = str(winreg.QueryValueEx(ckey, 'DisplayName')[0])
                                    if 'xxmi' in disp.lower() or 'efmi' in disp.lower():
                                        loc = (
                                            str(winreg.QueryValueEx(ckey, 'InstallLocation')[0])
                                            .strip()
                                            .strip('"')
                                        )
                                        if loc:
                                            xxmi_roots.append(Path(loc))
                            except OSError:
                                pass
                except OSError:
                    pass
        except (ImportError, OSError):
            pass

    for xr in xxmi_roots:
        cfg_file = xr / 'XXMI Launcher Config.json'
        if cfg_file.is_file():
            try:
                cfg = json.loads(cfg_file.read_text(encoding='utf-8-sig', errors='ignore'))
                efmi_imp = ((cfg.get('Importers') or {}).get('EFMI') or {}).get('Importer') or {}
                imp_folder = str(efmi_imp.get('importer_folder') or '').strip()
                if imp_folder:
                    p = Path(imp_folder)
                    cands.append(p / 'Mods' if p.is_absolute() else (xr / p / 'Mods'))
            except (OSError, ValueError, TypeError):
                pass
        cands.extend([
            xr / 'EFMI' / 'Mods',
            xr / 'Resources' / 'Packages' / 'EFMI' / 'Mods',
        ])

    for env_base in ('APPDATA', 'LOCALAPPDATA', 'USERPROFILE'):
        val = os.environ.get(env_base)
        if val:
            cands.append(Path(val) / 'EFMI' / 'Mods')

    for drv in 'CDEFGHIJKLMNOPQRSTUVWXYZ':
        if not Path(f'{drv}:/').exists():
            continue
        for rel in (
            'XXMI Launcher/EFMI/Mods',
            'Games/XXMI Launcher/EFMI/Mods',
            'Games/EFMI/Mods',
            'EFMI/Mods',
            'Software/XXMI Launcher/EFMI/Mods',
            'Tools/XXMI Launcher/EFMI/Mods',
        ):
            cands.append(Path(f'{drv}:/{rel}'))
    if root is not None:
        cands.append(Path(root) / 'inputs' / 'efmi-mods')

    found: list[str] = []
    seen: set[str] = set()
    for c in cands:
        try:
            if c.is_dir():
                rc = str(c.resolve())
                key = rc.lower() if pc.NATIVE_WINDOWS else rc
                if key not in seen:
                    seen.add(key)
                    found.append(rc)
        except OSError:
            pass
    return found


def looks_like_efmi_character_mod(folder: Path) -> Path | None:
    """Return main INI path if folder looks like an EFMI/XXMI character or weapon mod root."""
    return _classify_efmi_folder(folder)[0]


def _score_efmi_ini_text(txt: str) -> int:
    low = txt.lower()
    if '[mod]' in low and 'target.path=' in low:
        return -1
    score = 0
    if 'textureoverride' in low:
        score += 4
    if 'drawindexed' in low:
        score += 4
    if 'commandlist_draw_' in low or 'efmiv1' in low:
        score += 3
    if 'vb0' in low or 'ib =' in low or 'ib=' in low:
        score += 2
    return score


def _classify_efmi_folder(folder: Path) -> tuple[Path | None, bool]:
    """Return ``(main INI path, matched-via-primary-pass)`` for an EFMI mod folder."""
    try:
        primary: list[Path] = []
        secondary: list[Path] = []
        with os.scandir(folder) as it:
            for dent in it:
                name = dent.name
                if os.path.splitext(name)[1].lower() != '.ini':
                    continue
                if not dent.is_file():
                    continue
                p = Path(dent.path)
                low = name.lower()
                if any(tok in low for tok in SKIP_INI_TOKENS):
                    secondary.append(p)
                else:
                    primary.append(p)
        if not primary and not secondary:
            from studio.core.modular_ini import modular_inis
            _, mod_inis = modular_inis(folder)
            for p in mod_inis:
                low = p.name.lower()
                if any(tok in low for tok in SKIP_INI_TOKENS):
                    secondary.append(p)
                else:
                    primary.append(p)
    except OSError:
        return None, False
    if not primary and not secondary:
        return None, False

    def score_ini(ini: Path) -> int:
        try:
            txt = ini.read_text(encoding='utf-8', errors='ignore')
        except OSError:
            return -1
        return _score_efmi_ini_text(txt)

    def best_of(candidates: list[Path]) -> Path | None:
        best_ini = None
        best_score = -1
        for ini in candidates:
            score = score_ini(ini)
            if score >= 6 and score > best_score:
                best_score = score
                best_ini = ini
        return best_ini

    found = best_of(primary)
    if found is not None:
        return found, True
    return best_of(secondary), False


_MAX_MOD_DEPTH = 5


def _scan_candidate(folder: Path) -> tuple[Path | None, bool]:
    """Return (main INI, descend into children) for both scans and mutation checks."""
    if folder.name.startswith('.') or folder.is_symlink() or folder.is_junction():
        return None, False
    ini, primary_hit = _classify_efmi_folder(folder)
    if folder.name.lower() in _EXACT_SKIP_SCAN_DIRS and not primary_hit:
        return None, False
    return ini, ini is None


def is_scanned_efmi_mod(base: Path, rel: Path) -> bool:
    """Follow one scan branch, stopping at a wrapper exclusion or an earlier mod root."""
    if not 1 <= len(rel.parts) <= _MAX_MOD_DEPTH:
        return False
    current = base
    for part in rel.parts:
        current /= part
        ini, descend = _scan_candidate(current)
        if not descend:
            return ini is not None and current == base / rel
    return False


def scan_efmi_mods_dir(
    efmi_mods_dir: Path,
    existing_library_folders: set[str] | None = None,
    include_disabled: bool = True,
) -> list[dict[str, Any]]:
    """Recursively discover convertible EFMI/XXMI mods inside an EFMI Mods directory.

    Recurses cleanly into ``DISABLED`` / ``DISABLED_`` / ``DISABLED `` wrapper
    directories and exposes ``enabled`` / ``disabled`` metadata on each entry.
    """
    base = Path(efmi_mods_dir).resolve()
    if not base.is_dir():
        return []
    existing_norm = {
        re.sub(r'[^a-z0-9\u4e00-\u9fff]+', '', n.lower().removesuffix('-eff'))
        for n in (existing_library_folders or set())
    }

    results: list[dict[str, Any]] = []

    def walk(cur: Path, depth: int, rel_parts: tuple[str, ...]) -> None:
        if depth > _MAX_MOD_DEPTH:
            return
        if depth:
            is_disabled = any(bool(_DISABLED_PART_RE.match(part)) for part in rel_parts)
            if is_disabled and not include_disabled:
                return
            main_ini, descend = _scan_candidate(cur)
            if main_ini is not None:
                display_name = meaningful_efmi_mod_name(cur, stop_at=base)
                norm_name = re.sub(r'[^a-z0-9\u4e00-\u9fff]+', '', display_name.lower())
                already = norm_name in existing_norm or any(
                    norm_name and (norm_name in ex or ex in norm_name)
                    for ex in existing_norm
                    if len(ex) >= 5
                )
                results.append({
                    'name': display_name,
                    'folder_name': rel_parts[-1],
                    'path': str(cur),
                    'ini': main_ini.relative_to(cur).as_posix(),
                    'already_in_library': already,
                    'enabled': not is_disabled,
                    'disabled': is_disabled,
                })
            if not descend:
                return
        try:
            with os.scandir(cur) as it:
                children = sorted(
                    ((d.name, d.path) for d in it if d.is_dir(follow_symlinks=False)),
                    key=lambda item: item[0].lower(),
                )
        except OSError:
            return
        for cname, cpath in children:
            walk(Path(cpath), depth + 1, (*rel_parts, cname))

    walk(base, 0, ())
    return results


def _declared_ini_namespace(txt: str) -> str:
    """Extract the top-level ``namespace = ...`` header before the first ``[Section]``."""
    for raw_line in txt.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith(';'):
            continue
        if stripped.startswith('['):
            break
        m = _NAMESPACE_DECL_RE.match(stripped)
        if m:
            return m.group(1).strip()
    return ''


def _copy_ini_and_referenced_assets(
    ini_path: Path,
    ini_text: str,
    anc_root: Path,
    tree_root: Path,
    dest_base: Path,
) -> None:
    """Copy a shared controller INI and any local assets it references into ``dest_base``."""
    tree_resolved = tree_root.resolve()
    rel_ini = ini_path.resolve().relative_to(anc_root.resolve())
    dst_ini = dest_base / rel_ini
    dst_ini.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ini_path, dst_ini)

    ini_dir = ini_path.parent.resolve()
    for m in _ASSET_KV_RE.finditer(ini_text):
        raw_ref = m.group(1).strip().strip('"').replace('\\', '/')
        if not raw_ref or raw_ref.lower() == 'null' or ':' in raw_ref or raw_ref.startswith('/'):
            continue
        src_asset = (ini_dir / raw_ref).resolve()
        if not src_asset.is_file():
            continue
        if tree_resolved != src_asset and tree_resolved not in src_asset.parents:
            continue
        try:
            rel_asset = src_asset.relative_to(anc_root.resolve())
        except ValueError:
            continue
        dst_asset = dest_base / rel_asset
        if not dst_asset.exists():
            dst_asset.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_asset, dst_asset)


def _extract_pure_namespace_stub(
    namespace_name: str,
    provider_text: str,
    referenced_vars: set[str],
) -> str:
    """Build a non-draw ``namespace`` controller INI stub from a sibling character INI.

    Preserves ``[Constants]`` user-state declarations and keyboard ``[Key*]`` / pure
    variable-cycle ``[CommandList*]`` sections for ``namespace_name`` while excluding
    all mesh/texture/shader/override sections so the receiving sub-mod's geometry and
    materials are never polluted by its sibling mod.
    """
    sections: list[tuple[str, list[str]]] = []
    cur_header = ''
    cur_lines: list[str] = []
    for line in provider_text.splitlines():
        s = line.strip()
        if s.startswith('[') and s.endswith(']'):
            if cur_header:
                sections.append((cur_header, cur_lines))
            cur_header = s[1:-1].strip()
            cur_lines = []
        elif cur_header:
            cur_lines.append(line)
    if cur_header:
        sections.append((cur_header, cur_lines))

    constants_lines: list[str] = []
    key_blocks: list[tuple[str, list[str]]] = []
    needed_cmds: set[str] = set()
    cmd_map: dict[str, tuple[str, list[str]]] = {}

    for header, lines in sections:
        h_low = header.lower()
        if h_low == 'constants':
            for raw in lines:
                m = _GLOBAL_VAR_DECL_RE.match(raw)
                if not m:
                    continue
                vname = m.group(1).lower()
                if vname in _IDENTITY_RUNTIME_VARS:
                    continue
                if 'persist' in raw.lower() or vname in referenced_vars:
                    constants_lines.append(raw.strip())
        elif h_low.startswith('commandlist'):
            cmd_map[h_low] = (header, lines)
        elif h_low.startswith('key'):
            joined_low = '\n'.join(lines).lower()
            if any(btn in joined_low for btn in ('vk_lbutton', 'vk_rbutton', 'vk_mbutton')):
                continue
            touches_ref = any(v in joined_low for v in referenced_vars)
            run_target = ''
            for raw in lines:
                kv = raw.partition(';')[0].strip()
                if kv.lower().startswith('run'):
                    _, _, rhs = kv.partition('=')
                    run_target = rhs.strip().lower()
            if touches_ref or run_target:
                key_blocks.append((header, lines, run_target, touches_ref))  # type: ignore[arg-type]

    kept_key_sections: list[tuple[str, list[str]]] = []
    for item in key_blocks:
        header, lines, run_target, touches_ref = item  # type: ignore[misc]
        if touches_ref:
            kept_key_sections.append((header, lines))
            if run_target:
                needed_cmds.add(run_target)
        elif run_target and run_target in cmd_map:
            cmd_text_low = '\n'.join(cmd_map[run_target][1]).lower()
            if any(v in cmd_text_low for v in referenced_vars):
                kept_key_sections.append((header, lines))
                needed_cmds.add(run_target)

    forbidden_cmd_tokens = (
        'drawindexed',
        'handling',
        'ps-t',
        'vs-t',
        'cs-t',
        'cs-u',
        'customshader',
        'ib =',
        'ib=',
        'vb0',
        'vb1',
        'vb2',
    )
    kept_cmd_sections: list[tuple[str, list[str]]] = []
    for cmd_low in sorted(needed_cmds):
        entry = cmd_map.get(cmd_low)
        if not entry:
            continue
        chdr, clines = entry
        body_low = '\n'.join(line.partition(';')[0] for line in clines).lower()
        if any(tok in body_low for tok in forbidden_cmd_tokens):
            continue
        kept_cmd_sections.append((chdr, clines))

    out_lines = [f'namespace = {namespace_name}', '']
    if constants_lines:
        out_lines.append('[Constants]')
        out_lines.extend(constants_lines)
        out_lines.append('')
    for hdr, blines in kept_key_sections:
        out_lines.append(f'[{hdr}]')
        out_lines.extend(blines)
        out_lines.append('')
    for hdr, blines in kept_cmd_sections:
        out_lines.append(f'[{hdr}]')
        out_lines.extend(blines)
        out_lines.append('')
    return '\n'.join(out_lines).rstrip() + '\n'


def preserve_shared_namespace_assets(
    tree_root: Path,
    mod_dirs: list[Path],
    *,
    target_mod_dirs: list[Path] | None = None,
) -> bool:
    """Copy ancestor shared controller INIs and resolve cross-mod ``namespace`` links.

    Args:
        tree_root: Extracted archive or multi-mod parent root containing ``mod_dirs``.
        mod_dirs: Source EFMI mod root directories discovered inside ``tree_root``.
        target_mod_dirs: Destination mod directories to receive ``_shared_ns`` files
            (defaults to ``mod_dirs`` in-place, e.g. inside staging).

    Returns:
        True if any shared controller INI or namespace stub was materialized.
    """
    tree_resolved = Path(tree_root).resolve()
    src_mods = [Path(m).resolve() for m in mod_dirs]
    dst_mods = [Path(m).resolve() for m in (target_mod_dirs or mod_dirs)]
    if not src_mods or len(src_mods) != len(dst_mods):
        return False

    src_mod_set = set(src_mods)
    changed = False

    # 1. Ancestor non-character shared INIs (e.g. root Menu/Controller INIs + UI assets).
    for src_mod, dst_mod in zip(src_mods, dst_mods, strict=True):
        ancestors: list[Path] = []
        cur = src_mod.parent
        while True:
            if cur in src_mod_set:
                break
            if cur != tree_resolved and tree_resolved not in cur.parents:
                break
            ancestors.append(cur)
            if cur == tree_resolved:
                break
            cur = cur.parent
        for anc in reversed(ancestors):
            try:
                with os.scandir(anc) as it:
                    anc_inis = sorted(
                        (
                            Path(d.path)
                            for d in it
                            if d.is_file()
                            and os.path.splitext(d.name)[1].lower() == '.ini'
                            and not os.path.splitext(d.name)[0].lower().startswith(('disabled', 'backup'))
                        ),
                        key=lambda p: p.name.lower(),
                    )
            except OSError:
                continue
            for ini in anc_inis:
                try:
                    txt = ini.read_text(encoding='utf-8', errors='ignore')
                except OSError:
                    continue
                if _score_efmi_ini_text(txt) < 0 or _score_efmi_ini_text(txt) >= 6:
                    continue
                rel_anc = anc.relative_to(tree_resolved)
                ns_dest = dst_mod / '_shared_ns' / rel_anc
                _copy_ini_and_referenced_assets(ini, txt, anc, tree_resolved, ns_dest)
                changed = True

    # 2. Index all `namespace = <NS>` declarations across `tree_root`.
    ns_providers: dict[str, list[tuple[Path, str, str, bool]]] = {}
    for ini in sorted(tree_resolved.rglob('*.ini')):
        if '_shared_ns' in ini.parts or ini.stem.lower().startswith(('disabled', 'backup')):
            continue
        try:
            txt = ini.read_text(encoding='utf-8', errors='ignore')
        except OSError:
            continue
        ns_name = _declared_ini_namespace(txt)
        if not ns_name:
            continue
        in_mod = any(m == ini.parent or m in ini.parents for m in src_mods)
        is_char_ini = in_mod and _score_efmi_ini_text(txt) >= 6
        ns_providers.setdefault(ns_name.lower(), []).append(
            (ini.resolve(), ns_name, txt, is_char_ini)
        )

    if not ns_providers:
        return changed

    # 3. Materialize missing referenced namespaces into each destination sub-mod.
    for src_mod, dst_mod in zip(src_mods, dst_mods, strict=True):
        declared_local: set[str] = set()
        ref_vars_by_ns: dict[str, set[str]] = {}
        scan_roots = [dst_mod] if dst_mod == src_mod else [src_mod, dst_mod]
        for sroot in scan_roots:
            if not sroot.is_dir():
                continue
            for ini in sorted(sroot.rglob('*.ini')):
                if ini.stem.lower().startswith(('disabled', 'backup')):
                    continue
                try:
                    txt = ini.read_text(encoding='utf-8', errors='ignore')
                except OSError:
                    continue
                ns_decl = _declared_ini_namespace(txt)
                if ns_decl:
                    declared_local.add(ns_decl.lower())
                for m in _CROSS_NS_REF_RE.finditer(txt):
                    ns_key = m.group(1).strip().lower()
                    sym = '$' + m.group(2).strip().lower()
                    ref_vars_by_ns.setdefault(ns_key, set()).add(sym)

        for ns_low, ref_vars in sorted(ref_vars_by_ns.items()):
            if ns_low in declared_local:
                continue
            providers = ns_providers.get(ns_low) or []
            if not providers:
                continue
            for p_ini, orig_ns, p_txt, is_char_ini in providers:
                if p_ini == src_mod or src_mod in p_ini.parents:
                    continue
                if not is_char_ini:
                    ns_dest = dst_mod / '_shared_ns' / ns_low
                    _copy_ini_and_referenced_assets(
                        p_ini, p_txt, p_ini.parent, tree_resolved, ns_dest
                    )
                    declared_local.add(ns_low)
                    changed = True
                    break
                stub_txt = _extract_pure_namespace_stub(orig_ns, p_txt, ref_vars)
                stub_path = dst_mod / '_shared_ns' / f'{ns_low}_shared.ini'
                stub_path.parent.mkdir(parents=True, exist_ok=True)
                stub_path.write_text(stub_txt, encoding='utf-8')
                declared_local.add(ns_low)
                changed = True
                break

    return changed


_looks_like_efmi_character_mod = looks_like_efmi_character_mod
