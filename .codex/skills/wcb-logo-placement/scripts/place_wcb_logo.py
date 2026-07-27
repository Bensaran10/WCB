#!/usr/bin/env python3
"""Compatibility entrypoint for the job-scoped WCB Logo Script.

The legacy flat-path implementation was retired. All arguments are handled by
``scripts/wcb_place_logo.py`` and therefore require ``--job-id`` and
``--job-card``.
"""

from __future__ import annotations

import runpy
from pathlib import Path


ROOT = Path(__file__).resolve().parents[4]
runpy.run_path(str(ROOT / "scripts/wcb_place_logo.py"), run_name="__main__")
