"""Endfield Studio Workshop: visual EFF Format 3 material, glow-flow, 3D interact,
physics, dissolve, weather, audio, and logic-mod authoring backend.
"""
from __future__ import annotations

from studio.workshop.composer import (
    apply_workshop_spec,
    preview_workshop_diff,
)
from studio.workshop.effanim import (
    build_gradient_rgb_curves,
    build_pulse_curve,
    build_ramp_curve,
    decode_animation_samples_v1,
    encode_animation_samples_v1,
)
from studio.workshop.glow_flow import estimate_glow_vram
from studio.workshop.mask_extractor import extract_mask_preview
from studio.workshop.package_io import (
    inspect_workshop_package,
    list_backup_snapshots,
    restore_backup_snapshot,
)
from studio.workshop.presets import detect_character_bones, list_workshop_presets

__all__ = [
    'apply_workshop_spec',
    'build_gradient_rgb_curves',
    'build_pulse_curve',
    'build_ramp_curve',
    'decode_animation_samples_v1',
    'detect_character_bones',
    'encode_animation_samples_v1',
    'estimate_glow_vram',
    'extract_mask_preview',
    'inspect_workshop_package',
    'list_backup_snapshots',
    'list_workshop_presets',
    'preview_workshop_diff',
    'restore_backup_snapshot',
]
