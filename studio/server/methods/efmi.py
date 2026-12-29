"""efmi.* methods: directory detection, scanning, inspect, conversion jobs."""
from __future__ import annotations

from pathlib import Path
import re

from studio.core.characters import CharacterDetectionBatch, auto_detect_character, load_mod_profile
from studio.core.mod_library.efmi_scan import detect_efmi_mods_dirs, scan_efmi_mods_dir
from studio.ecosystems.eff.convert_cmd import (
    build_convert_command as _build_eff_convert_command,
    resolve_convert_cli_command,
)
from studio.i18n import tr
from studio.paths import Work
from studio.server.context import ServerContext
from studio.server.rpc import invalid_params

_cli_command = resolve_convert_cli_command


def build_convert_command(ctx: ServerContext, opts: dict) -> list[str]:
    """Build the EFMI -> EFF conversion CLI command, raising JsonRpcError on missing modDir."""
    try:
        return _build_eff_convert_command(ctx, opts)
    except ValueError as exc:
        raise invalid_params(str(exc)) from exc


def _clean_part_name(mesh_name: str, cid: int) -> str:
    name = re.sub(r'^Component\d+_', '', str(mesh_name or ''), flags=re.IGNORECASE)
    name = re.sub(r'^CommandList_Draw_', '', name, flags=re.IGNORECASE)
    name = re.sub(r'^[0-9a-f]{6,10}-\d+-[0-9._]*', '', name, flags=re.IGNORECASE)
    name = re.sub(r'^_+copy$|_copy$', '', name, flags=re.IGNORECASE)
    name = re.sub(r'\.\d+$', '', name).strip('_- ')
    if not name or name.lower() in ('copy', 'mesh', 'draw'):
        return tr('workers.inspect.component_fallback', cid=cid)
    return name[:22]


def inspect_mod(mod_dir: Path) -> dict:
    """Qt-free port of the legacy ModInspectWorker analysis."""
    from studio.core.effkeys import resolve_default_eff_keys
    from studio.pipeline.blender.export.conditions import (
        _is_static_component_wrapper,
        combine_conditions,
        draw_switch_conditions,
    )
    from studio.pipeline.efmi.compute_diffuse import panel_diffuse_recipes
    import studio.pipeline.efmi.parser as recon
    from studio.pipeline.efmi.switch_states import switch_states
    from studio.pipeline.efmi.draw_plan import expand_condition
    from studio.pipeline.efmi.draw_plan import expand_toggle_aliases

    parsed = recon.parse_mod(mod_dir)
    alias_sources = expand_toggle_aliases(parsed)

    def expanded_conditions(draw) -> str:
        """A draw's condition stack with ``[CommandListProcessToggles]`` aliases expanded."""
        return expand_condition(combine_conditions(draw.conditions), alias_sources)

    diffuse_recipes = panel_diffuse_recipes(parsed)
    total_draws = sum(len(c.draws) for c in parsed.components.values())
    ttl_draws = sum(1 for c in parsed.components.values() for d in c.draws if d.ttl)

    color_vars: set[str] = set()
    var_parts: dict[str, list[str]] = {}
    var_has_ttl: dict[str, bool] = {}
    var_values_seen: dict[str, set[int]] = {}

    candidates = []
    groups: dict[str, list[dict]] = {}
    component_counts = {cid: len(comp.draws) for cid, comp in parsed.components.items()}

    for cid, c in parsed.components.items():
        for d in c.draws:
            part = _clean_part_name(d.mesh_name, cid)
            matched = diffuse_recipes.keys() & {
                name.casefold() for name in d.runtime_texture_slots.values()
            }
            if len(matched) == 1:
                for variant in diffuse_recipes[next(iter(matched))]:
                    for variable, value in variant['conditions'].items():
                        color_vars.add(variable)
                        var_values_seen.setdefault(variable, set()).add(value)
                        parts = var_parts.setdefault(variable, [])
                        if part not in parts:
                            parts.append(part)
            for cb in d.color_bindings:
                var = str(cb.get('variable') or '')
                if var:
                    color_vars.add(var)
                    lst = var_parts.setdefault(var, [])
                    if part not in lst:
                        lst.append(part)
                    try:
                        var_values_seen.setdefault(var, set()).add(int(cb.get('value', 0)))
                    except (TypeError, ValueError):
                        pass
            obj = {'efmi_component': cid, 'efmi_conditions': expanded_conditions(d)}
            for condition in draw_switch_conditions(obj, parsed.toggle_aliases, parsed.key_swaps):
                var, states = condition
                groups.setdefault(var, []).append(obj)
                candidates.append((var, states, part, d.ttl))

    for var, states, part, ttl in candidates:
        if _is_static_component_wrapper(var, groups[var], component_counts, parsed.key_swaps):
            continue
        values = states if isinstance(states, tuple) else (states,)
        var_values_seen.setdefault(var, set()).update(values)
        parts = var_parts.setdefault(var, [])
        if part not in parts:
            parts.append(part)
        if ttl:
            var_has_ttl[var] = True

    switches: list[dict] = []
    seen_vars: set[str] = set()
    for var in sorted(var_values_seen):
        meta = parsed.key_swaps.get(var, {})
        seen_vars.add(var)
        vals, default = switch_states(
            var,
            meta.get('values') or [],
            var_values_seen.get(var, ()),
            parsed.defaults,
        )
        is_color = var in color_vars or 'color' in var.lower()
        parts = var_parts.get(var, [])
        hint_bits = []
        if is_color:
            hint_bits.append(tr('workers.inspect.color_levels', count=len(vals)))
        else:
            hint_bits.append(tr('workers.inspect.switch_levels', count=len(vals)))
        if var_has_ttl.get(var):
            hint_bits.append(tr('workers.inspect.ttl_transparent'))
        if parts:
            more = tr('workers.inspect.parts_more', count=len(parts)) if len(parts) > 2 else ''
            shown = ' / '.join(parts[:2]) + more
            hint_bits.append(shown)
        switches.append(
            {
                'variable': var,
                'source_key': meta.get('key', ''),
                'values': vals,
                'default_val': default,
                'is_color': is_color,
                'hint': ' · '.join(hint_bits),
            }
        )

    for var in sorted(color_vars):
        if var not in seen_vars:
            vals, default = switch_states(
                var,
                [],
                var_values_seen.get(var, ()),
                parsed.defaults,
            )
            parts = var_parts.get(var, [])
            shown = ' / '.join(parts[:2]) if parts else ''
            switches.append(
                {
                    'variable': var,
                    'source_key': '',
                    'values': vals,
                    'default_val': default,
                    'is_color': True,
                    'hint': tr('workers.inspect.color_levels', count=len(vals))
                    + (f' · {shown}' if shown else ''),
                }
            )

    resolve_default_eff_keys(switches)
    det_char, det_reason = auto_detect_character(None, mod_dir, parsed=parsed)
    profile, profile_path = load_mod_profile(None, mod_dir)
    return {
        'ok': True,
        'ini_name': parsed.ini_path.name,
        'format': 'raw XXMI' if getattr(parsed, 'raw_xxmi', False) else 'EFMI',
        'components': len(parsed.components),
        'draws': total_draws,
        'ttl_draws': ttl_draws,
        'switches': switches,
        'color_vars': sorted(color_vars),
        'detected_character': det_char,
        'detected_reason': det_reason,
        'profile': profile,
        'profile_path': str(profile_path) if profile_path else '',
    }


def register(registry: dict) -> None:
    """Register ``efmi.*`` JSON-RPC handlers."""

    def efmi_detect_dirs(ctx: ServerContext, params):
        del params
        return {'dirs': detect_efmi_mods_dirs(ctx.data_root)}

    def efmi_scan(ctx: ServerContext, params):
        params = params if isinstance(params, dict) else {}
        base = params.get('dir')
        if not base:
            settings = ctx.settings()
            base = settings.get('efmi_mods_dir')
        if not base:
            base = str(ctx.data_root / 'inputs' / 'efmi-mods')
        base_path = Path(str(base))
        mods = scan_efmi_mods_dir(base_path)
        if not mods and base_path.is_dir():
            from studio.core.mod_library.efmi_scan import looks_like_efmi_character_mod
            hit = looks_like_efmi_character_mod(base_path)
            if hit is not None:
                mods = [{
                    'name': base_path.name,
                    'folder_name': base_path.name,
                    'path': str(base_path.resolve()),
                    'ini': hit.name,
                    'already_in_library': False,
                    'enabled': True,
                    'disabled': False,
                    'kind': 'folder',
                }]
        for m in mods:
            m.setdefault('kind', 'folder')
        if params.get('includeArchives') and base_path.is_dir():
            mod_roots = {Path(str(m['path'])).resolve() for m in mods}
            seen_archives: set[str] = set()
            for pat in ('*.zip', '*.7z', '*.rar'):
                for cand in sorted(base_path.glob(pat), key=lambda p: p.name.lower()):
                    if not cand.is_file():
                        continue
                    resolved = cand.resolve()
                    if any(r == resolved.parent or r in resolved.parents for r in mod_roots):
                        continue
                    key = str(resolved).casefold()
                    if key in seen_archives:
                        continue
                    seen_archives.add(key)
                    mods.append({
                        'name': cand.stem,
                        'folder_name': cand.name,
                        'path': str(resolved),
                        'ini': cand.suffix.lower(),
                        'already_in_library': False,
                        'enabled': True,
                        'disabled': False,
                        'kind': 'archive',
                    })
            mods.sort(key=lambda m: (str(m.get('kind') or 'folder') != 'folder', str(m.get('name') or '').lower()))
        root_id = (
            ctx.roots.register_dynamic('efmi', str(base))
            if base_path.is_dir()
            else None
        )
        return {'dir': str(base), 'rootId': root_id, 'mods': mods}

    def efmi_inspect(ctx: ServerContext, params):
        mod_dir = (params or {}).get('modDir') if isinstance(params, dict) else None
        if not mod_dir:
            raise invalid_params('efmi.inspect requires "modDir"')
        mod_path = Path(str(mod_dir))
        if not mod_path.is_dir():
            raise invalid_params(f'mod directory not found: {mod_path}')
        with ctx.lock_for(f'inspect:{mod_path}'):
            try:
                result = inspect_mod(mod_path)
            except Exception as exc:  # noqa: BLE001 - Broad catch: return structured inspect error
                return {'ok': False, 'error': str(exc), 'modDir': str(mod_path)}
        result['modDir'] = str(mod_path)
        root_id = ctx.register_dynamic_root(
            'efmi',
            mod_path if _is_single_mod(result) else mod_path.parent,
        )
        result['rootId'] = root_id
        return result

    def efmi_convert(ctx: ServerContext, params):
        if not isinstance(params, dict):
            raise invalid_params('efmi.convert expects an object')
        cmd = build_convert_command(ctx, params)
        if params.get('dryRun'):
            return {'command': cmd, 'dryRun': True}
        label = Path(str(params.get('modDir') or 'mod')).name
        job = ctx.jobs.start('convert', cmd, cwd=ctx.resource_root, label=label)
        return {'jobId': job.id}

    def efmi_prepare_paths(ctx: ServerContext, params):
        """Classify and extract dropped/picked EFMI folders or archives."""
        if not isinstance(params, dict) or not isinstance(params.get('paths'), list):
            raise invalid_params('efmi.preparePaths requires a "paths" list')
        from studio.core.mod_library.drop import classify_and_prepare_drop
        staging_root = ctx.data_root / Work.DROPPED
        staging_root.mkdir(parents=True, exist_ok=True)
        items: list[dict] = []
        eff_paths: list[str] = []
        unknown: list[dict] = []
        total_paths = len(params['paths'])

        def notify(
            path: Path,
            index: int,
            phase: str,
            bytes_done: int = 0,
            bytes_total: int = 0,
        ) -> None:
            try:
                ctx.notify(
                    'drop.progress',
                    {
                        'path': str(path),
                        'name': path.name,
                        'index': index,
                        'total': total_paths,
                        'phase': phase,
                        'bytesDone': bytes_done,
                        'bytesTotal': bytes_total,
                    },
                )
            except OSError:
                pass

        detector = CharacterDetectionBatch()
        for index, raw in enumerate(params['paths'], 1):
            src = Path(str(raw))
            if not src.exists():
                unknown.append({'path': str(raw), 'name': src.name, 'reason': 'missing'})
                continue
            notify(src, index, 'scan')

            def progress(
                phase: str,
                done: int,
                total: int,
                _src: Path = src,
                _index: int = index,
            ) -> None:
                notify(_src, _index, phase, done, total)

            try:
                kind, targets, reason = classify_and_prepare_drop(
                    src,
                    staging_root,
                    progress=progress,
                )
            except Exception as exc:  # noqa: BLE001 - Broad catch: per-path isolation
                unknown.append(
                    {'path': str(src), 'name': src.name, 'reason': str(exc)[:160]}
                )
                notify(src, index, 'error')
                continue
            if kind == 'eff':
                eff_paths.extend(str(t) for t in (targets or [src]))
            elif kind == 'efmi':
                for mod_dir in targets:
                    dpath = Path(mod_dir)
                    notify(src, index, 'detect')
                    try:
                        det, reason = detector.detect(dpath)
                    except (OSError, ValueError, RuntimeError):
                        det, reason = None, ''
                    items.append(
                        {
                            'path': str(dpath),
                            'name': dpath.name,
                            'character': det or '',
                            'reason': reason or '',
                        }
                    )
            else:
                unknown.append(
                    {
                        'path': str(src),
                        'name': src.name,
                        'reason': reason or 'not_mod_dir',
                    }
                )
            notify(src, index, 'done')
        return {'items': items, 'effPaths': eff_paths, 'unknown': unknown}

    registry['efmi.detectDirs'] = efmi_detect_dirs
    registry['efmi.scan'] = efmi_scan
    registry['efmi.inspect'] = efmi_inspect
    registry['efmi.convert'] = efmi_convert
    registry['efmi.preparePaths'] = efmi_prepare_paths


def _is_single_mod(inspect_result: dict) -> bool:
    return bool(inspect_result.get('components'))
