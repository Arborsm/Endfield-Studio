"""Registry of post-export adapters: small, declared, switchable package fixes.

An *adapter* is one self-contained fix applied to a converted package after
the EFF export: a fact it looks for (``evidence``), what it needs to run
(``preconditions``), the change it makes (``apply``), and what it did
(``report``).  Registering them behind one interface gives every fix the same
vocabulary in ``conversion-report.json`` and one switch on the command line
(``--adapter NAME=on|off``), so a user can turn a fix off without hunting for
its bespoke flag.

Only logic that runs in plain Python belongs here.  Work that needs Blender's
scene (TTL materials, cutouts, multi-material splits) is not an adapter; an
adapter may still read the mod and report what that work keeps and loses.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    'Adapter',
    'AdapterContext',
    'AdapterReport',
    'adapter_names',
    'apply_adapters',
    'decide_materials',
    'disabled_adapters',
    'get_adapter',
    'register_adapter',
    'resolve_adapter_switches',
]


@dataclass
class AdapterContext:
    """Everything an adapter may read about the conversion it runs in.

    ``mod_root`` is the source EFMI mod, ``parsed`` its parse (built on demand
    from ``mod_root`` when omitted), ``package`` the exported EFF package and
    ``official_package`` the official source it targets.
    """

    mod_root: Any
    package: Any
    official_package: Any
    parsed: Any = None
    #: Keyword arguments the export passes through to ``apply`` (for example
    #: the Blender mesh reader); adapters that need none ignore it.
    #: ``apply_adapters`` stores the adapter's own ``evidence`` result under
    # ``"evidence"`` before calling ``preconditions`` and ``apply``, so those
    #: hooks can reuse it instead of recomputing it.
    extras: dict[str, Any] = field(default_factory=dict)

    def parse(self) -> Any:
        """Return the parsed mod, parsing ``mod_root`` on first use."""
        if self.parsed is None:
            from pathlib import Path

            from studio.pipeline.efmi.parser import parse_mod

            self.parsed = parse_mod(Path(self.mod_root))
        return self.parsed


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
    #: Set when one of the adapter's hooks raised: ``{stage, type, message}``
    #: with ``stage`` the hook that failed (``evidence``, ``preconditions`` or
    #: ``apply``).  Absent from the report otherwise.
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
    """One post-export fix.  See the module docstring for the four hooks."""

    name: str
    #: Return the facts the decision rests on (always recorded, even when the
    #: adapter ends up skipped or disabled-with-``evidence``).
    evidence: Callable[[AdapterContext], dict[str, Any]]
    #: Return ``{requirement: bool}``; any false value keeps ``apply`` from
    #: running and is recorded as the reason.
    preconditions: Callable[[AdapterContext], dict[str, bool]]
    #: Make the change.  Returns ``(applied, added_parts, removed_parts,
    #: downgrade, warnings)``.
    apply: Callable[
        [AdapterContext], tuple[list[str], list[str], list[str], list[str], list[str]]
    ]
    #: One line for ``--help`` and reports.
    description: str = ''
    #: Optional: the adapter's verdict on each draw's material, as data the
    #: export reads (``MaterialDecision``, one per decided draw).  It runs
    #: with ``apply``'s preconditions and is reported through the same
    #: ``applied`` / ``downgrade`` lines; an adapter without it only reports.
    decide: Callable[[AdapterContext], list[Any]] | None = None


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
    from studio.pipeline.adapters import rabbitfx_textures  # noqa: F401
    from studio.pipeline.adapters import zenkashiki_overlay  # noqa: F401


def resolve_adapter_switches(cli_values: Iterable[str] | None) -> dict[str, bool]:
    """Parse ``--adapter NAME=on|off`` values into ``{name: enabled}``.

    Only names given on the command line are returned, so a caller can tell an
    explicit choice from an unset one; the last value given for a name wins.
    Every name and value is validated here, so a typo fails with the list of
    valid names instead of being silently ignored.
    """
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


def _registry_order() -> dict[str, int]:
    """Return ``{adapter name: position}`` in the order adapters run."""
    return {name: index for index, name in enumerate(sorted(_REGISTRY))}


def disabled_adapters(switches: Mapping[str, bool] | None) -> list[str]:
    """Return the names switched off, for forwarding to the export step."""
    return sorted(name for name, on in (switches or {}).items() if not on)


def decide_materials(
    context: AdapterContext,
    switches: Mapping[str, bool] | None = None,
    reasons: Mapping[str, str] | None = None,
) -> dict[tuple[int, int], Any]:
    """Return every adapter's material decisions for ``context``, merged per draw.

    Runs the adapters that declare a ``decide`` hook, under the same switches
    and ``reasons`` as ``apply_adapters`` (an adapter switched off, ruled out
    by a reason, with an unmet precondition or whose hook raises decides
    nothing).  The result is keyed by ``(component_id, source_index)``; a draw
    with no entry is exported by the fallback path.

    The registry is in name order, so when two adapters disagree about one
    kind the alphabetically earlier adapter wins
    (``material_decisions.merge_material_decisions``).
    """
    load_adapters()
    from studio.pipeline.efmi.material_decisions import merge_material_decisions

    resolved = {name: True for name in _REGISTRY}
    resolved.update({k: bool(v) for k, v in (switches or {}).items() if k in _REGISTRY})
    decisions: list[Any] = []
    for name in sorted(_REGISTRY):
        adapter = _REGISTRY[name]
        if adapter.decide is None or not resolved[name] or (reasons or {}).get(name):
            continue
        try:
            # The same hand-over ``apply_adapters`` makes: the evidence the
            # decision rests on is recorded before the hooks that reuse it.
            context.extras['evidence'] = dict(adapter.evidence(context) or {})
            checked = adapter.preconditions(context) or {}
            if not all(bool(value) for value in checked.values()):
                continue
            decisions.extend(adapter.decide(context) or ())
        except Exception:
            # A hook that raises decides nothing; ``apply_adapters`` reports
            # the failure under ``failed`` for the same adapter.
            continue
    return merge_material_decisions(decisions, adapter_order=_registry_order())


def apply_adapters(
    context: AdapterContext,
    switches: Mapping[str, bool] | None = None,
    reasons: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Run every registered adapter that is switched on; report all of them.

    Adapters run in name order.  One must not depend on another's change.
    A hook that raises is reported under ``failed`` and changes nothing; the
    remaining adapters still run.

    A disabled adapter is still reported, with ``enabled: false``, its
    ``reason`` when one is known, and no ``evidence`` (its hooks never run, so
    it costs nothing and changes nothing).

    ``reasons`` explains, per name, why it is off or cannot apply; a reason
    given for an adapter that is still switched on turns it off, which is how
    a package property (part-local bone palettes, say) rules an adapter out.
    """
    load_adapters()
    reports: list[dict[str, Any]] = []
    resolved = {name: True for name in _REGISTRY}
    resolved.update({k: bool(v) for k, v in (switches or {}).items() if k in _REGISTRY})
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
            # One adapter's bug must not stop the adapters after it.  The
            # failed one is reported with a ``failed`` key; whatever its hooks
            # wrote before raising is dropped from the report.
            context.extras.pop('adapter_diagnostics', None)
            report.failed = {
                'stage': stage, 'type': type(exc).__name__, 'message': str(exc),
            }
            report.reason = f'failed in {stage}: {type(exc).__name__}: {exc}'
            # An ``apply`` that raised may have changed the package part-way,
            # so its outcome is never reported as applied.
            report.applied = []
            report.added_parts = []
            report.removed_parts = []
            report.downgrade = []
            report.warnings = []
            report.diagnostics = []
        reports.append(report.to_json())
    return reports
