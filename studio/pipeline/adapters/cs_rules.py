"""Project verified EFMI texture operators onto final EFF material parameters."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from studio.pipeline.efmi.material_decisions import EffectDiagnostic

if TYPE_CHECKING:
    from studio.pipeline.adapters.cs_material_controls import CsDispatchBinding


def preset_selector(binding: CsDispatchBinding) -> tuple[str, int, int] | None:
    """Only exhaustive, single-selector integer branches can become an int slider."""
    presets = binding.presets
    if not binding.profile or len(presets) < 2 or not all(p['complete'] for p in presets):
        return None
    var = presets[0]['branch_var']
    if any(p['branch_var'] != var or p['resources'] != presets[0]['resources'] for p in presets):
        return None
    values = {p['branch_value'] for p in presets}
    if (len(values) != len(presets) or not all(v.is_integer() and 0 <= v <= 2**31 - 1 for v in values)
            or max(values) - min(values) != len(values) - 1 or binding.defaults[var] not in values):
        return None
    return var, int(min(values)), int(max(values))


def _tint_gain(mode: float, value: str) -> str:
    """Least-squares gain for saturated HLSL blends on a unit gray ramp.

    EFF only multiplies the input. Minimizing integral (x*g - blend(x,t))²
    gives g=3*integral x*blend(x,t) dx. LinearLight integrates separately
    either side of t=0.5 because its clipped plateau changes ends.
    """
    if mode == 2:
        d = f'(2 * {value} - 1)'
        # For negative d: 1 + 1.5d - 0.5d³; for positive d: 1.5 - 0.5(1-d)³.
        low, high = f'min({d}, 0)', f'clamp(2 - 2 * {value}, 0, 1)'
        return f'1.5 + {low} * (1.5 - 0.5 * {low} * {low}) - 0.5 * {high} * {high} * {high}'
    if mode == 3:
        return f'0.625 + 0.75 * {value}'
    if mode == 4:
        return f'1 + 0.5 * {value}'
    return f'clamp({value}, 0, 1)'


def _lightmap(mode: float, base: str, value: str) -> str:
    if mode >= 0.5:
        return f'clamp({value}, 0, 1)'
    return f'clamp({base} + 2 * {value} - 1, 0, 1)'


@dataclass(frozen=True)
class EmittedCsRule:
    variable: str
    projection: str


@dataclass(frozen=True)
class CsControl:
    binding: CsDispatchBinding
    lane: int
    diagnostic: EffectDiagnostic

    def render(self, target: str, base: float, variable: str,
               ensure_parameter: Callable[..., str]) -> tuple[list[str], str]:
        """Return native, total-assignment v2 branches and their emitted evidence."""
        b = self.binding
        tint = b.profile == 'gray_blend'
        donor = f'{base:.9g}'

        def project(mode: float, value: str) -> str:
            if tint:
                return f'{donor} * ({_tint_gain(mode, value)})'
            return _lightmap(mode, donor, value)

        if b.presets:
            cases = []
            for preset in b.presets:
                params = preset['params']
                control = params[b.param_row]
                mode = control[3] if tint else params[b.param_row + 1][0]
                cases.append((preset['branch_value'], project(mode, f'{control[self.lane]:.9g}')))
            cases.sort()
            selector = variable
            description = f'{len(cases)} literal presets (uniform projection)'
        elif b.mode_var:
            if tint:
                default = 0 if b.initially_off else (b.mode if b.mode in (2, 3, 4) else 1)
                label = 'Tint: 0 Off, 1 Multiply, 2 LinearLight, 3 Overlay, 4 Screen'
                cases = [(0, donor)] + [(i, project(i, variable)) for i in range(1, 5)]
            else:
                default = int(b.mode >= 0.5)
                label = f'{b.group_label} LightMap: 0 Offset, 1 Override'
                cases = [(i, project(i, variable)) for i in range(2)]
                # A neutral offset is itself a bypass. For other disabled
                # defaults expose an explicit off state without renumbering modes.
                if b.initially_off and (default or any(
                    b.defaults[var] != 0.5 for var in (b.x_var, b.y_var, b.w_var) if var
                )):
                    default = 2
                    cases.append((2, donor))
                    label += ', 2 Off'
            selector = ensure_parameter(b.mode_var, default=default, min_val=0, max_val=len(cases) - 1,
                                        label=label, is_int=True, cycle_values=tuple(range(len(cases))))
            description = f'{label} ({selector})'
        else:
            name = ({2: 'LinearLight', 3: 'Overlay', 4: 'Screen'}.get(b.mode, 'Multiply')
                    if tint else 'Offset' if b.mode < 0.5 else 'Override')
            return [f'do={target} = {project(b.mode, variable)}'], name
        lines = ['do=']
        for index, (value, expr) in enumerate(cases):
            if index == len(cases) - 1:
                lines.append('    else')
            else:
                keyword = 'if' if index == 0 else 'elseif'
                lines.append(f'    {keyword} {selector} == {value:g}')
            lines.append(f'        {target} = {expr}')
        lines.append('    endif')
        return lines, description
