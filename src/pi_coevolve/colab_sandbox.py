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
import signal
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
    agent_output_tail: str = ""
    # Which tokenizer the turns' token IDs belong to ("qwen3" for the local vLLM recipe).
    model_family: str = "qwen3"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def build_pi_models_json(base_url: str, api_key: str, model_id: str) -> str:
    """Build Pi's models.json pinning `api: openai-completions` (the capture proxy and shim speak it)."""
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


# Host environment variables the agent may inherit. Everything else (HF_TOKEN, cloud and API keys,
# proxy settings, notebook state) is withheld from the agent process and its tools.
AGENT_ENV_ALLOWLIST: tuple[str, ...] = ("PATH", "LANG", "LC_ALL", "TERM", "TZ")

DEFAULT_AGENT_IMAGE = "pi-rl-base:1.5.2"


_SECRET_SUFFIXES = ("_TOKEN", "_API_KEY", "_SECRET", "_PASSWORD", "_KEY")
_SECRET_PREFIXES = ("HF_", "HUGGING_FACE", "AWS_", "GOOGLE_", "OPENAI", "ANTHROPIC", "OPENROUTER", "TINKER")


def scrub_secrets(env: "os._Environ[str] | dict[str, str]") -> dict[str, str]:
    """Copy of ``env`` without anything that looks like a credential."""
    return {k: v for k, v in env.items()
            if not (k.upper().endswith(_SECRET_SUFFIXES) or k.upper().startswith(_SECRET_PREFIXES))}


def build_agent_env(*, home: Path, app_dir: Path, base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Minimal agent environment: an allowlist of host variables plus the workspace paths."""
    source = os.environ if base_env is None else base_env
    env = {k: source[k] for k in AGENT_ENV_ALLOWLIST if k in source}
    env.update(
        {
            "HOME": str(home),
            "APP_DIR": str(app_dir),
            "PYTHONPATH": str(app_dir),
            "TMPDIR": str(home / "tmp"),
        }
    )
    return env


def _kill_process_group(proc: subprocess.Popen) -> None:
    """Kill the agent and every tool process it started, then reap the agent."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass


def run_agent_process(
    argv: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    timeout_sec: float,
) -> tuple[int | None, bool, str]:
    """Run the agent in its own process group; on exit or timeout, kill anything it left running.

    Returns `(exit_code, timed_out, output_tail)`. The whole group is killed before returning, so
    no tool process can keep editing the workspace while the verifier runs.
    """
    # Output goes to a file, not a pipe: a background tool holding the pipe open would otherwise
    # keep the agent "running" after it exits and let that tool finish its writes.
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as out_fh:
        proc = subprocess.Popen(
            argv,
            cwd=cwd,
            env=env,
            stdout=out_fh,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
        timed_out = False
        try:
            proc.wait(timeout=timeout_sec)
        except subprocess.TimeoutExpired:
            timed_out = True
        # Whether the agent exited or timed out, background tool processes may still be alive in
        # its process group. Kill the whole group before the verifier runs.
        _kill_process_group(proc)
        out_fh.seek(0)
        out = out_fh.read()
    return (None if timed_out else proc.returncode), timed_out, (out or "")[-4000:]


def build_docker_agent_argv(
    *,
    container_name: str,
    image: str,
    app_dir: Path,
    models_json: Path,
    pi_args: list[str],
    network: str = "host",
) -> list[str]:
    """`docker run` command for one rollout: only the workspace and Pi's model config are mounted.

    Hidden tests, oracle solutions, checkpoints and host credentials stay on the host. The proxy is
    reached over the host network, so `network="host"` is the default; pass a dedicated Docker
    network to restrict egress further.
    """
    return [
        "docker",
        "run",
        "--rm",
        "--name",
        container_name,
        "--network",
        network,
        "--user",
        f"{os.getuid()}:{os.getgid()}",
        "--env",
        "HOME=/home/agent",
        "--env",
        "APP_DIR=/app",
        "--env",
        "PYTHONPATH=/app",
        "--tmpfs",
        "/home/agent:rw,exec,mode=1777",
        "--volume",
        f"{app_dir}:/app:rw",
        "--volume",
        f"{models_json}:/home/agent/.pi/agent/models.json:ro",
        "--workdir",
        "/app",
        image,
        "pi",
        *pi_args,
    ]


def run_colab_pi_rollout(
    task_dir: str | Path,
    task_index: int,
    rollout_index: int,
    proxy: CaptureProxyServer,
    model_id: str,
    timeout_sec: float = 600.0,
    reward_config: RewardConfig | None = None,
    pi_bin: str = "pi",
    sandbox: str = "colab_local",
    agent_image: str = DEFAULT_AGENT_IMAGE,
    model_family: str = "qwen3",
) -> ColabRolloutRecord:
    """Run one Pi rollout on a Harbor task in a fresh temp directory and grade with `tests/test.sh`.

    `sandbox="colab_local"` runs Pi on the host with a scrubbed environment in its own process
    group. It is NOT a security boundary: the agent can still read any file the host user can.
    `sandbox="docker"` runs Pi in a container that only sees the workspace (requires a Docker
    daemon and the `pi-rl-base` image from `docker/Dockerfile.pi-base`).
    """
    if sandbox not in ("colab_local", "docker"):
        raise ValueError(f"unsupported rollout sandbox: {sandbox!r}")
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

        models_json = fake_home / ".pi" / "agent" / "models.json"
        models_json.write_text(
            build_pi_models_json(proxy.base_url, session_id, model_id),
            encoding="utf-8",
        )

        (fake_home / "tmp").mkdir(parents=True, exist_ok=True)
        if sandbox == "docker":
            container_name = f"pi-rollout-{session_id}"
            argv = build_docker_agent_argv(
                container_name=container_name,
                image=agent_image,
                app_dir=app_dir,
                models_json=models_json,
                pi_args=["--provider", "local", "--model", model_id, "--print", instruction],
            )
            try:
                # The docker CLI itself needs the host env (DOCKER_HOST etc.); the container only
                # receives the variables passed with --env in `build_docker_agent_argv`.
                pi_exit_code, timed_out, agent_tail = run_agent_process(
                    argv, cwd=app_dir, env=dict(os.environ), timeout_sec=timeout_sec
                )
            finally:
                # Killing the docker CLI does not stop the container; stop it explicitly.
                subprocess.run(["docker", "kill", container_name], capture_output=True, check=False)
        else:
            # Rewrite `/app` references in instruction to the staged temp directory for local mode.
            local_instruction = instruction.replace("/app", str(app_dir))
            pi_exit_code, timed_out, agent_tail = run_agent_process(
                [pi_bin, "--provider", "local", "--model", model_id, "--print", local_instruction],
                cwd=app_dir,
                env=build_agent_env(home=fake_home, app_dir=app_dir),
                timeout_sec=timeout_sec,
            )

        # Grade workspace using the task's hidden verifier (never copied into app_dir)
        # The verifier imports code the agent wrote, so it gets the same secret-free view of the
        # host environment as the agent rather than the notebook's full environment.
        verifier_env = {
            **scrub_secrets(os.environ),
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
            agent_output_tail=agent_tail,
            model_family=model_family,
        )
