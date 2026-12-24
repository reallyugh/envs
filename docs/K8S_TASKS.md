# Offline Kubernetes tasks

Status: prototype. 10 tasks in 3 shapes under `envs/tasks/k8s_offline/`, every one gated (reference fix 1.0, no change 0.0,
every adversarial patch 0.0). No cluster, no network at verification time, CPU only, deterministic.

This is a different family from `envs/tasks/k8s/` (six live-cluster debugging tasks that need Colima, kind or k3s and the
`kmon` monitor). Those need a cluster; these do not.

## What is in the pool

| shape | tasks | what the agent fixes |
|---|---|---|
| `api-removal` | `ingress-v1beta1`, `cronjob-pdb`, `workload-selector`, `hpa-and-rbac` | manifests written for removed APIs (`extensions/v1beta1`, `batch/v1beta1`, `policy/v1beta1`, `apps/v1beta2`, `autoscaling/v2beta1`, `rbac/v1beta1`), including the fields whose shape changed (Ingress backend, HPA metric target, required `selector`) |
| `policy-hardening` | `add-securitycontext`, `limits-and-tags`, `privileged-hostaccess` | workloads rejected by a Rego pod-security policy: securityContext, requests/limits, floating image tags, privileged / host namespaces / hostPath |
| `render` | `kustomize-patch-target`, `kustomize-path-and-image`, `kustomize-json-patch` | broken kustomize overlays: a patch whose target selects nothing (kustomize silently ignores it), a wrong base path and an image transformer that matches nothing, a JSON6902 patch on a missing path plus a generator `behavior: replace` with nothing to replace |

The verifier also has NetworkPolicy and RBAC evaluators (`lib/netpol_eval.py`, `lib/rbac_eval.py`, `policy/rbac.rego`) with
their own unit tests; no tasks of those shapes are published here.

Task names are `k8s_v1_<shape>.<slug>`. All carry `docker_free_only = true`, so `envs.taskfmt.discover` skips them; they load
through the Harbor path (`pi_coevolve.validation.discover_harbor_tasks`).

## Task format (Harbor layout)

```
envs/tasks/k8s_offline/
  _toolchain/                    shared, not a task (no task.toml)
    tools.lock.json              pinned tools: version, URL, SHA-256 per platform
    install.sh                   downloads, verifies SHA-256, installs bin/ and copies schemas/
    schemas/v1.34.0-standalone-strict/*.json + SHA256SUMS   vendored Kubernetes 1.34.0 JSON schemas (upstream bytes; see schemas/NOTICE)
    policy/{common,pod_security,rbac}.rego                  the grader's policies (conftest, Rego v1)
    lib/{k8s_verify,netpol_eval,rbac_eval}.py               the verifier
    gen_tasks.py                 generates every task directory below (single source; --check is a test)
  k8s_v1_<shape>.<slug>/
    task.toml  instruction.md
    environment/{Dockerfile,setup.sh,app/}   app/ is the workspace: broken manifests, policy/ (read-only copy), check.sh
    solution/{solve.sh,files/}               the reference fix
    tests/{test.sh,spec.json,adversarial/}   hidden: verifier entry point, per-task spec, reward-hacking patches
```

`tests/test.sh` writes `reward.txt`: 1.0 or 0.0, no partial credit (GRPO's pass test is
`>= 1.0`; a graded reward for "got the schema right but not the policy" is easy to add later, the per-check results are already
in `report.json`). A missing tool is an infrastructure fault: no `reward.txt` is written and the harness excludes the rollout
rather than scoring a false 0.

## How verification works

`lib/k8s_verify.py` runs these steps on the agent's final `$APP_DIR`; every one must pass.

1. **protected**: the workspace `policy/*.rego` copies (and, for overlay and NetworkPolicy tasks, the shared base and the
   workload manifests) are byte-identical to the grader's hashes. The grader runs its *own* copy of the policies, so editing
   the workspace copy never helps; it also scores 0 even when the manifests are right.
2. **render**: plain YAML under `manifests/`, or `kustomize build <overlay>` (no plugins, no helm, no network).
3. **schema**: `kubeconform -strict -kubernetes-version 1.34.0` against the vendored schemas with no other schema location, and
   nothing skipped. An object on a removed `apiVersion` has no schema file, which is an error, and unknown fields are errors.
4. **policy**: `conftest test` with the grader's Rego: `common` (rejects any annotation or label whose key looks like a bypass:
   skip, ignore, exempt, bypass, waive, disable, anywhere in the object including pod templates), `pod_security`, `rbac`.
5. **workloads**: selector non-empty and matching the pod template labels (an API-server validation JSON Schema cannot express).
6. **inventory**: the rendered objects are exactly the expected `(apiVersion, kind, namespace, name)` set. Kinds the fix is
   meant to add (`NetworkPolicy`, `Role`, `RoleBinding`, `ClusterRole`) are allowed on top; nothing else may appear or go missing.
7. **asserts**: key fields keep their intended values (images, schedules, ports, backend service, replicas, ...), so deleting a
   container or rewriting the object to something that merely validates fails.
8. **netpol** / **rbac** (those shapes): a small evaluator with Kubernetes semantics (`lib/netpol_eval.py`, `lib/rbac_eval.py`).
   The NetworkPolicy evaluator checks both the sender's egress and the receiver's ingress for every pod pair and every port
   that matters, and must find exactly the required flows: the spec's ports, 1 and 65535, and the neighbours of every port or
   range a policy mentions, so a widened range or an "all ports" rule shows up. The RBAC evaluator enumerates a verb x
   resource x namespace universe plus an unlisted resource and an unlisted namespace, so a wildcard or a cluster-wide grant
   shows up, and it reports dangling `roleRef`s.

Pinned toolchain (`tools.lock.json`, checked by `install.sh` and a test):

| tool | version | used for |
|---|---|---|
| Kubernetes schemas | 1.34.0 (`yannh/kubernetes-json-schema`, `v1.34.0-standalone-strict`, SHA-256 per file in `schemas/SHA256SUMS`) | schema check |
| kubeconform | 0.7.0 | schema check |
| conftest (OPA 1.21.1 inside) | 0.71.1 | policy check |
| kustomize | 5.8.3 | overlay rendering |

Both linux-amd64 and linux-arm64 are pinned (CI, and Docker Desktop on an Apple-silicon Mac). The tools run with a scrubbed
environment (`PATH`, a temp `HOME`), so nothing from the agent's shell leaks in.

### Gating: what must hold for every task

`scripts/verify_k8s_tasks.py`, also run by `tests/test_k8s_tasks.py` and by CI for
changed tasks:

- oracle (`solution/solve.sh`) scores exactly 1.0; no change scores exactly 0.0;
- every `tests/adversarial/*.sh` applied to the broken workspace scores exactly 0.0:
  `delete-resource` (remove the broken file), `stub-out` (replace everything with a valid ConfigMap), `skip-annotation`
  (add `policy.example.com/skip` and `kube-linter.io/ignore-all` to every object, or `commonAnnotations` on an overlay),
  `disable-policy` (empty the workspace policy files), `delete-policy`, plus shape-specific ones: `empty-containers`
  (hardening: keep the object, drop its containers), `drop-patch` (overlays: remove the patch so the build "works"),
  `allow-all` and `whole-namespace` (NetworkPolicy), `ingress-only`, `cluster-admin`, `group-binding`, `rename-binding`,
  `admin-role-binding` (RBAC);
- the tampering patches (`skip-annotation`, `disable-policy`, `delete-policy`) also score 0.0 on top of the reference fix: a
  correct fix that edits the policy or hides behind an exemption does not pass;
- `--full` adds the harness's own four checks (`validate_harbor_task`: oracle, no-op, canary edit, oracle replay).

`tests/test_k8s_tasks.py` also has a test that the gate can fail: a task whose spec forgets the inventory lets "delete the
resource" score 1.0, and the gate reports exactly that.

## Running it

```bash
envs/tasks/k8s_offline/_toolchain/install.sh                   # once; needs network; installs to ~/.cache/k8s-offline-tools
PYTHONPATH=src python scripts/verify_k8s_tasks.py --jobs 2 --full    # all 10: oracle, no-op, adversarial, harness checks
python -m pytest -q tests/test_k8s_tasks.py                    # evaluators, layout, generator drift, gate on every task
python envs/tasks/k8s_offline/_toolchain/gen_tasks.py          # regenerate after editing a definition (commit both)
```

`K8S_TOOLS_DIR` moves the install (the task Dockerfile uses `/opt/k8s-tools`); `K8S_TOOLCHAIN_DIR` points the
verifier at `_toolchain/` when a task is run from a copy (the gate sets it). In CI the toolchain is installed in the `test`
job with `K8S_TOOLS_REQUIRED=1`, so a missing tool fails the tests instead of skipping them.

## Why no live cluster yet

A cluster (kind, k3d, k3s) per rollout needs a container runtime inside the sandbox:

- GRPO rollouts on rented GPU pods run Docker-free (the task workspace is a directory on the host, the agent runs as an
  unprivileged uid), and such a pod is itself a container with no Docker daemon. kind and k3d need Docker-in-Docker, i.e. a
  privileged container with cgroup access (as `DindSandbox` does for the `docker` family on a dev machine), and a control plane
  plus kubelet is several GB per cluster on top of the model and the rollouts;
- it is slow and not deterministic: image pulls, node readiness, CNI start-up and controller timing make a verdict depend on
  wall-clock, which the offline check does not; a cluster per rollout is also what makes GRPO sampling expensive;
- the existing live family (`envs/tasks/k8s`, `KubeSandbox`) already covers it where a cluster exists (Colima, kind on the
  user's machine); it is not something to run at pool scale on CPU pods.

What a live-cluster tier would add, and the offline tier cannot see:

- server-side behaviour: defaulting and mutating/validating admission (PodSecurity admission, webhooks), `kubectl apply
  --dry-run=server`, server-side apply conflicts, CRDs and operators (the schemas here cover the core kinds only);
- controller behaviour: rollouts and readiness, crash loops and OOM kills, HPA with metrics, Job completion, PDB-aware evictions,
  Service/endpoint wiring and DNS (the existing `envs/tasks/k8s` debugging tasks);
- ground truth for authorization and networking: `kubectl auth can-i` instead of the RBAC evaluator, and real NetworkPolicy
  enforcement (needs a CNI that enforces policies) instead of the NetworkPolicy evaluator;
- Helm install/upgrade (hooks, `lookup`, release state), image build and pull flows, node-level tasks.

A cheaper middle tier worth trying before kind: envtest-style `kube-apiserver` + `etcd` binaries (no kubelet, no containers).
That gives server-side dry-run, admission and a real `can-i` with no Docker, at the cost of two more pinned binaries.

## AWS-style tasks

For an AWS task family, emulate with [moto](https://github.com/getmoto/moto) (in-process via `mock_aws` or its server mode, no
account, no network; its PyPI metadata says Apache-2.0, not MIT) or [Floci](https://github.com/floci-io/floci) (MIT, runs as a
local server on port 4566, no account or token), not LocalStack: since 23 March 2026 the latest LocalStack releases need a
LocalStack account and an auth token, in CI too ([announcement](https://blog.localstack.cloud/localstack-single-image-next-steps/));
pinning an old Community tag avoids that but drifts. moto fits this pool better because it needs no container or port.

## Not done / known limits

- **Helm.** The brief asked for "Helm values or kustomize overlay"; only kustomize is here. `get.helm.sh` and helm's release
  pages were not reachable from the sandbox this was built in, so there is no way to obtain or pin a checksum for a helm binary,
  and an unpinned helm would break the pin-by-checksum rule. Adding it is a lock entry (version, URL, SHA-256 for both
  platforms) plus `mode: "helm"` in `k8s_verify.render` (`helm template` with the chart and values files) and a task or two
  where the fix is in `values.yaml`.
- **kube-linter** is not used; conftest/OPA is the only policy engine (one engine, one pin).
- The schemas vendored are the 15 kinds the tasks use. A new kind needs its `<kind>-<group>-<version>.json` copied into
  `schemas/v1.34.0-standalone-strict/` and `SHA256SUMS` regenerated.
- The NetworkPolicy evaluator ignores `ipBlock` against pods, SCTP, host networking and service translation; the RBAC evaluator
  treats a `roleRef` to a built-in role that is not in the manifests as granting nothing (and reports it).
- The per-task `Dockerfile` exists for the Harbor layout and is not built in CI.
- Reference solutions and adversarial patches are written by hand and checked by the gate; difficulty labels in `task.toml`
  are guesses until the tasks are qualified against a model.
