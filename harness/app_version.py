"""Firefox versions of the test copy (.ff-app/Firefox.app) and the user's /Applications/Firefox.app.

The harness only reads Info.plist. It never writes to /Applications/Firefox.app.
"""

from __future__ import annotations

import plistlib
from pathlib import Path

SYSTEM_APP = Path("/Applications/Firefox.app")


def app_version(app: Path) -> str | None:
    """The CFBundleShortVersionString of a Firefox.app, or None."""
    try:
        with open(app / "Contents" / "Info.plist", "rb") as f:
            return plistlib.load(f).get("CFBundleShortVersionString")
    except (OSError, plistlib.InvalidFileException):
        return None


def version_warning(copy: Path) -> str | None:
    """A warning when the test copy and /Applications/Firefox.app have different versions, else None."""
    ours, system = app_version(copy), app_version(SYSTEM_APP)
    if not ours or not system or ours == system:
        return None
    return (
        f"WARNING: the test Firefox is {ours}, /Applications/Firefox.app is {system}. "
        "Refresh the copy: uv run harness/ff.py app-copy --force"
    )
