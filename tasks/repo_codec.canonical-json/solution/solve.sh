#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${APP_DIR:-/app}"
cat <<'EOF' > "${APP_DIR}/canon_codec/canonical.py"
"""Canonical JSON serialization and content addressing."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

MAX_SAFE_INT = (1 << 53) - 1


class CanonicalJSONError(ValueError):
    """Raised when an object cannot be represented in canonical JSON."""


def _encode(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise CanonicalJSONError(f"Non-finite float not allowed: {value!r}")
        if value == 0.0:
            return "0"
        if value.is_integer() and abs(value) <= MAX_SAFE_INT:
            return str(int(value))
        return json.dumps(value, allow_nan=False)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(_encode(item) for item in value) + "]"
    if isinstance(value, dict):
        items: list[tuple[str, Any]] = []
        for k, v in value.items():
            if not isinstance(k, str):
                raise CanonicalJSONError(f"Object keys must be strings, got {type(k).__name__}")
            items.append((k, v))
        items.sort(key=lambda kv: kv[0].encode("utf-8"))
        parts = [f"{json.dumps(k, ensure_ascii=False)}:{_encode(v)}" for k, v in items]
        return "{" + ",".join(parts) + "}"
    raise CanonicalJSONError(f"Unsupported type for canonical JSON: {type(value).__name__}")


def dumps_canonical(obj: Any) -> str:
    return _encode(obj)


def content_digest(obj: Any) -> str:
    raw = dumps_canonical(obj).encode("utf-8")
    return f"sha256:{hashlib.sha256(raw).hexdigest()}"
EOF
