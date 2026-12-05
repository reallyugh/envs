#!/usr/bin/env python3
"""kmon: a small Kubernetes health monitor (stdlib only, shells out to kubectl).

    kmon                       # one pass over all namespaces, human-readable
    kmon -n shop --json        # findings as JSON
    kmon -n shop --watch 15    # re-check every 15 s, print only changes
    python -m envs.monitor.summarize -n shop --provider tinker-oai --model ...   # + LLM summary

It flags the failure modes an on-call engineer checks first:
pods in CrashLoopBackOff / ImagePullBackOff / ErrImagePull / CreateContainerConfigError,
containers OOMKilled or restarting, Pending pods that can't be scheduled, running pods
failing readiness, Deployments short of replicas, Services with no endpoints, nodes not
Ready or under Memory/Disk/PID pressure, and recent Warning events.

This file has no dependencies outside the standard library so it can be copied into the
toolbox image as /usr/local/bin/kmon. The built-in summary is rule-based; an LLM summary
lives in summarize.py.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from collections import Counter
from typing import Any, Callable

Runner = Callable[[list[str]], tuple[str, int]]

WAITING_BAD = {
    "CrashLoopBackOff": "error",
    "ImagePullBackOff": "error",
    "ErrImagePull": "error",
    "InvalidImageName": "error",
    "CreateContainerConfigError": "error",
    "CreateContainerError": "error",
    "RunContainerError": "error",
}
TERMINATED_BAD = {"OOMKilled": "error", "Error": "warning", "ContainerCannotRun": "error"}
NODE_PRESSURE = ("MemoryPressure", "DiskPressure", "PIDPressure", "NetworkUnavailable")
RESTART_WARN = 3


def kubectl_runner(kubeconfig: str | None = None, context: str | None = None) -> Runner:
    base = ["kubectl"] + (["--kubeconfig", kubeconfig] if kubeconfig else []) + (["--context", context] if context else [])

    def run(args: list[str]) -> tuple[str, int]:
        p = subprocess.run(base + args, capture_output=True, text=True, timeout=60)
        return (p.stdout if p.returncode == 0 else p.stderr), p.returncode

    return run


def collect(run: Runner, namespace: str | None = None) -> dict[str, Any]:
    """Fetch the objects kmon looks at. Missing permissions for one kind don't stop the rest."""
    scope = ["-n", namespace] if namespace else ["-A"]
    data: dict[str, Any] = {"namespace": namespace, "errors": []}
    for key, args in {
        "pods": ["get", "pods", *scope, "-o", "json"],
        "events": ["get", "events", *scope, "-o", "json"],
        "deployments": ["get", "deployments", *scope, "-o", "json"],
        "services": ["get", "services", *scope, "-o", "json"],
        "endpoints": ["get", "endpoints", *scope, "-o", "json"],
        "nodes": ["get", "nodes", "-o", "json"],
    }.items():
        out, rc = run(args)
        if rc != 0:
            data["errors"].append(f"{key}: {out.strip()[:200]}")
            data[key] = []
            continue
        try:
            data[key] = json.loads(out).get("items", [])
        except json.JSONDecodeError:
            data["errors"].append(f"{key}: unparseable output")
            data[key] = []
    return data


def _f(sev: str, kind: str, obj: dict, reason: str, message: str, **extra) -> dict[str, Any]:
    md = obj.get("metadata", {})
    return {"severity": sev, "kind": kind, "namespace": md.get("namespace"), "name": md.get("name"),
            "reason": reason, "message": (message or "")[:400], **extra}


def _owner(pod: dict) -> str | None:
    for o in pod.get("metadata", {}).get("ownerReferences", []) or []:
        return f"{o.get('kind')}/{o.get('name')}"
    return None


def analyze(data: dict[str, Any], event_window_s: float = 900, now: float | None = None) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for pod in data.get("pods", []):
        st = pod.get("status", {})
        owner = _owner(pod)
        for cs in (st.get("initContainerStatuses") or []) + (st.get("containerStatuses") or []):
            c = cs.get("name")
            w = (cs.get("state") or {}).get("waiting") or {}
            if w.get("reason") in WAITING_BAD:
                findings.append(_f(WAITING_BAD[w["reason"]], "Pod", pod, w["reason"], w.get("message", ""),
                                   container=c, image=cs.get("image"), owner=owner))
            last = (cs.get("lastState") or {}).get("terminated") or {}
            cur = (cs.get("state") or {}).get("terminated") or {}
            for term in (cur, last):
                if term.get("reason") in TERMINATED_BAD:
                    findings.append(_f(TERMINATED_BAD[term["reason"]], "Pod", pod, term["reason"],
                                       f"exit code {term.get('exitCode')}", container=c, owner=owner))
                    break
            if (cs.get("restartCount") or 0) >= RESTART_WARN and w.get("reason") != "CrashLoopBackOff":
                findings.append(_f("warning", "Pod", pod, "Restarting", f"{cs['restartCount']} restarts", container=c, owner=owner))
        if st.get("phase") == "Pending":
            sched = next((x for x in st.get("conditions") or [] if x.get("type") == "PodScheduled"), None)
            if sched and sched.get("status") == "False":
                findings.append(_f("error", "Pod", pod, "Unschedulable", sched.get("message", ""), owner=owner))
        if st.get("phase") == "Running":
            ready = next((x for x in st.get("conditions") or [] if x.get("type") == "Ready"), None)
            waiting_bad = any(((cs.get("state") or {}).get("waiting") or {}).get("reason") in WAITING_BAD
                              for cs in st.get("containerStatuses") or [])
            if ready and ready.get("status") == "False" and not waiting_bad:
                findings.append(_f("warning", "Pod", pod, "NotReady", ready.get("message") or "readiness checks failing", owner=owner))

    for d in data.get("deployments", []):
        want = (d.get("spec") or {}).get("replicas", 1)
        avail = (d.get("status") or {}).get("availableReplicas") or 0
        if want and avail < want:
            findings.append(_f("error" if avail == 0 else "warning", "Deployment", d, "ReplicasUnavailable",
                               f"{avail}/{want} available"))

    eps = {(e["metadata"].get("namespace"), e["metadata"]["name"]): e for e in data.get("endpoints", [])}
    for s in data.get("services", []):
        spec = s.get("spec") or {}
        if not spec.get("selector") or spec.get("type") == "ExternalName":
            continue
        ep = eps.get((s["metadata"].get("namespace"), s["metadata"]["name"]))
        ready = sum(len(sub.get("addresses") or []) for sub in (ep or {}).get("subsets") or [])
        if ready == 0:
            sel = ",".join(f"{k}={v}" for k, v in spec["selector"].items())
            findings.append(_f("error", "Service", s, "NoEndpoints", f"no ready endpoints for selector {sel}"))

    for n in data.get("nodes", []):
        for c in (n.get("status") or {}).get("conditions") or []:
            if c.get("type") == "Ready" and c.get("status") != "True":
                findings.append(_f("error", "Node", n, "NodeNotReady", c.get("message", "")))
            elif c.get("type") in NODE_PRESSURE and c.get("status") == "True":
                findings.append(_f("warning", "Node", n, c["type"], c.get("message", "")))

    now = now or time.time()
    counts: Counter = Counter()
    sample: dict[tuple, dict] = {}
    for e in data.get("events", []):
        if e.get("type") != "Warning":
            continue
        ts = e.get("lastTimestamp") or e.get("eventTime") or (e.get("metadata") or {}).get("creationTimestamp")
        if ts and event_window_s:
            try:
                t = time.mktime(time.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone
                if now - t > event_window_s:
                    continue
            except ValueError:
                pass
        io = e.get("involvedObject") or {}
        key = (io.get("namespace"), io.get("kind"), io.get("name"), e.get("reason"))
        counts[key] += e.get("count") or 1
        sample[key] = e
    for key, n in counts.items():
        ns, kind, name, reason = key
        findings.append({"severity": "info", "kind": "Event", "namespace": ns, "name": f"{kind}/{name}",
                         "reason": reason, "message": (sample[key].get("message") or "")[:400], "count": n})

    for err in data.get("errors", []):
        findings.append({"severity": "warning", "kind": "kmon", "namespace": data.get("namespace"), "name": "collect",
                         "reason": "CollectError", "message": err})
    order = {"error": 0, "warning": 1, "info": 2}
    findings.sort(key=lambda f: (order.get(f["severity"], 3), f["kind"] == "Event", f.get("namespace") or "", f.get("name") or ""))
    return findings


HINTS = {
    "ImagePullBackOff": "the image can't be pulled: check the image name and tag, and registry credentials",
    "ErrImagePull": "the image can't be pulled: check the image name and tag, and registry credentials",
    "InvalidImageName": "the image reference is malformed",
    "CrashLoopBackOff": "the container keeps exiting: read `kubectl logs --previous` and its config/env",
    "CreateContainerConfigError": "the container spec references a missing ConfigMap/Secret or key",
    "OOMKilled": "the container exceeded its memory limit: compare usage with resources.limits.memory",
    "Unschedulable": "no node fits the pod: check nodeSelector/affinity/taints and resource requests",
    "NotReady": "the readiness probe is failing: check the probe's port/path against what the app serves",
    "NoEndpoints": "no ready pods match the Service selector: compare selector with pod labels and readiness",
    "ReplicasUnavailable": "the Deployment has fewer available replicas than desired",
    "NodeNotReady": "a node is not Ready: check kubelet and node conditions",
}


def rules_summary(findings: list[dict[str, Any]], namespace: str | None = None) -> str:
    scope = f"namespace {namespace}" if namespace else "the cluster"
    problems = [f for f in findings if f["severity"] in ("error", "warning") and f["kind"] != "kmon"]
    if not problems:
        return f"No problems found in {scope}."
    by_reason: dict[str, list[dict]] = {}
    for f in problems:
        by_reason.setdefault(f["reason"], []).append(f)
    parts = []
    for reason, fs in by_reason.items():
        names = sorted({f"{f['kind'].lower()} {f['name']}" for f in fs})
        shown = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
        detail = next((f.get("message") for f in fs if f.get("message")), "")
        hint = HINTS.get(reason, "")
        parts.append(f"{reason} on {shown}" + (f" ({detail})" if detail else "") + (f"; {hint}" if hint else "") + ".")
    return f"{len(problems)} problem(s) in {scope}: " + " ".join(parts)


def signal_hits(expected: list[str], findings: list[dict[str, Any]], summary: str | None) -> tuple[list[str], list[str]]:
    """Which expected signals (e.g. "ImagePullBackOff") show up in the findings or the summary text."""
    text = (summary or "").lower()
    reasons = {f["reason"].lower() for f in findings}
    hit = [s for s in expected if s.lower() in reasons or s.lower() in text]
    return hit, [s for s in expected if s not in hit]


def render(findings: list[dict[str, Any]]) -> str:
    if not findings:
        return "OK: no findings"
    rows = []
    for f in findings:
        extra = f" container={f['container']}" if f.get("container") else ""
        cnt = f" x{f['count']}" if f.get("count") else ""
        rows.append(f"{f['severity'].upper():7s} {f['kind']:10s} {(f.get('namespace') or '-'):20s} {f['name']:40s} "
                    f"{f['reason']}{cnt}{extra}: {f.get('message', '')}")
    return "\n".join(rows)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="kmon")
    ap.add_argument("-n", "--namespace")
    ap.add_argument("--kubeconfig")
    ap.add_argument("--context")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--watch", type=float, default=0, help="re-check every N seconds")
    ap.add_argument("--events-window", type=float, default=900, help="only Warning events newer than this many seconds (0 = all)")
    a = ap.parse_args(argv)
    run = kubectl_runner(a.kubeconfig, a.context)
    prev = None
    while True:
        findings = analyze(collect(run, a.namespace), a.events_window)
        if a.json:
            out = json.dumps({"findings": findings, "summary": rules_summary(findings, a.namespace)}, indent=2)
        else:
            out = render(findings) + "\n\n" + rules_summary(findings, a.namespace)
        if out != prev:
            print(out, flush=True)
            prev = out
        if not a.watch:
            return 1 if any(f["severity"] == "error" for f in findings) else 0
        time.sleep(a.watch)


if __name__ == "__main__":
    sys.exit(main())
