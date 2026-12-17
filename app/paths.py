"""Where the frozen build keeps its writable files (data, .env, browsers).

On Windows the executable sits in a plain folder and everything lives next to
it: data/, .env, browsers/. A macOS build is an .app bundle, and the
executable is buried at Contents/MacOS/<name>. "Next to the executable" would
then mean "inside the bundle": the database would be lost every time the app
is replaced, and macOS shows a bundle to the user as one single file.

So on macOS the writable folder is the standard Application Support location.
The .app itself stays one self-contained object that can be moved anywhere,
and its data survives updates.
"""
from __future__ import annotations

import sys
from pathlib import Path

APP_NAME = "ReviewsAnalyzer"


def writable_base() -> Path:
    """Folder holding data/, .env, config/ and browsers/."""
    if not getattr(sys, "frozen", False):
        return Path(__file__).resolve().parent.parent
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_NAME
    return Path(sys.executable).resolve().parent
