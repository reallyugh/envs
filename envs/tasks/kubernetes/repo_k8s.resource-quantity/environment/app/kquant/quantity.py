"""Parse and compare Kubernetes resource quantities."""

import re

SUFFIXES = {
    "Ki": 1024, "Mi": 1024 ** 2, "Gi": 1024 ** 3, "Ti": 1024 ** 4, "Pi": 1024 ** 5, "Ei": 1024 ** 6,
    "n": 1e-9, "u": 1e-6, "m": 1e-3, "": 1, "k": 1e3, "K": 1e3,
    "M": 1e6, "G": 1e9, "T": 1e12, "P": 1e15, "E": 1e18,
}
PATTERN = re.compile(r"^([+-]?[0-9.]+)([A-Za-z]*)$")


def parse_quantity(value):
    if isinstance(value, (int, float)):
        return float(value)
    m = PATTERN.match(value.strip())
    if not m or m.group(2) not in SUFFIXES:
        raise ValueError(f"invalid quantity {value!r}")
    return float(m.group(1)) * SUFFIXES[m.group(2)]


def compare(a, b):
    x, y = parse_quantity(a), parse_quantity(b)
    return (x > y) - (x < y)


def total(values):
    return sum(parse_quantity(v) for v in values)


def to_millicores(value):
    return int(parse_quantity(value) * 1000)


def to_bytes(value):
    return int(parse_quantity(value))


def check_limits(resources):
    requests = resources.get("requests") or {}
    limits = resources.get("limits") or {}
    out = []
    for name in sorted(requests):
        if name in limits and compare(requests[name], limits[name]) > 0:
            out.append(f"{name}: request {requests[name]} exceeds limit {limits[name]}")
    return out
