"""Tests for the generic Harbor task gate (scripts/verify_tasks.py) and the CI scripts that call it."""
from __future__ import annotations

import importlib.util
import shutil
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location("verify_tasks", REPO_ROOT / "scripts" / "verify_tasks.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_discover_finds_both_layouts_and_skips_flat_tasks():
    vt = _load()
    names = {p.name for p in vt.discover([REPO_ROOT / r for r in vt.DEFAULT_ROOTS])}
    assert "repo_cli.log-window" in names            # tasks/<task>
    assert "repo_semver.prerelease-order" in names   # envs/tasks/<family>/<task>
    # Flat-layout tasks (setup.sh / verify.sh) are not Harbor tasks.
    for p in vt.discover([REPO_ROOT / "envs" / "tasks"]):
        assert (p / "solution" / "solve.sh").is_file()


def test_gate_passes_a_good_task_and_fails_one_whose_tests_pass_without_a_fix(tmp_path, capsys):
    vt = _load()
    good = REPO_ROOT / "tasks" / "repo_cli.log-window"
    assert vt.main(["--tasks-dir", str(good)]) == 0
    assert capsys.readouterr().out.strip().endswith("1 tasks; 1 passed; 0 failed")

    # Apply the reference fix to the starting code: the no-change attempt now scores 1.0, so the gate must fail.
    broken = tmp_path / good.name
    shutil.copytree(good, broken)
    app = broken / "environment" / "app"
    subprocess.run(["bash", str(broken / "solution" / "solve.sh")], cwd=app, check=True,
                   env={"PATH": "/usr/bin:/bin", "APP_DIR": str(app)}, capture_output=True)
    assert vt.main(["--tasks-dir", str(broken)]) == 1
    assert "1 tasks; 0 passed; 1 failed" in capsys.readouterr().out


def test_filter_that_matches_nothing_reports_zero_tasks(capsys):
    vt = _load()
    assert vt.main(["--only", "no-such-task-name"]) == 0
    assert capsys.readouterr().out.strip() == "0 tasks; 0 passed; 0 failed"


def test_change_scope_treats_task_markdown_as_code(tmp_path):
    script = REPO_ROOT / "scripts" / "ci" / "change_scope.sh"

    def scope(files: list[str]) -> str:
        repo = tmp_path / f"r{len(list(tmp_path.iterdir()))}"
        repo.mkdir()
        git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        subprocess.run(git + ["init", "-q"], check=True)
        (repo / "seed").write_text("x")
        subprocess.run(git + ["add", "-A"], check=True)
        subprocess.run(git + ["commit", "-qm", "seed"], check=True)
        base = subprocess.run(git + ["rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
        for f in files:
            (repo / f).parent.mkdir(parents=True, exist_ok=True)
            (repo / f).write_text("y")
        subprocess.run(git + ["add", "-A"], check=True)
        subprocess.run(git + ["commit", "-qm", "change"], check=True)
        out = subprocess.run(["bash", str(script), base, "HEAD"], cwd=repo, check=True, capture_output=True, text=True)
        return out.stdout.strip()

    assert scope(["docs/a.md", "README.md"]) == "code=false"
    assert scope(["tasks/t/instruction.md"]) == "code=true"
    assert scope(["scripts/x.py"]) == "code=true"
