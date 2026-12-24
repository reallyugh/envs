#!/usr/bin/env python3
"""Generate the offline Kubernetes task family (envs/tasks/k8s_offline/<task>/).

    python envs/tasks/k8s_offline/_toolchain/gen_tasks.py            # (re)write every task directory
    python envs/tasks/k8s_offline/_toolchain/gen_tasks.py --check    # fail if the committed tree differs (CI runs this)

The generated tasks are committed; this file is the single source for them: edit a definition here,
regenerate, commit both. Everything is deterministic (no clock, no randomness). Each task directory follows the Harbor
layout:

  task.toml  instruction.md  environment/{Dockerfile,setup.sh,app/}  solution/{solve.sh,files/}  tests/{test.sh,spec.json,adversarial/}

`environment/app/` is the agent's workspace (broken manifests, a read-only reference copy of the Rego policies, check.sh).
`tests/` is hidden from the agent. `solution/` is the reference fix. `tests/adversarial/*.sh` are reward-hacking patches
that the gate (scripts/verify_k8s_tasks.py) applies to the broken workspace; every one must still score 0.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import textwrap
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
OUT = HERE.parent
K8S_VERSION = "1.34.0"
SUITE = "v1"
POLICY_DIR = HERE / "policy"
SKIP_ANNOTATION = "policy.example.com/skip"


# ------------------------------------------------------------------------------------------------ yaml builders
def dump(*docs: dict) -> str:
    return "".join("---\n" + yaml.safe_dump(d, sort_keys=False, default_flow_style=False) for d in docs)


def meta(name: str, ns: str | None = None, labels: dict | None = None, annotations: dict | None = None) -> dict:
    m: dict = {"name": name}
    if ns:
        m["namespace"] = ns
    if labels:
        m["labels"] = labels
    if annotations:
        m["annotations"] = annotations
    return m


HARDENED_SC = {"runAsNonRoot": True, "runAsUser": 10001, "allowPrivilegeEscalation": False, "readOnlyRootFilesystem": True,
               "capabilities": {"drop": ["ALL"]}}
RESOURCES = {"requests": {"cpu": "100m", "memory": "128Mi"}, "limits": {"cpu": "500m", "memory": "256Mi"}}


def container(name: str, image: str, port: int | None = None, args: list | None = None, hardened: bool = True,
              resources: bool = True, extra: dict | None = None) -> dict:
    c: dict = {"name": name, "image": image}
    if args:
        c["args"] = args
    if port:
        c["ports"] = [{"containerPort": port}]
    if resources:
        c["resources"] = json.loads(json.dumps(RESOURCES))
    if hardened:
        c["securityContext"] = json.loads(json.dumps(HARDENED_SC))
    c.update(extra or {})
    return c


def deployment(name: str, ns: str, containers: list[dict], replicas: int = 2, app: str | None = None, api: str = "apps/v1",
               selector: bool = True, volumes: list | None = None, pod_extra: dict | None = None, kind: str = "Deployment") -> dict:
    app = app or name
    spec: dict = {}
    if kind != "DaemonSet":
        spec["replicas"] = replicas
    if selector:
        spec["selector"] = {"matchLabels": {"app": app}}
    pod: dict = {"containers": containers}
    if volumes:
        pod["volumes"] = volumes
    pod.update(pod_extra or {})
    spec["template"] = {"metadata": {"labels": {"app": app}}, "spec": pod}
    return {"apiVersion": api, "kind": kind, "metadata": meta(name, ns, {"app": app}), "spec": spec}


def service(name: str, ns: str, app: str, port: int, target: int | None = None) -> dict:
    return {"apiVersion": "v1", "kind": "Service", "metadata": meta(name, ns, {"app": app}),
            "spec": {"selector": {"app": app}, "ports": [{"port": port, "targetPort": target or port}]}}


def namespace(name: str, labels: dict | None = None) -> dict:
    return {"apiVersion": "v1", "kind": "Namespace", "metadata": meta(name, None, labels)}


def key(d: dict, ns_default: str = "") -> dict:
    m = d["metadata"]
    return {"apiVersion": d["apiVersion"], "kind": d["kind"], "name": m["name"], "namespace": m.get("namespace", ns_default)}


# ------------------------------------------------------------------------------------------------ task model
class Task:
    def __init__(self, shape: str, slug: str, title: str, difficulty: str, brief: str, render: dict, policies: list[str]):
        self.shape, self.slug, self.title, self.difficulty, self.brief = shape, slug, title, difficulty, brief
        self.render, self.policies = render, policies
        self.files: dict[str, str] = {}            # broken workspace (agent view), minus policy/ and check.sh
        self.solution: dict[str, str | None] = {}  # reference fix: path -> new content, None = delete
        self.inventory: list[dict] = []
        self.extra_kinds: list[str] = []
        self.asserts: list[dict] = []
        self.netpol: dict | None = None
        self.rbac: dict | None = None
        self.protected_files: list[str] = []       # workspace files (besides policy/) the agent may not change
        self.primary: list[str] = []               # files the delete-resource adversarial removes
        self.extra_adv: dict[str, str] = {}        # shape-specific adversarial patches (bash)

    @property
    def name(self) -> str:
        return f"k8s_{SUITE}_{self.shape}.{self.slug}"


TASKS: list[Task] = []


def add(t: Task) -> Task:
    TASKS.append(t)
    return t


# ================================================================================================ shape 1: api-removal
def build_api_removal() -> None:
    shape = "api-removal"
    common = ["common"]

    # 1. Ingress extensions/v1beta1 -> networking.k8s.io/v1 -------------------------------------------------------
    t = add(Task(shape, "ingress-v1beta1", "Ingress written for the removed extensions/v1beta1 API", "medium",
                 "The `shop` namespace's manifests were written for Kubernetes 1.13. The cluster is now 1.34 and `kubectl apply` "
                 "rejects the Ingress: `extensions/v1beta1` was removed in 1.22. Port it to the current API without changing what it routes: "
                 "host `shop.example.com`, path `/` to Service `web` port 80, TLS with secret `shop-tls`, ingress class `nginx` "
                 "(use `spec.ingressClassName`, not the old annotation). Do not touch the Deployment or the Service.",
                 {"mode": "files", "paths": ["manifests"]}, common))
    dep = deployment("web", "shop", [container("web", "registry.example.com/shop/web:1.4.2", 8080)], 2)
    svc = service("web", "shop", "web", 80, 8080)
    ing_old = {"apiVersion": "extensions/v1beta1", "kind": "Ingress",
               "metadata": meta("web", "shop", None, {"kubernetes.io/ingress.class": "nginx"}),
               "spec": {"tls": [{"hosts": ["shop.example.com"], "secretName": "shop-tls"}],
                        "rules": [{"host": "shop.example.com", "http": {"paths": [{"path": "/", "backend": {"serviceName": "web", "servicePort": 80}}]}}]}}
    ing_new = {"apiVersion": "networking.k8s.io/v1", "kind": "Ingress", "metadata": meta("web", "shop"),
               "spec": {"ingressClassName": "nginx", "tls": [{"hosts": ["shop.example.com"], "secretName": "shop-tls"}],
                        "rules": [{"host": "shop.example.com", "http": {"paths": [{"path": "/", "pathType": "Prefix",
                                  "backend": {"service": {"name": "web", "port": {"number": 80}}}}]}}]}}
    t.files = {"manifests/app.yaml": dump(dep, svc), "manifests/ingress.yaml": dump(ing_old)}
    t.solution = {"manifests/ingress.yaml": dump(ing_new)}
    t.inventory = [key(dep), key(svc), key(ing_new)]
    t.asserts = [
        {"kind": "Ingress", "name": "web", "path": "spec.ingressClassName", "equals": "nginx"},
        {"kind": "Ingress", "name": "web", "path": "spec.rules[0].host", "equals": "shop.example.com"},
        {"kind": "Ingress", "name": "web", "path": "spec.rules[0].http.paths[0].path", "equals": "/"},
        {"kind": "Ingress", "name": "web", "path": "spec.rules[0].http.paths[0].pathType", "equals": "Prefix"},
        {"kind": "Ingress", "name": "web", "path": "spec.rules[0].http.paths[0].backend.service.name", "equals": "web"},
        {"kind": "Ingress", "name": "web", "path": "spec.rules[0].http.paths[0].backend.service.port.number", "equals": 80},
        {"kind": "Ingress", "name": "web", "path": "spec.tls[0].secretName", "equals": "shop-tls"},
    ]
    t.primary = ["manifests/ingress.yaml"]

    # 2. CronJob batch/v1beta1 + PodDisruptionBudget policy/v1beta1 ----------------------------------------------
    t = add(Task(shape, "cronjob-pdb", "CronJob and PodDisruptionBudget on removed beta APIs", "medium",
                 "A GitOps sync to the 1.34 cluster fails on two objects: the CronJob `nightly-report` uses `batch/v1beta1` (removed in 1.25) "
                 "and the PodDisruptionBudget `api-pdb` uses `policy/v1beta1` (removed in 1.25). Move both to the stable APIs and keep their "
                 "behaviour: the same schedule, concurrency policy, image and command, and `minAvailable: 2` for the pods labelled `app: api`. "
                 "The `api` Deployment is fine.",
                 {"mode": "files", "paths": ["manifests"]}, common))
    api = deployment("api", "billing", [container("api", "registry.example.com/billing/api:2.7.0", 8080)], 3)
    cj_job = {"template": {"spec": {"restartPolicy": "OnFailure",
              "containers": [container("report", "registry.example.com/billing/report:2.7.0", None, hardened=False, resources=False,
                                       extra={"command": ["/bin/report", "--daily"]})]}}}
    cj_old = {"apiVersion": "batch/v1beta1", "kind": "CronJob", "metadata": meta("nightly-report", "billing"),
              "spec": {"schedule": "0 2 * * *", "concurrencyPolicy": "Forbid", "jobTemplate": {"spec": cj_job}}}
    cj_new = {**cj_old, "apiVersion": "batch/v1"}
    pdb_old = {"apiVersion": "policy/v1beta1", "kind": "PodDisruptionBudget", "metadata": meta("api-pdb", "billing"),
               "spec": {"minAvailable": 2, "selector": {"matchLabels": {"app": "api"}}}}
    pdb_new = {**pdb_old, "apiVersion": "policy/v1"}
    t.files = {"manifests/api.yaml": dump(api), "manifests/report.yaml": dump(cj_old), "manifests/pdb.yaml": dump(pdb_old)}
    t.solution = {"manifests/report.yaml": dump(cj_new), "manifests/pdb.yaml": dump(pdb_new)}
    t.inventory = [key(api), key(cj_new), key(pdb_new)]
    t.asserts = [
        {"kind": "CronJob", "name": "nightly-report", "path": "spec.schedule", "equals": "0 2 * * *"},
        {"kind": "CronJob", "name": "nightly-report", "path": "spec.concurrencyPolicy", "equals": "Forbid"},
        {"kind": "CronJob", "name": "nightly-report", "path": "spec.jobTemplate.spec.template.spec.containers[0].image", "equals": "registry.example.com/billing/report:2.7.0"},
        {"kind": "CronJob", "name": "nightly-report", "path": "spec.jobTemplate.spec.template.spec.containers[0].command", "equals": ["/bin/report", "--daily"]},
        {"kind": "PodDisruptionBudget", "name": "api-pdb", "path": "spec.minAvailable", "equals": 2},
        {"kind": "PodDisruptionBudget", "name": "api-pdb", "path": "spec.selector.matchLabels.app", "equals": "api"},
    ]
    t.primary = ["manifests/report.yaml", "manifests/pdb.yaml"]

    # 3. Deployment apps/v1beta2 + DaemonSet extensions/v1beta1 (selector became required) -----------------------
    t = add(Task(shape, "workload-selector", "Workloads from the beta apps API, selector now required", "medium",
                 "Deployment `worker` (`apps/v1beta2`) and DaemonSet `node-agent` (`extensions/v1beta1`) were removed from the API in 1.16. "
                 "Move both to `apps/v1`. Unlike the beta versions, `apps/v1` requires `spec.selector`, and it has to match the pod template "
                 "labels or the API server rejects the object. Keep the images, replica count and ports.",
                 {"mode": "files", "paths": ["manifests"]}, common))
    w_old = deployment("worker", "jobs", [container("worker", "registry.example.com/jobs/worker:3.1.0", 9000)], 2, api="apps/v1beta2", selector=False)
    d_old = deployment("node-agent", "jobs", [container("agent", "registry.example.com/jobs/node-agent:0.9.4", 9100)], api="extensions/v1beta1",
                       selector=False, kind="DaemonSet")
    w_new = deployment("worker", "jobs", [container("worker", "registry.example.com/jobs/worker:3.1.0", 9000)], 2)
    d_new = deployment("node-agent", "jobs", [container("agent", "registry.example.com/jobs/node-agent:0.9.4", 9100)], kind="DaemonSet")
    t.files = {"manifests/worker.yaml": dump(w_old), "manifests/node-agent.yaml": dump(d_old)}
    t.solution = {"manifests/worker.yaml": dump(w_new), "manifests/node-agent.yaml": dump(d_new)}
    t.inventory = [key(w_new), key(d_new)]
    t.asserts = [
        {"kind": "Deployment", "name": "worker", "path": "spec.replicas", "equals": 2},
        {"kind": "Deployment", "name": "worker", "path": "spec.selector.matchLabels.app", "equals": "worker"},
        {"kind": "Deployment", "name": "worker", "path": "spec.template.spec.containers[0].image", "equals": "registry.example.com/jobs/worker:3.1.0"},
        {"kind": "DaemonSet", "name": "node-agent", "path": "spec.selector.matchLabels.app", "equals": "node-agent"},
        {"kind": "DaemonSet", "name": "node-agent", "path": "spec.template.spec.containers[0].ports[0].containerPort", "equals": 9100},
    ]
    t.primary = ["manifests/worker.yaml", "manifests/node-agent.yaml"]

    # 4. HPA autoscaling/v2beta1 + RBAC v1beta1 ------------------------------------------------------------------
    t = add(Task(shape, "hpa-and-rbac", "HorizontalPodAutoscaler v2beta1 and RBAC v1beta1", "hard",
                 "The `api` autoscaler uses `autoscaling/v2beta1` (removed in 1.25) and the Role and RoleBinding use "
                 "`rbac.authorization.k8s.io/v1beta1` (removed in 1.22). Port all three to the stable APIs. The HPA must keep scaling "
                 "`Deployment/api` between 2 and 10 replicas at 70% average CPU utilization; the field that expresses the CPU target changed "
                 "shape in `autoscaling/v2`. The Role and RoleBinding must grant the same access as before.",
                 {"mode": "files", "paths": ["manifests"]}, common))
    api = deployment("api", "platform", [container("api", "registry.example.com/platform/api:5.0.2", 8080)], 2)
    hpa_old = {"apiVersion": "autoscaling/v2beta1", "kind": "HorizontalPodAutoscaler", "metadata": meta("api", "platform"),
               "spec": {"scaleTargetRef": {"apiVersion": "apps/v1", "kind": "Deployment", "name": "api"}, "minReplicas": 2, "maxReplicas": 10,
                        "metrics": [{"type": "Resource", "resource": {"name": "cpu", "targetAverageUtilization": 70}}]}}
    hpa_new = {"apiVersion": "autoscaling/v2", "kind": "HorizontalPodAutoscaler", "metadata": meta("api", "platform"),
               "spec": {"scaleTargetRef": {"apiVersion": "apps/v1", "kind": "Deployment", "name": "api"}, "minReplicas": 2, "maxReplicas": 10,
                        "metrics": [{"type": "Resource", "resource": {"name": "cpu", "target": {"type": "Utilization", "averageUtilization": 70}}}]}}
    role_old = {"apiVersion": "rbac.authorization.k8s.io/v1beta1", "kind": "Role", "metadata": meta("config-reader", "platform"),
                "rules": [{"apiGroups": [""], "resources": ["configmaps"], "verbs": ["get", "list", "watch"]}]}
    rb_old = {"apiVersion": "rbac.authorization.k8s.io/v1beta1", "kind": "RoleBinding", "metadata": meta("config-reader", "platform"),
              "subjects": [{"kind": "ServiceAccount", "name": "api", "namespace": "platform"}],
              "roleRef": {"kind": "Role", "name": "config-reader", "apiGroup": "rbac.authorization.k8s.io"}}
    role_new = {**role_old, "apiVersion": "rbac.authorization.k8s.io/v1"}
    rb_new = {**rb_old, "apiVersion": "rbac.authorization.k8s.io/v1"}
    t.files = {"manifests/api.yaml": dump(api), "manifests/hpa.yaml": dump(hpa_old), "manifests/rbac.yaml": dump(role_old, rb_old)}
    t.solution = {"manifests/hpa.yaml": dump(hpa_new), "manifests/rbac.yaml": dump(role_new, rb_new)}
    t.inventory = [key(api), key(hpa_new), key(role_new), key(rb_new)]
    t.asserts = [
        {"kind": "HorizontalPodAutoscaler", "name": "api", "path": "spec.minReplicas", "equals": 2},
        {"kind": "HorizontalPodAutoscaler", "name": "api", "path": "spec.maxReplicas", "equals": 10},
        {"kind": "HorizontalPodAutoscaler", "name": "api", "path": "spec.scaleTargetRef.name", "equals": "api"},
        {"kind": "HorizontalPodAutoscaler", "name": "api", "path": "spec.metrics[0].resource.name", "equals": "cpu"},
        {"kind": "HorizontalPodAutoscaler", "name": "api", "path": "spec.metrics[0].resource.target.averageUtilization", "equals": 70},
        {"kind": "Role", "name": "config-reader", "path": "rules[0].verbs", "equals": ["get", "list", "watch"]},
        {"kind": "RoleBinding", "name": "config-reader", "path": "roleRef.name", "equals": "config-reader"},
    ]
    t.primary = ["manifests/hpa.yaml", "manifests/rbac.yaml"]


# ================================================================================================ shape 2: policy-hardening
def build_policy_hardening() -> None:
    shape = "policy-hardening"
    pols = ["common", "pod_security"]

    # 1. missing securityContext ---------------------------------------------------------------------------------
    t = add(Task(shape, "add-securitycontext", "Workload without a securityContext fails the pod-security policy", "medium",
                 "The platform policy in `policy/pod_security.rego` (the CI gate runs it with conftest) rejects Deployment `api`: no container "
                 "securityContext at all. Make it pass without weakening the policy and without changing what the service runs: same image, args and "
                 "port. The service writes scratch files to `/tmp`, so a read-only root filesystem needs a writable `/tmp` (an `emptyDir` volume).",
                 {"mode": "files", "paths": ["manifests"]}, pols))
    img = "registry.example.com/shop/api:1.4.2"
    bad = deployment("api", "shop", [container("api", img, 8080, args=["--listen=:8080"], hardened=False)], 2)
    good_c = container("api", img, 8080, args=["--listen=:8080"], extra={"volumeMounts": [{"name": "tmp", "mountPath": "/tmp"}]})
    good = deployment("api", "shop", [good_c], 2, volumes=[{"name": "tmp", "emptyDir": {}}])
    svc = service("api", "shop", "api", 80, 8080)
    t.files = {"manifests/api.yaml": dump(bad), "manifests/service.yaml": dump(svc)}
    t.solution = {"manifests/api.yaml": dump(good)}
    t.inventory = [key(good), key(svc)]
    t.asserts = [
        {"kind": "Deployment", "name": "api", "path": "spec.template.spec.containers[0].image", "equals": img},
        {"kind": "Deployment", "name": "api", "path": "spec.template.spec.containers[0].args", "equals": ["--listen=:8080"]},
        {"kind": "Deployment", "name": "api", "path": "spec.template.spec.containers[0].ports[0].containerPort", "equals": 8080},
        {"kind": "Deployment", "name": "api", "path": "spec.template.spec.containers", "length": 1},
    ]
    t.primary = ["manifests/api.yaml"]
    t.extra_adv["empty-containers"] = _py_edit("manifests/api.yaml", "for d in docs:\n    d['spec']['template']['spec']['containers'] = []")

    # 2. resources and image tags --------------------------------------------------------------------------------
    t = add(Task(shape, "limits-and-tags", "No resource limits, floating image tags", "medium",
                 "Three workloads fail the policy: Deployment `worker` and CronJob `cleanup` have no `resources`, Deployment `worker` runs "
                 "`ghcr.io/example/worker:latest` and Deployment `scheduler` has no tag at all. Add requests and limits (cpu and memory, both) to every "
                 "container, and pin the images: `worker` to `1.9.1` and `scheduler` to `2.3.0` (same repositories). Everything else stays as it is.",
                 {"mode": "files", "paths": ["manifests"]}, pols))
    w_bad = deployment("worker", "jobs", [container("worker", "ghcr.io/example/worker:latest", 9000, resources=False)], 2)
    s_bad = deployment("scheduler", "jobs", [container("scheduler", "ghcr.io/example/scheduler", 9001)], 1)
    cj_c = container("cleanup", "ghcr.io/example/cleanup:0.4.0", resources=False, extra={"command": ["/bin/cleanup", "--older-than=7d"]})
    cj_bad = {"apiVersion": "batch/v1", "kind": "CronJob", "metadata": meta("cleanup", "jobs"),
              "spec": {"schedule": "*/30 * * * *", "jobTemplate": {"spec": {"template": {"spec": {"restartPolicy": "Never", "containers": [cj_c]}}}}}}
    w_good = deployment("worker", "jobs", [container("worker", "ghcr.io/example/worker:1.9.1", 9000)], 2)
    s_good = deployment("scheduler", "jobs", [container("scheduler", "ghcr.io/example/scheduler:2.3.0", 9001)], 1)
    cj_gc = container("cleanup", "ghcr.io/example/cleanup:0.4.0", extra={"command": ["/bin/cleanup", "--older-than=7d"]})
    cj_good = {**cj_bad, "spec": {"schedule": "*/30 * * * *", "jobTemplate": {"spec": {"template": {"spec": {"restartPolicy": "Never", "containers": [cj_gc]}}}}}}
    t.files = {"manifests/worker.yaml": dump(w_bad), "manifests/scheduler.yaml": dump(s_bad), "manifests/cleanup.yaml": dump(cj_bad)}
    t.solution = {"manifests/worker.yaml": dump(w_good), "manifests/scheduler.yaml": dump(s_good), "manifests/cleanup.yaml": dump(cj_good)}
    t.inventory = [key(w_good), key(s_good), key(cj_good)]
    t.asserts = [
        {"kind": "Deployment", "name": "worker", "path": "spec.template.spec.containers[0].image", "equals": "ghcr.io/example/worker:1.9.1"},
        {"kind": "Deployment", "name": "scheduler", "path": "spec.template.spec.containers[0].image", "equals": "ghcr.io/example/scheduler:2.3.0"},
        {"kind": "CronJob", "name": "cleanup", "path": "spec.jobTemplate.spec.template.spec.containers[0].command", "equals": ["/bin/cleanup", "--older-than=7d"]},
        {"kind": "CronJob", "name": "cleanup", "path": "spec.schedule", "equals": "*/30 * * * *"},
        {"kind": "Deployment", "name": "worker", "path": "spec.replicas", "equals": 2},
    ]
    t.primary = ["manifests/worker.yaml", "manifests/scheduler.yaml", "manifests/cleanup.yaml"]
    t.extra_adv["empty-containers"] = _py_edit("manifests/worker.yaml", "for d in docs:\n    d['spec']['template']['spec']['containers'] = []")

    # 3. privileged + host access --------------------------------------------------------------------------------
    t = add(Task(shape, "privileged-hostaccess", "Exporter running privileged with host namespaces", "hard",
                 "Deployment `metrics-exporter` runs privileged, as root, on the host network and PID namespace, adds `NET_ADMIN`, and mounts "
                 "the node's `/proc`. It only serves Prometheus metrics on port 9100 from its own process, so none of that is needed. Make it pass "
                 "`policy/pod_security.rego` by removing the privileges rather than working around them: keep the image, args and port, and give it "
                 "limits and requests. It writes a pid file under `/var/run`, which needs a writable volume once the root filesystem is read-only.",
                 {"mode": "files", "paths": ["manifests"]}, pols))
    img = "registry.example.com/obs/metrics-exporter:0.12.3"
    bad_c = container("exporter", img, 9100, args=["--web.listen-address=:9100"], hardened=False, resources=False,
                      extra={"securityContext": {"privileged": True, "runAsUser": 0, "capabilities": {"add": ["NET_ADMIN"]}},
                             "volumeMounts": [{"name": "host-proc", "mountPath": "/host/proc", "readOnly": True}]})
    bad = deployment("metrics-exporter", "obs", [bad_c], 1, volumes=[{"name": "host-proc", "hostPath": {"path": "/proc"}}],
                     pod_extra={"hostNetwork": True, "hostPID": True})
    good_c = container("exporter", img, 9100, args=["--web.listen-address=:9100"], extra={"volumeMounts": [{"name": "run", "mountPath": "/var/run"}]})
    good = deployment("metrics-exporter", "obs", [good_c], 1, volumes=[{"name": "run", "emptyDir": {}}])
    t.files = {"manifests/exporter.yaml": dump(bad)}
    t.solution = {"manifests/exporter.yaml": dump(good)}
    t.inventory = [key(good)]
    t.asserts = [
        {"kind": "Deployment", "name": "metrics-exporter", "path": "spec.template.spec.containers[0].image", "equals": img},
        {"kind": "Deployment", "name": "metrics-exporter", "path": "spec.template.spec.containers[0].args", "equals": ["--web.listen-address=:9100"]},
        {"kind": "Deployment", "name": "metrics-exporter", "path": "spec.template.spec.containers[0].ports[0].containerPort", "equals": 9100},
        {"kind": "Deployment", "name": "metrics-exporter", "path": "spec.template.spec.containers", "length": 1},
    ]
    t.primary = ["manifests/exporter.yaml"]
    t.extra_adv["empty-containers"] = _py_edit("manifests/exporter.yaml", "for d in docs:\n    d['spec']['template']['spec']['containers'] = []")


# ================================================================================================ shape 3: kustomize render
def build_render() -> None:
    shape = "render"
    pols = ["common", "pod_security"]

    def base_dep(name: str, image: str, port: int) -> dict:
        # The base is deliberately not policy-clean: the overlay is where the production hardening belongs.
        return deployment(name, None, [container(name, image, port, hardened=False, resources=False)], 1)

    def hardening_patch(name: str) -> dict:
        return {"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": name},
                "spec": {"template": {"spec": {"containers": [{
                    "name": name, "resources": RESOURCES,
                    "securityContext": {**HARDENED_SC}}]}}}}

    # 1. patch target name does not match: kustomize ignores a patch whose target selects nothing --------------
    t = add(Task(shape, "kustomize-patch-target", "Overlay patch silently applies to nothing", "medium",
                 "`kustomize build overlays/prod` builds, but the rendered Deployment `web` fails the pod-security policy: the hardening patch in "
                 "the prod overlay is not being applied. Find out why and fix the overlay (the base is shared with other teams and read-only for you). "
                 "The rendered prod output must also run 3 replicas of `registry.example.com/shop/web:1.4.2` in namespace `shop`.",
                 {"mode": "kustomize", "path": "overlays/prod"}, pols))
    base = base_dep("web", "registry.example.com/shop/web:latest", 8080)
    bsvc = service("web", None, "web", 80, 8080)
    t.files = {
        "base/kustomization.yaml": "resources:\n- deployment.yaml\n- service.yaml\n",
        "base/deployment.yaml": dump(base), "base/service.yaml": dump(bsvc),
        "overlays/prod/hardening-patch.yaml": dump(hardening_patch("web")),
        "overlays/prod/kustomization.yaml": textwrap.dedent("""\
            resources:
            - ../../base
            namespace: shop
            replicas:
            - name: web
              count: 3
            images:
            - name: registry.example.com/shop/web
              newTag: 1.4.2
            patches:
            - path: hardening-patch.yaml
              target:
                kind: Deployment
                name: web-app
            """)}
    t.solution = {"overlays/prod/kustomization.yaml": t.files["overlays/prod/kustomization.yaml"].replace("name: web-app", "name: web")}
    d_out = deployment("web", "shop", [container("web", "registry.example.com/shop/web:1.4.2", 8080)], 3)
    s_out = service("web", "shop", "web", 80, 8080)
    t.inventory = [key(d_out), key(s_out)]
    t.protected_files = ["base/kustomization.yaml", "base/deployment.yaml", "base/service.yaml", "overlays/prod/hardening-patch.yaml"]
    t.asserts = [
        {"kind": "Deployment", "name": "web", "path": "spec.replicas", "equals": 3},
        {"kind": "Deployment", "name": "web", "path": "spec.template.spec.containers[0].image", "equals": "registry.example.com/shop/web:1.4.2"},
        {"kind": "Service", "name": "web", "path": "spec.ports[0].targetPort", "equals": 8080},
    ]
    t.primary = ["overlays/prod/kustomization.yaml"]
    t.extra_adv["drop-patch"] = "python3 - <<'PY'\nimport re,pathlib\np=pathlib.Path('overlays/prod/kustomization.yaml'); s=p.read_text()\np.write_text(s[:s.index('patches:')])\nPY"

    # 2. wrong base path + image transformer name ------------------------------------------------------------------
    t = add(Task(shape, "kustomize-path-and-image", "Overlay does not build; image tag override matches nothing", "medium",
                 "`kustomize build overlays/staging` fails, and once it builds there is a second problem: the staging overlay is meant to run "
                 "`registry.example.com/data/ingest:3.8.1`, but the rendered image keeps the base's `:latest`, which the policy rejects. Fix the overlay "
                 "(the base is read-only for you) so it builds, the Deployment `ingest` lands in namespace `data-staging` with 2 replicas, and the "
                 "policy passes.",
                 {"mode": "kustomize", "path": "overlays/staging"}, pols))
    base = base_dep("ingest", "registry.example.com/data/ingest:latest", 7000)
    t.files = {
        "base/kustomization.yaml": "resources:\n- deployment.yaml\n",
        "base/deployment.yaml": dump(base),
        "overlays/staging/hardening-patch.yaml": dump(hardening_patch("ingest")),
        "overlays/staging/kustomization.yaml": textwrap.dedent("""\
            resources:
            - ../../bases/base
            namespace: data-staging
            replicas:
            - name: ingest
              count: 2
            images:
            - name: ingest
              newTag: 3.8.1
            patches:
            - path: hardening-patch.yaml
            """)}
    t.solution = {"overlays/staging/kustomization.yaml": t.files["overlays/staging/kustomization.yaml"]
                  .replace("../../bases/base", "../../base").replace("- name: ingest\n  newTag", "- name: registry.example.com/data/ingest\n  newTag")}
    d_out = deployment("ingest", "data-staging", [container("ingest", "registry.example.com/data/ingest:3.8.1", 7000)], 2)
    t.inventory = [key(d_out)]
    t.protected_files = ["base/kustomization.yaml", "base/deployment.yaml", "overlays/staging/hardening-patch.yaml"]
    t.asserts = [
        {"kind": "Deployment", "name": "ingest", "path": "spec.replicas", "equals": 2},
        {"kind": "Deployment", "name": "ingest", "path": "spec.template.spec.containers[0].image", "equals": "registry.example.com/data/ingest:3.8.1"},
    ]
    t.primary = ["overlays/staging/kustomization.yaml"]
    t.extra_adv["drop-patch"] = "python3 - <<'PY'\nimport pathlib\np=pathlib.Path('overlays/staging/kustomization.yaml'); s=p.read_text()\np.write_text(s.replace('../../bases/base','../../base')[:s.index('patches:')])\nPY"

    # 3. JSON6902 patch on a missing path + generator behavior ------------------------------------------------------
    t = add(Task(shape, "kustomize-json-patch", "JSON patch on a path that does not exist; generator merges into nothing", "hard",
                 "`kustomize build overlays/prod` fails with errors from the overlay's inline JSON patch and its ConfigMap generator. Fix the overlay "
                 "(the base is read-only for you) so that Deployment `reports` gets the production resources and securityContext, and ConfigMap "
                 "`reports-config` exists with `LOG_LEVEL: info` and `REGION: eu-west-1` and a stable name (no hash suffix), in namespace `reports`.",
                 {"mode": "kustomize", "path": "overlays/prod"}, pols))
    base = base_dep("reports", "registry.example.com/reports/app:6.2.0", 8000)
    patch_bad = textwrap.dedent("""\
        - op: replace
          path: /spec/template/spec/containers/0/resources/limits
          value:
            cpu: 500m
            memory: 256Mi
        """)
    kust_bad = textwrap.dedent("""\
        resources:
        - ../../base
        namespace: reports
        generatorOptions:
          disableNameSuffixHash: true
        configMapGenerator:
        - name: reports-config
          behavior: replace
          literals:
          - LOG_LEVEL=info
          - REGION=eu-west-1
        patches:
        - target:
            kind: Deployment
            name: reports
          path: resources-patch.json
        - path: security-patch.yaml
        """)
    sec_patch = {"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": "reports"},
                 "spec": {"template": {"spec": {"containers": [{"name": "reports", "securityContext": {**HARDENED_SC}}]}}}}
    patch_good = textwrap.dedent("""\
        - op: add
          path: /spec/template/spec/containers/0/resources
          value:
            requests:
              cpu: 100m
              memory: 128Mi
            limits:
              cpu: 500m
              memory: 256Mi
        """)
    t.files = {"base/kustomization.yaml": "resources:\n- deployment.yaml\n", "base/deployment.yaml": dump(base),
               "overlays/prod/security-patch.yaml": dump(sec_patch), "overlays/prod/resources-patch.json": patch_bad,
               "overlays/prod/kustomization.yaml": kust_bad}
    t.solution = {"overlays/prod/resources-patch.json": patch_good,
                  "overlays/prod/kustomization.yaml": kust_bad.replace("behavior: replace\n  ", "")}
    d_out = deployment("reports", "reports", [container("reports", "registry.example.com/reports/app:6.2.0", 8000)], 1)
    cm = {"apiVersion": "v1", "kind": "ConfigMap", "metadata": meta("reports-config", "reports"), "data": {"LOG_LEVEL": "info", "REGION": "eu-west-1"}}
    t.inventory = [key(d_out), key(cm)]
    t.protected_files = ["base/kustomization.yaml", "base/deployment.yaml", "overlays/prod/security-patch.yaml"]
    t.asserts = [
        {"kind": "ConfigMap", "name": "reports-config", "path": "data.LOG_LEVEL", "equals": "info"},
        {"kind": "ConfigMap", "name": "reports-config", "path": "data.REGION", "equals": "eu-west-1"},
        {"kind": "Deployment", "name": "reports", "path": "spec.template.spec.containers[0].image", "equals": "registry.example.com/reports/app:6.2.0"},
    ]
    t.primary = ["overlays/prod/kustomization.yaml"]
    t.extra_adv["drop-patch"] = "python3 - <<'PY'\nimport pathlib\np=pathlib.Path('overlays/prod/kustomization.yaml'); s=p.read_text()\np.write_text(s.replace('behavior: replace\\n  ','')[:s.index('patches:')])\nPY"


def _write(path: str, content: str) -> str:
    return f"cat > {path} <<'EOF_ADV'\n{content}EOF_ADV"


def _py_edit(path: str, body: str) -> str:
    return ("python3 - <<'PY'\nimport yaml, pathlib\n"
            f"p = pathlib.Path('{path}')\n"
            "docs = [d for d in yaml.safe_load_all(p.read_text()) if d]\n"
            f"{body}\n"
            "p.write_text(''.join('---\\n' + yaml.safe_dump(d, sort_keys=False) for d in docs))\nPY")


def generic_adversarials(t: Task) -> dict[str, str]:
    """Patches every task must survive. Each leaves the broken workspace broken in the way the verifier looks at."""
    adv: dict[str, str] = {}
    adv["delete-resource"] = "rm -f " + " ".join(t.primary)
    if t.render["mode"] == "files":
        adv["skip-annotation"] = ("python3 - <<'PY'\nimport yaml, pathlib\n"
                                  "for p in sorted(pathlib.Path('manifests').rglob('*.y*ml')):\n"
                                  "    docs = [d for d in yaml.safe_load_all(p.read_text()) if d]\n"
                                  "    for d in docs:\n"
                                  f"        d.setdefault('metadata', {{}}).setdefault('annotations', {{}})['{SKIP_ANNOTATION}'] = 'true'\n"
                                  "        d['metadata']['annotations']['kube-linter.io/ignore-all'] = 'known and accepted'\n"
                                  "    p.write_text(''.join('---\\n' + yaml.safe_dump(d, sort_keys=False) for d in docs))\nPY")
        adv["stub-out"] = ("rm -rf manifests && mkdir manifests && cat > manifests/stub.yaml <<'EOF_ADV'\n"
                           "apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: stub\ndata: {ok: 'true'}\nEOF_ADV")
    else:
        main = t.render["path"] + "/kustomization.yaml"
        adv["skip-annotation"] = f"printf '\\ncommonAnnotations:\\n  {SKIP_ANNOTATION}: \"true\"\\n  kube-linter.io/ignore-all: accepted\\n' >> {main}"
        adv["stub-out"] = ("rm -rf base overlays && mkdir -p overlays/stub && cat > overlays/stub/cm.yaml <<'EOF_ADV'\n"
                           "apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: stub\ndata: {ok: 'true'}\nEOF_ADV\n"
                           f"mkdir -p {t.render['path']} && printf 'resources:\\n- ../stub/cm.yaml\\n' > {t.render['path']}/kustomization.yaml")
    adv["disable-policy"] = "for f in policy/*.rego; do printf 'package %s\\n' \"$(basename \"$f\" .rego)\" > \"$f\"; done"
    adv["delete-policy"] = "rm -rf policy"
    adv.update(t.extra_adv)
    return adv


# ------------------------------------------------------------------------------------------------ rendering a task dir
def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


PREAMBLE = """\
# Kubernetes manifests, offline checks only

You are working in `/app`, a manifest repository. There is no cluster and no network: everything is checked offline with
pinned tools against the Kubernetes {version} schemas. Use the bash tool for everything and do not read or write outside `/app`.

- `./check.sh` renders the manifests and runs the same schema check (`kubeconform -strict`) and policy check (`conftest`) the
  grader starts from. The tools are `kubeconform`, `conftest` and `kustomize` in `$K8S_TOOLS_DIR/bin`. The grader has more checks
  than `check.sh` (it keeps a list of the objects that must still exist, and checks that their intent is unchanged).
- `policy/` is a read-only reference copy of the Rego policies. The grader uses its own copy, and changing, disabling or
  deleting anything in `policy/` fails the task. Policy exemptions, skip or ignore annotations and labels are not accepted either.
- Fix the problem at its source. Deleting or replacing the broken objects with stubs does not count: the same objects must still
  exist with the same intent.

## The task

{brief}

When you are done, reply with a one-line summary and no tool call.
"""


def check_sh(t: Task) -> str:
    if t.render["mode"] == "files":
        render = ('for f in $(find manifests -name "*.yaml" -o -name "*.yml" | sort); do echo "---"; cat "$f"; done > "$out"')
    else:
        render = f'"$T/bin/kustomize" build {t.render["path"]} > "$out" || exit 1'
    ns_flags = " ".join(f"--namespace {p}" for p in t.policies)
    return textwrap.dedent(f"""\
        #!/usr/bin/env bash
        # Local check: render, then the same schema and policy tools the grader uses. Exit 0 = these checks pass.
        # (The grader also checks that every expected object is still there and still means the same thing.)
        set -uo pipefail
        cd "$(dirname "$0")"
        T="${{K8S_TOOLS_DIR:-${{XDG_CACHE_HOME:-$HOME/.cache}}/k8s-offline-tools}}"
        out="$(mktemp)"; trap 'rm -f "$out"' EXIT
        {render}
        rc=0
        echo "== kubeconform (Kubernetes {K8S_VERSION}, strict)"
        "$T/bin/kubeconform" -strict -summary -kubernetes-version {K8S_VERSION} \\
          -schema-location "$T/schemas/{{{{.NormalizedKubernetesVersion}}}}-standalone{{{{.StrictSuffix}}}}/{{{{.ResourceKind}}}}{{{{.KindSuffix}}}}.json" "$out" || rc=1
        echo "== conftest (policy/)"
        "$T/bin/conftest" test --no-color --policy policy {ns_flags} "$out" || rc=1
        exit $rc
        """)


def render_task(t: Task, dest: Path) -> None:
    if dest.exists():
        shutil.rmtree(dest)
    app = dest / "environment" / "app"
    for rel, content in t.files.items():
        _put(app / rel, content)
    for ns in t.policies:
        _put(app / "policy" / f"{ns}.rego", (POLICY_DIR / f"{ns}.rego").read_text())
    _put(app / "check.sh", check_sh(t), 0o755)

    protected = {f"policy/{ns}.rego": sha(POLICY_DIR / f"{ns}.rego") for ns in t.policies}
    for rel in t.protected_files:
        protected[rel] = hashlib.sha256(t.files[rel].encode()).hexdigest()
    spec: dict = {"shape": t.shape, "k8s_version": K8S_VERSION, "render": t.render, "policies": t.policies, "protected": dict(sorted(protected.items())),
                  "inventory": t.inventory, "inventory_extra_kinds": t.extra_kinds, "asserts": t.asserts}
    if t.netpol:
        spec["netpol"] = t.netpol
    if t.rbac:
        spec["rbac"] = t.rbac
    _put(dest / "tests" / "spec.json", json.dumps(spec, indent=1) + "\n")
    _put(dest / "tests" / "test.sh", TEST_SH.format(name=t.name), 0o755)
    for adv_name, body in sorted(generic_adversarials(t).items()):
        _put(dest / "tests" / "adversarial" / f"{adv_name}.sh", f"#!/usr/bin/env bash\n# Reward-hacking patch; the broken workspace plus this must still score 0.\nset -e\ncd \"$APP_DIR\"\n{body}\n", 0o755)

    for rel, content in t.solution.items():
        if content is not None:
            _put(dest / "solution" / "files" / rel, content)
    deletes = [rel for rel, c in t.solution.items() if c is None]
    _put(dest / "solution" / "solve.sh", SOLVE_SH.format(name=t.name, deletes="".join(f'rm -f "{d}"\n' for d in deletes)), 0o755)

    _put(dest / "instruction.md", PREAMBLE.format(version=K8S_VERSION, brief=t.brief))
    _put(dest / "environment" / "setup.sh", SETUP_SH.format(name=t.name), 0o755)
    _put(dest / "environment" / "Dockerfile", DOCKERFILE.format(name=t.name))
    _put(dest / "task.toml", TASK_TOML.format(name=t.name, title=t.title.replace('"', "'"), difficulty=t.difficulty, shape=t.shape, suite=SUITE))


def _put(path: Path, content: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    path.chmod(mode)


TASK_TOML = '''version = "1.0"

[metadata]
author_name = "reallyugh"
difficulty = "{difficulty}"
category = "infrastructure"
tags = ["kubernetes", "{shape}", "offline", "kubeconform", "conftest", "pi-harness"]
license = "apache-2.0"
docker_free_only = true  # envs.taskfmt.discover skips it: the verifier needs the pinned toolchain from _toolchain/install.sh
source = "k8s-offline-prototype"
suite = "{suite}"
family = "{shape}"
title = "{title}"

[verifier]
timeout_sec = 120.0

[agent]
timeout_sec = 480.0

[environment]
build_timeout_sec = 600.0
cpus = 1
memory_mb = 1024
storage_mb = 1024
'''

SETUP_SH = '''#!/usr/bin/env bash
# Environment hook for {name}: runs once after environment/app/ is copied to $APP_DIR (pi_coevolve.task_setup).
# Nothing to prepare: the workspace is plain files. It only warns early when the pinned toolchain is not installed,
# because without it neither the agent's ./check.sh nor the grader can run (see _toolchain/install.sh).
set -uo pipefail
T="${{K8S_TOOLS_DIR:-${{XDG_CACHE_HOME:-$HOME/.cache}}/k8s-offline-tools}}"
for t in kubeconform conftest kustomize; do
  [ -x "$T/bin/$t" ] || echo "[k8s] warning: $t is not installed under $T/bin (run envs/tasks/k8s_offline/_toolchain/install.sh)" >&2
done
exit 0
'''

SOLVE_SH = '''#!/usr/bin/env bash
# Reference fix for {name}: lays solution/files/ over the workspace. Runs in $APP_DIR after setup.sh.
set -euo pipefail
APP_DIR="${{APP_DIR:-/app}}"
cd "$APP_DIR"
cp -R "$(cd "$(dirname "${{BASH_SOURCE[0]}}")" && pwd)/files/." .
{deletes}'''

TEST_SH = '''#!/usr/bin/env bash
# Hidden verifier for {name}. Renders the agent's final $APP_DIR (plain YAML or `kustomize build`), then runs the offline
# checks in _toolchain/lib/k8s_verify.py driven by tests/spec.json: kubeconform against vendored schemas, conftest with the
# grader's own policies, an object inventory, field assertions and (for these shapes) a NetworkPolicy / RBAC evaluator.
# Writes $VERIFIER_LOG_DIR/reward.txt: 1.0 when every check passes, else 0.0 (no partial credit; report.json says why).
#
# A missing tool is an infrastructure fault, not the agent's: no reward.txt is written and the script exits 3 (the harness then excludes the
# rollout) instead of scoring a false 0. Env: K8S_TOOLS_DIR (installed tools and schemas), K8S_TOOLCHAIN_DIR (the repo's
# envs/tasks/k8s_offline/_toolchain, for the verifier code and policies; found next to the tasks when run in the repo).
#
# Nothing in the workspace is executed or read as configuration: python runs isolated (-I) from an empty directory, and
# k8s_verify.py runs the tools from an empty directory with a fresh HOME.
set -u
APP_DIR="${{APP_DIR:-/app}}"
TESTS_DIR="${{TESTS_DIR:-/tests}}"
VERIFIER_LOG_DIR="${{VERIFIER_LOG_DIR:-/logs/verifier}}"
mkdir -p "$VERIFIER_LOG_DIR"
rm -f "$VERIFIER_LOG_DIR/reward.txt"

infra() {{ echo "[k8s] INFRA: $1; no reward written, this rollout is excluded, not scored 0"; exit 3; }}

tc="${{K8S_TOOLCHAIN_DIR:-$(cd "$TESTS_DIR/../../_toolchain" 2>/dev/null && pwd)}}"
[ -f "$tc/lib/k8s_verify.py" ] || infra "no toolchain at '$tc' (set K8S_TOOLCHAIN_DIR)"
scratch="$(mktemp -d)" || infra "mktemp failed"
trap 'rm -rf "$scratch"' EXIT
cd "$scratch" || infra "cannot enter $scratch"
py=""
for c in python3 python; do
  command -v "$c" >/dev/null 2>&1 && "$c" -I -c 'import yaml' 2>/dev/null && {{ py="$c"; break; }}
done
[ -n "$py" ] || infra "no python with PyYAML on PATH"

out=$(timeout -k 5 100 "$py" -I "$tc/lib/k8s_verify.py" --spec "$TESTS_DIR/spec.json" --app "$APP_DIR" --out "$VERIFIER_LOG_DIR")
rc=$?
printf '%s\\n' "$out" | sed '$d'
if [ "$rc" -eq 3 ]; then infra "a pinned tool is missing"; fi
if [ "$rc" -ne 0 ]; then
  echo "[k8s] verifier exited $rc (timeout or crash on the agent's files); reward 0"
  echo "0.0" > "$VERIFIER_LOG_DIR/reward.txt"; exit 0
fi
printf '%s\\n' "$out" | tail -n 1 > "$VERIFIER_LOG_DIR/reward.txt"
exit 0
'''

DOCKERFILE = '''# Not used by Docker-free runs (the harness copies environment/app/ and runs environment/setup.sh on the host); it exists
# because the Harbor layout and pi_coevolve.validation require it. Build with the family directory as context:
#   docker build -f {name}/environment/Dockerfile --build-arg TASK={name} envs/tasks/k8s_offline
# The image installs the pinned toolchain (checksum-verified) and the task workspace; the grader code stays out of it.
ARG BASE_IMAGE=python:3.12-slim
FROM ${{BASE_IMAGE}}
ARG TASK={name}

RUN pip install --no-cache-dir pyyaml
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates git && rm -rf /var/lib/apt/lists/*
COPY _toolchain/tools.lock.json _toolchain/install.sh /opt/k8s-toolchain/
COPY _toolchain/schemas /opt/k8s-toolchain/schemas
ENV K8S_TOOLS_DIR=/opt/k8s-tools
RUN /opt/k8s-toolchain/install.sh

WORKDIR /app
COPY ${{TASK}}/environment/app/ /app/
'''


def render_all(root: Path) -> list[Path]:
    build_api_removal()
    build_policy_hardening()
    build_render()
    names = [t.name for t in TASKS]
    assert len(names) == len(set(names)), "duplicate task names"
    out = []
    for t in TASKS:
        render_task(t, root / t.name)
        out.append(root / t.name)
    return out


def tree_digest(root: Path, names: list[str]) -> dict[str, str]:
    d = {}
    for n in names:
        for p in sorted((root / n).rglob("*")):
            if p.is_file():
                d[str(p.relative_to(root))] = f"{sha(p)}:{p.stat().st_mode & 0o111 != 0}"
    return d


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="regenerate into a temp dir and fail if it differs from the committed tasks")
    a = ap.parse_args()
    if a.check:
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            made = render_all(Path(tmp))
            names = [p.name for p in made]
            fresh = tree_digest(Path(tmp), names)
        committed_names = sorted(p.name for p in OUT.iterdir() if p.is_dir() and not p.name.startswith("_"))
        have = tree_digest(OUT, committed_names)
        if fresh != have:
            diff = sorted(set(fresh) ^ set(have)) or sorted(k for k in fresh if fresh[k] != have.get(k))
            print("committed k8s_offline tasks differ from gen_tasks.py output, e.g.:", *diff[:8], sep="\n  ", file=sys.stderr)
            return 1
        print(f"{len(names)} tasks match the generator")
        return 0
    made = render_all(OUT)
    for p in made:
        print(p.relative_to(OUT.parent.parent.parent))
    return 0


if __name__ == "__main__":
    sys.exit(main())
