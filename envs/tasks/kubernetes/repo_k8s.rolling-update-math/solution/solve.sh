#!/usr/bin/env bash
set -euo pipefail
APP_DIR="${APP_DIR:-/app}"
mkdir -p "$(dirname "$APP_DIR/rollout/strategy.py")"
cat > "$APP_DIR/rollout/strategy.py" <<'PYEOF'
"""Deployment rolling-update math."""

import re

PERCENT = re.compile(r"([0-9]+)%")


def _parse(value, name, cap_100):
    """Return (kind, number) after validating an int-or-percent value."""
    if isinstance(value, bool):
        raise ValueError(f"{name}: invalid value {value!r}")
    if isinstance(value, int):
        if value < 0:
            raise ValueError(f"{name}: must be non-negative")
        return "int", value
    if isinstance(value, str):
        m = PERCENT.fullmatch(value)
        if m:
            pct = int(m.group(1))
            if cap_100 and pct > 100:
                raise ValueError(f"{name}: must not be greater than 100%")
            return "pct", pct
    raise ValueError(f"{name}: invalid value {value!r}")


def resolve(replicas, max_surge="25%", max_unavailable="25%"):
    if isinstance(replicas, bool) or not isinstance(replicas, int) or replicas < 0:
        raise ValueError(f"invalid replicas {replicas!r}")
    s_kind, s_val = _parse(max_surge, "maxSurge", False)
    u_kind, u_val = _parse(max_unavailable, "maxUnavailable", True)
    if s_val == 0 and u_val == 0:
        raise ValueError("maxUnavailable may not be 0 when maxSurge is 0")
    surge = -(-s_val * replicas // 100) if s_kind == "pct" else s_val
    unavailable = (u_val * replicas) // 100 if u_kind == "pct" else u_val
    if surge == 0 and unavailable == 0:
        unavailable = 1
    return surge, unavailable


def simulate(replicas, max_surge="25%", max_unavailable="25%"):
    surge, unavailable = resolve(replicas, max_surge, max_unavailable)
    old, new, ready = replicas, 0, 0
    steps = []
    while not (old == 0 and ready == replicas):
        ready = new
        if old + new < replicas + surge:
            new += min(replicas + surge - (old + new), replicas - new)
        max_down = (old + new) - (replicas - unavailable) - (new - ready)
        if max_down > 0:
            old -= min(old, max_down)
        step = (old, new, ready)
        if steps and steps[-1] == step:
            raise RuntimeError("rollout is stuck")
        steps.append(step)
    return steps
PYEOF
