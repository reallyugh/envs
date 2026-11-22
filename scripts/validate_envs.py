#!/usr/bin/env python3
"""Validate Harbor RL tasks (metadata screen + 4 OpenEnv semantic checks).

Examples:
  # Google Colab (no Docker daemon required):
  python scripts/validate_envs.py --tasks-dir tasks --backend local

  # Local machine or GCP VM with Docker:
  python scripts/validate_envs.py --tasks-dir tasks --backend docker

  # Delegate to Hugging Face OpenEnv CLI when installed:
  python scripts/validate_envs.py --tasks-dir tasks --openenv-sandbox hf-sandbox
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from pi_coevolve.validation import discover_harbor_tasks, validate_harbor_task


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--tasks-dir", type=Path, default=Path("tasks"), help="Directory containing Harbor tasks")
    p.add_argument(
        "--backend",
        choices=("local", "docker"),
        default="local",
        help="`local` works in Google Colab without Docker; `docker` builds each task Dockerfile",
    )
    p.add_argument(
        "--openenv-sandbox",
        default="",
        help="Optional: delegate to `openenv validate <task> --sandbox <backend>` (e.g. hf-sandbox)",
    )
    p.add_argument("--exclude-repos", default="", help="Comma-separated repo families to exclude")
    p.add_argument("--json-out", type=Path, default=None, help="Optional path to write JSON validation report")
    return p.parse_args()


def main() -> int:
    args = parse_args()
    tasks = discover_harbor_tasks(args.tasks_dir)
    if not tasks:
        print(f"No Harbor tasks found under {args.tasks_dir}", file=sys.stderr)
        return 2

    excluded = {r.strip() for r in args.exclude_repos.split(",") if r.strip()}
    report = []
    failures = 0

    for tdir in tasks:
        if args.openenv_sandbox:
            proc = subprocess.run(
                ["openenv", "validate", str(tdir), "--sandbox", args.openenv_sandbox],
                check=False,
            )
            ok = proc.returncode == 0
            report.append({"task_name": tdir.name, "backend": f"openenv:{args.openenv_sandbox}", "passed": ok})
            status = "PASS" if ok else "FAIL"
            print(f"[{status}] {tdir.name} (openenv validate --sandbox {args.openenv_sandbox})")
            if not ok:
                failures += 1
            continue

        res = validate_harbor_task(tdir, backend=args.backend, excluded_repos=excluded)
        report.append(res.to_dict())
        status = "PASS" if res.passed else "FAIL"
        rewards = res.rewards
        print(
            f"[{status}] {res.task_name} ({args.backend}) "
            f"oracle={rewards.get('oracle_1')} noop={rewards.get('noop')} "
            f"canary={rewards.get('canary')} replay={rewards.get('oracle_2')}"
        )
        for err in res.errors:
            print(f"       error: {err}")
        if not res.passed:
            failures += 1

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(f"\nValidated {len(tasks)} task(s): {len(tasks) - failures} passed, {failures} failed.")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
