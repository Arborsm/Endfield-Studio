"""texturePerf.* RPC methods: import and compare local EFF v2.0.41 reports.

Only explicit local files chosen by the user are read. Responses carry the
basename (never the absolute path) and parsed telemetry; the raw log/report
text is not returned.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from studio.ecosystems.eff.performance_report import (
    LOG_MAX_BYTES,
    REPORT_MAX_BYTES,
    PerformanceReportError,
    compare_performance_files,
    import_performance_file,
)
from studio.server.context import ServerContext
from studio.server.rpc import invalid_params

_ALLOWED_SUFFIXES = {'.json', '.txt', '.log'}


def _require_local_file(params: Any, key: str) -> Path:
    if not isinstance(params, dict):
        raise invalid_params('texturePerf.* expects an object')
    raw = params.get(key)
    if not isinstance(raw, str) or not raw.strip():
        raise invalid_params(f'texturePerf.* requires "{key}"')
    if '\x00' in raw:
        raise invalid_params('file path contains a NUL byte')
    candidate = Path(raw.strip()).expanduser()
    if not candidate.is_absolute():
        raise invalid_params(f'"{key}" must be an absolute path')
    try:
        resolved = candidate.resolve(strict=True)
    except OSError:
        raise invalid_params('file not found') from None
    if not resolved.is_file():
        raise invalid_params('selected path is not a file')
    if resolved.suffix.lower() not in _ALLOWED_SUFFIXES:
        raise invalid_params('select an EFF .json/.txt report or eff_log.txt')
    try:
        size = resolved.stat().st_size
    except OSError:
        raise invalid_params('selected file cannot be read') from None
    if size <= 0:
        raise invalid_params('selected file is empty')
    name = resolved.name.lower()
    limit = LOG_MAX_BYTES if (name.endswith('.log') or 'eff_log' in name) else REPORT_MAX_BYTES
    if size > limit:
        raise invalid_params(f'selected file exceeds the {limit // (1024 * 1024)} MiB import limit')
    return resolved


def _import(path: Path) -> dict[str, Any]:
    try:
        return import_performance_file(path)
    except PerformanceReportError as exc:
        raise invalid_params(str(exc)) from exc
    except OSError:
        raise invalid_params('selected file cannot be read') from None


def register(registry: dict) -> None:
    def texture_perf_import(ctx: ServerContext, params: Any) -> dict[str, Any]:
        path = _require_local_file(params, 'path')
        return _import(path)

    def texture_perf_compare(ctx: ServerContext, params: Any) -> dict[str, Any]:
        if not isinstance(params, dict):
            raise invalid_params('texturePerf.compare expects an object')
        baseline = _require_local_file(params, 'baselinePath')
        optimized = _require_local_file(params, 'optimizedPath')
        context = params.get('context')
        if not isinstance(context, dict):
            raise invalid_params('texturePerf.compare requires a comparison context')
        try:
            return compare_performance_files(
                baseline,
                optimized,
                scene=context.get('scene'),
                party=context.get('party'),
                view=context.get('view'),
                variable=context.get('variable'),
                confirmed_single_variable=context.get('confirmedSingleVariable') is True,
            )
        except PerformanceReportError as exc:
            raise invalid_params(str(exc)) from exc
        except OSError:
            raise invalid_params('selected file cannot be read') from None

    registry['texturePerf.import'] = texture_perf_import
    registry['texturePerf.compare'] = texture_perf_compare
