"""Automatic cloth/skirt bone generation, geometric/AI skinning, collision fitting, and EFF Format 3 apply."""
from __future__ import annotations

from studio.workshop.autorig.colliders import (
    PHYSICS_STYLE_PRESETS,
    FittedCapsuleCollider,
    fit_body_colliders,
    fit_sleeve_colliders,
    resolve_physics_preset,
)
from studio.workshop.autorig.detect import detect_cloth_candidates, inspect_all_garment_parts
from studio.workshop.autorig.evaluate import evaluate_autorig_solution
from studio.workshop.autorig.rig_gen import (
    CONNECTION_MODE_INT,
    GeneratedBone,
    GeneratedRig,
    generate_cloth_chains,
    generate_sleeve_chains,
)
from studio.workshop.autorig.solver import solve_autorig

__all__ = [
    'CONNECTION_MODE_INT',
    'FittedCapsuleCollider',
    'GeneratedBone',
    'GeneratedRig',
    'PHYSICS_STYLE_PRESETS',
    'detect_cloth_candidates',
    'evaluate_autorig_solution',
    'fit_body_colliders',
    'fit_sleeve_colliders',
    'generate_cloth_chains',
    'generate_sleeve_chains',
    'inspect_all_garment_parts',
    'resolve_physics_preset',
    'solve_autorig',
]
