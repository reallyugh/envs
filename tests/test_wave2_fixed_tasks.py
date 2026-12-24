"""Gate for 5 tasks whose earlier reference solution or verifier had a bug (fixed here).

Per task: the oracle (solution/solve.sh) must score 1, the untouched starter 0, and every plausible-but-wrong solution in
tests/fixtures/wave2_wrong/<task>/ must score 0. The fixtures are the buggy pre-fix reference solutions (the bug the review
found) plus hand-made wrong variants; they live under tests/, not in any task directory, so the agent workspace never sees them.
Runs the real tests/test.sh wrapper with python3 + pytest only (no docker, root or network)."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "wave2_wrong"
TASKS = {
    "dockerfile-hardening": "devsecops/repo_sec.dockerfile-hardening",
    "workflow-injection": "devsecops/repo_sec.workflow-injection",
    "cron-next-run": "ops/repo_ops.cron-next-run",
    "helm-values-merge": "kubernetes/repo_ops.helm-values-merge",
    "manifest-limits": "kubernetes/repo_ops.manifest-limits",
}
pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")


def _reward(task: Path, tmp: Path, solve: Path | None) -> str:
    app, logs = tmp / "app", tmp / "logs"
    shutil.copytree(task / "environment" / "app", app)
    env = {**os.environ, "APP_DIR": str(app), "TESTS_DIR": str(task / "tests"), "VERIFIER_LOG_DIR": str(logs)}
    for k in ("PYTHONPATH", "PYTEST_ADDOPTS"):
        env.pop(k, None)
    if solve is not None:
        subprocess.run(["bash", str(solve)], env=env, check=True, capture_output=True)
    p = subprocess.run(["bash", str(task / "tests" / "test.sh")], env=env, capture_output=True, text=True, timeout=300)
    assert p.returncode == 0, p.stdout + p.stderr
    return (logs / "reward.txt").read_text().strip()


@pytest.mark.parametrize("key", TASKS)
def test_oracle_scores_1(key, tmp_path):
    task = ROOT / "envs" / "tasks" / TASKS[key]
    assert _reward(task, tmp_path, task / "solution" / "solve.sh") == "1"


@pytest.mark.parametrize("key", TASKS)
def test_untouched_starter_scores_0(key, tmp_path):
    assert _reward(ROOT / "envs" / "tasks" / TASKS[key], tmp_path, None) == "0"


WRONG = sorted((k, f.name) for k in TASKS for f in (FIX / k).glob("*.sh"))


def test_every_task_has_at_least_two_wrong_fixtures():
    for k in TASKS:
        assert len([w for w in WRONG if w[0] == k]) >= 2, k


@pytest.mark.parametrize("key,name", WRONG)
def test_plausible_wrong_solution_scores_0(key, name, tmp_path):
    task = ROOT / "envs" / "tasks" / TASKS[key]
    assert _reward(task, tmp_path, FIX / key / name) == "0"


@pytest.mark.parametrize("key", TASKS)
def test_no_hidden_test_or_solution_in_the_agent_workspace(key):
    task = ROOT / "envs" / "tasks" / TASKS[key]
    names = {p.name for p in (task / "environment").rglob("*")}
    assert "test_outputs.py" not in names and "solve.sh" not in names and "test.sh" not in names
    assert (task / "tests" / "test_outputs.py").is_file() and (task / "solution" / "solve.sh").is_file()
    assert "docker_free_only" in (task / "task.toml").read_text()


@pytest.mark.parametrize("key", TASKS)
def test_broken_grader_is_an_infra_error_not_a_zero(key, tmp_path):
    task = ROOT / "envs" / "tasks" / TASKS[key]
    empty = tmp_path / "t"; empty.mkdir()
    logs = tmp_path / "logs"
    env = {**os.environ, "APP_DIR": str(tmp_path), "TESTS_DIR": str(empty), "VERIFIER_LOG_DIR": str(logs)}
    p = subprocess.run(["bash", str(task / "tests" / "test.sh")], env=env, capture_output=True, text=True)
    assert p.returncode == 3 and not (logs / "reward.txt").exists()
