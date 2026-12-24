"""Layer Helm-style values."""


def merge(*layers):
    result = {}
    for layer in layers:
        for key, value in layer.items():
            if isinstance(value, dict) and isinstance(result.get(key), dict):
                result[key].update(value)
            elif isinstance(value, list) and isinstance(result.get(key), list):
                result[key] = result[key] + value
            else:
                result[key] = value
    return result


def _value(raw):
    if raw in ("true", "false"):
        return raw == "true"
    if raw.isdigit():
        return int(raw)
    return raw.strip('"')


def parse_set(expr):
    path, raw = expr.split("=")
    keys = path.split(".")
    out = {}
    cur = out
    for k in keys[:-1]:
        cur = cur.setdefault(k, {})
    cur[keys[-1]] = _value(raw)
    return out


def apply_sets(values, sets):
    return merge(values, *[parse_set(s) for s in sets])
