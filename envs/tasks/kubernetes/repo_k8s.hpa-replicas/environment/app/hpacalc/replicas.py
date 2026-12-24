"""HorizontalPodAutoscaler replica calculation for a CPU utilization target."""

import math


def replicas_for_utilization(current_replicas, pods, target, tolerance=0.1):
    percents = [p["usage"] * 100 / p["request"] for p in pods if p.get("usage") is not None]
    if not percents:
        raise ValueError("no metrics")
    utilization = sum(percents) / len(percents)
    return math.ceil(len(percents) * utilization / target)


def desired_replicas(current_replicas, pods, target, min_replicas, max_replicas, tolerance=0.1):
    proposal = replicas_for_utilization(current_replicas, pods, target, tolerance)
    return max(min_replicas, min(max_replicas, proposal))
