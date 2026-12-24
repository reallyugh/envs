#!/usr/bin/env bash
set -euo pipefail
APP_DIR="${APP_DIR:-/app}"
mkdir -p "$(dirname "$APP_DIR/hpacalc/replicas.py")"
cat > "$APP_DIR/hpacalc/replicas.py" <<'PYEOF'
"""HorizontalPodAutoscaler replica calculation for a CPU utilization target."""

import math


def _ratio(usage, requests, target):
    total_req = sum(requests[n] for n in usage)
    utilization = sum(usage.values()) * 100 // total_req
    return utilization / target


def replicas_for_utilization(current_replicas, pods, target, tolerance=0.1):
    if isinstance(target, bool) or not isinstance(target, int) or target <= 0:
        raise ValueError(f"invalid target {target!r}")
    requests, usage, unready, missing = {}, {}, [], []
    for p in pods:
        name, req = p["name"], p.get("request")
        if not req or req <= 0:
            raise ValueError(f"pod {name} has no CPU request")
        requests[name] = req
        if p.get("usage") is None:
            missing.append(name)
        elif not p.get("ready", True):
            unready.append(name)
        else:
            usage[name] = p["usage"]
    if not usage:
        raise ValueError("did not receive metrics for any ready pod")
    ratio = _ratio(usage, requests, target)
    scale_up_unready = bool(unready) and ratio > 1.0
    if not scale_up_unready and not missing:
        if abs(1.0 - ratio) <= tolerance:
            return current_replicas
        return math.ceil(ratio * len(usage))
    if missing:
        if ratio < 1.0:
            for n in missing:
                usage[n] = requests[n]
        elif ratio > 1.0:
            for n in missing:
                usage[n] = 0
    if scale_up_unready:
        for n in unready:
            usage[n] = 0
    new_ratio = _ratio(usage, requests, target)
    if (abs(1.0 - new_ratio) <= tolerance or (ratio < 1.0 and new_ratio > 1.0)
            or (ratio > 1.0 and new_ratio < 1.0)):
        return current_replicas
    proposal = math.ceil(new_ratio * len(usage))
    if (new_ratio < 1.0 and proposal > current_replicas) or (new_ratio > 1.0 and proposal < current_replicas):
        return current_replicas
    return proposal


def desired_replicas(current_replicas, pods, target, min_replicas, max_replicas, tolerance=0.1):
    if current_replicas == 0:
        return 0
    proposal = replicas_for_utilization(current_replicas, pods, target, tolerance)
    return max(min_replicas, min(max_replicas, proposal))
PYEOF
