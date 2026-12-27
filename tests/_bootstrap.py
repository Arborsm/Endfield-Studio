"""Shared import path bootstrap for standard-library unittest discovery.

Ensures the repository root is on ``sys.path`` when running
``python -m unittest discover -s tests -v`` without ``pytest``.
"""

from __future__ import annotations

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
