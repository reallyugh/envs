"""Canonical JSON serialization and content addressing."""

from __future__ import annotations

import hashlib
import json
from typing import Any


class CanonicalJSONError(ValueError):
    """Raised when an object cannot be represented in canonical JSON."""


def dumps_canonical(obj: Any) -> str:
    # BUG: allows NaN/Inf, escapes unicode, keeps -0.0 / 1.0, coerces non-string keys, adds spaces
    return json.dumps(obj, sort_keys=True)


def content_digest(obj: Any) -> str:
    raw = dumps_canonical(obj).encode("utf-8")
    return f"sha256:{hashlib.sha256(raw).hexdigest()}"
