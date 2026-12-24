"""Scan config text for committed secrets."""

import math
import re
from collections import Counter

SECRET_WORDS = ("password", "passwd", "secret", "token", "api_key", "apikey", "private_key")
PEM = re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----")
ASSIGN = re.compile(r"^([A-Za-z_][A-Za-z0-9_.-]*)\s*[=:]\s*(.*)$")
CHARSET = re.compile(r"^[A-Za-z0-9+/=_-]+$")


def shannon_entropy(s):
    if not s:
        return 0.0
    n = len(s)
    return -sum((c / n) * math.log(c / n) for c in Counter(s).values())


def scan(text, min_entropy=4.0):
    findings = []
    for no, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if line.rstrip().endswith("# keyscan:allow"):
            continue
        m = PEM.search(line)
        if m:
            findings.append((no, m.start() + 1, "KS001"))
            continue
        m = ASSIGN.match(stripped)
        if not m:
            continue
        key, value = m.group(1), m.group(2).strip().strip("'\"")
        col = len(key) + 2
        if not value:
            continue
        if any(w in key.lower() for w in SECRET_WORDS):
            findings.append((no, col, "KS002"))
        elif len(value) > 20 and CHARSET.match(value) and shannon_entropy(value) >= min_entropy:
            findings.append((no, col, "KS003"))
    return findings
