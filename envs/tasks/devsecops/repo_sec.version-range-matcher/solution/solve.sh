#!/usr/bin/env bash
set -euo pipefail
APP_DIR="${APP_DIR:-/app}"
mkdir -p "$(dirname "$APP_DIR/verspec/ranges.py")"
cat > "$APP_DIR/verspec/ranges.py" <<'PYEOF'
"""Semantic-version comparison and advisory range matching."""

import functools
import re

IDENT = r"[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*"
VERSION = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:-(" + IDENT + r"))?(?:\+(" + IDENT + r"))?$")
COMPARATOR = re.compile(r"(>=|<=|>|<|=)?\s*([^\s<>=|]+)")


def parse_version(s):
    m = VERSION.match(s.strip())
    if not m:
        raise ValueError("invalid version: %r" % s)
    pre = tuple(m.group(4).split(".")) if m.group(4) else ()
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), pre)


def _key(v):
    major, minor, patch, pre = parse_version(v)
    if not pre:
        pre_key = (1,)
    else:
        pre_key = (0,) + tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in pre)
    return (major, minor, patch, pre_key)


def compare(a, b):
    ka, kb = _key(a), _key(b)
    return (ka > kb) - (ka < kb)


OPS = {
    ">=": lambda c: c >= 0,
    "<=": lambda c: c <= 0,
    ">": lambda c: c > 0,
    "<": lambda c: c < 0,
    "=": lambda c: c == 0,
}


def _parse_set(text):
    text = text.strip()
    if text == "*":
        return None
    comps = []
    pos = 0
    while pos < len(text):
        if text[pos].isspace():
            pos += 1
            continue
        m = COMPARATOR.match(text, pos)
        if not m:
            raise ValueError("bad comparator in %r" % text)
        parse_version(m.group(2))
        comps.append((m.group(1) or "=", m.group(2)))
        pos = m.end()
    if not comps:
        raise ValueError("empty comparator set")
    return comps


def _set_matches(version, comps, include_prerelease):
    v = parse_version(version)
    if comps is None:
        return include_prerelease or not v[3]
    if not all(OPS[op](compare(version, ver)) for op, ver in comps):
        return False
    if v[3] and not include_prerelease:
        for _, ver in comps:
            c = parse_version(ver)
            if c[3] and c[:3] == v[:3]:
                return True
        return False
    return True


def matches(version, spec, include_prerelease=False):
    return any(_set_matches(version, _parse_set(part), include_prerelease) for part in spec.split("||"))


def sort_versions(versions):
    return sorted(versions, key=functools.cmp_to_key(compare))
PYEOF
