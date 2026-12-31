"""Motion acceptance for staged cloth exports. Measurements come from the desktop viewer."""
from __future__ import annotations

import hashlib
import math
from pathlib import Path

from studio.workshop.package_io import BACKUP_ROOT_DIR


def package_stamp(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob('*')):
        if BACKUP_ROOT_DIR in path.parts or not path.is_file():
            continue
        digest.update(path.relative_to(root).as_posix().encode('utf8') + b'\0')
        with path.open('rb') as stream:
            digest.update(hashlib.file_digest(stream, 'sha256').digest())
    return digest.hexdigest()


def evaluate_motion(motion: dict, solution: dict) -> dict:
    """Compare like-for-like triangle contacts and severe edge strain at fixed times."""
    paths = {layer['meshPath'] for layer in solution['layers']}
    panels = motion['panels']
    required = {layer['meshPath'] for layer in solution['layers'] if layer['affectedVertices']}
    if not panels or set(panels) - paths or required - set(panels) or len(set(panels)) != len(panels):
        raise ValueError('缺少有效的衣层对照')
    metrics = [*panels, 'strain']
    reasons, summary = [], {}
    improvement = 0
    for name, frames in (('sprint', [0, 3, 5, 7, 8, 11, 13, 15]), ('overview', [0, 12, 25, 38, 48, 60, 75, 90])):
        clip = motion[name]
        if not clip['file'] or [r['frame'] for r in clip['samples']] != frames:
            raise ValueError('动作采样不完整')
        totals = {}
        for key in metrics:
            values = [[row[side][key] for row in clip['samples']] for side in ('before', 'after')]
            if any(not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0
                   or (key == 'strain' and v > 1) for group in values for v in group):
                raise ValueError('动作采样值无效')
            before, after = [sum(group) / len(frames) for group in values]
            totals[key] = [before, after]
            if key == 'strain':
                peak_b, peak_a = max(values[0]), max(values[1])
                if after > max(before + 1e-8, 0.115) or peak_a > max(peak_b + 0.08, 0.22):
                    reasons.append(f'{name} / {key}: {before:.4f} → {after:.4f}')
            elif after > before + 1e-8:
                reasons.append(f'{name} / {key}: {before:.4f} → {after:.4f}')
            improvement += before - after
        summary[name] = totals
    if motion['sprint']['file'] == motion['overview']['file'] or improvement <= 1e-8:
        reasons.append('缺少两组不同动作或无改善')
    return dict(passed=not reasons, reasons=reasons, averages=summary)


def verify_physics(group, params):
    """Compare the imported EFFPHYS values, not just the authoring controls."""
    fields = {
        'connectionMode': 'connectionMode', 'damping': 'damping.value',
        'angleRestorationStiffness': 'angleRestorationConstraint.stiffness.value',
        'angleLimit': 'angleLimitConstraint.limitAngle.value',
        'useAngleLimit': 'angleLimitConstraint.useAngleLimit',
        'worldInertia': 'inertiaConstraint.worldInertia', 'localInertia': 'inertiaConstraint.localInertia',
        'colliderFriction': 'colliderCollisionConstraint.friction',
        'colliderLimitDistance': 'colliderCollisionConstraint.limitDistance.value',
    }
    actual = {key: group['native'].get('serializeData.' + path) for key, path in fields.items()}
    actual.update(gravity=group['gravity'], nodeRadius=group['nodeRadius'])
    for key, value in actual.items():
        if value is None or not math.isclose(value, params[key], abs_tol=1e-5):
            raise ValueError(f"EFFPHYS {key}: expected {params[key]}, got {value}")
