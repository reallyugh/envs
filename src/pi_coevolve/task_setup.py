"""Optional per-task environment hook for Docker-free runs.

A task may ship `environment/setup.sh`. It runs on the host once, after `environment/app/` has been
copied to the rollout's APP_DIR and before the agent starts (and before the validation trials). Tasks
use it to put files in place that cannot be committed under their real names (for example a
`pyproject.toml` / `uv.lock` stored as `*.fixture`) and to make sure a shared local service is up.

The hook is not a security boundary and not part of the verifier: the agent never sees the script, but
it runs with the host user's rights, like `tests/test.sh`. A failing hook is reported on stderr and does
not abort the rollout (an exception here would abort the whole round).
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


_SECRET_SUFFIXES = ("_TOKEN", "_API_KEY", "_SECRET", "_PASSWORD", "_KEY")
_SECRET_PREFIXES = ("HF_", "HUGGING_FACE", "AWS_", "GOOGLE_", "OPENAI", "ANTHROPIC", "OPENROUTER", "TINKER")


def scrub_secrets(env) -> dict[str, str]:
    """Copy of ``env`` without anything that looks like a credential."""
    return {k: v for k, v in env.items()
            if not (k.upper().endswith(_SECRET_SUFFIXES) or k.upper().startswith(_SECRET_PREFIXES))}


def run_environment_setup(task_dir: str | Path, app_dir: str | Path, *, timeout_sec: float = 120.0) -> int | None:
    """Run `<task>/environment/setup.sh` in `app_dir`. Returns its exit code, or None if the task has none."""
    script = Path(task_dir) / "environment" / "setup.sh"
    if not script.is_file():
        return None
    env = {**scrub_secrets(os.environ), "APP_DIR": str(app_dir), "TASK_DIR": str(Path(task_dir).resolve())}
    try:
        proc = subprocess.run(
            ["bash", str(script.resolve())], cwd=app_dir, env=env, stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=timeout_sec, check=False,
        )
    except subprocess.TimeoutExpired:
        print(f"[task_setup] {Path(task_dir).name}: setup.sh timed out after {timeout_sec:.0f}s", file=sys.stderr)
        return 124
    if proc.returncode != 0:
        print(f"[task_setup] {Path(task_dir).name}: setup.sh exited {proc.returncode}: "
              f"{(proc.stdout + proc.stderr).strip()[-400:]}", file=sys.stderr)
    elif proc.stderr.strip():
        print(f"[task_setup] {Path(task_dir).name}: {proc.stderr.strip()[-400:]}", file=sys.stderr)
    return proc.returncode
