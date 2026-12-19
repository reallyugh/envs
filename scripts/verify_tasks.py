#!/usr/bin/env python3
"""Offline gate for Harbor-layout tasks: the reference fix must score exactly 1.0 and no change exactly 0.0.

    python scripts/verify_tasks.py                       # every Harbor task under the default roots
    python scripts/verify_tasks.py --only repo_semver    # tasks whose name contains the substring
    python scripts/verify_tasks.py --tasks-dir tasks --jobs 4

Each task runs through ``pi_coevolve.validation.validate_harbor_task`` with the local (Docker-free) backend: metadata
screen, reference solution twice (must be 1.0 both times), no-op attempt (must be 0.0) and a known-wrong canary edit
(must not score above the no-op). The exact 1.0 / 0.0 check is stricter than the validator's own "oracle above no-op"
rule, so a task whose tests pass without a fix, or only partly pass with it, fails here.

The last line printed is ``<n> tasks; <k> passed; <f> failed``. A filter that matches nothing prints ``0 tasks;`` and
exits 0; callers that require at least one task (scripts/ci/task_gate.sh) check for that line.
"""
from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from pi_coevolve.validation import REQUIRED_FILES, validate_harbor_task  # noqa: E402

DEFAULT_ROOTS = ("tasks", "envs/tasks")


def is_harbor_task(path: Path) -> bool:
    """A Harbor task has task.toml plus the environment/solution/tests files the validator needs."""
    return path.is_dir() and all((path / rel).is_file() for rel in REQUIRED_FILES)


def discover(roots: list[Path]) -> list[Path]:
    """Harbor task directories directly under each root or one family level below it (envs/tasks/<family>/<task>)."""
    found: list[Path] = []
    for root in roots:
        if not root.is_dir():
            continue
        if is_harbor_task(root):
            found.append(root)
            continue
        for child in sorted(root.iterdir()):
            if is_harbor_task(child):
                found.append(child)
            elif child.is_dir():
                found.extend(g for g in sorted(child.iterdir()) if is_harbor_task(g))
    seen: set[Path] = set()
    unique = []
    for p in found:
        r = p.resolve()
        if r not in seen:
            seen.add(r)
            unique.append(p)
    return unique


def check(task_dir: Path) -> dict:
    res = validate_harbor_task(task_dir, backend="local")
    r = res.rewards
    exact = r.get("oracle_1") == 1.0 and r.get("oracle_2") == 1.0 and r.get("noop") == 0.0
    errors = list(res.errors)
    if res.passed and not exact:
        errors.append(f"expected reference fix = 1.0 and no change = 0.0, got {r}")
    return {"task": task_dir.name, "dir": str(task_dir), "passed": res.passed and exact, "rewards": r, "errors": errors}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--tasks-dir", action="append", default=None,
                    help="task root or single task dir (repeatable; default: tasks/ and envs/tasks/)")
    ap.add_argument("--only", action="append", default=None, help="substring filter on the task name (repeatable)")
    ap.add_argument("--jobs", type=int, default=1, help="tasks checked in parallel")
    ap.add_argument("--json", action="store_true", help="print one JSON line per task")
    args = ap.parse_args(argv)

    roots = [Path(p) if Path(p).is_absolute() else REPO_ROOT / p for p in (args.tasks_dir or DEFAULT_ROOTS)]
    tasks = discover(roots)
    if args.only:
        tasks = [t for t in tasks if any(s in t.name for s in args.only)]

    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        results = list(pool.map(check, tasks))

    failed = 0
    for res in results:
        if args.json:
            print(json.dumps(res, sort_keys=True))
        else:
            mark = "PASS" if res["passed"] else "FAIL"
            print(f"{mark} {res['task']} rewards={res['rewards']}")
            for e in res["errors"]:
                print(f"     {e}")
        failed += not res["passed"]
    print(f"{len(results)} tasks; {len(results) - failed} passed; {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
