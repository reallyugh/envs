#!/usr/bin/env bash
set -euo pipefail
APP_DIR="${APP_DIR:-/app}"
mkdir -p "$(dirname "$APP_DIR/kquant/quantity.py")"
cat > "$APP_DIR/kquant/quantity.py" <<'PYEOF'
"""Parse and compare Kubernetes resource quantities."""

import math
import re
from fractions import Fraction

BINARY = {"Ki": 2 ** 10, "Mi": 2 ** 20, "Gi": 2 ** 30, "Ti": 2 ** 40, "Pi": 2 ** 50, "Ei": 2 ** 60}
DECIMAL = {
    "n": Fraction(1, 10 ** 9), "u": Fraction(1, 10 ** 6), "m": Fraction(1, 1000),
    "k": 10 ** 3, "M": 10 ** 6, "G": 10 ** 9, "T": 10 ** 12, "P": 10 ** 15, "E": 10 ** 18,
}
PATTERN = re.compile(
    r"([+-]?)([0-9]+(?:\.[0-9]*)?|\.[0-9]+)"
    r"(?:(Ki|Mi|Gi|Ti|Pi|Ei|[numkMGTPE])|[eE]([+-]?[0-9]+))?"
)


def parse_quantity(value):
    if isinstance(value, Fraction):
        return value
    if isinstance(value, bool) or value is None:
        raise ValueError(f"invalid quantity {value!r}")
    if isinstance(value, (int, float)):
        value = str(value)
    if not isinstance(value, str):
        raise ValueError(f"invalid quantity {value!r}")
    m = PATTERN.fullmatch(value)
    if not m:
        raise ValueError(f"invalid quantity {value!r}")
    sign, number, suffix, exponent = m.groups()
    result = Fraction(number)
    if suffix in BINARY:
        result *= BINARY[suffix]
    elif suffix:
        result *= DECIMAL[suffix]
    elif exponent is not None:
        result *= Fraction(10) ** int(exponent)
    return -result if sign == "-" else result


def compare(a, b):
    x, y = parse_quantity(a), parse_quantity(b)
    return (x > y) - (x < y)


def total(values):
    return sum((parse_quantity(v) for v in values), Fraction(0))


def to_millicores(value):
    return math.ceil(parse_quantity(value) * 1000)


def to_bytes(value):
    return math.ceil(parse_quantity(value))


def check_limits(resources):
    requests = resources.get("requests") or {}
    limits = resources.get("limits") or {}
    out = []
    for name in sorted(requests):
        if name in limits and compare(requests[name], limits[name]) > 0:
            out.append(f"{name}: request {requests[name]} exceeds limit {limits[name]}")
    return out
PYEOF
