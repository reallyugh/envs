"""The live Kubernetes tasks (envs/tasks/k8s) without a cluster: the scripts parse, and shared grader code has not drifted apart."""
import subprocess
from collections import defaultdict

import pytest

from envs.taskfmt import discover

TASKS = [t for t in discover() if t.family == "k8s"]


@pytest.mark.parametrize("task", TASKS, ids=lambda t: t.slug)
def test_scripts_parse(task):
    for script in task.path.rglob("*.sh"):
        r = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
    python = (task.path / "verify.sh").read_text().partition("<<'PY'\n")[2]
    compile(python.rsplit("\nPY", 1)[0], task.slug, "exec")


def test_shared_grader_code_is_the_same_everywhere():
    parts = defaultdict(set)
    for t in TASKS:
        shared, found, _ = (t.path / "verify.sh").read_text().partition("# --- this task ---")
        if found:
            parts[next(x for x in shared.splitlines() if x.startswith("# --- shared"))].add(shared)
    assert parts and all(len(texts) == 1 for texts in parts.values())
