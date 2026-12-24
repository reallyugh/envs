#!/usr/bin/env python3
"""Keep every pytest/Node.js-graded task on the shared hidden verifier (envs/tasks/_shared/).

A task directory must be self-contained (only its tests/ directory is uploaded to the grader), so each task carries a
byte-identical copy of the shared verifier next to a three-line tests/test.sh that sets EXPECTED_TESTS. This script
writes those files; `--check` (run by CI via tests/test_task_verifiers.py) fails when a copy drifts, a test.sh is not
the standard wrapper, or a stray tests/pytest.ini / tests/conftest.py is present (the shared verifier ignores both, so
they would only mislead).

  python scripts/sync_task_verifiers.py            # rewrite the copies and wrappers (keeps each task's EXPECTED_TESTS)
  python scripts/sync_task_verifiers.py --check    # CI: exit 1 and list what is out of date
  python scripts/sync_task_verifiers.py --count-missing   # first migration of a task: count the tests its oracle passes

Task roots: envs/tasks/{swe,devsecops,kubernetes,ops} and the repo-root tasks/. A task is pytest-graded when tests/test_outputs.py exists and
Node.js-graded when tests/run_tests.js exists.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TASKS = REPO / "envs" / "tasks"
SHARED = TASKS / "_shared"
ROOTS = (TASKS / "swe", TASKS / "devsecops", TASKS / "kubernetes", TASKS / "ops", REPO / "tasks")

WRAPPER = """#!/usr/bin/env bash
# Hidden verifier: the shared isolated grader in {helper} (a copy of envs/tasks/_shared/{helper}; edit that file and
# run scripts/sync_task_verifiers.py). Reward 1 only if exactly EXPECTED_TESTS tests pass; exit 3 and no reward when
# the grader itself is broken.
EXPECTED_TESTS={n} exec bash "$(dirname "${{BASH_SOURCE[0]}}")/{helper}"
"""
_N = re.compile(r"^EXPECTED_TESTS=(\d+)\b", re.M)


def task_dirs() -> list[Path]:
    out = []
    for root in ROOTS:
        for t in sorted(root.glob("*/")):
            if (t / "task.toml").is_file() and (t / "tests").is_dir():
                out.append(t)
    return out


def helper_for(task: Path) -> str | None:
    if (task / "tests" / "run_tests.js").is_file():
        return "verify_node.sh"
    if (task / "tests" / "test_outputs.py").is_file():
        return "verify_pytest.sh"
    return None


def expected_tests(task: Path) -> int | None:
    test_sh = task / "tests" / "test.sh"
    m = _N.search(test_sh.read_text()) if test_sh.is_file() else None
    return int(m.group(1)) if m else None


def count_oracle_tests(task: Path) -> int:
    """Number of tests the hidden test file collects against the reference fix (pytest tasks only)."""
    with tempfile.TemporaryDirectory() as tmp:
        app = Path(tmp) / "app"
        shutil.copytree(task / "environment" / "app", app)
        env = {**os.environ, "APP_DIR": str(app)}
        subprocess.run(["bash", str(task / "solution" / "solve.sh")], cwd=app, env=env, check=True, capture_output=True)
        p = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider",
                            str(task / "tests" / "test_outputs.py")], cwd=tmp, env={**env, "PYTHONPATH": str(app)},
                           capture_output=True, text=True, check=False)
        m = re.search(r"^(\d+) tests? collected", p.stdout, re.M)
        if not m:
            raise RuntimeError(f"{task.name}: could not count tests:\n{p.stdout[-800:]}{p.stderr[-800:]}")
        return int(m.group(1))


def plan(task: Path, count_missing: bool) -> tuple[dict[Path, str], list[Path], list[str]]:
    """(files to write, files to delete, problems) for one task."""
    helper = helper_for(task)
    if helper is None:
        return {}, [], []
    problems: list[str] = []
    n = expected_tests(task)
    if n is None and count_missing and helper == "verify_pytest.sh":
        n = count_oracle_tests(task)
    if n is None:
        return {}, [], [f"{task.relative_to(REPO)}: tests/test.sh has no EXPECTED_TESTS (run with --count-missing)"]
    want = {task / "tests" / helper: (SHARED / helper).read_text(),
            task / "tests" / "test.sh": WRAPPER.format(helper=helper, n=n)}
    stray = [task / "tests" / f for f in ("pytest.ini", "conftest.py") if (task / "tests" / f).exists()]
    return want, stray, problems


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="report drift and exit 1 instead of writing")
    ap.add_argument("--count-missing", action="store_true", help="count EXPECTED_TESTS from the oracle where unset")
    args = ap.parse_args()
    drift: list[str] = []
    n_tasks = 0
    for task in task_dirs():
        want, stray, problems = plan(task, args.count_missing)
        drift += problems
        n_tasks += bool(want)
        for path, text in want.items():
            if not path.is_file() or path.read_text() != text:
                drift.append(f"{path.relative_to(REPO)}: out of date")
                if not args.check:
                    path.write_text(text)
                    path.chmod(0o755)
        for path in stray:
            drift.append(f"{path.relative_to(REPO)}: stray file (the shared verifier ignores it)")
            if not args.check:
                path.unlink()
    print(f"{n_tasks} tasks on the shared verifier")
    if drift:
        print(("out of date:\n  " if args.check else "updated:\n  ") + "\n  ".join(drift))
    return 1 if args.check and drift else 0


if __name__ == "__main__":
    sys.exit(main())
