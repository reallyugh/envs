"""Set up, verify and validate tasks.

    python -m envs.runner list
    python -m envs.runner validate --family sysadmin          # oracle must pass, no-op must fail
    python -m envs.runner validate --family k8s --backend kind
    python -m envs.runner shell sysadmin/port-conflict        # broken env, drop into a shell to poke at it

Validation is the same gate the repo's Harbor tasks use (oracle_max / floor_gap):
a task is only usable for SFT or RL if its oracle passes and doing nothing fails.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path

from envs import taskfmt
from envs.sandbox import Sandbox, open_sandbox
from envs.taskfmt import Task


@dataclass
class Verdict:
    passed: bool
    reward: float
    output: str
    duration_s: float
    error: str | None = None


def prepare(task: Task, sb: Sandbox, timeout: float = 300) -> None:
    """Stage files/ and run setup.sh. Raises if setup fails (a broken task, not an agent failure)."""
    if task.layout == "harbor":
        return
    files = task.path / "files"
    if files.is_dir():
        sb.exec("mkdir -p /task", timeout=30)
        sb.put_dir(files, "/task")
    r = sb.run_script(task.path / "setup.sh", timeout=timeout)
    if r.exit_code != 0:
        raise RuntimeError(f"setup.sh failed for {task.id} (rc={r.exit_code}):\n{r.output[-3000:]}")


def verify(task: Task, sb: Sandbox) -> Verdict:
    t0 = time.monotonic()
    if task.layout == "harbor":
        sb.exec("rm -rf /tests && mkdir -p /tests /logs/verifier && rm -f /logs/verifier/reward.txt", timeout=30)
        sb.put_dir(task.path / "tests", "/tests")
        r = sb.exec("bash /tests/test.sh", timeout=task.verify_timeout_s, cwd="/app")
        reward_txt, rc = sb.read_file("/logs/verifier/reward.txt")
        sb.exec("rm -rf /tests", timeout=30)
        try:
            reward = float(reward_txt.strip()) if rc == 0 else 0.0
        except ValueError:
            reward = 0.0
        err = None if rc == 0 else "verifier wrote no reward.txt"
        return Verdict(reward >= 1.0, reward, r.output[-8000:], time.monotonic() - t0, err)
    r = sb.run_script(task.path / "verify.sh", timeout=task.verify_timeout_s)
    ok = r.exit_code == 0
    error = "verifier timed out" if r.timed_out else None
    if task.family == "k8s" and not error and r.exit_code not in (0, 1):
        error = f"verifier error (rc={r.exit_code}): {r.output[-500:]}"
    return Verdict(ok, float(ok), r.output[-8000:], time.monotonic() - t0, error)


def apply_oracle(task: Task, sb: Sandbox) -> None:
    script = task.path / ("solution/solve.sh" if task.layout == "harbor" else "solution.sh")
    r = sb.run_script(script, timeout=600)
    if r.exit_code != 0:
        raise RuntimeError(f"oracle failed for {task.id}: {r.output[-2000:]}")


@contextmanager
def _validation_sandbox(task, backend, **kw):
    with open_sandbox(task, backend, **kw) as sb:
        try:
            yield sb
        except Exception:
            if task.family == "k8s":
                # Namespace deletion starts on sandbox close. Keep diagnostics best effort.
                with suppress(Exception):
                    status = sb.exec('kubectl -n "$NS" get pods,svc,deploy --request-timeout=6s', timeout=10)
                    print(task.id, status.output[-1500:], file=sys.stderr)
            raise


def validate(task: Task, backend: str | None = None, **kw) -> dict:
    out = {"task": task.id, "noop_fails": None, "oracle_passes": None, "error": None}
    try:
        with _validation_sandbox(task, backend, **kw) as sb:
            prepare(task, sb)
            baseline = verify(task, sb)
            if baseline.error:
                raise RuntimeError(f"no-op verifier: {baseline.error}")
            out["noop_fails"] = not baseline.passed
            if baseline.passed:
                raise RuntimeError("verifier accepted the broken fixture")
        # k8s: every tempting wrong fix must be rejected and every other right fix accepted, each in a fresh namespace.
        for script in sorted([*task.path.glob("wrong*.sh"), *task.path.glob("right*.sh")]) if task.family == "k8s" else []:
            right = script.name.startswith("right")
            with _validation_sandbox(task, backend, **kw) as sb:
                prepare(task, sb)
                repair = sb.run_script(script, timeout=180)
                if repair.timed_out or repair.exit_code != 0:
                    raise RuntimeError(f"{script.name} did not apply: {repair.output[-500:]}")
                v = verify(task, sb)
                if v.error:
                    raise RuntimeError(f"{script.name} verifier: {v.error}")
                why = next((x for x in reversed(v.output.splitlines()) if x.startswith("FAIL")), "")
                out["fixes"] = {**out.get("fixes", {}), script.name: "accepted" if v.passed else f"rejected {why}".strip()}
                if v.passed != right:
                    raise RuntimeError(f"verifier {'accepted' if v.passed else 'rejected'} {script.name}: {v.output[-1500:]}")
        with _validation_sandbox(task, backend, **kw) as sb:
            prepare(task, sb)
            apply_oracle(task, sb)
            v = verify(task, sb)
            if v.error:
                raise RuntimeError(f"reference verifier: {v.error}")
            out["oracle_passes"] = v.passed
            if not v.passed:
                raise RuntimeError(f"reference repair rejected: {v.output[-1500:]}")
    except Exception as e:  # noqa: BLE001 - report, keep going
        out["error"] = f"{type(e).__name__}: {e}"[-2000:]
    out["ok"] = bool(not out["error"] and out["noop_fails"] and out["oracle_passes"])
    return out


def kube_kwargs(a: argparse.Namespace) -> dict:
    kw = {}
    if getattr(a, "kind_name", None):
        kw["kind_name"] = a.kind_name
    if getattr(a, "kubeconfig", None):
        kw["kubeconfig"] = a.kubeconfig
    if getattr(a, "context", None):
        kw["context"] = a.context
    if getattr(a, "network", None):
        kw["network"] = a.network
    return kw


def add_backend_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--backend", choices=["docker", "dind", "kind", "kubeconfig", "local"], help="override the task's backend (k8s: kind or kubeconfig)")
    p.add_argument("--kind-name", default="tb")
    p.add_argument("--kubeconfig")
    p.add_argument("--context", help="kube context, e.g. colima or k3s-default")
    p.add_argument("--network", help="docker network for the k8s toolbox (default: host; kind: kind)")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m envs.runner")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("list", "validate"):
        p = sub.add_parser(name)
        p.add_argument("--family", action="append", choices=taskfmt.FAMILIES)
        p.add_argument("--task", action="append", help="task id or slug")
        add_backend_args(p)
    p = sub.add_parser("shell")
    p.add_argument("task")
    add_backend_args(p)
    a = ap.parse_args(argv)

    tasks = taskfmt.discover()
    if a.cmd == "shell":
        (task,) = taskfmt.select(tasks, ids=[a.task])
        sb = open_sandbox(task, a.backend, **kube_kwargs(a))
        prepare(task, sb)
        print(task.render_instruction(getattr(sb, "namespace", None)))
        subprocess.call(["docker", "exec", "-it", "-w", sb.workdir, *sum((["-e", f"{k}={v}"] for k, v in sb.env.items()), []),
                         sb.container, sb.shell])
        v = verify(task, sb)
        print(("PASS" if v.passed else "FAIL") + "\n" + v.output[-2000:])
        sb.close()
        return 0

    tasks = taskfmt.select(tasks, a.family, a.task)
    if a.cmd == "list":
        for t in tasks:
            print(f"{t.id:45s} {t.backend:10s} {t.difficulty:7s} {t.title}")
        return 0
    results = []
    for t in tasks:
        r = validate(t, a.backend, **kube_kwargs(a))
        results.append(r)
        mark = "ok  " if r["ok"] else "FAIL"
        print(f"{mark} {t.id:45s} noop_fails={r['noop_fails']} oracle_passes={r['oracle_passes']}", flush=True)
        for name, said in r.get("fixes", {}).items():
            print(f"     {name}: {said[:300]}", flush=True)
        if r["error"]:
            print("     " + r["error"].replace("\n", "\n     ")[:1500], flush=True)
    print(json.dumps({"ok": sum(r["ok"] for r in results), "total": len(results)}))
    return 0 if all(r["ok"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
