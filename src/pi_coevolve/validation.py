"""Harbor task eligibility screening and 4-check semantic validation.

Implements the exact validation checks from Hugging Face's `harness-adapters-at-scale` pipeline
(`openenv validate`):
  1. Metadata & license screen (permissive license, required Harbor files present, no forbidden benchmark repo overlap).
  2. `semantic.oracle_max`: reference `solution/solve.sh` earns maximum reward (1.0).
  3. `semantic.floor_gap`: doing nothing (noop) scores strictly lower than oracle (0.0).
  4. `semantic.canary_floor`: a known-wrong canary edit scores <= noop (0.0).
  5. `runtime.episode_determinism`: replaying the oracle in a second fresh environment gives identical reward.

Supports two execution backends:
  - `docker`: builds `environment/Dockerfile` and runs each check in a fresh container (standard Harbor).
  - `local`: stages `environment/app/` in fresh temp directories with `APP_DIR`/`TESTS_DIR`/`VERIFIER_LOG_DIR`
    so validation also runs natively inside Google Colab (where no Docker daemon is available).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import tomllib
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Literal

from .task_setup import run_environment_setup

PERMISSIVE_LICENSES = frozenset(
    {
        "apache-2.0",
        "mit",
        "bsd-2-clause",
        "bsd-3-clause",
        "isc",
        "cc0-1.0",
        "unlicense",
    }
)

REQUIRED_FILES = (
    "task.toml",
    "instruction.md",
    "environment/Dockerfile",
    "solution/solve.sh",
    "tests/test.sh",
)


@dataclass
class TaskValidationResult:
    task_name: str
    task_dir: str
    backend: str
    passed: bool
    checks: dict[str, bool] = field(default_factory=dict)
    rewards: dict[str, float | None] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def discover_harbor_tasks(tasks_root: str | Path) -> list[Path]:
    """Discover all Harbor task directories containing `task.toml`."""
    root = Path(tasks_root)
    if not root.exists():
        return []
    tasks: list[Path] = []
    for child in sorted(root.iterdir()):
        if child.is_dir() and (child / "task.toml").is_file():
            tasks.append(child)
    return tasks


def screen_task_metadata(
    task_dir: Path,
    excluded_repos: set[str] | None = None,
) -> tuple[bool, list[str]]:
    """Verify Harbor file layout, task.toml schema, permissive license, and repo exclusions."""
    errors: list[str] = []
    for rel in REQUIRED_FILES:
        path = task_dir / rel
        if not path.is_file():
            errors.append(f"Missing required Harbor file: {rel}")

    if errors:
        return False, errors

    try:
        manifest = tomllib.loads((task_dir / "task.toml").read_text(encoding="utf-8"))
    except Exception as exc:
        return False, [f"Invalid task.toml: {exc}"]

    meta = manifest.get("metadata") or {}
    lic = str(meta.get("license", "")).strip().lower()
    if lic and lic not in PERMISSIVE_LICENSES:
        errors.append(f"Non-permissive license {lic!r}; expected one of {sorted(PERMISSIVE_LICENSES)}")
    if not lic:
        errors.append("Missing metadata.license in task.toml")

    if meta.get("not_for_training") is True:
        errors.append("Task marked metadata.not_for_training = true")

    family = task_dir.name.split(".", 1)[0]
    if excluded_repos and family in excluded_repos:
        errors.append(f"Task family {family!r} is in excluded benchmark repositories")

    instruction = (task_dir / "instruction.md").read_text(encoding="utf-8").strip()
    if len(instruction) < 20:
        errors.append("instruction.md is unexpectedly short")

    return len(errors) == 0, errors


def _read_reward_file(reward_path: Path) -> float | None:
    if not reward_path.is_file():
        return None
    raw = reward_path.read_text(encoding="utf-8").strip()
    try:
        return float(raw)
    except ValueError:
        return None


def _apply_canary_mutation(app_dir: Path) -> None:
    """Apply a known-wrong canary mutation (syntax-valid stub overwrite of first non-test .py module)."""
    candidates = sorted(
        p
        for p in app_dir.rglob("*.py")
        if p.name != "__init__.py" and "tests" not in p.parts
    )
    if not candidates:
        (app_dir / "_canary_broken.py").write_text("raise RuntimeError('canary')\n", encoding="utf-8")
        return
    target = candidates[0]
    target.write_text("# Known-wrong canary mutation\n", encoding="utf-8")


def _run_local_trial(task_dir: Path, mode: Literal["noop", "oracle", "canary"]) -> tuple[float | None, str]:
    """Run a single validation trial locally without Docker (Google Colab compatible)."""
    app_src = task_dir / "environment" / "app"
    if not app_src.is_dir():
        return None, f"Local backend requires {app_src} directory"

    with tempfile.TemporaryDirectory(prefix=f"harbor_val_{task_dir.name}_") as tmp:
        tmp_path = Path(tmp)
        app_dir = tmp_path / "app"
        logs_dir = tmp_path / "logs" / "verifier"
        logs_dir.mkdir(parents=True, exist_ok=True)
        shutil.copytree(app_src, app_dir)
        run_environment_setup(task_dir, app_dir)  # optional environment/setup.sh

        env = {
            **os.environ,
            "APP_DIR": str(app_dir),
            "TESTS_DIR": str((task_dir / "tests").resolve()),
            "VERIFIER_LOG_DIR": str(logs_dir),
        }

        if mode == "oracle":
            proc = subprocess.run(
                ["bash", str((task_dir / "solution" / "solve.sh").resolve())],
                cwd=app_dir,
                env=env,
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            if proc.returncode != 0:
                return None, f"solve.sh failed (rc={proc.returncode}): {proc.stderr or proc.stdout}"
        elif mode == "canary":
            _apply_canary_mutation(app_dir)

        test_proc = subprocess.run(
            ["bash", str((task_dir / "tests" / "test.sh").resolve())],
            cwd=app_dir,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        reward = _read_reward_file(logs_dir / "reward.txt")
        output = (test_proc.stdout + "\n" + test_proc.stderr).strip()
        return reward, output


def _docker_build(task_dir: Path, image_tag: str) -> tuple[bool, str]:
    proc = subprocess.run(
        ["docker", "build", "-q", "-t", image_tag, str(task_dir / "environment")],
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    if proc.returncode != 0:
        return False, f"docker build failed: {proc.stderr or proc.stdout}"
    return True, image_tag


def _run_docker_trial(
    task_dir: Path,
    image_tag: str,
    mode: Literal["noop", "oracle", "canary"],
) -> tuple[float | None, str]:
    """Run one isolated Harbor trial inside Docker mounting /tests read-only at verification time."""
    with tempfile.TemporaryDirectory(prefix=f"harbor_docker_{task_dir.name}_") as tmp:
        logs_dir = Path(tmp) / "verifier"
        logs_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(logs_dir, 0o777)

        if mode == "oracle":
            inner_cmd = "bash /solution/solve.sh && bash /tests/test.sh"
        elif mode == "canary":
            inner_cmd = (
                "python3 -c \"import pathlib; "
                "ps = sorted(p for p in pathlib.Path('/app').rglob('*.py') "
                "if p.name != '__init__.py' and 'tests' not in p.parts); "
                "ps[0].write_text('# canary\\n') if ps else None\" "
                "&& bash /tests/test.sh"
            )
        else:
            inner_cmd = "bash /tests/test.sh"

        cmd = [
            "docker",
            "run",
            "--rm",
            "-v",
            f"{(task_dir / 'tests').resolve()}:/tests:ro",
            "-v",
            f"{(task_dir / 'solution').resolve()}:/solution:ro",
            "-v",
            f"{logs_dir.resolve()}:/logs/verifier",
            image_tag,
            "bash",
            "-lc",
            inner_cmd,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180, check=False)
        reward = _read_reward_file(logs_dir / "reward.txt")
        output = (proc.stdout + "\n" + proc.stderr).strip()
        return reward, output


def validate_harbor_task(
    task_dir: str | Path,
    backend: Literal["local", "docker"] = "local",
    excluded_repos: set[str] | None = None,
) -> TaskValidationResult:
    """Execute metadata screen + all 4 OpenEnv semantic checks on a single Harbor task."""
    tdir = Path(task_dir)
    result = TaskValidationResult(
        task_name=tdir.name,
        task_dir=str(tdir),
        backend=backend,
        passed=False,
    )

    meta_ok, meta_errors = screen_task_metadata(tdir, excluded_repos=excluded_repos)
    result.checks["metadata.screen"] = meta_ok
    if not meta_ok:
        result.errors.extend(meta_errors)
        return result

    image_tag = f"harbor-val-{tdir.name.lower().replace('.', '-')}:latest"
    if backend == "docker":
        built, build_msg = _docker_build(tdir, image_tag)
        result.checks["runtime.docker_build"] = built
        if not built:
            result.errors.append(build_msg)
            return result

    def _run(mode: Literal["noop", "oracle", "canary"]) -> tuple[float | None, str]:
        if backend == "docker":
            return _run_docker_trial(tdir, image_tag, mode)
        return _run_local_trial(tdir, mode)

    oracle_r1, oracle_out1 = _run("oracle")
    noop_r, noop_out = _run("noop")
    canary_r, canary_out = _run("canary")
    oracle_r2, oracle_out2 = _run("oracle")

    result.rewards = {
        "oracle_1": oracle_r1,
        "noop": noop_r,
        "canary": canary_r,
        "oracle_2": oracle_r2,
    }

    oracle_max = oracle_r1 is not None and oracle_r1 >= 1.0
    floor_gap = (
        oracle_r1 is not None
        and noop_r is not None
        and noop_r < oracle_r1
    )
    canary_floor = (
        noop_r is not None
        and canary_r is not None
        and canary_r <= noop_r
    )
    determinism = oracle_r1 is not None and oracle_r2 is not None and oracle_r1 == oracle_r2

    result.checks["semantic.oracle_max"] = oracle_max
    result.checks["semantic.floor_gap"] = floor_gap
    result.checks["semantic.canary_floor"] = canary_floor
    result.checks["runtime.episode_determinism"] = determinism

    if not oracle_max:
        result.errors.append(f"semantic.oracle_max failed (reward={oracle_r1}): {oracle_out1[-300:]}")
    if not floor_gap:
        result.errors.append(f"semantic.floor_gap failed (noop={noop_r}, oracle={oracle_r1}): {noop_out[-300:]}")
    if not canary_floor:
        result.errors.append(f"semantic.canary_floor failed (canary={canary_r}, noop={noop_r}): {canary_out[-300:]}")
    if not determinism:
        result.errors.append(f"runtime.episode_determinism failed ({oracle_r1} != {oracle_r2}): {oracle_out2[-300:]}")

    result.passed = all(result.checks.values())
    return result
