"""Limit pytest collection to project code, excluding local and upstream trees."""
from __future__ import annotations

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Build outputs and user data roots can contain downloaded toolchains with their
# own Python test suites (Blender's bundled site-packages, for example); they
# are never part of this project's test run.
collect_ignore_glob = [
    'scripts/research/*',
    'data/*',
    'artifacts/*',
    '.cache/*',
    'upstream/*',
    '.venv/*',
]
