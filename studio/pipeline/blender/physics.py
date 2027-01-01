"""Attach official source Physics to an existing conversion blend.

Run:
blender -b -noaudio input.blend --python studio/pipeline/blender/physics.py -- <components.json> <out_blend>
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.pipeline.blender.runtime import (  # noqa: E402
    ensure_eff_addon,
    scene_rig_armatures,
)


def _parent_path(path: str) -> str:
    return path.rsplit('/', 1)[0] if '/' in path else ''


def _chain_root(path: str, path_set: set[str]) -> str:
    cur = path
    while True:
        parent = _parent_path(cur)
        if not parent or parent not in path_set:
            return cur
        cur = parent


def _prune_childless_roots(path_set: set[str]) -> set[str]:
    removed: set[str] = set()
    while True:
        roots = {p for p in path_set if _parent_path(p) not in path_set}
        has_child = {_parent_path(p) for p in path_set if _parent_path(p) in path_set}
        dead = roots - has_child
        if not dead:
            break
        path_set -= dead
        removed |= dead
    return removed


def deduplicate_physics_group_paths(
    group_paths: list[list[str]],
    ignored_by_group: list[set[str]] | None = None,
) -> tuple[list[list[str]], list[dict[str, Any]]]:
    """Ensure every moving bone belongs to at most one authored physics group.

    EFF runtime rejects a package when two authored ``BeyondBoneCloth`` groups
    drive the same ``MOVE`` bone.  ``FIXED`` chain roots may still overlap a
    parent group's ``MOVE`` bone (chained attachments).

    When two groups claim the same ``MOVE`` bone, the winner is chosen by:
    1. Not marked ``IGNORE`` in the source group's ``selectionData`` (if known)
    2. Deeper original chain root (attached sub-chain beats parent coat/hair)
    3. Larger subtree under the conflicting bone (preserves continuing chains)
    4. Smaller original group size (specialized group beats umbrella group)
    5. Earlier group index (deterministic tie-breaker)

    Losing groups drop the conflicting bone and its descendants so no detached
    ``FIXED`` root remains inside an excluded branch, then prune any childless
    roots.  Groups left with fewer than two nodes return an empty list.
    """
    orders = [list(dict.fromkeys(paths)) for paths in group_paths]
    sets = [set(order) for order in orders]
    orig_sets = [set(s) for s in sets]
    ignored = [
        set(ignored_by_group[i]) if ignored_by_group and i < len(ignored_by_group) else set()
        for i in range(len(sets))
    ]
    dropped: list[list[str]] = [[] for _ in sets]

    for s in sets:
        _prune_childless_roots(s)

    def subtree_size(idx: int, bone: str) -> int:
        prefix = bone + '/'
        return sum(1 for p in sets[idx] if p == bone or p.startswith(prefix))

    max_iters = sum(len(s) for s in sets) + 1
    for _ in range(max_iters):
        move_owners: dict[str, list[int]] = {}
        for idx, s in enumerate(sets):
            for path in s:
                if _parent_path(path) in s:
                    move_owners.setdefault(path, []).append(idx)
        conflicts = {
            path: owners for path, owners in move_owners.items() if len(owners) > 1
        }
        if not conflicts:
            break
        bone = min(conflicts, key=lambda p: (p.count('/'), p))
        owners = conflicts[bone]

        def score(idx: int) -> tuple[int, int, int, int, int]:
            root = _chain_root(bone, orig_sets[idx])
            return (
                0 if bone in ignored[idx] else 1,
                root.count('/'),
                subtree_size(idx, bone),
                -len(orig_sets[idx]),
                -idx,
            )

        winner = max(owners, key=score)
        prefix = bone + '/'
        for loser in owners:
            if loser == winner:
                continue
            to_drop = {
                p for p in sets[loser] if p == bone or p.startswith(prefix)
            }
            sets[loser] -= to_drop
            pruned = _prune_childless_roots(sets[loser])
            dropped[loser].extend(sorted(to_drop | pruned))

    resolved: list[list[str]] = []
    report: list[dict[str, Any]] = []
    for idx, order in enumerate(orders):
        _prune_childless_roots(sets[idx])
        kept = [p for p in order if p in sets[idx]]
        if len(kept) < 2:
            if kept:
                dropped[idx].extend(kept)
            kept = []
        resolved.append(kept)
        if dropped[idx]:
            report.append({
                'group_index': idx,
                'original_count': len(order),
                'kept_count': len(kept),
                'dropped': list(dict.fromkeys(dropped[idx])),
            })
    return resolved, report


def _native_ignored_paths(native_module: Any, native_group: Any) -> set[str]:
    """Return bone paths explicitly marked IGNORE in the group's selectionData."""
    try:
        if native_group.get(getattr(native_module, 'SELECTION_PREVIEW_ERROR', '')):
            return set()
        cache_key = getattr(native_module, 'NODE_SAMPLE_CACHE', '')
        samples: dict[str, Any]
        if cache_key and cache_key in native_group:
            samples = json.loads(str(native_group.get(cache_key, '{}')))
        elif hasattr(native_module, 'cache_native_bone_samples'):
            samples = native_module.cache_native_bone_samples(native_group)
        else:
            return set()
        if not isinstance(samples, dict):
            return set()
        return {
            path
            for path, info in samples.items()
            if isinstance(info, dict) and info.get('role') == 'IGNORE'
        }
    except Exception:
        return set()


def main(argv: list[str] | None = None) -> int:
    """Import native EFF physics groups and convert them to authoring groups."""
    import bpy

    ensure_eff_addon()

    if argv is None:
        args = sys.argv[sys.argv.index('--') + 1 :] if '--' in sys.argv else []
    else:
        args = list(argv)
    if len(args) < 2:
        raise SystemExit(
            'usage: studio/pipeline/blender/physics.py -- '
            '<components.json> <out_blend>'
        )
    source_file = Path(args[0]).resolve()
    out_blend = Path(args[1]).resolve()

    import EFF_Blender.eiem_physics_authoring as author
    import EFF_Blender.eiem_physics_native as native
    import EFF_Blender.eiem_physics_source as source

    armatures = scene_rig_armatures(bpy)
    if len(armatures) != 1:
        raise RuntimeError(
            f'expected exactly one armature, got {len(armatures)}'
        )
    rig = armatures[0]
    rig.hide_set(False)
    bpy.context.view_layer.update()

    rig, made = native.import_source(source_file, rig)
    lookup = native.rig_paths(rig)
    native_groups = [o for o in made if o.eiem_physics.kind == 'NATIVE_GROUP']

    raw_paths_list: list[list[str]] = []
    ignored_list: list[set[str]] = []
    for native_group in native_groups:
        payload = native.snapshot(native_group)
        component = native.record(native_group)
        paths = source.group_transform_paths(payload, component)
        missing = [path for path in paths if path not in lookup]
        if missing:
            raise RuntimeError(
                f'{native_group.name} missing rig bones: {missing[:5]}'
            )
        raw_paths_list.append(paths)
        ignored_list.append(_native_ignored_paths(native, native_group))

    deduped_paths_list, dedup_events = deduplicate_physics_group_paths(
        raw_paths_list, ignored_list
    )
    for event in dedup_events:
        event['native_group'] = native_groups[event['group_index']].name
        print(
            'DEDUPED_OVERLAP',
            event['native_group'],
            f"{event['original_count']} -> {event['kept_count']}",
            'dropped',
            len(event['dropped']),
        )

    converted: list[dict[str, Any]] = []
    skipped_colliders: dict[str, list[str]] = {}
    skipped_empty_groups: list[str] = []
    for native_group, paths in zip(native_groups, deduped_paths_list):
        # Keep source components as reference but hide them from normal viewport
        # work.
        native_group.hide_set(True)
        if not paths:
            skipped_empty_groups.append(native_group.name)
            print('SKIPPED_EMPTY_GROUP', native_group.name)
            continue
        selection = [lookup[path] for path in paths]
        group = author.create_group(
            rig,
            selection,
            native_group.eiem_physics.label or native_group.name,
            template=native_group,
        )
        for ref in native_group.eiem_physics.colliders:
            collider = ref.object
            if (
                collider is None
                or collider.eiem_physics.kind != 'NATIVE_COLLIDER'
            ):
                continue
            geometry = source.collider_geometry(native.current_record(collider))
            if geometry['shape'] == 'PLANE':
                skipped_colliders.setdefault(native_group.name, []).append(
                    collider.name
                )
                continue
            group.eiem_physics.colliders.add().object = collider
        converted.append({
            'native_group': native_group.name,
            'author_group': group.name,
            'nodes': len(group.eiem_physics.nodes),
            'colliders': len(group.eiem_physics.colliders),
            'paths': paths,
        })
        print(
            'CONVERTED',
            native_group.name,
            '->',
            group.name,
            'nodes',
            len(group.eiem_physics.nodes),
            'colliders',
            len(group.eiem_physics.colliders),
        )

    report = {
        'source': str(source_file),
        'rig': rig.name,
        'native_made': [(o.name, o.eiem_physics.kind) for o in made],
        'converted': converted,
        'skipped_plane_colliders': skipped_colliders,
        'deduplicated_overlaps': dedup_events,
        'skipped_empty_groups': skipped_empty_groups,
    }
    out_blend.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(out_blend))
    print('PHYSICS_REPORT ' + json.dumps(report, ensure_ascii=False))
    print('SAVED', out_blend)
    return 0


if __name__ == '__main__':
    main()
