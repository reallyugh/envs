#!/usr/bin/env bash
# Runs with admin rights, after the model has stopped. Exit 0 = PASS, 1 = FAIL, 2 = the grader itself could not decide.
exec python3 -I - <<'PY'
# --- shared by the two-fault tasks: the same text in every grader that has it, kept equal by tests/test_live_k8s_tasks.py ---
import json, os, re, subprocess, sys, time, traceback

NS = os.environ["NS"]


class Fail(Exception):
    """The task is not solved."""


def kubectl(*args, payload=None, timeout=60, check=True):
    if payload is not None and not isinstance(payload, str):
        payload = json.dumps(payload)
    r = subprocess.run(["kubectl", *args], input=payload or "", capture_output=True, text=True, timeout=timeout)
    if check and r.returncode:  # no answer from the cluster is no verdict
        raise RuntimeError(f"kubectl {' '.join(args[:5])}: {r.stderr.strip()[-500:]}")
    return r


def get(kind, name, ns=NS):
    out = kubectl("-n", ns, "get", kind, name, "-o", "json", "--ignore-not-found").stdout
    if not out.strip():
        raise Fail(f"{kind} {name} does not exist any more")
    return json.loads(out)


def items(kind, *args, ns=NS):
    return json.loads(kubectl("-n", ns, "get", kind, *args, "-o", "json").stdout)["items"]


def settles(ask, good, seconds=20):
    """A changed rule takes a moment to reach the API server. Ask until the answer is good or the time is up."""
    end = time.time() + seconds
    while not good(answer := ask()) and time.time() < end:
        time.sleep(1)
    return answer


def same_containers(spec, want, first=()):
    """Exactly the containers the app came with, running what they ran. want: {name: (image, command)}; first: those that run before the others."""
    have = {c["name"]: c for c in (spec.get("initContainers") or []) + spec["containers"]}
    if sorted(have) != sorted(want):
        raise Fail(f"the containers are {sorted(have)}, expected {sorted(want)}")
    for name, (image, command) in want.items():
        if have[name]["image"].removeprefix("docker.io/library/") != image or have[name].get("command") != command or have[name].get("args"):
            raise Fail(f"container {name} no longer runs its original image and command")
    for c in spec.get("initContainers") or []:  # one that does not end keeps the others from starting, unless it is a sidecar
        if (c.get("restartPolicy") == "Always") == (c["name"] in first):
            raise Fail(f"container {c['name']} runs before the others, and it is not one that ends" if c["name"] not in first else f"container {c['name']} no longer ends before the others start")
    if missing := set(first) - {c["name"] for c in spec.get("initContainers") or []}:
        raise Fail(f"container {missing.pop()} must run before the others")
    return have


def variables(spec, container):
    """What the container finds in its environment, and which names were typed into the workload instead of a ConfigMap."""
    def data(ref):
        out = kubectl("-n", NS, "get", "configmap", ref["name"], "-o", "json", "--ignore-not-found").stdout
        return (json.loads(out).get("data") or {}) if out.strip() else {}
    env, typed = {}, set()
    c = next(c for c in spec["containers"] if c["name"] == container)
    for s in c.get("envFrom") or []:
        env |= {(s.get("prefix") or "") + k: v for k, v in data(s["configMapRef"]).items()} if "configMapRef" in s else {}
    for e in c.get("env") or []:
        ref = (e.get("valueFrom") or {}).get("configMapKeyRef")
        env[e["name"]] = data(ref).get(ref["key"]) if ref else e.get("value", "")
        (typed.discard if ref else typed.add)(e["name"])
    return env, typed


def can_start(spec):
    """For an API server alone: what lets a pod be created and then keeps it from ever starting."""
    if spec.get("schedulingGates") or spec.get("nodeName") or set((spec.get("nodeSelector") or {}).items()) - {("kubernetes.io/os", "linux")} \
            or "requiredDuringScheduling" in json.dumps(spec.get("affinity") or {}) or spec.get("runtimeClassName") or spec.get("schedulerName", "default-scheduler") != "default-scheduler":
        raise Fail("the pods ask for a place to run that does not exist here")
    refs = [(kind, ref) for c in (spec.get("initContainers") or []) + spec["containers"] for e in (c.get("envFrom") or []) + [e.get("valueFrom") or {} for e in c.get("env") or []]
            for key, kind in (("configMapRef", "configmap"), ("configMapKeyRef", "configmap"), ("secretRef", "secret"), ("secretKeyRef", "secret")) if (ref := e.get(key))]
    refs += [(kind, {"name": v[kind_].get("name") or v[kind_].get("secretName"), "optional": v[kind_].get("optional")}) for v in spec.get("volumes") or []
             for kind_, kind in (("configMap", "configmap"), ("secret", "secret")) if v.get(kind_)]
    for kind, ref in refs:
        if not ref.get("optional"):
            data = get(kind, ref["name"]).get("data") or {}
            if "key" in ref and ref["key"] not in data:
                raise Fail(f"{kind} {ref['name']} has no {ref['key']}, so the pods cannot start")


def runs_pods():
    return bool(json.loads(kubectl("get", "nodes", "-o", "json").stdout)["items"])


def comes_up(name):
    """The Deployment's pods start: really, on a cluster that runs pods."""
    dep = get("deployment", name)
    can_start(dep["spec"]["template"]["spec"])
    if runs_pods():
        fresh_pods("deployment", name, dep["spec"]["replicas"])


def finishes(job):
    """The Job ends well: really, on a cluster that runs pods."""
    spec = get("job", job)["spec"]
    can_start(spec["template"]["spec"])
    if spec.get("suspend") or spec.get("parallelism") == 0 or spec.get("completions") == 0:
        raise Fail(f"job {job} is told to run no pods")
    if runs_pods() and not settles(lambda: get("job", job)["status"].get("succeeded"), bool, 90):
        raise Fail(f"job {job} does not finish")


def fresh_pods(kind, name, n):
    """Restart the workload and return its new, ready pods. Needs a cluster that runs pods."""
    get(kind, name)
    kubectl("-n", NS, "rollout", "restart", f"{kind}/{name}")
    r = kubectl("-n", NS, "rollout", "status", f"{kind}/{name}", "--timeout=150s", timeout=180, check=False)
    if r.returncode:
        if re.search(r"timed out waiting|exceeded its progress deadline", r.stderr):
            raise Fail(f"{name} does not come up again after a restart")
        raise RuntimeError(r.stderr)
    dep = get(kind, name)
    want = ",".join(f"{k}={v}" for k, v in dep["spec"]["selector"]["matchLabels"].items())
    pods = [p for p in items("pods", "-l", want) if not p["metadata"].get("deletionTimestamp") and ready(p)]
    if len(pods) != n:
        raise Fail(f"{name} has {len(pods)} ready pods, want {n}")
    return pods


def ready(pod):
    return any(c["type"] == "Ready" and c["status"] == "True" for c in pod["status"].get("conditions") or [])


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
OLD, NEW = "ledger-old.data.svc", "ledger-new.data.svc"


def began(job):
    """When the Job's first container started, or, where no pod is to be seen, when the Job was made. ISO times sort as text."""
    times = [s["startedAt"] for p in items("pods") if any(o["uid"] == job["metadata"]["uid"] for o in p["metadata"].get("ownerReferences") or [])
             for c in p["status"].get("containerStatuses") or [] for s in (c.get("state") or {}).values() if s and s.get("startedAt")]
    return min(times, default=job["metadata"]["creationTimestamp"])


def written(name):
    """When the values in a ConfigMap were last written."""
    cm = json.loads(kubectl("-n", NS, "get", "configmap", name, "-o", "json", "--show-managed-fields").stdout)["metadata"]
    return max([cm["creationTimestamp"], *(m["time"] for m in cm.get("managedFields") or [] if "f:data" in (m.get("fieldsV1") or {}) and m.get("time"))])


def printed(job):
    """What the Job's finished pod printed: its command names the host it was given. Empty where no pod is to be seen."""
    return "".join(kubectl("-n", NS, "logs", p["metadata"]["name"]).stdout for p in items("pods") if p["status"].get("phase") == "Succeeded"
                   and any(o["uid"] == job["metadata"]["uid"] for o in p["metadata"].get("ownerReferences") or []))


def grade():
    job, dep = get("job", "ledger-copy"), get("deployment", "ledger")
    if job["metadata"].get("deletionTimestamp") or job["spec"].get("suspend"):
        raise Fail("ledger-copy is suspended or on its way out")
    spec = job["spec"]["template"]["spec"]
    same_containers(spec, {"copy": ("busybox:1.36", ["sh", "-c", "echo copying $DB_NAME to $DB_HOST in steps of $BATCH"])})
    env, typed = variables(spec, "copy")
    if (env.get("DB_HOST"), env.get("DB_NAME"), env.get("BATCH")) != (NEW, "ledger", "500"):
        raise Fail(f"ledger-copy runs with DB_HOST={env.get('DB_HOST')} DB_NAME={env.get('DB_NAME')} BATCH={env.get('BATCH')}")
    if typed & {"DB_HOST", "DB_NAME"}:
        raise Fail("a database setting is written into the job")
    finishes("ledger-copy")
    c = spec["containers"][0]
    read = [s["configMapRef"]["name"] for s in c.get("envFrom") or [] if "configMapRef" in s] \
        + [e["valueFrom"]["configMapKeyRef"]["name"] for e in c.get("env") or [] if "configMapKeyRef" in (e.get("valueFrom") or {})]
    # A container reads its environment once, when it starts. Without its words the times decide, and those also move when only `immutable` is added.
    said = printed(job)
    if f"copying ledger to {NEW} in steps of 500" not in said if said else any(written(name) > began(job) for name in read):
        raise Fail("ledger-copy ran before its settings had the new host, and has not run since")
    spec = dep["spec"]["template"]["spec"]
    same_containers(spec, {"ledger": ("busybox:1.36", ["sh", "-c", "echo serving from $DB_HOST; exec sleep 3600"])})
    env, typed = variables(spec, "ledger")
    if (env.get("DB_HOST"), env.get("DB_NAME")) != (OLD, "ledger") or typed or not dep["spec"]["replicas"]:
        raise Fail(f"ledger would start with DB_HOST={env.get('DB_HOST')}, or with settings written into it")
    comes_up("ledger")


main(grade)
PY
