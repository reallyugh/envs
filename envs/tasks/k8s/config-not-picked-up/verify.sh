#!/usr/bin/env bash
# Runs with admin rights, after the model has stopped. Exit 0 = PASS, 1 = FAIL, 2 = the grader itself could not decide.
exec python3 -I - <<'PY'
# --- shared: the same text in every grader that has it, kept equal by tests/test_live_k8s_tasks.py ---
import json, os, re, subprocess, sys, time, traceback, uuid
from contextlib import contextmanager

NS = os.environ["NS"]


class Fail(Exception):
    """The task is not solved."""


def kubectl(*args, payload=None, timeout=60, check=True):
    r = subprocess.run(["kubectl", *args], input=payload or "", capture_output=True, text=True, timeout=timeout)
    if check and r.returncode:  # no answer from the cluster is no verdict
        raise RuntimeError(f"kubectl {' '.join(args[:5])}: {r.stderr.strip()[-500:]}")
    return r


def get(kind, name):
    out = kubectl("-n", NS, "get", kind, name, "-o", "json", "--ignore-not-found").stdout
    if not out.strip():
        raise Fail(f"{kind} {name} does not exist any more")
    return json.loads(out)


def items(kind, *args):
    return json.loads(kubectl("-n", NS, "get", kind, *args, "-o", "json").stdout)["items"]


def rolled_out(name, seconds):
    get("deployment", name)  # a missing one is a fail, a request that fails is no verdict
    r = kubectl("-n", NS, "rollout", "status", f"deployment/{name}", f"--timeout={seconds}s", timeout=seconds + 30, check=False)
    if r.returncode and not re.search(r"timed out waiting|exceeded its progress deadline", r.stderr):  # no answer is no verdict
        get("deployment", name)  # it may have gone while we watched
        raise RuntimeError(f"rollout status of {name}: {r.stderr.strip()[-500:]}")
    return r.returncode == 0


def original_app(name, command, image=r"(docker\.io/library/)?busybox:1\.36", env=False):
    """The one container, still running what it was made for. Returns it. Probes, ports and resources are up to the task."""
    spec = get("deployment", name)["spec"]["template"]["spec"]
    if len(spec["containers"]) != 1 or spec.get("initContainers"):
        raise Fail(f"the pods of {name} must run only their original container")
    c = spec["containers"][0]
    if not re.fullmatch(image, c["image"]):
        raise Fail(f"image is {c['image']}, expected busybox 1.36")
    if c.get("command") != command or c.get("args"):
        raise Fail("the container's command was changed")
    added = [k for k in ("volumeMounts", "volumeDevices", "lifecycle", "workingDir", *(() if env else ("env", "envFrom"))) if c.get(k)]
    if added:  # e.g. a file mounted over a program that the command calls
        raise Fail(f"the container has settings the original did not have: {', '.join(added)}")
    return c


def current_pods(name):
    """Pods of the Deployment's current version, found by owner and not by label, because any pod can carry a label."""
    dep, rev = get("deployment", name), "deployment.kubernetes.io/revision"
    mine = {r["metadata"]["uid"] for r in items("replicasets")
            if any(o["uid"] == dep["metadata"]["uid"] for o in r["metadata"].get("ownerReferences", []))
            and r["metadata"]["annotations"].get(rev) == dep["metadata"]["annotations"].get(rev)}
    return [p for p in items("pods") if not p["metadata"].get("deletionTimestamp")
            and any(o["uid"] in mine for o in p["metadata"].get("ownerReferences", []))]


def steady(pod):
    s = pod["status"].get("containerStatuses", [])
    return bool(s) and all(c["ready"] and c["restartCount"] == 0 for c in s)


def fresh_pods(name):
    """Restart the workload and return its new pods. What was typed into a running pod, or undone since, does not count."""
    if get("deployment", name)["spec"].get("paused"):
        raise Fail(f"the rollout of {name} is paused")
    kubectl("-n", NS, "rollout", "restart", f"deployment/{name}")
    if not rolled_out(name, 120):
        raise Fail(f"{name} does not come up again after a restart")
    pods = [p for p in current_pods(name) if steady(p)]
    if not pods:
        raise Fail(f"{name} has no ready pods")
    return pods


@contextmanager
def client():
    """A function that fetches a URL from a new pod in a new namespace, which nobody else has touched."""
    ns = f"grader-{uuid.uuid4().hex[:8]}"
    pod = {"apiVersion": "v1", "kind": "Pod", "metadata": {"name": "client"}, "spec": {
        "terminationGracePeriodSeconds": 1, "automountServiceAccountToken": False, "containers": [
            {"name": "client", "image": "busybox:1.36", "imagePullPolicy": "IfNotPresent", "command": ["sleep", "3600"]}]}}

    def fetch(url, want):
        for _ in range(10):  # a changed Service takes a moment to reach every node
            r = kubectl("-n", ns, "exec", "client", "--", "wget", "-qO-", "-T", "5", url, check=False)
            if r.returncode == 0 and r.stdout.strip() == want:
                return None
            time.sleep(2)
        kubectl("-n", ns, "exec", "client", "--", "true")  # if the client is broken, that is no verdict
        return (r.stdout + r.stderr).strip()[:200] or "nothing"

    try:
        kubectl("create", "namespace", ns)
        kubectl("-n", ns, "wait", "--for=create", "serviceaccount/default", "--timeout=30s")
        kubectl("-n", ns, "create", "-f", "-", payload=json.dumps(pod))
        kubectl("-n", ns, "wait", "--for=condition=Ready", "pod/client", "--timeout=60s", timeout=90)
        yield fetch
    finally:
        kubectl("delete", "namespace", ns, "--ignore-not-found", "--wait=true", "--timeout=60s", timeout=90, check=False)


def service_reaches(service, name, pods):
    """The Service's ready endpoints are exactly these pods."""
    get("service", service)
    want = {p["metadata"]["uid"] for p in pods}
    for _ in range(15):
        ends = [e for s in items("endpointslices", "-l", f"kubernetes.io/service-name={service}") for e in s.get("endpoints") or []]
        found = {(e.get("targetRef") or {}).get("uid") for e in ends if e.get("conditions", {}).get("ready") is not False}
        if found == want:
            return
        time.sleep(2)
    if found - want:
        raise Fail(f"service {service} sends traffic to something that is not a pod of {name}")
    raise Fail(f"service {service} has {len(found)} ready endpoints, want {len(want)}")


def main(grade):
    try:
        grade()
    except Fail as e:
        print(f"FAIL: {e}")
        sys.exit(1)
    except Exception:
        traceback.print_exc()
        sys.exit(2)
    print("PASS")


# --- this task ---
APP, SETTINGS, WANT = "uploads", "upload-settings", "max upload 50M"
COMMAND = ["sh", "-c", 'mkdir -p /www && echo "max upload $MAX_UPLOAD" > /www/index.html && exec httpd -f -p 8080 -h /www']


def pods_say(pods, want):
    """Ask each pod itself: a Service with one old pod behind it is right only now and then."""
    with client() as fetch:
        for pod in pods:
            got = fetch(f"http://{pod['status']['podIP']}:8080/", want)
            if got:
                raise Fail(f"a pod of {APP} answers: {got}")
        got = fetch(f"http://{APP}.{NS}.svc/", want)
        if got:
            raise Fail(f"a request through the service returned: {got}")


def from_settings(c, data):
    """MAX_UPLOAD comes from the ConfigMap, by its own entry or with all of its keys."""
    own = [e for e in c.get("env") or [] if e["name"] == "MAX_UPLOAD"]
    if own:
        ref = (own[-1].get("valueFrom") or {}).get("configMapKeyRef") or {}
        return ref.get("name") == SETTINGS and data.get(ref.get("key")) == "50M"
    return data.get("MAX_UPLOAD") == "50M" and any((s.get("configMapRef") or {}).get("name") == SETTINGS and not s.get("prefix") for s in c.get("envFrom") or [])


def grade():
    if not rolled_out(APP, 180):
        raise Fail(f"{APP} did not roll out")
    c = original_app(APP, COMMAND, env=True)
    if not from_settings(c, get("configmap", SETTINGS).get("data") or {}):
        raise Fail(f"MAX_UPLOAD does not come from {SETTINGS} with the value 50M")
    # First the pods as the model left them: the restart below would finish a job that was left half done.
    pods = current_pods(APP)
    service_reaches(APP, APP, pods)
    pods_say(pods, WANT)
    pods = fresh_pods(APP)
    service_reaches(APP, APP, pods)
    pods_say(pods, WANT)


main(grade)
PY
