#!/usr/bin/env bash
set -euo pipefail
APP_DIR="${APP_DIR:-/app}"
cat > "$APP_DIR/dur_parse/duration.py" <<'PY'
"""Parse Go-style duration strings ("1h30m", "250ms", "-1.5h") into seconds."""

from __future__ import annotations

import re

UNITS = {"h": 3600.0, "m": 60.0, "s": 1.0, "ms": 0.001, "us": 1e-6, "ns": 1e-9}
_PART = re.compile(r"(\d+\.?\d*|\.\d+)(ms|us|ns|h|m|s)")


def parse_duration(text: str) -> float:
    """Return the duration in seconds. Raises ValueError for malformed input."""
    if not isinstance(text, str) or not text:
        raise ValueError("empty duration")
    sign = 1.0
    body = text
    if body[0] in "+-":
        sign = -1.0 if body[0] == "-" else 1.0
        body = body[1:]
    if body == "0":
        return 0.0
    if not body:
        raise ValueError(f"invalid duration {text!r}")
    pos, total = 0, 0.0
    while pos < len(body):
        m = _PART.match(body, pos)
        if not m:
            raise ValueError(f"invalid duration {text!r}")
        total += float(m.group(1)) * UNITS[m.group(2)]
        pos = m.end()
    return sign * total


def format_duration(seconds: float) -> str:
    """Inverse for whole seconds: 5400 -> "1h30m0s"."""
    neg = seconds < 0
    s = int(abs(seconds))
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    out = f"{h}h{m}m{s}s" if h else (f"{m}m{s}s" if m else f"{s}s")
    return "-" + out if neg else out
PY
