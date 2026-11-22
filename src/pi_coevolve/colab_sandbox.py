"""Docker-free isolated Harbor task runner for Earendil's minimal `pi` harness in Google Colab.

Google Colab VMs do not run a Docker daemon. This module runs the exact same Harbor tasks
(`tasks/<name>/`) locally in an isolated temporary workspace:
  1. Copies `environment/app/` into a fresh temp directory and initializes a clean git commit.
  2. Writes an isolated `~/.pi/agent/models.json` pinned to `api: "openai-completions"` pointing
     at the local `CaptureProxyServer` (with the unique rollout `session_id` as `apiKey`).
  3. Invokes `pi --provider local --model <model_id> --print "<instruction>"` inside that workspace.
  4. Runs the task's hidden `tests/test.sh` verifier with `APP_DIR`, `TESTS_DIR`, `VERIFIER_LOG_DIR`.
  5. Returns a complete `ColabRolloutRecord` containing reward, tool calls, blocked calls, and
     the exact vLLM token IDs + processed logprobs for QLoRA GRPO training.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .capture_proxy import CaptureProxyServer, CapturedTurn
from .reward import RewardConfig, compute_harbor_reward


@dataclass
class ColabRolloutRecord:
    task_name: str
    task_index: int
    rollout_index: int
    session_id: str
    env_reward: float | None
    shaped_reward: float | None
    tool_call_count: int
    blocked_tool_call_count: int
    timed_out: bool
    turns: list[dict[str, Any]] = field(default_factory=list)
    pi_exit_code: int | None = None
    verifier_output: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def build_pi_models_json(base_url: str, api_key: str, model_id: str) -> str:
    """Build Pi's models.json pinning `api: openai-completions` (required for Qwen3.8-27B-pi)."""
    payload = {
        "providers": {
            "local": {
                "baseUrl": base_url.rstrip("/"),
                "api": "openai-completions",
                "apiKey": api_key,
                "models": [{"id": model_id}],
            }
        }
    }
    return json.dumps(payload, indent=2)


def run_colab_pi_rollout(
    task_dir: str | Path,
    task_index: int,
    rollout_index: int,
    proxy: CaptureProxyServer,
    model_id: str,
    timeout_sec: float = 600.0,
    reward_config: RewardConfig | None = None,
    pi_bin: str = "pi",
) -> ColabRolloutRecord:
    """Run one Pi rollout on a Harbor task in a fresh temp directory and grade with `tests/test.sh`."""
    tdir = Path(task_dir).resolve()
    app_src = tdir / "environment" / "app"
    instruction = (tdir / "instruction.md").read_text(encoding="utf-8")
    session_id = f"{tdir.name}-{rollout_index}-{uuid.uuid4().hex[:8]}"
    proxy.register_session(session_id)

    with tempfile.TemporaryDirectory(prefix=f"pi_colab_{tdir.name}_") as tmp:
        tmp_path = Path(tmp)
        app_dir = tmp_path / "app"
        fake_home = tmp_path / "home"
        logs_dir = tmp_path / "logs" / "verifier"
        (fake_home / ".pi" / "agent").mkdir(parents=True, exist_ok=True)
        logs_dir.mkdir(parents=True, exist_ok=True)

        shutil.copytree(app_src, app_dir)
        subprocess.run(["git", "init", "-q"], cwd=app_dir, check=True)
        subprocess.run(["git", "config", "user.email", "colab@harbor.local"], cwd=app_dir, check=True)
        subprocess.run(["git", "config", "user.name", "Colab Sandbox"], cwd=app_dir, check=True)
        subprocess.run(["git", "add", "-A"], cwd=app_dir, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "Initial task state"], cwd=app_dir, check=True)

        # Rewrite `/app` references in instruction to the staged temp directory for Colab local mode.
        local_instruction = instruction.replace("/app", str(app_dir))
        (fake_home / ".pi" / "agent" / "models.json").write_text(
            build_pi_models_json(proxy.base_url, session_id, model_id),
            encoding="utf-8",
        )

        agent_env = {
            **os.environ,
            "HOME": str(fake_home),
            "APP_DIR": str(app_dir),
            "PYTHONPATH": str(app_dir),
        }

        timed_out = False
        pi_exit_code: int | None = None
        try:
            proc = subprocess.run(
                [pi_bin, "--provider", "local", "--model", model_id, "--print", local_instruction],
                cwd=app_dir,
                env=agent_env,
                capture_output=True,
                text=True,
                timeout=timeout_sec,
                check=False,
            )
            pi_exit_code = proc.returncode
        except subprocess.TimeoutExpired:
            timed_out = True

        # Grade workspace using the task's hidden verifier (never copied into app_dir)
        verifier_env = {
            **os.environ,
            "APP_DIR": str(app_dir),
            "TESTS_DIR": str((tdir / "tests").resolve()),
            "VERIFIER_LOG_DIR": str(logs_dir),
        }
        vproc = subprocess.run(
            ["bash", str((tdir / "tests" / "test.sh").resolve())],
            cwd=app_dir,
            env=verifier_env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )

        reward_file = logs_dir / "reward.txt"
        env_reward: float | None = None
        if reward_file.is_file():
            try:
                env_reward = float(reward_file.read_text(encoding="utf-8").strip())
            except ValueError:
                env_reward = None

        turns: list[CapturedTurn] = proxy.pop_session_turns(session_id)
        tool_calls = sum(len(t.tool_calls) for t in turns)
        blocked_calls = sum(len(t.blocked_tool_calls) for t in turns)
        shaped = compute_harbor_reward(
            env_reward=env_reward,
            tool_call_count=tool_calls,
            timed_out=timed_out,
            config=reward_config,
        )

        return ColabRolloutRecord(
            task_name=tdir.name,
            task_index=task_index,
            rollout_index=rollout_index,
            session_id=session_id,
            env_reward=env_reward,
            shaped_reward=shaped,
            tool_call_count=tool_calls,
            blocked_tool_call_count=blocked_calls,
            timed_out=timed_out,
            turns=[t.to_dict() for t in turns],
            pi_exit_code=pi_exit_code,
            verifier_output=(vproc.stdout + "\n" + vproc.stderr).strip(),
        )
