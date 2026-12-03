"""SmartDevOps: a read-only board of the backend on the owner's Raspberry Pi."""
from __future__ import annotations

import os
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent


def version() -> str:
    """The deployed git commit: SDO_VERSION, else the VERSION file written by install.sh, else 'dev'."""
    env = os.environ.get("SDO_VERSION", "").strip()
    if env:
        return env
    f = PACKAGE_DIR / "VERSION"
    try:
        return f.read_text(encoding="utf-8").strip() or "dev"
    except OSError:
        return "dev"
