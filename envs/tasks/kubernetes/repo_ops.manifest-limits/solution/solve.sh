#!/usr/bin/env bash
set -euo pipefail
APP_DIR="${APP_DIR:-/app}"
mkdir -p "$(dirname "$APP_DIR/kubelint/limits.py")"
cat > "$APP_DIR/kubelint/limits.py" <<'PYEOF'
"""Check Kubernetes workloads for resources and probes."""

import copy

TEMPLATED = ("Deployment", "StatefulSet", "DaemonSet", "ReplicaSet", "Job")
NO_PROBE = ("Job", "CronJob", "Pod")
FIELDS = ("limits.cpu", "limits.memory", "requests.cpu", "requests.memory")


def _pod_spec(manifest):
    kind = manifest.get("kind")
    spec = manifest.get("spec") or {}
    if kind == "Pod":
        return spec
    if kind in TEMPLATED:
        return (spec.get("template") or {}).get("spec") or {}
    if kind == "CronJob":
        job = (spec.get("jobTemplate") or {}).get("spec") or {}
        return (job.get("template") or {}).get("spec") or {}
    return None


def check(manifest):
    if not manifest:
        return []
    spec = _pod_spec(manifest)
    if spec is None:
        return []
    kind = manifest["kind"]
    name = (manifest.get("metadata") or {}).get("name", "")
    out = []
    groups = [(spec.get("containers") or [], kind not in NO_PROBE),
              (spec.get("initContainers") or [], False)]
    for containers, need_probe in groups:
        for c in containers:
            res = c.get("resources") or {}
            for f in FIELDS:
                section, key = f.split(".")
                if (res.get(section) or {}).get(key) is None:
                    out.append(f"{kind}/{name} {c.get('name')}: missing {f}")
            if need_probe and not c.get("readinessProbe"):
                out.append(f"{kind}/{name} {c.get('name')}: missing readinessProbe")
    return out


def check_all(manifests):
    out = []
    for m in manifests:
        if m is not None:
            out += check(m)
    return out


def fix(manifest, defaults):
    new = copy.deepcopy(manifest)
    spec = _pod_spec(new)
    if spec is None:
        return new
    for key in ("containers", "initContainers"):
        for c in spec.get(key) or []:
            res = c.get("resources") or {}
            for section in ("limits", "requests"):
                sec = dict(res.get(section) or {})
                for k in ("cpu", "memory"):
                    if sec.get(k) is None:
                        sec[k] = defaults[section][k]
                res[section] = sec
            c["resources"] = res
    return new
PYEOF
