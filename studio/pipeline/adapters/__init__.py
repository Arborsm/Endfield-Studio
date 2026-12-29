"""Registry of multi-stage pipeline adapters: switchable, auditable package hooks.

An *adapter* is one self-contained unit of pipeline intelligence that can attach
to any stage of the EFMI -> EFF conversion pipeline:

1. ``on_parse(ctx, parsed)`` -- augment or repair ``ParsedMod`` right after INI
   parsing (variables, switch domains, toggle aliases, branch patches, replayed
   CommandList roots).
2. ``on_slot_map(ctx, slot_map, meshes)`` -- augment component -> official mesh
   mappings and drifted texture hash aliases during bone-slot map construction.
3. ``decide(ctx)`` -- emit per-draw :class:`MaterialDecision` records consumed
   during Blender reconstruction and export.
4. ``on_export_policy(ctx)`` -- contribute export-stage filtering policies
   (e.g. ``keep_unmodified_targets``, ``skip_components``).
5. ``apply(ctx)`` -- post-export package edits (such as ``body_base``) and
   unified diagnostic reporting into ``conversion-report.json``.

Adapters carry a ``priority`` (default ``100``; lower runs earlier, breaking
ties alphabetically by ``name``).  Every existing post-export / material
adapter remains 100% compatible without changes.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

__all__ = [
    'Adapter',
    'AdapterContext',
    'AdapterReport',
    'adapter_names',
    'apply_adapters',
    'collect_export_policies',
    'decide_materials',
    'disabled_adapters',
    'get_adapter',
    'register_adapter',
    'resolve_adapter_switches',
    'run_parse_adapters',
    'run_slot_map_adapters',
]


@dataclass
class AdapterContext:
    """Everything an adapter may read about the conversion it runs in.

    ``mod_root`` is the source EFMI mod, ``parsed`` its parse (built on demand
    from ``mod_root`` when omitted), ``package`` the exported EFF package,
    ``official_package`` the official source it targets, and ``profile`` the
    resolved per-mod profile (loaded on demand when omitted).
    """

    mod_root: Any
    package: Any
    official_package: Any
    parsed: Any = None
    profile: Mapping[str, Any] | None = None
    adapter_switches: Mapping[str, bool] | None = None
    #: Keyword arguments the export passes through to stage hooks.
    #: ``apply_adapters`` stores the adapter's own ``evidence`` result under
    #: ``"evidence"`` before calling ``preconditions`` and ``apply``.
    extras: dict[str, Any] = field(default_factory=dict)

    def parse(self) -> Any:
        """Return the parsed mod, parsing ``mod_root`` on first use."""
        if self.parsed is None:
            from studio.pipeline.efmi.parser import parse_mod

            self.parsed = parse_mod(
                Path(self.mod_root),
                profile=dict(self.profile) if self.profile is not None else None,
                adapter_switches=(
                    dict(self.adapter_switches)
                    if self.adapter_switches is not None
                    else None
                ),
            )
        return self.parsed

    def load_profile(self) -> dict[str, Any]:
        """Return the per-mod profile dict, loading from disk on first use."""
        if self.profile is not None:
            return dict(self.profile)
        if not self.mod_root:
            return {}
        try:
            from studio.core.characters import load_mod_profile

            loaded, _chosen = load_mod_profile(None, Path(self.mod_root))
            self.profile = loaded
            return dict(loaded)
        except Exception:
            return {}


@dataclass
class AdapterReport:
    """What one adapter found and did; serialised into ``adapters`` in the report."""

    name: str
    enabled: bool
    #: Why the adapter did not run, when it did not (switched off, or a
    #: package property that rules it out); empty when it ran.
    reason: str = ''
    evidence: dict[str, Any] = field(default_factory=dict)
    preconditions: dict[str, Any] = field(default_factory=dict)
    applied: list[str] = field(default_factory=list)
    added_parts: list[str] = field(default_factory=list)
    removed_parts: list[str] = field(default_factory=list)
    downgrade: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    #: Structured effect diagnostics emitted by the adapter (only serialised
    #: when non-empty, matching ``failed``).
    diagnostics: list[dict[str, Any]] = field(default_factory=list)
    #: Set when one of the adapter's hooks raised: ``{stage, type, message}``.
    failed: dict[str, str] | None = None

    def to_json(self) -> dict[str, Any]:
        return (
            {
                'name': self.name,
                'enabled': self.enabled,
                'reason': self.reason,
                'evidence': self.evidence,
                'preconditions': self.preconditions,
                'applied': list(self.applied),
                'added_parts': list(self.added_parts),
                'removed_parts': list(self.removed_parts),
                'downgrade': list(self.downgrade),
                'warnings': list(self.warnings),
            }
            | ({'diagnostics': list(self.diagnostics)} if self.diagnostics else {})
            | ({'failed': dict(self.failed)} if self.failed else {})
        )


@dataclass(frozen=True)
class Adapter:
    """One multi-stage pipeline adapter.  See the module docstring for hooks."""

    name: str
    #: Return the facts the decision rests on.
    evidence: Callable[[AdapterContext], dict[str, Any]]
    #: Return ``{requirement: bool}``; any false value keeps ``apply`` from
    #: running and is recorded as the reason.
    preconditions: Callable[[AdapterContext], dict[str, bool]]
    #: Post-export change / report hook. Returns
    #: ``(applied, added_parts, removed_parts, downgrade, warnings)``.
    apply: Callable[
        [AdapterContext], tuple[list[str], list[str], list[str], list[str], list[str]]
    ]
    #: One line for ``--help`` and reports.
    description: str = ''
    #: Optional: material decisions emitted at reconstruction time.
    decide: Callable[[AdapterContext], list[Any]] | None = None
    #: Execution priority (lower runs earlier; ties break by name).
    priority: int = 100
    #: Optional Stage 1 hook: mutate/augment ``ParsedMod`` after INI parsing.
    on_parse: Callable[[AdapterContext, Any], list[str]] | None = None
    #: Optional Stage 2 hook: augment ``slot_map`` using official ``meshes``.
    on_slot_map: Callable[
        [AdapterContext, dict[str, Any], list[dict[str, Any]]], list[str]
    ] | None = None
    #: Optional Stage 4 hook: return export-stage policy overrides.
    on_export_policy: Callable[[AdapterContext], dict[str, Any]] | None = None


_REGISTRY: dict[str, Adapter] = {}


def register_adapter(adapter: Adapter) -> Adapter:
    """Add ``adapter`` to the registry; registering a name twice is a bug."""
    if adapter.name in _REGISTRY:
        raise ValueError(f'adapter {adapter.name!r} is already registered')
    _REGISTRY[adapter.name] = adapter
    return adapter


def get_adapter(name: str) -> Adapter:
    if name not in _REGISTRY:
        raise KeyError(f'unknown adapter {name!r}; known: {sorted(_REGISTRY)}')
    return _REGISTRY[name]


def adapter_names() -> list[str]:
    return sorted(_REGISTRY)


def load_adapters() -> None:
    """Import every built-in adapter module so the registry is complete."""
    from studio.pipeline.adapters import body_base  # noqa: F401
    from studio.pipeline.adapters import cs_material_controls  # noqa: F401
    from studio.pipeline.adapters import effect_diagnostics  # noqa: F401
    from studio.pipeline.adapters import efmittl_translucency  # noqa: F401
    from studio.pipeline.adapters import profile_supplement  # noqa: F401
    from studio.pipeline.adapters import rabbitfx_textures  # noqa: F401
    from studio.pipeline.adapters import zenkashiki_overlay  # noqa: F401


def resolve_adapter_switches(cli_values: Iterable[str] | None) -> dict[str, bool]:
    """Parse ``--adapter NAME=on|off`` values into ``{name: enabled}``."""
    load_adapters()
    switches: dict[str, bool] = {}
    for raw in cli_values or ():
        name, separator, value = str(raw).partition('=')
        name = name.strip()
        value = value.strip().lower()
        if not separator or value not in ('on', 'off'):
            raise ValueError(
                f'--adapter expects NAME=on|off, got {raw!r}; '
                f'known adapters: {", ".join(adapter_names())}'
            )
        if name not in _REGISTRY:
            raise ValueError(
                f'unknown adapter {name!r}; known adapters: '
                f'{", ".join(adapter_names())}'
            )
        switches[name] = value == 'on'
    return switches


def _execution_order() -> list[str]:
    """Return adapter names sorted by ``(priority, name)``."""
    return sorted(
        _REGISTRY,
        key=lambda name: (_REGISTRY[name].priority, name),
    )


def _registry_order() -> dict[str, int]:
    """Return ``{adapter name: position}`` in priority execution order."""
    return {name: index for index, name in enumerate(_execution_order())}


def disabled_adapters(switches: Mapping[str, bool] | None) -> list[str]:
    """Return the names switched off, for forwarding to the export step."""
    return sorted(name for name, on in (switches or {}).items() if not on)


def _resolve_enabled(switches: Mapping[str, bool] | None) -> dict[str, bool]:
    resolved = {name: True for name in _REGISTRY}
    resolved.update({k: bool(v) for k, v in (switches or {}).items() if k in _REGISTRY})
    return resolved


def run_parse_adapters(
    parsed: Any,
    context: AdapterContext,
    switches: Mapping[str, bool] | None = None,
    reasons: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Run every enabled adapter's ``on_parse`` hook in priority order."""
    load_adapters()
    resolved = _resolve_enabled(switches)
    context.parsed = parsed
    records: list[dict[str, Any]] = []
    for name in _execution_order():
        adapter = _REGISTRY[name]
        if adapter.on_parse is None or not resolved[name] or (reasons or {}).get(name):
            continue
        try:
            applied = list(adapter.on_parse(context, parsed) or ())
            if applied:
                records.append({'adapter': name, 'applied': applied})
        except Exception as exc:
            records.append({
                'adapter': name,
                'applied': [],
                'failed': {'stage': 'on_parse', 'type': type(exc).__name__, 'message': str(exc)},
            })
    return records


def run_slot_map_adapters(
    slot_map: dict[str, Any],
    meshes: list[dict[str, Any]],
    context: AdapterContext,
    switches: Mapping[str, bool] | None = None,
    reasons: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Run every enabled adapter's ``on_slot_map`` hook in priority order."""
    load_adapters()
    resolved = _resolve_enabled(switches)
    records: list[dict[str, Any]] = []
    for name in _execution_order():
        adapter = _REGISTRY[name]
        if adapter.on_slot_map is None or not resolved[name] or (reasons or {}).get(name):
            continue
        try:
            applied = list(adapter.on_slot_map(context, slot_map, meshes) or ())
            if applied:
                records.append({'adapter': name, 'applied': applied})
        except Exception as exc:
            records.append({
                'adapter': name,
                'applied': [],
                'failed': {'stage': 'on_slot_map', 'type': type(exc).__name__, 'message': str(exc)},
            })
    return records


def collect_export_policies(
    context: AdapterContext,
    switches: Mapping[str, bool] | None = None,
    reasons: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Merge export-stage policy overrides from all enabled adapters."""
    load_adapters()
    resolved = _resolve_enabled(switches)
    keep_targets: list[str] = []
    hide_targets: list[str] = []
    skip_components: set[int] = set()
    force_include: set[int] = set()
    for name in _execution_order():
        adapter = _REGISTRY[name]
        if adapter.on_export_policy is None or not resolved[name] or (reasons or {}).get(name):
            continue
        try:
            policy = adapter.on_export_policy(context) or {}
        except Exception:
            continue
        for tok in policy.get('keep_unmodified_targets') or ():
            s = str(tok).strip()
            if s and s not in keep_targets:
                keep_targets.append(s)
        for tok in policy.get('hide_official_targets') or ():
            s = str(tok).strip()
            if s and s not in hide_targets:
                hide_targets.append(s)
        for cid in policy.get('skip_components') or ():
            try:
                skip_components.add(int(cid))
            except (TypeError, ValueError):
                pass
        for cid in policy.get('force_include_components') or ():
            try:
                force_include.add(int(cid))
            except (TypeError, ValueError):
                pass
    return {
        'keep_unmodified_targets': keep_targets,
        'hide_official_targets': hide_targets,
        'skip_components': sorted(skip_components),
        'force_include_components': sorted(force_include),
    }


def decide_materials(
    context: AdapterContext,
    switches: Mapping[str, bool] | None = None,
    reasons: Mapping[str, str] | None = None,
) -> dict[tuple[int, int], Any]:
    """Return every adapter's material decisions for ``context``, merged per draw."""
    load_adapters()
    from studio.pipeline.efmi.material_decisions import merge_material_decisions

    resolved = _resolve_enabled(switches)
    decisions: list[Any] = []
    for name in _execution_order():
        adapter = _REGISTRY[name]
        if adapter.decide is None or not resolved[name] or (reasons or {}).get(name):
            continue
        try:
            context.extras['evidence'] = dict(adapter.evidence(context) or {})
            checked = adapter.preconditions(context) or {}
            if not all(bool(value) for value in checked.values()):
                continue
            decisions.extend(adapter.decide(context) or ())
        except Exception:
            continue
    return merge_material_decisions(decisions, adapter_order=_registry_order())


def apply_adapters(
    context: AdapterContext,
    switches: Mapping[str, bool] | None = None,
    reasons: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Run every registered adapter that is switched on; report all of them."""
    load_adapters()
    reports: list[dict[str, Any]] = []
    resolved = _resolve_enabled(switches)
    for name in sorted(_REGISTRY):
        adapter = _REGISTRY[name]
        reason = str((reasons or {}).get(name, ''))
        enabled = resolved[name] and not reason
        report = AdapterReport(name=name, enabled=enabled, reason=reason)
        if not enabled:
            reports.append(report.to_json())
            continue
        stage = 'evidence'
        try:
            report.evidence = dict(adapter.evidence(context) or {})
            context.extras['evidence'] = report.evidence
            stage = 'preconditions'
            checked = adapter.preconditions(context) or {}
            report.preconditions = {key: bool(value) for key, value in checked.items()}
            unmet = [key for key, value in checked.items() if not value]
            if unmet:
                report.applied = [f'skipped: unmet {", ".join(sorted(unmet))}']
                reports.append(report.to_json())
                continue
            stage = 'apply'
            context.extras.pop('adapter_diagnostics', None)
            applied, added, removed, downgrade, warnings = adapter.apply(context)
            emitted_diagnostics = context.extras.pop('adapter_diagnostics', None)
            if emitted_diagnostics:
                report.diagnostics = [
                    dict(item) for item in emitted_diagnostics if isinstance(item, Mapping)
                ]
            report.applied = list(applied)
            report.added_parts = list(added)
            report.removed_parts = list(removed)
            report.downgrade = list(downgrade)
            report.warnings = list(warnings)
        except Exception as exc:
            context.extras.pop('adapter_diagnostics', None)
            report.failed = {
                'stage': stage, 'type': type(exc).__name__, 'message': str(exc),
            }
            report.reason = f'failed in {stage}: {type(exc).__name__}: {exc}'
            report.applied = []
            report.added_parts = []
            report.removed_parts = []
            report.downgrade = []
            report.warnings = []
            report.diagnostics = []
        reports.append(report.to_json())
    return reports
