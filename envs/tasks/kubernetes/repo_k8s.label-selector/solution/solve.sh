#!/usr/bin/env bash
set -euo pipefail
APP_DIR="${APP_DIR:-/app}"
mkdir -p "$(dirname "$APP_DIR/kselect/selector.py")"
cat > "$APP_DIR/kselect/selector.py" <<'PYEOF'
"""Kubernetes label selectors."""

import re

OPERATORS = ("In", "NotIn", "Exists", "DoesNotExist")
KEY = re.compile(r"[A-Za-z0-9._/-]+")
VALUE = re.compile(r"[A-Za-z0-9._-]*")
SET_FORM = re.compile(r"(\S+)\s+(in|notin)\s*\((.*)\)", re.S)


def _requirements(selector):
    reqs = []
    for k, v in (selector.get("matchLabels") or {}).items():
        reqs.append((k, "In", [v]))
    for e in selector.get("matchExpressions") or []:
        op = e.get("operator")
        values = list(e.get("values") or [])
        if op not in OPERATORS:
            raise ValueError(f"unknown operator {op!r}")
        if op in ("In", "NotIn") and not values:
            raise ValueError(f"operator {op} needs values")
        if op in ("Exists", "DoesNotExist") and values:
            raise ValueError(f"operator {op} takes no values")
        reqs.append((e.get("key"), op, values))
    return reqs


def matches(selector, labels):
    if selector is None:
        return False
    labels = labels or {}
    for key, op, values in _requirements(selector):
        if op == "In":
            ok = key in labels and labels[key] in values
        elif op == "NotIn":
            ok = key not in labels or labels[key] not in values
        elif op == "Exists":
            ok = key in labels
        else:
            ok = key not in labels
        if not ok:
            return False
    return True


def _split_top(text):
    parts, cur, depth = [], "", 0
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                raise ValueError("unbalanced parentheses")
        if ch == "," and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    if depth != 0:
        raise ValueError("unbalanced parentheses")
    parts.append(cur)
    return parts


def _key(k):
    k = k.strip()
    if not KEY.fullmatch(k):
        raise ValueError(f"invalid key {k!r}")
    return k


def _value(v, allow_empty=True):
    v = v.strip()
    if not VALUE.fullmatch(v) or (not v and not allow_empty):
        raise ValueError(f"invalid value {v!r}")
    return v


def _requirement(part):
    part = part.strip()
    if not part:
        raise ValueError("empty requirement")
    m = SET_FORM.fullmatch(part)
    if m:
        key, word, inner = m.groups()
        values = [_value(v, allow_empty=False) for v in inner.split(",")]
        return {"key": _key(key), "operator": "In" if word == "in" else "NotIn", "values": values}
    for sym, op in (("!=", "NotIn"), ("==", "In"), ("=", "In")):
        if sym in part:
            key, value = part.split(sym, 1)
            return {"key": _key(key), "operator": op, "values": [_value(value)]}
    if part.startswith("!"):
        return {"key": _key(part[1:]), "operator": "DoesNotExist"}
    return {"key": _key(part), "operator": "Exists"}


def parse_selector(text):
    if not text.strip():
        return {"matchExpressions": []}
    return {"matchExpressions": [_requirement(p) for p in _split_top(text)]}


def select(selector, objects):
    if isinstance(selector, str):
        selector = parse_selector(selector)
    out = []
    for o in objects:
        meta = o.get("metadata") or {}
        if matches(selector, meta.get("labels") or {}):
            out.append(meta.get("name"))
    return out
PYEOF
