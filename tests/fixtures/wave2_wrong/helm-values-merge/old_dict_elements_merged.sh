#!/usr/bin/env bash
set -euo pipefail
APP_DIR="${APP_DIR:-/app}"
mkdir -p "$(dirname "$APP_DIR/valuesmerge/merge.py")"
cat > "$APP_DIR/valuesmerge/merge.py" <<'PYEOF'
"""Layer Helm-style values."""

import copy
import re

INDEX = re.compile(r"^(.*)\[(\d+)\]$")


def _merge_into(base, layer, listwise=False):
    for key, value in layer.items():
        if value is None:
            base.pop(key, None)
        elif isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge_into(base[key], value, listwise)
        elif listwise and isinstance(value, list):
            existing = base.get(key) if isinstance(base.get(key), list) else []
            n = max(len(existing), len(value))
            new = []
            for i in range(n):
                v = value[i] if i < len(value) else None
                old = existing[i] if i < len(existing) else None
                if v is None:
                    new.append(copy.deepcopy(old))
                elif isinstance(v, dict) and isinstance(old, dict):
                    d = copy.deepcopy(old)
                    _merge_into(d, v, listwise)
                    new.append(d)
                else:
                    new.append(copy.deepcopy(v))
            base[key] = new
        else:
            base[key] = copy.deepcopy(value)
    return base


def merge(*layers):
    result = {}
    for layer in layers:
        _merge_into(result, layer)
    return result


def _value(raw):
    if len(raw) >= 2 and raw.startswith('"') and raw.endswith('"'):
        return raw[1:-1]
    low = raw.lower()
    if low in ("true", "false"):
        return low == "true"
    if low == "null":
        return None
    if re.fullmatch(r"-?\d+", raw):
        return int(raw)
    return raw


def _split_path(path):
    keys = []
    cur = ""
    i = 0
    while i < len(path):
        ch = path[i]
        if ch == "\\" and i + 1 < len(path) and path[i + 1] == ".":
            cur += "."
            i += 2
            continue
        if ch == ".":
            keys.append(cur)
            cur = ""
        else:
            cur += ch
        i += 1
    keys.append(cur)
    return keys


def parse_set(expr):
    path, raw = expr.split("=", 1)
    value = _value(raw)
    keys = _split_path(path)
    node = value
    for key in reversed(keys):
        m = INDEX.match(key)
        if m:
            name, idx = m.group(1), int(m.group(2))
            lst = [None] * (idx + 1)
            lst[idx] = node
            node = {name: lst}
        else:
            node = {key: node}
    return node


def apply_sets(values, sets):
    result = merge(values)
    for s in sets:
        _merge_into(result, parse_set(s), listwise=True)
    return result
PYEOF
