"""Deployment rolling-update math."""


def _scaled(value, replicas):
    if isinstance(value, int):
        if value < 0:
            raise ValueError(f"negative value {value!r}")
        return value
    pct = int(str(value).rstrip("%"))
    if pct < 0:
        raise ValueError(f"negative value {value!r}")
    return int(pct * replicas / 100)


def resolve(replicas, max_surge="25%", max_unavailable="25%"):
    if not isinstance(replicas, int) or replicas < 0:
        raise ValueError(f"invalid replicas {replicas!r}")
    return _scaled(max_surge, replicas), _scaled(max_unavailable, replicas)


def simulate(replicas, max_surge="25%", max_unavailable="25%"):
    surge, unavailable = resolve(replicas, max_surge, max_unavailable)
    old, new, ready = replicas, 0, 0
    steps = []
    while not (old == 0 and ready == replicas):
        ready = new
        if old + new < replicas + surge:
            new += min(replicas + surge - (old + new), replicas - new)
        max_down = (old + new) - (replicas - unavailable)
        if max_down > 0:
            old -= min(old, max_down)
        step = (old, new, ready)
        if steps and steps[-1] == step:
            raise RuntimeError("rollout is stuck")
        steps.append(step)
    return steps
