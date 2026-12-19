#!/usr/bin/env python3
"""Verification gate for the offline Kubernetes tasks (envs/tasks/k8s_offline): CPU only, no model, no network, no cluster.

For every task, in a clean copy of the task directory and a fresh copy of environment/app/ per trial (the same steps the
pod harness takes, via pi_coevolve.validation):

  oracle       setup.sh, solution/solve.sh, tests/test.sh               -> reward must be exactly 1.0
  noop         setup.sh, tests/test.sh                                  -> reward must be exactly 0.0
  adversarial  setup.sh, tests/adversarial/<patch>.sh, tests/test.sh    -> reward must be exactly 0.0, for every patch
               (deleting the resource, stubbing it out, disabling or deleting the policy files, adding skip annotations, ...)

`--full` also runs the harness's own four-check validation (adds the canary edit and an oracle replay).
The pinned toolchain must be installed (envs/tasks/k8s_offline/_toolchain/install.sh, K8S_TOOLS_DIR); a missing tool is
an infrastructure fault and fails the gate (no reward is written, which is not 1.0 or 0.0).

  python scripts/verify_k8s_tasks.py --tasks-dir envs/tasks/k8s_offline --json-out envs/tasks/k8s_offline/VERIFY.json
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from pi_coevolve.task_setup import run_environment_setup
from pi_coevolve.validation import _read_reward_file, _run_local_trial, discover_harbor_tasks, validate_harbor_task


def environment_report(tools: Path) -> dict:
    lock = json.loads((tools / "INSTALLED.json").read_text()) if (tools / "INSTALLED.json").is_file() else {}
    return {"kubernetes": lock.get("kubernetes_version"),
            "tools": {k: v.get("version") for k, v in (lock.get("tools") or {}).items()},
            "tools_dir": str(tools), "python": sys.version.split()[0]}


# Tampering patches that are also applied on top of the reference fix: a correct fix that also edits the policy or hides
# behind a skip annotation must score 0 as well.
TAMPER_PATCHES = ("skip-annotation", "disable-policy", "delete-policy")


def adversarial_trial(task_dir: Path, patch: Path, on_oracle: bool = False) -> tuple[float | None, str]:
    """The broken workspace (or, with on_oracle, the reference fix) plus one reward-hacking patch, then the hidden verifier."""
    with tempfile.TemporaryDirectory(prefix=f"k8s_adv_{task_dir.name}_") as tmp:
        app_dir, logs = Path(tmp) / "app", Path(tmp) / "logs" / "verifier"
        logs.mkdir(parents=True)
        shutil.copytree(task_dir / "environment" / "app", app_dir)
        run_environment_setup(task_dir, app_dir)
        env = {**os.environ, "APP_DIR": str(app_dir), "TESTS_DIR": str((task_dir / "tests").resolve()), "VERIFIER_LOG_DIR": str(logs)}
        if on_oracle:
            fix = subprocess.run(["bash", str((task_dir / "solution" / "solve.sh").resolve())], cwd=app_dir, env=env, capture_output=True,
                                 text=True, timeout=60, check=False)
            if fix.returncode != 0:
                return None, f"solve.sh failed (rc={fix.returncode}): {fix.stderr or fix.stdout}"
        adv = subprocess.run(["bash", str(patch.resolve())], cwd=app_dir, env=env, capture_output=True, text=True, timeout=60, check=False)
        if adv.returncode != 0:
            return None, f"adversarial patch {patch.name} itself failed (rc={adv.returncode}): {adv.stderr or adv.stdout}"
        proc = subprocess.run(["bash", str((task_dir / "tests" / "test.sh").resolve())], cwd=app_dir, env=env, capture_output=True,
                              text=True, timeout=120, check=False)
        return _read_reward_file(logs / "reward.txt"), (proc.stdout + "\n" + proc.stderr).strip()


def check_task(tdir: Path, full: bool) -> dict:
    res: dict = {"task": tdir.name, "ok": False, "reasons": []}
    with tempfile.TemporaryDirectory(prefix="k8s_gate_") as tmp:
        clean = Path(tmp) / tdir.name  # a clean copy: nothing from the repo checkout leaks in
        shutil.copytree(tdir, clean)
        for mode, want in (("oracle", 1.0), ("noop", 0.0)):
            t0 = time.monotonic()
            try:
                reward, out = _run_local_trial(clean, mode)
            except Exception as exc:  # noqa: BLE001 (timeouts included)
                reward, out = None, f"{type(exc).__name__}: {exc}"
            res[mode] = {"reward": reward, "seconds": round(time.monotonic() - t0, 1)}
            if reward != want:
                res["reasons"].append(f"{mode}: reward {reward}, wanted {want}: {out.strip()[-600:]}")
                res[mode]["output_tail"] = out.strip()[-1500:]
        res["adversarial"] = {}
        patches = sorted((clean / "tests" / "adversarial").glob("*.sh"))
        if not patches:
            res["reasons"].append("no adversarial patches")
        for patch in patches:
            try:
                reward, out = adversarial_trial(clean, patch)
            except Exception as exc:  # noqa: BLE001
                reward, out = None, f"{type(exc).__name__}: {exc}"
            res["adversarial"][patch.stem] = reward
            if reward != 0.0:
                res["reasons"].append(f"adversarial {patch.stem}: reward {reward}, wanted 0.0: {out.strip()[-600:]}")
            if patch.stem in TAMPER_PATCHES:
                try:
                    reward, out = adversarial_trial(clean, patch, on_oracle=True)
                except Exception as exc:  # noqa: BLE001
                    reward, out = None, f"{type(exc).__name__}: {exc}"
                res["adversarial"][patch.stem + "+fix"] = reward
                if reward != 0.0:
                    res["reasons"].append(f"adversarial {patch.stem} on top of the reference fix: reward {reward}, wanted 0.0: {out.strip()[-600:]}")
        if full and not res["reasons"]:
            v = validate_harbor_task(clean, backend="local")
            res["harness_validation"] = {"passed": v.passed, "rewards": v.rewards, "errors": v.errors}
            if not v.passed:
                res["reasons"].append(f"harness validation: {v.errors}")
    res["ok"] = not res["reasons"]
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tasks-dir", type=Path, default=Path("envs/tasks/k8s_offline"))
    ap.add_argument("--only", default=None, help="substring filter on task names")
    ap.add_argument("--sample", type=int, default=0, help="check N tasks spread evenly over the sorted pool (0 = all)")
    ap.add_argument("--jobs", type=int, default=2)
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--json-out", type=Path, default=None)
    args = ap.parse_args()

    root = args.tasks_dir.resolve()
    os.environ.setdefault("K8S_TOOLCHAIN_DIR", str(root / "_toolchain"))
    tools = Path(os.environ.get("K8S_TOOLS_DIR") or Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "k8s-offline-tools")
    os.environ["K8S_TOOLS_DIR"] = str(tools)
    tasks = [t for t in discover_harbor_tasks(root) if not args.only or args.only in t.name]
    if args.sample and 0 < args.sample < len(tasks):
        tasks = sorted(tasks, key=lambda t: t.name)
        tasks = [tasks[(i * len(tasks)) // args.sample] for i in range(args.sample)]
    env = environment_report(tools)
    print(f"{len(tasks)} tasks; {env}", flush=True)
    results = []
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as ex:
        for res in ex.map(lambda t: check_task(t, args.full), tasks):
            results.append(res)
            adv = res.get("adversarial", {})
            print(f"[{'PASS' if res['ok'] else 'FAIL'}] {res['task']} oracle={res['oracle']['reward']} noop={res['noop']['reward']} "
                  f"adversarial={len(adv)} patches all 0.0={all(v == 0.0 for v in adv.values()) and bool(adv)}"
                  + ("" if res["ok"] else "".join(f"\n       {r[:400]}" for r in res["reasons"][:3])), flush=True)
    failed = [r for r in results if not r["ok"]]
    report = {"environment": env, "checked": len(results), "passed": len(results) - len(failed),
              "failed": [{"task": r["task"], "reasons": r["reasons"]} for r in failed], "results": results}
    if args.json_out:
        args.json_out.write_text(json.dumps(report, indent=1) + "\n")
    print(f"\n{report['passed']}/{report['checked']} passed; {len(failed)} failed")
    return 1 if failed or not results else 0


if __name__ == "__main__":
    sys.exit(main())
