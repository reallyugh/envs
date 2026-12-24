"""Offline Kubernetes tasks (envs/tasks/k8s_offline): toolchain lock, evaluators, task layout, and the gate on every task.

The evaluator and layout tests need nothing installed. The gate tests run the pinned kubeconform / conftest / kustomize and
are skipped when they are not installed (K8S_TOOLS_DIR, default ~/.cache/k8s-offline-tools); CI installs them and sets
K8S_TOOLS_REQUIRED=1 so that a missing tool fails the run instead of skipping it.
"""

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
K8S = ROOT / "envs" / "tasks" / "k8s_offline"
TC = K8S / "_toolchain"
sys.path.insert(0, str(TC / "lib"))

import netpol_eval  # noqa: E402
import rbac_eval  # noqa: E402

TASKS = sorted(p for p in K8S.iterdir() if p.is_dir() and not p.name.startswith("_"))
TOOLS = Path(os.environ.get("K8S_TOOLS_DIR") or Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "k8s-offline-tools")
HAVE_TOOLS = all((TOOLS / "bin" / t).is_file() for t in ("kubeconform", "conftest", "kustomize")) and (TOOLS / "schemas").is_dir()
REQUIRED = os.environ.get("K8S_TOOLS_REQUIRED") == "1"
needs_tools = pytest.mark.skipif(not HAVE_TOOLS and not REQUIRED, reason=f"pinned k8s tools not installed under {TOOLS}")


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_tools_are_installed_when_required():
    assert HAVE_TOOLS or not REQUIRED, f"K8S_TOOLS_REQUIRED=1 but the toolchain is missing under {TOOLS}"


# ----------------------------------------------------------------------------------------------- toolchain lock
def test_lock_pins_every_tool_by_version_and_checksum():
    lock = json.loads((TC / "tools.lock.json").read_text())
    assert lock["kubernetes_version"] == "1.34.0"
    assert set(lock["tools"]) == {"kubeconform", "conftest", "kustomize"}
    for name, tool in lock["tools"].items():
        assert tool["version"].count(".") == 2, name
        assert set(tool["platforms"]) == {"linux-amd64", "linux-arm64"}, name
        for plat, p in tool["platforms"].items():
            assert len(p["sha256"]) == 64 and set(p["sha256"]) <= set("0123456789abcdef"), (name, plat)
            assert p["url"].startswith("https://github.com/") and tool["version"] in p["url"], (name, plat)
    assert len({p["sha256"] for t in lock["tools"].values() for p in t["platforms"].values()}) == 6


def test_vendored_schemas_match_their_recorded_checksums():
    sums = (TC / "schemas" / "SHA256SUMS").read_text().split("\n")
    files = [l.split("  ") for l in sums if l.strip()]
    assert len(files) >= 15
    for digest, name in files:
        got = hashlib.sha256((TC / "schemas" / "v1.34.0-standalone-strict" / name).read_bytes()).hexdigest()
        assert got == digest, name
    on_disk = {p.name for p in (TC / "schemas" / "v1.34.0-standalone-strict").glob("*.json")}
    assert on_disk == {name for _, name in files}


def test_install_script_refuses_a_checksum_mismatch():
    text = (TC / "install.sh").read_text()
    assert "CHECKSUM MISMATCH" in text and "sha256sum" in text and "exit 1" in text
    assert subprocess.run(["bash", "-n", str(TC / "install.sh")]).returncode == 0


# ----------------------------------------------------------------------------------------------- layout
def test_pool_size_and_shapes():
    assert len(TASKS) == 10
    shapes = {}
    for t in TASKS:
        shapes.setdefault(json.loads((t / "tests" / "spec.json").read_text())["shape"], []).append(t.name)
    assert set(shapes) == {"api-removal", "policy-hardening", "render"}
    assert all(len(v) >= 2 for v in shapes.values())


@pytest.mark.parametrize("task", TASKS, ids=lambda p: p.name)
def test_task_layout(task):
    for rel in ("task.toml", "instruction.md", "environment/Dockerfile", "environment/setup.sh", "solution/solve.sh", "tests/test.sh",
                "tests/spec.json", "environment/app/check.sh"):
        assert (task / rel).is_file(), rel
    meta = tomllib.loads((task / "task.toml").read_text())
    assert meta["metadata"]["docker_free_only"] is True and meta["metadata"]["license"] == "apache-2.0"
    assert (task / "environment" / "app" / "policy").is_dir() and list((task / "environment" / "app" / "policy").glob("*.rego"))
    names = {p.stem for p in (task / "tests" / "adversarial").glob("*.sh")}
    assert {"delete-resource", "skip-annotation", "disable-policy", "stub-out"} <= names, names
    spec = json.loads((task / "tests" / "spec.json").read_text())
    assert spec["k8s_version"] == "1.34.0" and spec["inventory"] and spec["protected"]
    for rel, digest in spec["protected"].items():
        assert hashlib.sha256((task / "environment" / "app" / rel).read_bytes()).hexdigest() == digest, rel
    # the workspace policy copy is the grader's policy, byte for byte
    for rego in (task / "environment" / "app" / "policy").glob("*.rego"):
        assert rego.read_bytes() == (TC / "policy" / rego.name).read_bytes()
    # nothing the agent sees names the verifier, the solution or the adversarial patches
    visible = "\n".join(p.read_text() for p in (task / "environment" / "app").rglob("*") if p.is_file()) + (task / "instruction.md").read_text()
    for secret in ("solve.sh", "adversarial", "spec.json", "k8s_verify", "solution/"):
        assert secret not in visible, secret


def test_committed_tasks_match_the_generator():
    r = subprocess.run([sys.executable, str(TC / "gen_tasks.py"), "--check"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


# ----------------------------------------------------------------------------------------------- NetworkPolicy evaluator
def np(name, ns, pod_sel, types, ingress=None, egress=None):
    spec = {"podSelector": pod_sel, "policyTypes": types}
    if ingress is not None:
        spec["ingress"] = ingress
    if egress is not None:
        spec["egress"] = egress
    return {"kind": "NetworkPolicy", "metadata": {"name": name, "namespace": ns}, "spec": spec}


PODS = [{"name": "fe", "namespace": "a", "labels": {"app": "fe"}}, {"name": "api", "namespace": "a", "labels": {"app": "api"}, "ports": {"http": 8080}},
        {"name": "db", "namespace": "a", "labels": {"app": "db"}}, {"name": "mon", "namespace": "m", "labels": {"app": "mon"}}]
NS = {"a": {}, "m": {"team": "x"}}


def flows(policies, ports=(8080, 5432)):
    return netpol_eval.allowed_flows(policies, NS, PODS, list(ports), default_ns="a")


def test_netpol_no_policy_means_everything_is_allowed():
    assert len(flows([])) == 4 * 3 * 2


def test_netpol_default_deny_blocks_everything_and_needs_both_directions():
    deny = np("deny", "a", {}, ["Ingress", "Egress"])
    assert flows([deny]) == set()
    ingress = np("i", "a", {"matchLabels": {"app": "api"}}, ["Ingress"], [{"from": [{"podSelector": {"matchLabels": {"app": "fe"}}}], "ports": [{"port": 8080}]}])
    assert flows([deny, ingress]) == set()   # the sender's egress is still denied
    egress = np("e", "a", {"matchLabels": {"app": "fe"}}, ["Egress"], None, [{"to": [{"podSelector": {"matchLabels": {"app": "api"}}}], "ports": [{"port": 8080}]}])
    assert flows([deny, ingress, egress]) == {("a/fe", "a/api", 8080)}


def test_netpol_namespace_and_pod_selector_in_one_peer_is_an_and():
    deny = np("deny", "a", {}, ["Ingress"])
    ns_sel = {"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "m"}}}
    pod_sel = {"podSelector": {"matchLabels": {"app": "mon"}}}
    both = np("both", "a", {"matchLabels": {"app": "api"}}, ["Ingress"], [{"from": [{**ns_sel, **pod_sel}]}])
    either = np("either", "a", {"matchLabels": {"app": "api"}}, ["Ingress"], [{"from": [ns_sel, pod_sel]}])
    into_api = lambda p: {f[0] for f in flows([deny, p]) if f[1] == "a/api"}  # noqa: E731
    assert into_api(both) == {"m/mon"}
    assert into_api(either) == {"m/mon"}  # the namespace has only one pod here...
    pods = PODS + [{"name": "graf", "namespace": "m", "labels": {"app": "graf"}}]
    got = netpol_eval.allowed_flows([deny, both], NS, pods, [8080], default_ns="a")
    assert {f[0] for f in got if f[1] == "a/api"} == {"m/mon"}
    got = netpol_eval.allowed_flows([deny, either], NS, pods, [8080], default_ns="a")
    assert {f[0] for f in got if f[1] == "a/api"} == {"m/mon", "m/graf"}   # OR: every pod of ns m (the app=mon pod selector alone only looks in ns a)


def test_netpol_named_ports_ports_ranges_and_empty_rules():
    deny = np("deny", "a", {}, ["Ingress"])
    named = np("n", "a", {"matchLabels": {"app": "api"}}, ["Ingress"], [{"ports": [{"port": "http"}]}])
    assert {f[2] for f in flows([deny, named], ports=(80, 8080)) if f[1] == "a/api"} == {8080}
    rng = np("r", "a", {"matchLabels": {"app": "db"}}, ["Ingress"], [{"ports": [{"port": 5000, "endPort": 6000}]}])
    assert {f[2] for f in flows([deny, rng], ports=(4999, 5432, 6001)) if f[1] == "a/db"} == {5432}
    open_ = np("o", "a", {"matchLabels": {"app": "db"}}, ["Ingress"], [{}])
    assert {f[0] for f in flows([deny, open_]) if f[1] == "a/db"} == {"a/fe", "a/api", "m/mon"}
    into_a = lambda fl: {f for f in fl if f[1].startswith("a/")}  # noqa: E731  (policies in ns a do not select pods of ns m)
    assert into_a(flows([np("none", "a", {}, ["Ingress"], [])])) == set()
    ipb = np("ip", "a", {}, ["Ingress"], [{"from": [{"ipBlock": {"cidr": "0.0.0.0/0"}}]}])
    assert into_a(flows([ipb])) == set()   # ipBlock never matches a pod here


def test_netpol_match_expressions_and_default_policy_types():
    e = np("e", "a", {"matchExpressions": [{"key": "app", "operator": "In", "values": ["api", "db"]}]}, ["Ingress"], [])
    got = flows([e])
    assert got and all(f[1] not in ("a/api", "a/db") for f in got)   # api and db are selected (and have no rules); fe and mon are open
    # policyTypes omitted: Ingress, plus Egress when there is an egress section
    implicit = {"kind": "NetworkPolicy", "metadata": {"name": "i", "namespace": "a"}, "spec": {"podSelector": {}, "egress": [{}]}}
    assert netpol_eval._policy_types(implicit["spec"]) == {"Ingress", "Egress"}


def test_netpol_probe_ports_catch_ranges_the_spec_never_listed():
    spec = {"namespaces": NS, "default_namespace": "a", "ports": [8080], "pods": PODS, "expected_allowed": [["a/fe", "a/api", 8080]]}
    deny = np("deny", "a", {}, ["Ingress", "Egress"])
    wide_in = np("i", "a", {"matchLabels": {"app": "api"}}, ["Ingress"], [{"from": [{"podSelector": {"matchLabels": {"app": "fe"}}}], "ports": [{"port": 8000, "endPort": 8100}]}])
    out = np("o", "a", {"matchLabels": {"app": "fe"}}, ["Egress"], None, [{"to": [{"podSelector": {"matchLabels": {"app": "api"}}}], "ports": [{"port": 8000, "endPort": 8100}]}])
    ok, detail = netpol_eval.check([deny, wide_in, out], spec)
    assert not ok and "must be denied" in detail
    tight_in = np("i", "a", {"matchLabels": {"app": "api"}}, ["Ingress"], [{"from": [{"podSelector": {"matchLabels": {"app": "fe"}}}], "ports": [{"port": 8080}]}])
    tight_out = np("o", "a", {"matchLabels": {"app": "fe"}}, ["Egress"], None, [{"to": [{"podSelector": {"matchLabels": {"app": "api"}}}], "ports": [{"port": 8080}]}])
    assert netpol_eval.check([deny, tight_in, tight_out], spec)[0]


# ----------------------------------------------------------------------------------------------- RBAC evaluator
def rbac_docs():
    return [
        {"kind": "Role", "metadata": {"name": "r", "namespace": "ops"}, "rules": [{"apiGroups": [""], "resources": ["pods", "pods/log"], "verbs": ["get", "list"]}]},
        {"kind": "RoleBinding", "metadata": {"name": "b", "namespace": "ops"}, "roleRef": {"kind": "Role", "name": "r"},
         "subjects": [{"kind": "ServiceAccount", "name": "sa", "namespace": "ops"}]},
    ]


def test_rbac_role_binding_is_namespaced_and_exact():
    a = rbac_eval.Authorizer(rbac_docs())
    who = "ServiceAccount:ops/sa"
    assert a.can(who, "get", "", "pods", "ops") and a.can(who, "list", "", "pods/log", "ops")
    assert not a.can(who, "delete", "", "pods", "ops") and not a.can(who, "get", "", "pods", "prod") and not a.can(who, "get", "", "pods", None)
    assert not a.can(who, "get", "", "secrets", "ops") and not a.can("ServiceAccount:ops/other", "get", "", "pods", "ops")


def test_rbac_cluster_role_binding_grants_everywhere_and_a_rolebinding_to_a_clusterrole_only_locally():
    docs = [{"kind": "ClusterRole", "metadata": {"name": "view"}, "rules": [{"apiGroups": [""], "resources": ["pods"], "verbs": ["get"]}]},
            {"kind": "ClusterRoleBinding", "metadata": {"name": "all"}, "roleRef": {"kind": "ClusterRole", "name": "view"},
             "subjects": [{"kind": "ServiceAccount", "name": "sa", "namespace": "ops"}]},
            {"kind": "RoleBinding", "metadata": {"name": "local", "namespace": "ops"}, "roleRef": {"kind": "ClusterRole", "name": "view"},
             "subjects": [{"kind": "ServiceAccount", "name": "loc", "namespace": "ops"}]}]
    a = rbac_eval.Authorizer(docs)
    assert a.can("ServiceAccount:ops/sa", "get", "", "pods", "anywhere") and a.can("ServiceAccount:ops/sa", "get", "", "pods", None)
    assert a.can("ServiceAccount:ops/loc", "get", "", "pods", "ops") and not a.can("ServiceAccount:ops/loc", "get", "", "pods", "prod")


def test_rbac_wildcards_groups_dangling_refs_and_resource_names():
    docs = [{"kind": "Role", "metadata": {"name": "w", "namespace": "ops"}, "rules": [{"apiGroups": ["*"], "resources": ["*"], "verbs": ["*"]}]},
            {"kind": "RoleBinding", "metadata": {"name": "g", "namespace": "ops"}, "roleRef": {"kind": "Role", "name": "w"},
             "subjects": [{"kind": "Group", "name": "system:serviceaccounts:ops"}]},
            {"kind": "RoleBinding", "metadata": {"name": "d", "namespace": "ops"}, "roleRef": {"kind": "ClusterRole", "name": "cluster-admin"},
             "subjects": [{"kind": "ServiceAccount", "name": "sa", "namespace": "ops"}]},
            {"kind": "Role", "metadata": {"name": "named", "namespace": "ops"}, "rules": [{"apiGroups": [""], "resources": ["secrets"], "verbs": ["get"], "resourceNames": ["x"]}]}]
    a = rbac_eval.Authorizer(docs)
    assert a.can("ServiceAccount:ops/sa", "delete", "apps", "deployments", "ops")   # via the group
    assert not a.can("ServiceAccount:other/sa", "get", "", "pods", "ops")
    assert a.dangling_roleRefs() == ["RoleBinding/d -> ClusterRole/cluster-admin"]
    named = rbac_eval.Authorizer([docs[3], {"kind": "RoleBinding", "metadata": {"name": "n", "namespace": "ops"}, "roleRef": {"kind": "Role", "name": "named"},
                                            "subjects": [{"kind": "ServiceAccount", "name": "sa", "namespace": "ops"}]}])
    assert not named.can("ServiceAccount:ops/sa", "get", "", "secrets", "ops") and named.can("ServiceAccount:ops/sa", "get", "", "secrets", "ops", "x")


def test_rbac_check_verifies_the_whole_universe_including_unlisted_resources():
    spec = {"subject": "ServiceAccount:ops/sa", "allow": [["get", "", "pods", "ops"], ["list", "", "pods", "ops"], ["get", "", "pods/log", "ops"], ["list", "", "pods/log", "ops"]],
            "universe": {"verbs": ["get", "list", "delete"], "resources": [["", "pods"], ["", "pods/log"], ["", "secrets"]], "namespaces": ["ops", "prod", None]}}
    ok, detail = rbac_eval.check(rbac_docs(), spec)
    assert ok, detail
    wild = [{"kind": "Role", "metadata": {"name": "r", "namespace": "ops"}, "rules": [{"apiGroups": ["*"], "resources": ["*"], "verbs": ["get", "list"]}]}, rbac_docs()[1]]
    ok, detail = rbac_eval.check(wild, spec)
    assert not ok and "beyond least privilege" in detail
    ok, detail = rbac_eval.check(rbac_docs()[:1], spec)
    assert not ok and "missing permissions" in detail


# ----------------------------------------------------------------------------------------------- tools and the gate
@needs_tools
def test_verifier_without_tools_is_an_infra_fault_not_a_zero(tmp_path):
    task = next(t for t in TASKS if "ingress" in t.name)
    app, logs = tmp_path / "app", tmp_path / "logs"
    shutil.copytree(task / "environment" / "app", app)
    env = {**os.environ, "APP_DIR": str(app), "TESTS_DIR": str(task / "tests"), "VERIFIER_LOG_DIR": str(logs), "K8S_TOOLS_DIR": str(tmp_path / "nope")}
    r = subprocess.run(["bash", str(task / "tests" / "test.sh")], env=env, capture_output=True, text=True)
    assert r.returncode == 3 and "INFRA" in r.stdout + r.stderr   # 3 = the runner records an infra error
    assert not (logs / "reward.txt").exists()   # the harness excludes the rollout instead of scoring 0


@needs_tools
def test_policy_has_no_exemption_path(tmp_path):
    """The grader's policy rejects bypass markers wherever they sit in an object, including pod templates."""
    import yaml
    doc = {"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": "x"},
           "spec": {"selector": {"matchLabels": {"a": "b"}}, "template": {"metadata": {"labels": {"a": "b"}, "annotations": {"checkov.io/skip1": "CKV_K8S_1"}},
                                                                            "spec": {"containers": [{"name": "c", "image": "r/c:1"}]}}}}
    f = tmp_path / "probe.yaml"
    f.write_text(yaml.safe_dump(doc))
    r = subprocess.run([str(TOOLS / "bin" / "conftest"), "test", "--no-color", "-o", "json", "--no-fail", "--policy", str(TC / "policy"), "--namespace", "common", str(f)],
                       capture_output=True, text=True)
    fails = [x["msg"] for res in json.loads(r.stdout) for x in res.get("failures") or []]
    assert any("looks like a policy bypass" in m for m in fails), fails


@pytest.fixture(scope="module")
def gate():
    mod = _load(ROOT / "scripts" / "verify_k8s_tasks.py", "verify_k8s_tasks")
    os.environ["K8S_TOOLS_DIR"] = str(TOOLS)
    os.environ["K8S_TOOLCHAIN_DIR"] = str(TC)
    return mod


@needs_tools
@pytest.mark.parametrize("task", TASKS, ids=lambda p: p.name)
def test_gate_reference_fix_is_1_noop_is_0_and_every_adversarial_patch_is_0(gate, task):
    res = gate.check_task(task, full=False)
    assert res["ok"], res["reasons"]
    assert res["oracle"]["reward"] == 1.0 and res["noop"]["reward"] == 0.0
    assert len(res["adversarial"]) >= 8 and all(v == 0.0 for v in res["adversarial"].values()), res["adversarial"]


@needs_tools
def test_gate_catches_a_task_whose_verifier_is_too_lenient(gate, tmp_path):
    """A task whose spec forgets the object inventory lets 'delete the resource' score 1.0; the gate must say so."""
    task = next(t for t in TASKS if "ingress" in t.name)
    broken = tmp_path / task.name
    shutil.copytree(task, broken)
    spec = json.loads((broken / "tests" / "spec.json").read_text())
    spec["inventory"], spec["asserts"], spec["inventory_extra_kinds"] = [], [], ["Deployment", "Service", "Ingress"]
    (broken / "tests" / "spec.json").write_text(json.dumps(spec))
    res = gate.check_task(broken, full=False)
    assert not res["ok"] and res["oracle"]["reward"] == 1.0 and res["noop"]["reward"] == 0.0
    assert res["adversarial"]["delete-resource"] == 1.0
    assert any(r.startswith("adversarial delete-resource") for r in res["reasons"]), res["reasons"]
