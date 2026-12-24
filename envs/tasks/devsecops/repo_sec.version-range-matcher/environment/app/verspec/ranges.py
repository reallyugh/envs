"""Semantic-version comparison and advisory range matching."""

import functools


def parse_version(s):
    s = s.strip()
    if s.startswith("v"):
        s = s[1:]
    s = s.split("+", 1)[0]
    core, _, pre = s.partition("-")
    parts = core.split(".")
    if len(parts) != 3:
        raise ValueError("invalid version: %r" % s)
    return (int(parts[0]), int(parts[1]), int(parts[2]), pre)


def _key(v):
    major, minor, patch, pre = parse_version(v)
    return (major, minor, patch, pre == "", pre)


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


def _satisfies(version, comp):
    for op in (">=", "<=", ">", "<", "="):
        if comp.startswith(op):
            return OPS[op](compare(version, comp[len(op):]))
    return compare(version, comp) == 0


def matches(version, spec, include_prerelease=False):
    for part in spec.split(" || "):
        comps = part.split()
        if comps == ["*"]:
            return True
        if all(_satisfies(version, c) for c in comps):
            return True
    return False


def sort_versions(versions):
    return sorted(versions, key=functools.cmp_to_key(compare))
