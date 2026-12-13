"""Steady-state time-variable discovery for EFMI command scripts."""
from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any


def scan_time_variables(sections: Iterable[Any]) -> set[str]:
    """Return variables whose steady-state value grows without bound.

    ``$var = time`` written unconditionally at ``[Present]`` top level tracks
    wall-clock time.  A self-increment inside a time-gated block is a frame
    counter and saturates the same way.  Namespaced sections expose both the
    local and fully-qualified spellings.
    """
    sections = list(sections or ())
    time_vars: set[str] = set()
    for section in sections:
        if not section.name.casefold().startswith('present'):
            continue
        depth = 0
        for raw in section.lines:
            line = raw.partition(';')[0].strip()
            low = line.lower()
            if re.match(r'^if\b', low):
                depth += 1
                continue
            if low == 'endif':
                depth = max(0, depth - 1)
                continue
            if depth:
                continue
            match = re.match(r'^(\$[\\\w]+)\s*=\s*time\s*$', line, re.IGNORECASE)
            if not match:
                continue
            var = match.group(1)
            time_vars.add(var)
            if section.namespace and '\\' not in var:
                time_vars.add(f'$\\{section.namespace}\\{var[1:]}')

    for section in sections:
        sec_name = section.name.casefold()
        if sec_name.startswith('key') or sec_name.startswith('present'):
            continue
        depth = 0
        time_depth: list[int] = []
        for raw in section.lines:
            line = raw.partition(';')[0].strip()
            low = line.lower()
            if re.match(r'^if\b', low):
                depth += 1
                if re.search(r'\btime\b', low):
                    time_depth.append(depth)
                continue
            if low == 'endif':
                while time_depth and time_depth[-1] >= depth:
                    time_depth.pop()
                depth = max(0, depth - 1)
                continue
            if not time_depth or depth < time_depth[-1]:
                continue
            match = re.match(
                r'^(\$[^\s=]+)\s*=\s*(?:\1\s*\+\s*[0-9.]+|[0-9.]+\s*\+\s*\1)\s*$',
                line,
            )
            if not match:
                continue
            var = match.group(1)
            time_vars.add(var)
            if section.namespace and '\\' not in var:
                time_vars.add(f'$\\{section.namespace}\\{var[1:]}')
    return time_vars


def parsed_time_variables(parsed: Any) -> set[str]:
    """Return the parsed time-variable set, scanning older/manual objects.

    ``ParsedMod`` carries the set, but tests and legacy callers sometimes build
    the model by hand.  Scanning again is cheap and makes the fallback exact.
    """
    found = set(getattr(parsed, 'time_variables', ()) or ())
    found.update(scan_time_variables(
        getattr(parsed, 'all_sections', None) or getattr(parsed, 'sections', ()) or ()
    ))
    return found
