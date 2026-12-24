#!/usr/bin/env bash
set -euo pipefail
APP_DIR="${APP_DIR:-/app}"
mkdir -p "$(dirname "$APP_DIR/keyscan/scanner.py")"
cat > "$APP_DIR/keyscan/scanner.py" <<'PYEOF'
"""Scan config text for committed secrets."""

import math
import re
from collections import Counter

SECRET_WORDS = ("password", "passwd", "secret", "token", "api_key", "apikey", "private_key")
PEM = re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----")
ASSIGN = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_.-]*)\s*[=:]\s*")
CHARSET = re.compile(r"^[A-Za-z0-9+/=_-]+$")
COMMENT = re.compile(r"[ \t]#")


def shannon_entropy(s):
    if not s:
        return 0.0
    n = len(s)
    return -sum((c / n) * math.log2(c / n) for c in Counter(s).values())


def _value(line, start):
    raw = line[start:]
    if raw[:1] in ("'", '"'):
        end = raw.find(raw[0], 1)
        if end != -1:
            return raw[1:end], start + 2
    m = COMMENT.search(raw)
    if m:
        raw = raw[:m.start()]
    return raw.rstrip(), start + 1


def _placeholder(value):
    return (value.startswith("${") and value.endswith("}")) or (value.startswith("<") and value.endswith(">"))


def scan(text, min_entropy=4.0):
    findings = []
    suppressed = set()
    for no, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            if "keyscan:allow-next" in line:
                suppressed.add(no + 1)
            continue
        if no in suppressed or "keyscan:allow" in line:
            continue
        m = PEM.search(line)
        if m:
            findings.append((no, m.start() + 1, "KS001"))
            continue
        m = ASSIGN.match(line)
        if not m:
            continue
        key = m.group(1).lower()
        value, col = _value(line, m.end())
        if not value:
            continue
        if any(w in key for w in SECRET_WORDS) and not _placeholder(value):
            findings.append((no, col, "KS002"))
        elif len(value) >= 20 and CHARSET.match(value) and shannon_entropy(value) >= min_entropy:
            findings.append((no, col, "KS003"))
    return findings
PYEOF
