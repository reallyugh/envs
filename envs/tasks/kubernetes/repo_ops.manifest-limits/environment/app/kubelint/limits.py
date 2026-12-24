"""Check Kubernetes workloads for resources and probes."""

WORKLOADS = ("Deployment", "StatefulSet", "DaemonSet")
FIELDS = ("limits.cpu", "limits.memory", "requests.cpu", "requests.memory")


def _pod_spec(manifest):
    kind = manifest.get("kind")
    if kind == "Pod":
        return manifest.get("spec")
    if kind in WORKLOADS:
        return manifest["spec"]["template"]["spec"]
    return None


def check(manifest):
    spec = _pod_spec(manifest)
    if spec is None:
        return []
    kind = manifest["kind"]
    name = manifest["metadata"]["name"]
    out = []
    for c in spec.get("containers", []) + spec.get("initContainers", []):
        res = c.get("resources", {})
        for f in FIELDS:
            section, key = f.split(".")
            if key not in res.get(section, {}):
                out.append(f"{kind}/{name} {c['name']}: missing {f}")
        if "readinessProbe" not in c:
            out.append(f"{kind}/{name} {c['name']}: missing readinessProbe")
    return out


def check_all(manifests):
    out = []
    for m in manifests:
        out += check(m)
    return out


def fix(manifest, defaults):
    spec = _pod_spec(manifest)
    if spec is None:
        return manifest
    for c in spec.get("containers", []):
        c.setdefault("resources", defaults)
    return manifest
