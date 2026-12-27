"""Parse EFF v2.0.41 performance reports and runtime logs.

The native monitor (``EiemPerf::FormatReportJson`` / ``FormatReportText`` in
EFF 2.0.41) writes a snapshot export as ``eff_perf_report_*.json`` and
``.txt``; the plugin also maintains ``plugin/eff_log.txt``. This module only
reads those files and never invents samples: every reported number comes from
the chosen file, and values a source does not carry stay ``None``.

The comparison side is deliberately conservative. A report pair is only
compared when the caller supplies scene, party, view and the single changed
variable, confirms that nothing else changed, and both reports were produced
with mods visible outside loading. Missing VRAM/texture-stream telemetry is
reported per metric instead of being filled with zeros.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

REPORT_MAX_BYTES = 8 * 1024 * 1024
LOG_MAX_BYTES = 32 * 1024 * 1024
MAX_REPORT_MODS = 2000
MAX_REPORT_DEMAND = 400
MAX_LOG_WINDOWS = 600
MAX_LOG_SESSIONS = 64
MAX_LOG_SCENE_ACTORS = 600
MAX_LOG_MOD_DDS_ROOTS = 64
MAX_LOG_MOD_DDS_FALLBACKS = 50
MAX_LOG_MATERIAL_SWITCHES = 200
MAX_LOG_NPC_GAPS = 20
MAX_CONTEXT_CHARS = 240

TARGET_EFF_VERSION = '2.0.41'

REPORT_HEADER = '=== EFF Performance & Stutter Diagnostic Report ==='
_LOG_LINE = re.compile(r'^\[(\d{2}:\d{2}:\d{2}\.\d{3})\] \[pid=(\d+) tid=(\d+)\] (.*)$')
_LOG_FIELD = re.compile(r'([A-Za-z][A-Za-z0-9_]*)=([^\s()]+)')
_BUILD_VERSION = re.compile(r'effVersion=([0-9A-Za-z._-]+)')


class PerformanceReportError(ValueError):
    """The selected file is not a usable EFF performance report or log."""


def _warning(code: str, severity: str, **fields: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {'code': code, 'severity': severity}
    if fields:
        entry['fields'] = {
            key: ('true' if value else 'false') if isinstance(value, bool) else value
            for key, value in fields.items()
        }
    return entry


def _text(value: Any, default: str = '') -> str:
    return value if isinstance(value, str) else default


def _bool(value: Any, default: bool = False) -> bool:
    return value if isinstance(value, bool) else default


def _required_bool(obj: dict[str, Any], key: str, field: str) -> bool:
    if not isinstance(obj.get(key), bool):
        raise PerformanceReportError(f'report field "{field}" is not a boolean')
    return bool(obj[key])


def _finite(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PerformanceReportError(f'report field "{field}" is not a number')
    number = float(value)
    if not math.isfinite(number):
        raise PerformanceReportError(f'report field "{field}" is not finite')
    return number


def _integer(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PerformanceReportError(f'report field "{field}" is not an integer')
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise PerformanceReportError(f'report field "{field}" is not a non-negative integer')
    return int(number)


def _obj(value: Any, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise PerformanceReportError(f'report field "{field}" is not an object')
    return value


def _list(value: Any, field: str) -> list[Any]:
    if not isinstance(value, list):
        raise PerformanceReportError(f'report field "{field}" is not an array')
    return value


def _sha_free_file_info(path: Path, kind: str, size: int, modified_ms: int) -> dict[str, Any]:
    return {
        'kind': kind,
        'fileName': path.name,
        'bytes': int(size),
        'modifiedMs': int(modified_ms),
    }


def _empty_metrics() -> dict[str, Any]:
    return {
        'fps': 0.0,
        'avgFrameMs': 0.0,
        'p95FrameMs': 0.0,
        'p99FrameMs': 0.0,
        'p1LowFps': 0.0,
        'maxFrameMs': 0.0,
        'effAvgMs': 0.0,
        'effPeakMs': 0.0,
        'effSharePct': 0.0,
        'ramWorkingSetMb': 0.0,
        'ramPrivateMb': 0.0,
        'vramAvailable': False,
        'vramUsedMb': 0.0,
        'vramBudgetMb': 0.0,
        'texStreamAvailable': False,
        'texStreamActive': False,
        'texCurrentMb': 0.0,
        'texNonStreamMb': 0.0,
        'texDesiredMb': 0.0,
        'texTargetMb': 0.0,
        'texBudgetMb': 0.0,
    }


def _empty_verdict() -> dict[str, Any]:
    # -1 is "not present in this export"; TXT reports carry no numeric verdict kind.
    return {'kind': -1, 'headlineZh': '', 'headlineEn': '', 'detailZh': '', 'detailEn': ''}


def _normalise_report(report: dict[str, Any], fmt: str, source_warnings: list[dict[str, Any]]) -> dict[str, Any]:
    version = _text(report.get('effVersion')).strip()
    if not version:
        raise PerformanceReportError('performance report is missing effVersion')
    metrics_raw = _obj(report.get('metrics'), 'metrics')
    metrics = _empty_metrics()
    for key in (
        'fps', 'avgFrameMs', 'p95FrameMs', 'p99FrameMs', 'p1LowFps', 'maxFrameMs',
        'effAvgMs', 'effPeakMs', 'effSharePct', 'ramWorkingSetMb', 'ramPrivateMb',
        'vramUsedMb', 'vramBudgetMb', 'texCurrentMb', 'texNonStreamMb',
        'texDesiredMb', 'texTargetMb', 'texBudgetMb',
    ):
        metrics[key] = _finite(metrics_raw.get(key), f'metrics.{key}')
    metrics['vramAvailable'] = _required_bool(metrics_raw, 'vramAvailable', 'metrics.vramAvailable')
    metrics['texStreamAvailable'] = _required_bool(metrics_raw, 'texStreamAvailable', 'metrics.texStreamAvailable')
    metrics['texStreamActive'] = _required_bool(metrics_raw, 'texStreamActive', 'metrics.texStreamActive')

    verdict_raw = _obj(report.get('verdict'), 'verdict')
    verdict = _empty_verdict()
    verdict['kind'] = _integer(verdict_raw.get('kind'), 'verdict.kind')
    for key in ('headlineZh', 'headlineEn', 'detailZh', 'detailEn'):
        verdict[key] = _text(verdict_raw.get(key))

    buckets: list[dict[str, Any]] = []
    for index, raw in enumerate(_list(report.get('buckets'), 'buckets')):
        item = _obj(raw, f'buckets[{index}]')
        buckets.append({
            'name': _text(item.get('name')),
            'avgMs': _finite(item.get('avgMs'), f'buckets[{index}].avgMs'),
            'peakMs': _finite(item.get('peakMs'), f'buckets[{index}].peakMs'),
        })
    if len(buckets) != 8:
        source_warnings.append(_warning('bucket-count-unexpected', 'warn', count=len(buckets)))

    mods_raw = _list(report.get('mods'), 'mods')
    mods: list[dict[str, Any]] = []
    for index, raw in enumerate(mods_raw[:MAX_REPORT_MODS]):
        item = _obj(raw, f'mods[{index}]')
        mods.append({
            'id': _text(item.get('id')),
            'label': _text(item.get('label')),
            'activeInScene': _bool(item.get('activeInScene')),
            'estimatedVramBytes': _integer(item.get('estimatedVramBytes'), f'mods[{index}].estimatedVramBytes'),
            'maxTextureDim': _integer(item.get('maxTextureDim'), f'mods[{index}].maxTextureDim'),
            'totalMeshVertices': _integer(item.get('totalMeshVertices'), f'mods[{index}].totalMeshVertices'),
            'totalBlendShapes': _integer(item.get('totalBlendShapes'), f'mods[{index}].totalBlendShapes'),
            'boundRenderers': _integer(item.get('boundRenderers'), f'mods[{index}].boundRenderers'),
            'recentPrepMs': _finite(item.get('recentPrepMs'), f'mods[{index}].recentPrepMs'),
            'recentHeaderMs': _finite(item.get('recentHeaderMs'), f'mods[{index}].recentHeaderMs'),
            'recentMaterialMs': _finite(item.get('recentMaterialMs'), f'mods[{index}].recentMaterialMs'),
            'recentTextureMs': _finite(item.get('recentTextureMs'), f'mods[{index}].recentTextureMs'),
        })
    if len(mods_raw) > len(mods):
        source_warnings.append(_warning('report-rows-truncated', 'warn', rows='mods', kept=len(mods), total=len(mods_raw)))

    demand_raw = _list(report.get('demandLoads'), 'demandLoads')
    demand: list[dict[str, Any]] = []
    for index, raw in enumerate(demand_raw[:MAX_REPORT_DEMAND]):
        item = _obj(raw, f'demandLoads[{index}]')
        demand.append({
            'bundleHash': _integer(item.get('bundleHash'), f'demandLoads[{index}].bundleHash'),
            'mods': _text(item.get('mods')),
            'prepareMs': _finite(item.get('prepareMs'), f'demandLoads[{index}].prepareMs'),
            'headerReadMs': _finite(item.get('headerReadMs'), f'demandLoads[{index}].headerReadMs'),
            'materialBuildMs': _finite(item.get('materialBuildMs'), f'demandLoads[{index}].materialBuildMs'),
            'texturePrepMs': _finite(item.get('texturePrepMs'), f'demandLoads[{index}].texturePrepMs'),
            'openedHeaders': _integer(item.get('openedHeaders'), f'demandLoads[{index}].openedHeaders'),
            'materials': _integer(item.get('materials'), f'demandLoads[{index}].materials'),
        })
    if len(demand_raw) > len(demand):
        source_warnings.append(_warning('report-rows-truncated', 'warn', rows='demandLoads', kept=len(demand), total=len(demand_raw)))

    extras: dict[str, Any] = {}
    if 'activeModVramEstMb' in report:
        extras['activeModVramEstMb'] = _finite(report.get('activeModVramEstMb'), 'activeModVramEstMb')
    if 'installedModVramEstMb' in report:
        extras['installedModVramEstMb'] = _finite(report.get('installedModVramEstMb'), 'installedModVramEstMb')
    if isinstance(report.get('counters'), dict):
        counters: dict[str, int] = {}
        for key, value in report['counters'].items():
            try:
                counters[str(key)] = _integer(value, f'counters.{key}')
            except PerformanceReportError:
                continue
        extras['counters'] = counters
    if 'hitchCount' in report:
        extras['hitchCount'] = _integer(report.get('hitchCount'), 'hitchCount')

    if version != TARGET_EFF_VERSION:
        source_warnings.append(_warning('report-version-differs', 'warn', expected=TARGET_EFF_VERSION, found=version))
    source_warnings.append(_warning('report-no-window-metadata', 'warn'))

    return {
        'format': fmt,
        'effVersion': version,
        'modsHidden': _required_bool(report, 'modsHidden', 'modsHidden'),
        'inLoading': _required_bool(report, 'inLoading', 'inLoading'),
        'verdict': verdict,
        'metrics': metrics,
        'buckets': buckets,
        'mods': mods,
        'demandLoads': demand,
        'extras': extras,
    }


def parse_json_report(text: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Parse ``eff_perf_report_*.json`` produced by EFF 2.0.41."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise PerformanceReportError(f'performance report JSON is invalid: {exc.msg}') from exc
    if not isinstance(data, dict):
        raise PerformanceReportError('performance report JSON root is not an object')
    warnings: list[dict[str, Any]] = []
    return _normalise_report(data, 'json', warnings), warnings


def _parse_number(text: str) -> float:
    try:
        value = float(text)
    except (TypeError, ValueError) as exc:
        raise PerformanceReportError(f'text report number is invalid: {text!r}') from exc
    if not math.isfinite(value):
        raise PerformanceReportError(f'text report number is not finite: {text!r}')
    return value


def _search(pattern: str, line: str, label: str) -> re.Match[str]:
    match = re.search(pattern, line)
    if match is None:
        raise PerformanceReportError(f'text report is missing {label}')
    return match


_TXT_FPS = re.compile(
    r'FPS:\s*([-\d.]+)\s*\|\s*Avg:\s*([-\d.]+)\s*ms\s*\|\s*P95:\s*([-\d.]+)\s*ms\s*\|'
    r'\s*P99:\s*([-\d.]+)\s*ms\s*\|\s*1%\s*Low:\s*([-\d.]+)\s*FPS\s*\|\s*Max:\s*([-\d.]+)\s*ms'
)
_TXT_EFF = re.compile(
    r'EFF CPU:\s*avg\s*([-\d.]+)\s*ms\s*\(([-\d.]+)%\s*of frame\)\s*\|'
    r'\s*peak\s*([-\d.]+)\s*ms\s*\|'
    r'\s*Hitches \(recent/total\):\s*(\d+)\s*/\s*(\d+)'
)
_TXT_RAM = re.compile(r'Process RAM:\s*WorkingSet\s*([-\d.]+)\s*MB\s*\|\s*Private\s*([-\d.]+)\s*MB')
_TXT_VRAM = re.compile(
    r'DXGI Local VRAM:\s*([-\d.]+)\s*/\s*([-\d.]+)\s*MB\s*\([^)]*\)\s*\|'
    r'\s*Active Mod Est:\s*([-\d.]+)\s*MB\s*\|\s*Installed Est:\s*([-\d.]+)\s*MB'
)
_TXT_TEX = re.compile(
    r'Unity Texture Streaming[^:]*:\s*active=(\d+)\s*\|\s*current\s*([-\d.]+)\s*MB\s*\|'
    r'\s*nonStream\s*([-\d.]+)\s*MB\s*\|\s*desired\s*([-\d.]+)\s*MB\s*\|'
    r'\s*target\s*([-\d.]+)\s*MB\s*\|\s*budget\s*([-\d.]+)\s*MB'
)
_TXT_BUCKET = re.compile(r'^\s{2}(.+?)\s+:\s+avg\s+([-\d.]+)\s+ms\s+\|\s+peak\s+([-\d.]+)\s+ms\s*$')
_TXT_MOD = re.compile(r'^\s*#(\d+)\s+(.*?)\s+\|\s+(IN-SCENE|idle\s*)\s+\|\s+VRAM\s*~\s*([-\d.]+)\s*MB\s*'
                      r'\(max\s*(\d+)px,\s*8K:(\d+)\s+4K:(\d+)\)\s*\|\s*verts\s*(\d+)\s*\|'
                      r'\s*shapes\s*(\d+)\s*\|\s*ren\s*(\d+)\s*\|\s*rules\(([^)]*)\)\s*\|\s*prep\s*([-\d.]+)ms')
_TXT_DEMAND = re.compile(
    r'^\s*bundle=([0-9A-Fa-f]+)\s+total=([-\d.]+)ms\s+\(hdr=([-\d.]+)\s+mat=([-\d.]+)\s+tex=([-\d.]+)\)'
    r'\s+headers=(\d+)\s+mats=(\d+)\s+mods=(.*)$'
)


def parse_text_report(text: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Parse ``eff_perf_report_*.txt`` produced by EFF 2.0.41."""
    lines = text.splitlines()
    header_index = next((i for i, line in enumerate(lines) if line.strip() == REPORT_HEADER), None)
    if header_index is None:
        raise PerformanceReportError('text file is not an EFF performance report')
    warnings: list[dict[str, Any]] = []
    metrics = _empty_metrics()
    verdict = _empty_verdict()
    mods_hidden = False
    in_loading = False
    counters: dict[str, int] = {}
    hitch_total = 0
    hitch_rows = 0
    saw_state = False
    saw_eff_cpu = False
    saw_ram = False
    buckets: list[dict[str, Any]] = []
    mods: list[dict[str, Any]] = []
    demand: list[dict[str, Any]] = []
    version = ''
    active_vram = None
    installed_vram = None
    section = ''
    saw_fps = False
    saw_verdict = False

    for raw in lines[header_index + 1:]:
        line = raw.rstrip()
        stripped = line.strip()
        if stripped.startswith('---') and stripped.endswith('---'):
            section = stripped
            continue
        if line.startswith('EFF Version:'):
            version = line.split(':', 1)[1].strip()
            continue
        if line.startswith('Mods Hidden:'):
            match = re.search(r'Mods Hidden:\s*(yes|no)\s*\|\s*In Loading:\s*(yes|no)', line)
            if match:
                mods_hidden = match.group(1) == 'yes'
                in_loading = match.group(2) == 'yes'
                saw_state = True
            continue
        if line.startswith('Verdict:'):
            body = line.split(':', 1)[1].strip()
            if body.endswith(')') and ' (' in body:
                headline_zh, _, tail = body.rpartition(' (')
                verdict['headlineZh'] = headline_zh
                verdict['headlineEn'] = tail[:-1]
            else:
                verdict['headlineZh'] = body
            saw_verdict = True
            continue
        if line.startswith('Detail:'):
            verdict['detailZh'] = line.split(':', 1)[1].strip()
            continue
        if line.startswith('FPS:'):
            match = _search(_TXT_FPS.pattern, line, 'frame metrics')
            metrics['fps'] = _parse_number(match.group(1))
            metrics['avgFrameMs'] = _parse_number(match.group(2))
            metrics['p95FrameMs'] = _parse_number(match.group(3))
            metrics['p99FrameMs'] = _parse_number(match.group(4))
            metrics['p1LowFps'] = _parse_number(match.group(5))
            metrics['maxFrameMs'] = _parse_number(match.group(6))
            saw_fps = True
            continue
        if line.startswith('EFF CPU:'):
            match = _search(_TXT_EFF.pattern, line, 'EFF CPU metrics')
            metrics['effAvgMs'] = _parse_number(match.group(1))
            metrics['effSharePct'] = _parse_number(match.group(2))
            metrics['effPeakMs'] = _parse_number(match.group(3))
            hitch_total = int(match.group(5))
            saw_eff_cpu = True
            continue
        if line.startswith('Process RAM:'):
            match = _search(_TXT_RAM.pattern, line, 'process RAM metrics')
            metrics['ramWorkingSetMb'] = _parse_number(match.group(1))
            metrics['ramPrivateMb'] = _parse_number(match.group(2))
            saw_ram = True
            continue
        if line.startswith('DXGI Local VRAM:'):
            match = _search(_TXT_VRAM.pattern, line, 'DXGI VRAM metrics')
            metrics['vramAvailable'] = True
            metrics['vramUsedMb'] = _parse_number(match.group(1))
            metrics['vramBudgetMb'] = _parse_number(match.group(2))
            active_vram = _parse_number(match.group(3))
            installed_vram = _parse_number(match.group(4))
            continue
        if line.startswith('Unity Texture Streaming'):
            match = _search(_TXT_TEX.pattern, line, 'Unity texture-streaming metrics')
            metrics['texStreamAvailable'] = True
            metrics['texStreamActive'] = match.group(1) == '1'
            metrics['texCurrentMb'] = _parse_number(match.group(2))
            metrics['texNonStreamMb'] = _parse_number(match.group(3))
            metrics['texDesiredMb'] = _parse_number(match.group(4))
            metrics['texTargetMb'] = _parse_number(match.group(5))
            metrics['texBudgetMb'] = _parse_number(match.group(6))
            continue
        if section.startswith('--- EFF Subsystem Breakdown'):
            match = _TXT_BUCKET.match(line)
            if match:
                buckets.append({
                    'name': match.group(1).strip(),
                    'avgMs': _parse_number(match.group(2)),
                    'peakMs': _parse_number(match.group(3)),
                })
            continue
        if section.startswith('--- Runtime Resource Counters'):
            for key, value in re.findall(r'([A-Za-z][A-Za-z0-9_]*)=(\d+)', line):
                counters[key] = int(value)
            continue
        if section.startswith('--- Top Mods'):
            match = _TXT_MOD.match(line)
            if match:
                rules = {}
                for key, value in re.findall(r'([A-Za-z]+):(\d+)', match.group(11)):
                    rules[key] = int(value)
                mods.append({
                    'id': '',
                    'label': match.group(2).strip(),
                    'activeInScene': match.group(3) == 'IN-SCENE',
                    'estimatedVramBytes': round(_parse_number(match.group(4)) * 1048576),
                    'maxTextureDim': int(match.group(5)),
                    'totalMeshVertices': int(match.group(8)),
                    'totalBlendShapes': int(match.group(9)),
                    'boundRenderers': int(match.group(10)),
                    'recentPrepMs': _parse_number(match.group(12)),
                    # The TXT export prints only total prep time; -1 marks the absent breakdown.
                    'recentHeaderMs': -1.0,
                    'recentMaterialMs': -1.0,
                    'recentTextureMs': -1.0,
                })
            continue
        if section.startswith('--- Recent Mod Demand Loads'):
            match = _TXT_DEMAND.match(line)
            if match:
                demand.append({
                    'bundleHash': int(match.group(1), 16),
                    'mods': match.group(8).strip(),
                    'prepareMs': _parse_number(match.group(2)),
                    'headerReadMs': _parse_number(match.group(3)),
                    'materialBuildMs': _parse_number(match.group(4)),
                    'texturePrepMs': _parse_number(match.group(5)),
                    'openedHeaders': int(match.group(6)),
                    'materials': int(match.group(7)),
                })
            continue
        if section.startswith('--- Recent Hitch Snapshots'):
            if stripped.startswith('frame='):
                hitch_rows += 1
            continue

    if not version:
        raise PerformanceReportError('text report is missing the EFF Version line')
    if not saw_fps:
        raise PerformanceReportError('text report is missing the FPS metrics line')
    if not saw_verdict:
        raise PerformanceReportError('text report is missing the Verdict line')
    if not saw_state:
        raise PerformanceReportError('text report is missing the Mods Hidden / In Loading line')
    if not saw_eff_cpu:
        raise PerformanceReportError('text report is missing the EFF CPU metrics line')
    if not saw_ram:
        raise PerformanceReportError('text report is missing the Process RAM line')
    if len(buckets) != 8:
        warnings.append(_warning('bucket-count-unexpected', 'warn', count=len(buckets)))
    if len(mods) > MAX_REPORT_MODS:
        mods = mods[:MAX_REPORT_MODS]
        warnings.append(_warning('report-rows-truncated', 'warn', rows='mods', kept=len(mods)))
    if len(demand) > MAX_REPORT_DEMAND:
        demand = demand[:MAX_REPORT_DEMAND]
        warnings.append(_warning('report-rows-truncated', 'warn', rows='demandLoads', kept=len(demand)))
    extras: dict[str, Any] = {}
    if active_vram is not None:
        extras['activeModVramEstMb'] = active_vram
    if installed_vram is not None:
        extras['installedModVramEstMb'] = installed_vram
    extras['counters'] = counters
    extras['hitchCount'] = hitch_total if hitch_total else hitch_rows
    if version != TARGET_EFF_VERSION:
        warnings.append(_warning('report-version-differs', 'warn', expected=TARGET_EFF_VERSION, found=version))
    warnings.append(_warning('report-no-window-metadata', 'warn'))
    return {
        'format': 'text',
        'effVersion': version,
        'modsHidden': mods_hidden,
        'inLoading': in_loading,
        'verdict': verdict,
        'metrics': metrics,
        'buckets': buckets,
        'mods': mods,
        'demandLoads': demand,
        'extras': extras,
    }, warnings


def parse_performance_report(text: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    stripped = text.lstrip('\ufeff \t\r\n')
    if stripped.startswith('{'):
        return parse_json_report(stripped)
    if REPORT_HEADER in text:
        return parse_text_report(text)
    raise PerformanceReportError('file is not an EFF performance report')


def _parse_log_fields(message: str) -> dict[str, str]:
    return {key: value for key, value in _LOG_FIELD.findall(message)}


def _with_optional_int(fields: dict[str, str], key: str) -> int | None:
    try:
        return int(fields[key])
    except (KeyError, ValueError):
        return None


def _with_optional_float(fields: dict[str, str], key: str) -> float | None:
    try:
        value = float(fields[key])
    except (KeyError, ValueError):
        return None
    return value if math.isfinite(value) else None


_LOG_KEY = re.compile(r'(?:(?<=\s)|^)([A-Za-z][A-Za-z0-9_]*)=')
_LOG_SIZE = re.compile(r'^(\d+)x(\d+)$')


def _parse_ordered_fields(message: str) -> dict[str, str]:
    """Parse ``key=value`` pairs where a value may contain spaces (paths/reasons)."""
    matches = list(_LOG_KEY.finditer(message))
    fields: dict[str, str] = {}
    for index, match in enumerate(matches):
        stop = matches[index + 1].start() if index + 1 < len(matches) else len(message)
        fields[match.group(1)] = message[match.end():stop].strip()
    return fields


def _sanitize_name(value: str | None, fallback: str = 'unknown') -> str:
    """Reduce a logged path/name to a bounded basename without its parent path."""
    raw = (value or '').strip().replace('\\', '/')
    name = raw.rstrip('/').rsplit('/', 1)[-1] if raw else ''
    name = re.sub(r'[\x00-\x1f<>:"|?*]+', '_', name).strip(' .')
    return name[:120] or fallback


def _sanitize_reason(value: str | None) -> str:
    return re.sub(r'[\x00-\x1f]+', ' ', (value or '').strip())[:240]


def _parse_size(value: str | None) -> tuple[int, int] | None:
    match = _LOG_SIZE.match((value or '').strip())
    if match is None:
        return None
    return int(match.group(1)), int(match.group(2))


def parse_eff_log(text: str, *, truncated: bool = False) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Summarise relevant markers from ``plugin/eff_log.txt``.

    The runtime log is not a report export: lines carry only time-of-day and
    PID/TID, and the per-slot/actor timers are aggregated. The returned caveats
    state those limits so the UI cannot present a log sample as a full-run or
    per-actor measurement.
    """
    warnings: list[dict[str, Any]] = []
    sessions: dict[int, dict[str, Any]] = {}
    order: list[int] = []
    frame_windows: list[dict[str, Any]] = []
    stage_perf: list[dict[str, Any]] = []
    scene_actors: list[dict[str, Any]] = []
    last_pid: int | None = None
    active_pid: int | None = None
    total_frame_windows = 0
    total_stage_windows = 0
    total_scene_rows = 0
    mod_dds_roots: dict[str, dict[str, Any]] = {}
    mod_dds_seen: set[tuple[int, str, str]] = set()
    mod_dds_rows = 0
    mod_dds_fallbacks: list[dict[str, Any]] = []
    mod_dds_fallback_seen: set[tuple[int, str, str, str]] = set()
    mod_dds_fallback_total = 0
    material_switches: list[dict[str, Any]] = []
    material_switch_total = 0
    material_merged_total = 0
    material_lazy_total = 0
    reclaim_count = 0
    reclaim_latest: dict[str, Any] | None = None
    npc_counts: dict[str, int] = {}
    npc_applied: dict[str, Any] | None = None
    npc_gaps: list[dict[str, Any]] = []
    game_texture_samples = 0
    game_texture_disabled = 0
    game_peak_current = 0
    game_peak_budget = 0.0
    game_max_budget = 0.0
    game_latest: dict[str, Any] | None = None
    control_counts = {'gap': 0, 'error': 0, 'reject': 0}
    control_by_kind: dict[str, int] = {}

    for line in text.splitlines():
        match = _LOG_LINE.match(line)
        if match is None:
            continue
        stamp, pid_raw, _tid, message = match.groups()
        pid = int(pid_raw)
        last_pid = pid
        session = sessions.get(pid)
        if session is None:
            if len(sessions) >= MAX_LOG_SESSIONS:
                continue
            session = {
                'pid': pid,
                'effVersion': '',
                'build': '',
                'firstTime': stamp,
                'lastTime': stamp,
                'lineCount': 0,
            }
            sessions[pid] = session
            order.append(pid)
        session['lineCount'] += 1
        session['lastTime'] = stamp
        if message.startswith('[BUILD]'):
            session['build'] = message.split(' ', 1)[1].split(' pid=', 1)[0].strip()
            version_match = _BUILD_VERSION.search(message)
            if version_match:
                session['effVersion'] = version_match.group(1)
            active_pid = pid
            continue
        if '[EFF-FRAME-PERF]' in message:
            total_frame_windows += 1
            fields = _parse_log_fields(message)
            frame = _with_optional_int(fields, 'frame')
            frames = _with_optional_int(fields, 'frames')
            mods_hidden = _with_optional_int(fields, 'modsHidden')
            avg_fps = _with_optional_float(fields, 'avgFps')
            p95 = _with_optional_float(fields, 'p95Ms')
            p99 = _with_optional_float(fields, 'p99Ms')
            max_ms = _with_optional_float(fields, 'maxMs')
            eff_ms = _with_optional_float(fields, 'effMs')
            if None in (frame, frames, mods_hidden, avg_fps, p95, p99, max_ms, eff_ms):
                continue
            buckets = {
                key: value
                for key in ('reload', 'input', 'anim', 'shapes', 'surface', 'post')
                if (value := _with_optional_float(fields, key)) is not None
            }
            frame_windows.append({
                'pid': pid,
                'time': stamp,
                'frame': frame,
                'modsHidden': bool(mods_hidden),
                'frames': frames,
                'avgFps': avg_fps,
                'p95Ms': p95,
                'p99Ms': p99,
                'maxMs': max_ms,
                'effMs': eff_ms,
                'buckets': buckets,
            })
            continue
        if '[STAGE-PERF]' in message:
            total_stage_windows += 1
            fields = _parse_log_fields(message)
            values = {
                key: _with_optional_float(fields, key)
                for key in ('syncMs', 'poseMs', 'clothMs', 'pinMs', 'gizmoMs', 'totalMs', 'maxMs')
            }
            integers = {
                key: _with_optional_int(fields, key)
                for key in ('slots', 'spawned', 'clothChains', 'clothBones')
            }
            if None in values.values() or None in integers.values():
                continue
            stage_perf.append({
                'pid': pid,
                'time': stamp,
                **integers,
                **values,
            })
            continue
        if '[STAGE-SCENE-ACTORS]' in message:
            total_scene_rows += 1
            fields = _parse_log_fields(message)
            squad = _with_optional_int(fields, 'squad')
            visible = _with_optional_int(fields, 'visible')
            if squad is None or visible is None:
                continue
            actors_raw = fields.get('actors', '')
            actors = [] if actors_raw in ('', '(none)') else [
                name for name in actors_raw.split(',') if name
            ]
            scene_actors.append({
                'pid': pid,
                'time': stamp,
                'squad': squad,
                'visible': visible,
                'actors': actors,
            })
            continue
        if message.startswith('[MOD-DDS] '):
            fields = _parse_ordered_fields(message)
            root_raw = fields.get('root') or ''
            file_raw = fields.get('file') or ''
            if not root_raw or not file_raw:
                continue
            mod_dds_rows += 1
            seen_key = (pid, root_raw, file_raw)
            if seen_key in mod_dds_seen:
                continue
            mod_dds_seen.add(seen_key)
            root_name = _sanitize_name(root_raw)
            root = mod_dds_roots.get(root_name)
            if root is None:
                root = {
                    'root': root_name,
                    'files': 0,
                    'encodedBytes': 0,
                    'originalBytes': 0,
                    'capUnmetFiles': 0,
                    'vramHints': {},
                }
                mod_dds_roots[root_name] = root
            root['files'] += 1
            root['encodedBytes'] += _with_optional_int(fields, 'encodedBytes') or 0
            root['originalBytes'] += _with_optional_int(fields, 'originalBytes') or 0
            if (_with_optional_int(fields, 'capUnmet') or 0) > 0:
                root['capUnmetFiles'] += 1
            hint = fields.get('vramHint') or 'unknown'
            root['vramHints'][hint] = root['vramHints'].get(hint, 0) + 1
            continue
        if message.startswith('[MOD-DDS-SOURCE-FALLBACK] '):
            mod_dds_fallback_total += 1
            fields = _parse_ordered_fields(message)
            root_raw = fields.get('root') or ''
            file_raw = fields.get('file') or ''
            action = fields.get('action') or 'unknown'
            if not root_raw or not file_raw:
                continue
            seen_key = (pid, root_raw, file_raw, action)
            if seen_key in mod_dds_fallback_seen:
                continue
            mod_dds_fallback_seen.add(seen_key)
            width, height = _parse_size(fields.get('size')) or (0, 0)
            row = {
                'pid': pid,
                'time': stamp,
                'root': _sanitize_name(root_raw),
                'file': _sanitize_name(file_raw),
                'width': width,
                'height': height,
                'format': _with_optional_int(fields, 'format') or 0,
                'action': action,
            }
            for key in ('mips', 'encodedBytes', 'cap'):
                value = _with_optional_int(fields, key)
                if value is not None:
                    row[key] = value
            reason = fields.get('reason')
            if reason:
                row['reason'] = _sanitize_reason(reason)
            mod_dds_fallbacks.append(row)
            continue
        if message.startswith('[DEMAND-MATERIAL-SWITCH] '):
            fields = _parse_ordered_fields(message)
            merged = _with_optional_int(fields, 'merged')
            lazy_parts = _with_optional_int(fields, 'lazyParts')
            outgoing = _with_optional_int(fields, 'outgoing')
            eager_uses = _with_optional_int(fields, 'eagerMaterialUses')
            if None in (merged, lazy_parts, outgoing, eager_uses):
                continue
            material_switch_total += 1
            material_merged_total += merged
            material_lazy_total += lazy_parts
            material_switches.append({
                'pid': pid,
                'time': stamp,
                'bundle': _sanitize_name(fields.get('bundle')),
                'merged': merged,
                'lazyParts': lazy_parts,
                'outgoing': outgoing,
                'eagerMaterialUses': eager_uses,
            })
            continue
        if message.startswith('[DEMAND-LIFETIME-RECLAIM] '):
            fields = _parse_ordered_fields(message)
            required = (
                'scope', 'retired', 'authoredInput', 'preparedRoot', 'activeProxy', 'liveRoots',
                'evictedViews', 'evictedViewBytes', 'evictedDependencyNodes', 'releasedMods',
                'catalogMeshes', 'catalogTextures', 'catalogMaterials', 'catalogPhysics',
                'materialVariants', 'logicalDependencies',
            )
            numbers = {key: _with_optional_int(fields, key) for key in required}
            if any(value is None for value in numbers.values()):
                continue
            graph_before, graph_after = 0, 0
            graph = fields.get('graphInputs', '')
            if '->' in graph:
                left, right = graph.split('->', 1)
                try:
                    graph_before, graph_after = int(left), int(right)
                except ValueError:
                    graph_before = graph_after = 0
            reclaim_count += 1
            reclaim_latest = {
                'pid': pid,
                'time': stamp,
                'scope': int(numbers['scope'] or 0),
                'key': fields.get('key') or '',
                'retired': int(numbers['retired'] or 0),
                'authoredInput': int(numbers['authoredInput'] or 0),
                'preparedRoot': int(numbers['preparedRoot'] or 0),
                'activeProxy': int(numbers['activeProxy'] or 0),
                'liveRoots': int(numbers['liveRoots'] or 0),
                'graphInputsBefore': graph_before,
                'graphInputsAfter': graph_after,
                'evictedViews': int(numbers['evictedViews'] or 0),
                'evictedViewBytes': int(numbers['evictedViewBytes'] or 0),
                'evictedDependencyNodes': int(numbers['evictedDependencyNodes'] or 0),
                'releasedMods': int(numbers['releasedMods'] or 0),
                'catalogMeshes': int(numbers['catalogMeshes'] or 0),
                'catalogTextures': int(numbers['catalogTextures'] or 0),
                'catalogMaterials': int(numbers['catalogMaterials'] or 0),
                'catalogPhysics': int(numbers['catalogPhysics'] or 0),
                'materialVariants': int(numbers['materialVariants'] or 0),
                'logicalDependencies': int(numbers['logicalDependencies'] or 0),
            }
            continue
        if message.startswith('[NPC-MOD-OVERLAY'):
            match_npc = re.match(r'\[NPC-MOD-OVERLAY(?:-([A-Z-]+))?\]', message)
            if match_npc is None:
                continue
            kind = (match_npc.group(1) or 'other').lower()
            npc_counts[kind] = npc_counts.get(kind, 0) + 1
            fields = _parse_ordered_fields(message)
            scope = _sanitize_name(fields.get('scope'), '-')
            char = _sanitize_name(fields.get('char'), '-')
            if kind == 'applied':
                matched = fields.get('matchedBones', '')
                matched_parts = matched.split('/', 1) if '/' in matched else ('0', '0')
                applied = {
                    'pid': pid,
                    'time': stamp,
                    'scope': scope,
                    'char': char,
                    'targets': _with_optional_int(fields, 'targets') or 0,
                    'parts': _with_optional_int(fields, 'parts') or 0,
                    'skips': _with_optional_int(fields, 'skips') or 0,
                    'matchedBones': _with_optional_int({'value': matched_parts[0]}, 'value') or 0,
                    'matchedBonesTotal': _with_optional_int({'value': matched_parts[-1]}, 'value') or 0,
                    'matCustom': _with_optional_int(fields, 'matCustom') or 0,
                    'matVanilla': _with_optional_int(fields, 'matVanilla') or 0,
                    'shapesBound': _with_optional_int(fields, 'shapesBound') or 0,
                }
                npc_applied = applied
            elif kind == 'gap':
                npc_gaps.append({
                    'pid': pid,
                    'time': stamp,
                    'scope': scope,
                    'char': char,
                    'reason': _sanitize_reason(fields.get('reason')),
                })
            continue
        if message.startswith('[GAME-TEXTURE-MEMORY] '):
            fields = _parse_ordered_fields(message)
            if fields.get('disabled') == '1':
                game_texture_disabled += 1
                continue
            current = _with_optional_int(fields, 'currentBytes')
            budget = _with_optional_float(fields, 'budgetMB')
            if current is None or budget is None:
                continue
            game_texture_samples += 1
            if game_texture_samples == 1 or current > game_peak_current:
                game_peak_current = current
                game_peak_budget = budget
            game_max_budget = max(game_max_budget, budget)
            game_latest = {
                'pid': pid,
                'time': stamp,
                'frame': _with_optional_int(fields, 'frame') or 0,
                'streamingActive': (_with_optional_int(fields, 'streamingActive') or 0) != 0,
                'currentBytes': current,
                'desiredBytes': _with_optional_int(fields, 'desiredBytes') or 0,
                'targetBytes': _with_optional_int(fields, 'targetBytes') or 0,
                'budgetMB': budget,
            }
            continue
        for tag, key in (
            ('[CONTROL-STATE-GAP]', 'gap'),
            ('[CONTROL-STATE-ERROR]', 'error'),
            ('[CONTROL-STATE-REJECT]', 'reject'),
        ):
            if message.startswith(tag):
                control_counts[key] += 1
                rest = message[len(tag):].strip()
                kind = rest.split('=', 1)[0].strip() if '=' in rest else 'other'
                control_by_kind[kind] = control_by_kind.get(kind, 0) + 1
                break

    if len(frame_windows) > MAX_LOG_WINDOWS:
        frame_windows = frame_windows[-MAX_LOG_WINDOWS:]
        warnings.append(_warning('log-rows-truncated', 'warn', rows='frameWindows', kept=len(frame_windows), total=total_frame_windows))
    if len(stage_perf) > MAX_LOG_WINDOWS:
        stage_perf = stage_perf[-MAX_LOG_WINDOWS:]
        warnings.append(_warning('log-rows-truncated', 'warn', rows='stagePerf', kept=len(stage_perf), total=total_stage_windows))
    if len(scene_actors) > MAX_LOG_SCENE_ACTORS:
        scene_actors = scene_actors[-MAX_LOG_SCENE_ACTORS:]
        warnings.append(_warning('log-rows-truncated', 'warn', rows='sceneActors', kept=len(scene_actors), total=total_scene_rows))

    mod_dds_root_rows = sorted(
        mod_dds_roots.values(),
        key=lambda row: row['encodedBytes'],
        reverse=True,
    )
    if len(mod_dds_root_rows) > MAX_LOG_MOD_DDS_ROOTS:
        warnings.append(_warning(
            'log-rows-truncated', 'warn',
            rows='modDdsRoots', kept=MAX_LOG_MOD_DDS_ROOTS, total=len(mod_dds_root_rows),
        ))
        mod_dds_root_rows = mod_dds_root_rows[:MAX_LOG_MOD_DDS_ROOTS]
    if len(mod_dds_fallbacks) > MAX_LOG_MOD_DDS_FALLBACKS:
        warnings.append(_warning(
            'log-rows-truncated', 'warn',
            rows='modDdsFallbacks', kept=MAX_LOG_MOD_DDS_FALLBACKS, total=mod_dds_fallback_total,
        ))
        mod_dds_fallbacks = mod_dds_fallbacks[-MAX_LOG_MOD_DDS_FALLBACKS:]
    if len(material_switches) > MAX_LOG_MATERIAL_SWITCHES:
        warnings.append(_warning(
            'log-rows-truncated', 'warn',
            rows='demandMaterialSwitches', kept=MAX_LOG_MATERIAL_SWITCHES, total=material_switch_total,
        ))
        material_switches = material_switches[-MAX_LOG_MATERIAL_SWITCHES:]
    if len(npc_gaps) > MAX_LOG_NPC_GAPS:
        warnings.append(_warning(
            'log-rows-truncated', 'warn',
            rows='npcModOverlay.recentGaps', kept=MAX_LOG_NPC_GAPS, total=len(npc_gaps),
        ))
        npc_gaps = npc_gaps[-MAX_LOG_NPC_GAPS:]

    if truncated:
        warnings.append(_warning('log-tail-partial', 'warn', bytes=LOG_MAX_BYTES))
    if active_pid is None:
        active_pid = last_pid if sessions else None
    if frame_windows:
        warnings.append(_warning('log-sampled-window', 'info', count=len(frame_windows)))
    if stage_perf:
        warnings.append(_warning('log-actor-aggregate', 'warn', count=len(stage_perf)))
    warnings.append(_warning('log-time-of-day', 'warn'))
    warnings.append(_warning('log-scene-context-unverified', 'warn'))
    warnings.append(_warning('log-actor-no-attribution', 'warn'))
    if mod_dds_rows:
        warnings.append(_warning(
            'log-mod-dds-selective', 'warn',
            rows=mod_dds_rows, uniqueFiles=len(mod_dds_seen),
        ))
    if game_texture_samples:
        warnings.append(_warning('log-game-texture-sampled', 'info', samples=game_texture_samples))
    if npc_counts:
        warnings.append(_warning('log-npc-overlay-events', 'info', count=sum(npc_counts.values())))
    control_total = sum(control_counts.values())
    if control_total:
        warnings.append(_warning('log-control-state-events', 'info', count=control_total))
    if mod_dds_rows or mod_dds_fallback_total or material_switch_total or npc_counts:
        warnings.append(_warning('log-paths-basename', 'info'))
    if not frame_windows and not stage_perf:
        warnings.append(_warning('log-no-perf-windows', 'warn'))

    latest_current = (game_latest or {}).get('currentBytes', 0)
    latest_budget = (game_latest or {}).get('budgetMB', 0.0)
    summary = {
        'truncated': bool(truncated),
        'sessions': [sessions[pid] for pid in order],
        'activePid': active_pid,
        'frameWindows': frame_windows,
        'stagePerf': stage_perf,
        'sceneActors': scene_actors,
        'modDds': {
            'roots': mod_dds_root_rows,
            'uniqueFiles': len(mod_dds_seen),
            'rows': mod_dds_rows,
            'duplicateRows': max(0, mod_dds_rows - len(mod_dds_seen)),
        },
        'modDdsFallbacks': {
            'total': mod_dds_fallback_total,
            'rows': mod_dds_fallbacks,
        },
        'demandMaterialSwitches': {
            'total': material_switch_total,
            'totalMerged': material_merged_total,
            'totalLazyParts': material_lazy_total,
            'rows': material_switches,
        },
        'demandLifetimeReclaim': {
            'count': reclaim_count,
            'latest': reclaim_latest,
        },
        'npcModOverlay': {
            'total': sum(npc_counts.values()),
            'counts': npc_counts,
            'lastApplied': npc_applied,
            'recentGaps': npc_gaps,
        },
        'gameTextureMemory': {
            'samples': game_texture_samples,
            'disabled': game_texture_disabled,
            'peakCurrentBytes': game_peak_current,
            'peakCurrentMb': round(game_peak_current / 1048576, 3),
            'peakBudgetMb': game_peak_budget,
            'maxBudgetMb': game_max_budget,
            'latestCurrentBytes': int(latest_current),
            'latestCurrentMb': round(int(latest_current) / 1048576, 3),
            'latestBudgetMb': float(latest_budget),
        },
        'controlState': {
            'gap': control_counts['gap'],
            'error': control_counts['error'],
            'reject': control_counts['reject'],
            'total': control_total,
            'byKind': control_by_kind,
        },
        'caveats': warnings,
    }
    return summary, warnings


def _report_bandwidth(path: Path) -> tuple[bytes, bool]:
    size = path.stat().st_size
    log_like = _looks_like_log(path)
    limit = LOG_MAX_BYTES if log_like else REPORT_MAX_BYTES
    if size <= limit:
        return path.read_bytes(), False
    if not log_like:
        raise PerformanceReportError(
            f'performance report exceeds the {REPORT_MAX_BYTES // (1024 * 1024)} MiB import limit'
        )
    with path.open('rb') as stream:
        stream.seek(size - limit)
        return stream.read(), True


def _looks_like_log(path: Path) -> bool:
    name = path.name.lower()
    return name.endswith('.log') or 'eff_log' in name


def detect_kind(path: Path) -> str:
    if _looks_like_log(path):
        return 'log'
    if path.suffix.lower() == '.json':
        return 'json'
    return 'text'


def import_performance_file(path: str | Path) -> dict[str, Any]:
    """Read one local report/log and return its parsed, disclosure-minimal view."""
    source = Path(path)
    if not source.is_file():
        raise PerformanceReportError(f'file not found: {source.name}')
    raw, truncated = _report_bandwidth(source)
    if b'\x00' in raw[:4096]:
        raise PerformanceReportError('file is not a UTF-8 text report')
    kind = detect_kind(source)
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError as exc:
        if kind == 'log':
            # A byte-limited tail can start in the middle of a multi-byte glyph.
            text = raw.decode('utf-8-sig', 'replace')
        else:
            raise PerformanceReportError('file is not UTF-8 text') from exc
    stat = source.stat()
    file_info = _sha_free_file_info(source, kind, stat.st_size, int(stat.st_mtime * 1000))
    warnings: list[dict[str, Any]] = []
    report = None
    log = None
    stripped = text.lstrip('\ufeff \t\r\n')
    if REPORT_HEADER in text:
        report, warnings = parse_text_report(text)
        file_info['kind'] = 'text'
        if truncated:
            raise PerformanceReportError('performance report exceeds the 8 MiB import limit')
    elif stripped.startswith('{'):
        report, warnings = parse_json_report(text)
        file_info['kind'] = 'json'
        if truncated:
            raise PerformanceReportError('performance report exceeds the 8 MiB import limit')
    elif kind == 'json':
        report, warnings = parse_json_report(text)
        if truncated:
            raise PerformanceReportError('performance report exceeds the 8 MiB import limit')
    else:
        log, warnings = parse_eff_log(text, truncated=truncated)
        file_info['kind'] = 'log'
    if log is not None and not log['sessions'] and not log['frameWindows'] and not log['stagePerf']:
        raise PerformanceReportError('file is not an EFF performance report or runtime log')
    if report is not None and not any(item['code'] == 'report-no-window-metadata' for item in warnings):
        warnings.append(_warning('report-no-window-metadata', 'warn'))
    return {
        'file': file_info,
        'report': report,
        'log': log,
        'warnings': warnings,
    }


def _clean_context_field(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise PerformanceReportError(f'comparison context "{field}" is required')
    cleaned = value.strip()
    if not cleaned:
        raise PerformanceReportError(f'comparison context "{field}" is required')
    if len(cleaned) > MAX_CONTEXT_CHARS:
        raise PerformanceReportError(f'comparison context "{field}" is too long')
    if any(ord(char) < 0x20 for char in cleaned):
        raise PerformanceReportError(f'comparison context "{field}" contains control characters')
    return cleaned


_METRIC_SPECS: tuple[tuple[str, str, str], ...] = (
    ('fps', 'higher-better', 'frame'),
    ('avgFrameMs', 'lower-better', 'frame'),
    ('p95FrameMs', 'lower-better', 'frame'),
    ('p99FrameMs', 'lower-better', 'frame'),
    ('p1LowFps', 'higher-better', 'frame'),
    ('maxFrameMs', 'lower-better', 'frame'),
    ('effAvgMs', 'lower-better', 'frame'),
    ('effPeakMs', 'lower-better', 'frame'),
    ('effSharePct', 'lower-better', 'frame'),
    ('ramWorkingSetMb', 'lower-better', 'ram'),
    ('ramPrivateMb', 'lower-better', 'ram'),
    ('vramUsedMb', 'lower-better', 'vram'),
    ('vramBudgetMb', 'neutral', 'vram'),
    ('texCurrentMb', 'lower-better', 'tex'),
    ('texNonStreamMb', 'lower-better', 'tex'),
    ('texDesiredMb', 'neutral', 'tex'),
    ('texTargetMb', 'lower-better', 'tex'),
    ('texBudgetMb', 'neutral', 'tex'),
)


def _metric_rows(baseline: dict[str, Any], optimized: dict[str, Any], warnings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    base_metrics = baseline['metrics']
    opt_metrics = optimized['metrics']
    vram_ok = bool(base_metrics['vramAvailable'] and opt_metrics['vramAvailable']
                   and base_metrics['vramBudgetMb'] > 1 and opt_metrics['vramBudgetMb'] > 1)
    tex_ok = bool(base_metrics['texStreamAvailable'] and opt_metrics['texStreamAvailable']
                  and base_metrics['texBudgetMb'] > 1 and opt_metrics['texBudgetMb'] > 1)
    if not vram_ok:
        warnings.append(_warning(
            'vram-unavailable', 'warn',
            baseline=bool(base_metrics['vramAvailable']),
            optimized=bool(opt_metrics['vramAvailable']),
        ))
    if not tex_ok:
        warnings.append(_warning(
            'texture-stream-unavailable', 'warn',
            baseline=bool(base_metrics['texStreamAvailable']),
            optimized=bool(opt_metrics['texStreamAvailable']),
        ))
    rows: list[dict[str, Any]] = []
    for key, direction, group in _METRIC_SPECS:
        allowed = (
            group in ('frame', 'ram')
            or (group == 'vram' and vram_ok)
            or (group == 'tex' and tex_ok)
        )
        if group == 'ram':
            base_value = base_metrics[key] if base_metrics[key] > 0 else None
            opt_value = opt_metrics[key] if opt_metrics[key] > 0 else None
        else:
            base_value = base_metrics[key] if allowed else None
            opt_value = opt_metrics[key] if allowed else None
        delta = None
        delta_pct = None
        if base_value is not None and opt_value is not None:
            delta = opt_value - base_value
            if base_value != 0:
                delta_pct = delta / base_value * 100.0
        rows.append({
            'key': key,
            'baseline': base_value,
            'optimized': opt_value,
            'delta': delta,
            'deltaPct': delta_pct,
            'direction': direction,
        })
    return rows


def compare_performance_files(
    baseline_path: str | Path,
    optimized_path: str | Path,
    *,
    scene: str,
    party: str,
    view: str,
    variable: str,
    confirmed_single_variable: bool,
) -> dict[str, Any]:
    """Compare two EFF report exports under explicit, user-attested conditions."""
    context = {
        'scene': _clean_context_field(scene, 'scene'),
        'party': _clean_context_field(party, 'party'),
        'view': _clean_context_field(view, 'view'),
        'variable': _clean_context_field(variable, 'variable'),
        'confirmedSingleVariable': bool(confirmed_single_variable),
    }
    baseline_source = Path(baseline_path).resolve()
    optimized_source = Path(optimized_path).resolve()
    if baseline_source == optimized_source:
        raise PerformanceReportError('baseline and optimized must be different files')
    baseline = import_performance_file(baseline_source)
    optimized = import_performance_file(optimized_source)
    warnings: list[dict[str, Any]] = []
    for imported in (baseline, optimized):
        for warning in imported['warnings']:
            if warning['code'] in {'report-no-window-metadata'}:
                continue
            if warning not in warnings:
                warnings.append(warning)
    blocked = False

    if not context['confirmedSingleVariable']:
        blocked = True
        warnings.append(_warning('comparison-single-variable-not-confirmed', 'block'))
    warnings.append(_warning('comparison-context-user-attested', 'info'))

    if baseline['report'] is None or optimized['report'] is None:
        blocked = True
        warnings.append(_warning(
            'comparison-requires-reports', 'block',
            baselineKind=baseline['file']['kind'],
            optimizedKind=optimized['file']['kind'],
        ))
        return {
            'comparable': False,
            'context': context,
            'baseline': baseline['file'],
            'optimized': optimized['file'],
            'baselineReport': baseline['report'],
            'optimizedReport': optimized['report'],
            'metrics': [],
            'warnings': warnings,
        }

    base_report = baseline['report']
    opt_report = optimized['report']
    if base_report['modsHidden'] or opt_report['modsHidden']:
        blocked = True
        warnings.append(_warning(
            'comparison-mods-hidden', 'block',
            baseline=base_report['modsHidden'],
            optimized=opt_report['modsHidden'],
        ))
    if base_report['inLoading'] or opt_report['inLoading']:
        blocked = True
        warnings.append(_warning(
            'comparison-in-loading', 'block',
            baseline=base_report['inLoading'],
            optimized=opt_report['inLoading'],
        ))
    if base_report['effVersion'] != opt_report['effVersion']:
        warnings.append(_warning(
            'comparison-version-differs', 'warn',
            baseline=base_report['effVersion'],
            optimized=opt_report['effVersion'],
        ))
    if base_report['format'] != opt_report['format']:
        warnings.append(_warning('comparison-mixed-formats', 'info'))
    if (base_report['metrics']['vramAvailable'] and opt_report['metrics']['vramAvailable']
            and abs(base_report['metrics']['vramBudgetMb'] - opt_report['metrics']['vramBudgetMb']) > 1.0):
        warnings.append(_warning(
            'comparison-vram-budget-changed', 'warn',
            baseline=base_report['metrics']['vramBudgetMb'],
            optimized=opt_report['metrics']['vramBudgetMb'],
        ))

    base_has_frames = base_report['metrics']['avgFrameMs'] > 0 or base_report['metrics']['fps'] > 0
    opt_has_frames = opt_report['metrics']['avgFrameMs'] > 0 or opt_report['metrics']['fps'] > 0
    if not base_has_frames or not opt_has_frames:
        blocked = True
        warnings.append(_warning(
            'comparison-no-frame-measurements', 'block',
            baseline=baseline['file']['fileName'],
            optimized=optimized['file']['fileName'],
        ))
    if not blocked:
        warnings.append(_warning('comparison-potentially-partial', 'warn'))

    return {
        'comparable': not blocked,
        'context': context,
        'baseline': baseline['file'],
        'optimized': optimized['file'],
        'baselineReport': base_report,
        'optimizedReport': opt_report,
        'metrics': _metric_rows(base_report, opt_report, warnings) if not blocked else [],
        'warnings': warnings,
    }
