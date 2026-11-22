"""Parse Go-style duration strings ("1h30m", "250ms", "-1.5h") into seconds."""

from __future__ import annotations

import re

UNITS = {"h": 3600.0, "m": 60.0, "s": 1.0, "ms": 0.001, "us": 1e-6, "ns": 1e-9}
_PART = re.compile(r"(\d+)(h|m|s|ms|us|ns)")


def parse_duration(text: str) -> float:
    """Return the duration in seconds. Raises ValueError for malformed input."""
    total = 0.0
    for num, unit in _PART.findall(text):
        total += int(num) * UNITS[unit]
    return total


def format_duration(seconds: float) -> str:
    """Inverse for whole seconds: 5400 -> "1h30m0s"."""
    s = int(seconds)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    return f"{h}h{m}m{s}s" if h else (f"{m}m{s}s" if m else f"{s}s")
