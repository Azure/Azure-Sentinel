"""Shared constants for Defender Workbook qualification."""
from __future__ import annotations

REQUIRED_UI_KINDS: tuple[str, ...] = (
    "open",
    "parameters",
    "tiles",
    "tabs",
    "conditional",
)

__all__ = ["REQUIRED_UI_KINDS"]
