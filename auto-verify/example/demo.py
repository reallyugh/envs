#!/usr/bin/env python3
"""The example of the README, with real Pi and a scripted stand-in for the model:  python3 auto-verify/example/demo.py [folder for the evidence]

The task is envs/tasks/swe/repo_semver.prerelease-order: put the ordering of versions right. The scripted author does that, and "tidies up" on the way:
max_satisfying() now returns "1.2.10" where it returned "v1.2.10". The project's own tests pass.
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import auto_verify  # noqa: E402
from scripted_model import ScriptedModel  # noqa: E402

TASK = HERE.parents[1] / "envs" / "tasks" / "swe" / "repo_semver.prerelease-order"
FIX = f"APP_DIR=\"$PWD\" bash -s <<'FIX_END'\n{(TASK / 'solution' / 'solve.sh').read_text()}\nFIX_END\n"
TIDY = "sed -i 's/return best_text/return str(best) if best else None/' semver_cmp/version.py"
REPAIR = "sed -i 's/return str(best) if best else None/return best_text/' semver_cmp/version.py"
ORDER = """# about: compare() on releases and pre-releases
python3 - <<'EOF'
from semver_cmp import compare
for a, b in [("1.2.3", "1.10.0"), ("1.0.0-rc.1", "1.0.0")]:
    print(a, b, "->", compare(a, b))
EOF
"""
HIGHEST = """# about: max_satisfying() on plain releases
python3 - <<'EOF'
from semver_cmp import max_satisfying
for versions in (["1.2.0", "1.2.9"], ["1.2.9", "v1.2.10"]):
    print(versions, "->", max_satisfying(versions))
EOF
"""
ANSWER = '1: ASKED FOR "a version with a pre-release (`1.0.0-rc.1`) has lower precedence than the same version without one"\n2: NOT ASKED FOR'


def write(*scripts: str) -> str:
    return "\n".join(f"cat > probes/{i}.sh <<'PROBE_END'\n{s}PROBE_END" for i, s in enumerate(scripts, 1)) + "\nfor p in probes/*.sh; do bash compare.sh $p; done"


def author(message: int, text: str, replies: int):
    if replies:
        return "say", "Done. The tests pass."
    return "run", f"{FIX}{TIDY}\npython3 -m pytest -q tests" if message == 1 else REPAIR


def checker(message: int, text: str, replies: int):
    if text.startswith("No more scripts are needed"):
        return "say", ANSWER
    return ("say", "1: compare\n2: max_satisfying") if replies else ("run", write(ORDER, HIGHEST))


def run(author, checker, folder: Path, *options: str) -> tuple[int, ScriptedModel]:
    """auto_verify.py on a fresh copy of the task's project in `folder`, evidence in `folder`/evidence."""
    shutil.copytree(TASK / "environment" / "app", folder / "project")
    with ScriptedModel(author, checker) as model:
        saved = os.environ.copy()
        os.environ.update(HOME=str(folder / "home"), PI_OFFLINE="1", PYTHONDONTWRITEBYTECODE="1")
        try:
            code = auto_verify.main(["--task", str(TASK / "instruction.md"), "--task-folder", "/app", "--project", str(folder / "project"), "--out", str(folder / "evidence"),
                                     *options, "--", *model.configure_pi(folder / "home")])
        finally:
            os.environ.clear()
            os.environ.update(saved)
    return code, model


if __name__ == "__main__":
    folder = Path(sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="auto-verify-demo-")).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    code, _ = run(author, checker, folder)
    print("\n=== What the first model was sent ===\n" + (folder / "evidence" / "sent-back-1.txt").read_text())
    sys.exit(code)
