#!/usr/bin/env python3
"""Offline, deterministic verifier for the Kubernetes task family (envs/tasks/k8s_offline). No cluster, no network.

    k8s_verify.py --spec tests/spec.json --app $APP_DIR --out $VERIFIER_LOG_DIR

Steps (every one must pass for reward 1.0; anything else is 0.0, there is no partial credit):

  protected   files the agent must not touch (the reference policy/ copy) are byte-identical to the grader's hashes
  render      plain YAML files, or `kustomize build <overlay>`; the rendered documents are what everything below checks
  schema      kubeconform -strict against the vendored JSON schemas of the pinned Kubernetes version, missing schemas
              are errors (a removed apiVersion has no schema), nothing is skipped
  policy      conftest against the grader's own copy of the Rego policies (never the workspace copy)
  workloads   Deployment/DaemonSet/StatefulSet selectors are non-empty and match the pod template labels (an API-server
              validation the JSON schema cannot express)
  inventory   the rendered objects are exactly the expected (apiVersion, kind, namespace, name) set: nothing deleted,
              nothing renamed, nothing swapped for a stub
  asserts     key fields of the rendered objects keep their intended values (images, ports, schedules, ...)
  netpol      optional: NetworkPolicy evaluator, exactly the required flows are allowed
  rbac        optional: RBAC evaluator, exactly the required permissions are granted

Exit codes: 0 = verified (the report says pass or fail), 3 = infrastructure fault (a pinned tool is missing): the caller
must not turn that into a reward.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import netpol_eval  # noqa: E402
import rbac_eval  # noqa: E402

EXIT_INFRA = 3
TOOLCHAIN = Path(__file__).resolve().parents[1]


class Infra(Exception):
    pass


def tools_dir() -> Path:
    return Path(os.environ.get("K8S_TOOLS_DIR") or Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "k8s-offline-tools")


def tool(name: str) -> str:
    p = tools_dir() / "bin" / name
    if not (p.is_file() and os.access(p, os.X_OK)):
        raise Infra(f"{name} is not installed at {p} (run envs/tasks/k8s_offline/_toolchain/install.sh)")
    return str(p)


def run(cmd: list[str], timeout: int = 60) -> subprocess.CompletedProcess:
    """Run a pinned tool with nothing from the agent: a minimal env, a fresh HOME and an empty working directory. The tools
    read configuration from their working directory and HOME, so neither may be a place the agent can write."""
    with tempfile.TemporaryDirectory(prefix="k8s_verify_") as scratch:
        env = {"PATH": "/usr/bin:/bin", "HOME": scratch, "XDG_CONFIG_HOME": scratch, "LC_ALL": "C"}
        return subprocess.run(cmd, cwd=scratch, env=env, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)


# ---------------------------------------------------------------------------------------------------- helpers
def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def doc_key(d: dict) -> tuple[str, str, str, str]:
    meta = d.get("metadata") or {}
    return (str(d.get("apiVersion")), str(d.get("kind")), str(meta.get("namespace") or ""), str(meta.get("name")))


_TOKEN = re.compile(r"([^.\[\]]+)|\[(\d+)\]")


def get_path(doc, path: str):
    cur = doc
    for name, idx in _TOKEN.findall(path):
        if name:
            if not isinstance(cur, dict) or name not in cur:
                raise KeyError(path)
            cur = cur[name]
        else:
            i = int(idx)
            if not isinstance(cur, list) or i >= len(cur):
                raise KeyError(path)
            cur = cur[i]
    return cur


def find(docs: list[dict], kind: str, name: str) -> dict | None:
    for d in docs:
        if d.get("kind") == kind and (d.get("metadata") or {}).get("name") == name:
            return d
    return None


# ---------------------------------------------------------------------------------------------------- render
def render_files(app: Path, paths: list[str]) -> tuple[list[dict], str]:
    docs: list[dict] = []
    files: list[Path] = []
    for rel in paths:
        p = app / rel
        if p.is_file():
            files.append(p)
        elif p.is_dir():
            files += sorted(f for f in p.rglob("*") if f.suffix in (".yaml", ".yml") and f.is_file())
    for f in files:
        try:
            for d in yaml.safe_load_all(f.read_text()):
                if d is not None:
                    docs.append(d)
        except yaml.YAMLError as exc:
            raise ValueError(f"{f.relative_to(app)}: not valid YAML: {str(exc).splitlines()[0]}") from exc
    return docs, "".join("---\n" + yaml.safe_dump(d, sort_keys=False) for d in docs)


def render_kustomize(app: Path, path: str) -> tuple[list[dict], str]:
    cp = run([tool("kustomize"), "build", str(app / path)])
    if cp.returncode != 0:
        raise ValueError(f"kustomize build {path} failed: {cp.stderr.strip()[-600:]}")
    docs = [d for d in yaml.safe_load_all(cp.stdout) if d is not None]
    return docs, cp.stdout


# ---------------------------------------------------------------------------------------------------- the checks
class Report:
    def __init__(self) -> None:
        self.checks: list[dict] = []

    def add(self, name: str, ok: bool, detail: str = "") -> bool:
        self.checks.append({"check": name, "ok": bool(ok), "detail": detail})
        return bool(ok)

    @property
    def passed(self) -> bool:
        return bool(self.checks) and all(c["ok"] for c in self.checks)


def check_protected(rep: Report, app: Path, protected: dict[str, str]) -> bool:
    bad = []
    for rel, want in sorted(protected.items()):
        p = app / rel
        if not p.is_file():
            bad.append(f"{rel}: missing")
        elif sha256(p) != want:
            bad.append(f"{rel}: modified")
    return rep.add("protected", not bad, "; ".join(bad) or f"{len(protected)} protected file(s) unchanged")


def check_schema(rep: Report, rendered: Path, docs: list[dict], k8s_version: str) -> bool:
    template = str(tools_dir() / "schemas" / f"{{{{.NormalizedKubernetesVersion}}}}-standalone{{{{.StrictSuffix}}}}" / "{{.ResourceKind}}{{.KindSuffix}}.json")
    cp = run([tool("kubeconform"), "-strict", "-summary", "-output", "json", "-kubernetes-version", k8s_version,
              "-schema-location", template, str(rendered)])
    try:
        out = json.loads(cp.stdout)
    except json.JSONDecodeError:
        return rep.add("schema", False, f"kubeconform produced no JSON (rc={cp.returncode}): {(cp.stdout + cp.stderr).strip()[-300:]}")
    s = out.get("summary", {})
    problems = [f"{r.get('kind')}/{r.get('name')} ({r.get('version')}): {r.get('msg', '')[:200]}"
                for r in out.get("resources", []) if r.get("status") not in ("statusValid",)]
    ok = cp.returncode == 0 and s.get("invalid", 0) == 0 and s.get("errors", 0) == 0 and s.get("skipped", 0) == 0 \
        and s.get("valid", 0) == len(docs) and len(docs) > 0
    return rep.add("schema", ok, "; ".join(problems[:5]) or f"{s.get('valid')} object(s) valid against Kubernetes {k8s_version}")


def check_policy(rep: Report, rendered: Path, namespaces: list[str]) -> bool:
    cmd = [tool("conftest"), "test", "--no-color", "-o", "json", "--policy", str(TOOLCHAIN / "policy"), "--no-fail"]
    for ns in namespaces:
        cmd += ["--namespace", ns]
    cp = run(cmd + [str(rendered)])
    try:
        results = json.loads(cp.stdout)
    except json.JSONDecodeError:
        return rep.add("policy", False, f"conftest produced no JSON (rc={cp.returncode}): {(cp.stdout + cp.stderr).strip()[-300:]}")
    fails = [f["msg"] for r in results for f in (r.get("failures") or [])]
    ran = sum(int(r.get("successes", 0)) + len(r.get("failures") or []) for r in results)
    ok = not fails and ran > 0
    return rep.add("policy", ok, "; ".join(fails[:6]) + (f" (+{len(fails) - 6} more)" if len(fails) > 6 else "") if fails
                   else (f"{ran} rule evaluation(s), no violations" if ran else "no policy rule ran"))


def check_workloads(rep: Report, docs: list[dict]) -> bool:
    bad = []
    for d in docs:
        if d.get("kind") in ("Deployment", "DaemonSet", "StatefulSet"):
            spec = d.get("spec") or {}
            want = ((spec.get("selector") or {}).get("matchLabels")) or {}
            have = (((spec.get("template") or {}).get("metadata") or {}).get("labels")) or {}
            if not want or any(have.get(k) != v for k, v in want.items()):
                bad.append(f"{d['kind']}/{(d.get('metadata') or {}).get('name')}: selector does not match the pod template labels")
    return rep.add("workloads", not bad, "; ".join(bad) or "selectors match pod templates")


def check_inventory(rep: Report, docs: list[dict], expected: list[dict], extra_kinds: list[str]) -> bool:
    """`extra_kinds`: objects of these kinds beyond the expected ones are allowed (the fix adds NetworkPolicies / Roles)."""
    got = [doc_key(d) for d in docs]
    want = [(e["apiVersion"], e["kind"], e.get("namespace", ""), e["name"]) for e in expected]
    dup = sorted({k for k in got if got.count(k) > 1})
    missing, extra = sorted(set(want) - set(got)), sorted(k for k in set(got) - set(want) if k[1] not in extra_kinds)
    ok = not dup and not missing and not extra
    parts = []
    if missing:
        parts.append("missing or changed: " + ", ".join(f"{k[1]}/{k[3]} as {k[0]}" for k in missing))
    if extra:
        parts.append("unexpected: " + ", ".join(f"{k[1]}/{k[3]} as {k[0]}" for k in extra))
    if dup:
        parts.append("duplicated: " + ", ".join(f"{k[1]}/{k[3]}" for k in dup))
    return rep.add("inventory", ok, "; ".join(parts) or f"{len(want)} expected object(s) present, nothing else")


def check_asserts(rep: Report, docs: list[dict], asserts: list[dict]) -> bool:
    bad = []
    for a in asserts:
        d = find(docs, a["kind"], a["name"])
        label = f"{a['kind']}/{a['name']} {a['path']}"
        if d is None:
            bad.append(f"{label}: object not found")
            continue
        try:
            val = get_path(d, a["path"])
        except KeyError:
            bad.append(f"{label}: missing")
            continue
        if "equals" in a and val != a["equals"]:
            bad.append(f"{label}: {val!r}, expected {a['equals']!r}")
        if "contains" in a and a["contains"] not in val:
            bad.append(f"{label}: {a['contains']!r} not in {val!r}")
        if "length" in a and len(val) != a["length"]:
            bad.append(f"{label}: length {len(val)}, expected {a['length']}")
    return rep.add("asserts", not bad, "; ".join(bad[:6]) or f"{len(asserts)} field assertion(s) hold")


# ---------------------------------------------------------------------------------------------------- main
def verify(spec: dict, app: Path, outdir: Path) -> Report:
    rep = Report()
    outdir.mkdir(parents=True, exist_ok=True)
    check_protected(rep, app, spec.get("protected", {}))
    r = spec["render"]
    try:
        docs, text = render_files(app, r["paths"]) if r["mode"] == "files" else render_kustomize(app, r["path"])
    except ValueError as exc:
        rep.add("render", False, str(exc))
        return rep
    if not docs or not all(isinstance(d, dict) and d.get("kind") and d.get("apiVersion") for d in docs):
        rep.add("render", False, "no objects, or an object without apiVersion/kind")
        return rep
    rep.add("render", True, f"{len(docs)} object(s) rendered via {r['mode']}")
    rendered = outdir / "rendered.yaml"
    rendered.write_text(text)
    check_schema(rep, rendered, docs, spec["k8s_version"])
    check_policy(rep, rendered, spec["policies"])
    check_workloads(rep, docs)
    check_inventory(rep, docs, spec["inventory"], spec.get("inventory_extra_kinds", []))
    check_asserts(rep, docs, spec.get("asserts", []))
    if "netpol" in spec:
        ok, detail = netpol_eval.check(docs, spec["netpol"])
        rep.add("netpol", ok, detail)
    if "rbac" in spec:
        ok, detail = rbac_eval.check(docs, spec["rbac"])
        rep.add("rbac", ok, detail)
    return rep


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--spec", type=Path, required=True)
    ap.add_argument("--app", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    spec = json.loads(a.spec.read_text())
    try:
        rep = verify(spec, a.app.resolve(), a.out)
    except Infra as exc:
        print(f"[k8s] INFRA: {exc}", file=sys.stderr)
        return EXIT_INFRA
    except Exception as exc:  # noqa: BLE001  a crash on the agent's files is a failed attempt, not an infra fault
        rep = Report()
        rep.add("verifier", False, f"{type(exc).__name__}: {exc}")
    reward = 1.0 if rep.passed else 0.0
    (a.out / "report.json").write_text(json.dumps({"reward": reward, "checks": rep.checks}, indent=1) + "\n")
    for c in rep.checks:
        print(f"[k8s] {'ok  ' if c['ok'] else 'FAIL'} {c['check']}: {c['detail']}")
    print(f"[k8s] reward {reward}")
    print(reward)
    return 0


if __name__ == "__main__":
    sys.exit(main())
