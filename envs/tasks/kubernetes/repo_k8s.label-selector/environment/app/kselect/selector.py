"""Kubernetes label selectors."""


def matches(selector, labels):
    if not selector:
        return True
    labels = labels or {}
    for k, v in (selector.get("matchLabels") or {}).items():
        if labels.get(k) != v:
            return False
    for e in selector.get("matchExpressions") or []:
        key, op, values = e["key"], e["operator"], e.get("values") or []
        if op == "In":
            if labels.get(key) not in values:
                return False
        elif op == "NotIn":
            if key not in labels or labels[key] in values:
                return False
        elif op == "Exists":
            if key not in labels:
                return False
        elif op == "DoesNotExist":
            if key in labels:
                return False
        else:
            raise ValueError(f"unknown operator {op!r}")
    return True


def parse_selector(text):
    exprs = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        if " notin " in part:
            key, rest = part.split(" notin ", 1)
            values = [v.strip() for v in rest.strip().strip("()").split(",")]
            exprs.append({"key": key.strip(), "operator": "NotIn", "values": values})
        elif " in " in part:
            key, rest = part.split(" in ", 1)
            values = [v.strip() for v in rest.strip().strip("()").split(",")]
            exprs.append({"key": key.strip(), "operator": "In", "values": values})
        elif "=" in part:
            key, value = part.split("=", 1)
            exprs.append({"key": key.strip(), "operator": "In", "values": [value.strip()]})
        elif part.startswith("!"):
            exprs.append({"key": part[1:].strip(), "operator": "DoesNotExist"})
        else:
            exprs.append({"key": part, "operator": "Exists"})
    return {"matchExpressions": exprs}


def select(selector, objects):
    if isinstance(selector, str):
        selector = parse_selector(selector)
    return [o["metadata"]["name"] for o in objects if matches(selector, o["metadata"]["labels"])]
