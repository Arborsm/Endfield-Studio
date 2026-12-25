"""Effective material defaults used by post-dedupe rule writers."""
from __future__ import annotations

import math
from pathlib import Path

from studio.core.effres import EffresError, read_material_resource
from studio.pipeline.efmi.package_ini import _parse_official_mat_full


class MaterialValues:
    """Overlay EFFMAT and INI edits on the target's declared official donor."""

    def __init__(self, package: Path, official_package: Path | None):
        self.package = package
        self.official_package = official_package
        self.donors: dict[str, Path] | None = None
        self.values: dict[str, tuple[dict[str, str], dict[str, dict[str, str]]]] = {}

    def _read(self, lines: list[str]) -> tuple[dict[str, str], dict[str, dict[str, str]]]:
        from studio.pipeline.efmi.ini_rules import _section_kv

        fields = _section_kv(lines)
        edits: dict[str, str] = {}
        if fields.get('path'):
            path = (self.package / fields['path']).resolve()
            if not path.is_relative_to(self.package.resolve()):
                return {}, {}
            try:
                text = read_material_resource(path).effmat_text
            except (EffresError, OSError):
                return {}, {}
            for line in text.splitlines():
                key, sep, value = line.partition('=')
                if sep and key.startswith(('source', 'float.', 'color.', 'value4.', 'remove.')):
                    edits[key.strip()] = value.strip()
        edits.update(fields)
        donor = Path(edits.get('source', '').replace('\\', '/')).stem or edits.get('source.asset', '')
        if not self.official_package or not donor:
            return edits, {}
        if self.donors is None:
            directory = self.official_package / 'materials'
            self.donors = {path.stem.casefold(): path for path in directory.glob('*.mat')}
        source = self.donors.get(donor.casefold())
        return edits, _parse_official_mat_full(source) if source else {}

    def scalar(self, target: str, lines: list[str], prop: str, component: str = '') -> float | None:
        if target not in self.values:
            self.values[target] = self._read(lines)
        edits, donor = self.values[target]
        kinds = ('color', 'value4') if component else ('float',)
        if any(f'remove.{kind}.{prop}' in edits for kind in kinds):
            return None
        raw = next((edits[f'{kind}.{prop}'] for kind in kinds if f'{kind}.{prop}' in edits), None)
        if raw is None:
            raw = next((donor[kind][prop] for kind in kinds if prop in donor.get(kind, {})), '')
        if component:
            parts = raw.split(',')
            if len(parts) != 4:
                return None
            raw = parts['rgba'.index(component)]
        try:
            scalar = float(raw)
        except ValueError:
            return None
        return scalar if math.isfinite(scalar) else None
