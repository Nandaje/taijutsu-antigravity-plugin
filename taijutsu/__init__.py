"""Taijutsu — Bulk episode video-to-video restyling pipeline plugin for Antigravity."""
from __future__ import annotations

__version__ = "1.0.0"

from taijutsu.state import TaijutsuState, WORKSPACE_FOLDERS
from taijutsu.api import create_app

__all__ = ["__version__", "TaijutsuState", "WORKSPACE_FOLDERS", "create_app"]
