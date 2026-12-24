"""Every pytest-graded coding task is on the shared, isolated verifier (envs/tasks/_shared/), and the verifier treats its own
breakage as an infrastructure error (exit 3, no reward) rather than a score."""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TASKS = ROOT / "envs" / "tasks"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_every_copy_matches_the_shared_verifier():
    p = subprocess.run([sys.executable, str(ROOT / "scripts" / "sync_task_verifiers.py"), "--check"],
                       capture_output=True, text=True)
    assert p.returncode == 0, p.stdout + p.stderr
    assert int(p.stdout.split()[0]) > 0


def test_every_executing_task_is_covered():
    sync = _load("sync_task_verifiers")
    covered = {t for t in sync.task_dirs() if sync.helper_for(t)}
    assert covered
    for t in covered:
        assert sync.expected_tests(t), t


def _run(task: Path, tmp: Path, env_extra: dict) -> tuple[int, Path]:
    app, logs = tmp / "app", tmp / "logs"
    shutil.copytree(task / "environment" / "app", app)
    env = {**os.environ, "APP_DIR": str(app), "TESTS_DIR": str(task / "tests"), "VERIFIER_LOG_DIR": str(logs), **env_extra}
    p = subprocess.run(["bash", str(task / "tests" / "test.sh")], env=env, capture_output=True, text=True, timeout=300)
    return p.returncode, logs / "reward.txt"


def test_grader_without_pytest_is_an_infra_error(tmp_path):
    # a python3 that cannot import pytest: the canary fails before the agent's code is loaded -> exit 3, no reward
    task = next(t for t in _load("sync_task_verifiers").task_dirs() if (t / "tests" / "test_outputs.py").is_file())
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "python3").write_text(f"#!/bin/sh\nexec {sys.executable} -I -c 'import sys; sys.exit(1)'\n")
    (fake / "python3").chmod(0o755)
    rc, reward = _run(task, tmp_path, {"PATH": f"{fake}:{os.environ['PATH']}"})
    assert rc == 3 and not reward.exists()
