"""Turn the exporter’s internal finite morph cells into native slider predicates."""
from __future__ import annotations

from pathlib import Path
import re

from studio.core.effkeys import switch_control_id
from studio.pipeline.efmi.ini_rules import _parse_ini_sections, _section_kv, _write_ini_sections


def rewrite_endpoint_controls(path: Path, namespace: str, controls: dict[str, str]) -> dict[str, str]:
    """Replace the add-on's temporary integer selector without changing its cells.

    The add-on writes these alternatives as finite comparisons against 0/1.
    Replacing an entire comparison, rather than the variable, is essential:
    the pre-endpoint branch also has to be true at fractional slider values.
    """
    if not controls:
        return {}
    order, sections = _parse_ini_sections(path)
    mappings = {}
    for driver, channel in controls.items():
        switch = '$switch_' + switch_control_id(namespace, driver)
        slider = '$efmi_shape_' + channel.lower()
        ref = re.compile(re.escape(switch) + r'(?!\w)', re.I)
        comparison = re.compile(ref.pattern + r'\s*(==|!=)\s*([01])(?![\d.])', re.I)
        touched = False
        has_switch = False
        for name in order:
            lines = sections.get(name)
            if not lines or not any(ref.search(line) for line in lines):
                continue
            kv = _section_kv(lines)
            if ((name.startswith('Key') and switch in kv)
                    or (name.startswith('Parameter') and kv.get('variable') == switch)):
                del sections[name]
                has_switch = True
                continue
            for i, line in enumerate(lines):
                if not ref.search(line):
                    continue
                if not name.startswith('Part') or line.partition('=')[0].strip() != 'visible':
                    raise ValueError(f'Unexpected endpoint selector in [{name}]: {line}')
                line = comparison.sub(
                    lambda m: f'{slider} {">=" if (m[1] == "==") == (m[2] == "1") else "<"} 1',
                    line,
                )
                if ref.search(line):
                    raise ValueError(f'Unrecognized endpoint selector in [{name}]: {line}')
                lines[i] = line
                touched = True
        if has_switch or touched:
            mappings[driver] = slider
    if mappings:
        _write_ini_sections(path, order, sections)
    return mappings
