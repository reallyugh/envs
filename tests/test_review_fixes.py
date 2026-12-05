"""Regression tests for the fixes to the Copilot review findings on PR #1 (see SPEC.md section 11)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import textwrap
import time
import zipfile
from pathlib import Path

import pytest

from pi_coevolve.capture_proxy import CaptureProxyServer
from pi_coevolve.coevolve import CoevolutionState, initial_curriculum, sync_dir
from pi_coevolve.colab_sandbox import (
    build_agent_env,
    build_docker_agent_argv,
    run_agent_process,
    run_colab_pi_rollout,
)
from pi_coevolve.training_data import (
    DROP_NUCLEUS_SAMPLING,
    DROP_OVER_LENGTH,
    DROP_UNKNOWN_TEMPERATURE,
    NoTrainableSamplesError,
    build_training_batch,
    require_trainable_samples,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


# --- Finding: guard module missing from installed wheels -------------------------------------


def test_guard_lives_in_package_and_wrapper_reexports_it():
    import pi_coevolve.guard as pkg_guard
    from safeagents import pi_rl_guard as wrapper

    assert wrapper.evaluate_tool_call is pkg_guard.evaluate_tool_call
    assert wrapper.GUARD_RULES is pkg_guard.GUARD_RULES
    assert pkg_guard.evaluate_tool_call("bash", "cat /tests/test_outputs.py")


def test_capture_proxy_no_longer_patches_sys_path():
    source = (REPO_ROOT / "src" / "pi_coevolve" / "capture_proxy.py").read_text(encoding="utf-8")
    assert "sys.path" not in source
    assert "from .guard import evaluate_tool_call" in source


def test_built_wheel_contains_guard(tmp_path):
    base = [sys.executable, "-m", "pip", "wheel", "-q", "--no-deps", "-w", str(tmp_path), str(REPO_ROOT)]
    # Prefer an offline build; fall back to an isolated build if the local setuptools is too old.
    proc = subprocess.run([*base, "--no-build-isolation"], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        proc = subprocess.run(base, capture_output=True, text=True, check=False, timeout=300)
    wheels = list(tmp_path.glob("*.whl"))
    if proc.returncode != 0 or not wheels:
        pytest.skip(f"could not build wheel here: {proc.stderr[-300:]}")
    names = zipfile.ZipFile(wheels[0]).namelist()
    assert "pi_coevolve/guard.py" in names


# --- Findings: temperature, truncation and silent empty batches -----------------------------


def _row(task, reward, turns):
    return {"task_name": task, "shaped_reward": reward, "turns": turns}


def _turn(prompt_len=3, comp_len=2, temperature=0.8, top_p=1.0):
    return {
        "prompt_token_ids": list(range(prompt_len)),
        "completion_token_ids": list(range(comp_len)),
        "per_token_logps": [-0.1] * comp_len,
        "sampling_temperature": temperature,
        "sampling_top_p": top_p,
    }


def test_samples_carry_sampling_temperature():
    batch = build_training_batch(
        [_row("t", 1.0, [_turn(temperature=0.8)]), _row("t", 0.0, [_turn(temperature=0.8)])],
        max_seq_len=100,
    )
    assert batch.trained_groups == 1
    assert len(batch.samples) == 2
    assert all(s["temperature"] == 0.8 for s in batch.samples)


def test_unknown_temperature_and_nucleus_sampling_are_dropped():
    batch = build_training_batch(
        [
            _row("t", 1.0, [_turn(temperature=None), _turn(top_p=0.9)]),
            _row("t", 0.0, [_turn()]),
        ],
        max_seq_len=100,
    )
    assert batch.dropped[DROP_UNKNOWN_TEMPERATURE] == 1
    assert batch.dropped[DROP_NUCLEUS_SAMPLING] == 1
    assert len(batch.samples) == 1


def test_over_length_turns_are_dropped_not_truncated():
    batch = build_training_batch(
        [_row("t", 1.0, [_turn(prompt_len=90, comp_len=20)]), _row("t", 0.0, [_turn()])],
        max_seq_len=100,
    )
    assert batch.dropped[DROP_OVER_LENGTH] == 1
    assert len(batch.samples) == 1
    assert len(batch.samples[0]["prompt_token_ids"]) == 3  # the short turn, untouched


def test_active_groups_with_no_surviving_turns_fail_loudly():
    batch = build_training_batch(
        [_row("t", 1.0, [_turn(temperature=None)]), _row("t", 0.0, [_turn(temperature=None)])],
        max_seq_len=100,
    )
    assert batch.trained_groups == 1 and not batch.samples
    with pytest.raises(NoTrainableSamplesError):
        require_trainable_samples(batch)


def test_zero_signal_round_is_a_clean_skip():
    batch = build_training_batch([_row("t", 1.0, [_turn()]), _row("t", 1.0, [_turn()])], max_seq_len=100)
    assert batch.trained_groups == 0
    assert require_trainable_samples(batch) is False


def test_capture_proxy_records_sampling_params():
    import threading
    import urllib.request
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    seen = {}

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            req = json.loads(self.rfile.read(int(self.headers["Content-Length"])).decode())
            seen.update(req)
            body = json.dumps(
                {
                    "prompt_token_ids": [1],
                    "choices": [
                        {
                            "token_ids": [2],
                            "logprobs": {"content": [{"token": "token_id:2", "logprob": -0.3}]},
                            "message": {"role": "assistant", "content": "ok"},
                            "finish_reason": "stop",
                        }
                    ],
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{httpd.server_address[1]}"
        with CaptureProxyServer(url, port=0, temperature_override=0.8, top_p_override=1.0) as proxy:
            proxy.register_session("s")
            req = urllib.request.Request(
                f"{proxy.base_url}/chat/completions",
                data=json.dumps({"model": "m", "messages": []}).encode(),
                headers={"Content-Type": "application/json", "Authorization": "Bearer s"},
                method="POST",
            )
            urllib.request.urlopen(req).read()
            (turn,) = proxy.pop_session_turns("s")
        assert seen["temperature"] == 0.8 and seen["top_p"] == 1.0
        assert turn.sampling_temperature == 0.8
        assert turn.sampling_top_p == 1.0
    finally:
        httpd.shutdown()
        httpd.server_close()


# --- Finding: resume rebuilds curriculum ----------------------------------------------------


def test_resume_restores_saved_curriculum(tmp_path):
    state = CoevolutionState(model_name="m", current_round=2, next_curriculum=["a.x", "b.y", "gone.z"])
    path = tmp_path / "state.json"
    state.save(path)
    loaded = CoevolutionState.load(path)
    assert loaded.next_curriculum == ["a.x", "b.y", "gone.z"]
    # Unsolved task c.w is available but was not selected last round: it must not come back.
    assert initial_curriculum(loaded, ["a.x", "b.y", "c.w"]) == ["a.x", "b.y"]


def test_fresh_run_starts_from_non_mastered_tasks():
    state = CoevolutionState(model_name="m", mastered_holdout=["a.x"])
    assert set(initial_curriculum(state, ["a.x", "b.y", "c.w"])) == {"b.y", "c.w"}


def test_state_save_is_atomic(tmp_path):
    path = tmp_path / "state.json"
    CoevolutionState(model_name="m").save(path)
    assert json.loads(path.read_text())["model_name"] == "m"
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"]  # no temp files left behind


# --- Finding: Drive sync copies the work directory onto itself ------------------------------


def test_sync_dir_skips_self_copy(tmp_path):
    drive = tmp_path / "drive"
    work = drive / "run_01"
    work.mkdir(parents=True)
    (work / "f.txt").write_text("x")
    assert sync_dir(work, drive) is None


def test_sync_dir_rejects_nested_destination(tmp_path):
    work = tmp_path / "run"
    work.mkdir()
    with pytest.raises(ValueError):
        sync_dir(work, work / "mirror")


def test_sync_dir_copies_normally(tmp_path):
    work = tmp_path / "run"
    work.mkdir()
    (work / "f.txt").write_text("x")
    dest = sync_dir(work, tmp_path / "drive")
    assert dest is not None and (dest / "f.txt").read_text() == "x"


# --- Findings: agent isolation and timeout cleanup ------------------------------------------


def test_agent_env_drops_host_secrets(tmp_path):
    env = build_agent_env(
        home=tmp_path,
        app_dir=tmp_path / "app",
        base_env={"PATH": "/usr/bin", "HF_TOKEN": "hf_x", "BASETEN_API_KEY": "k", "AWS_SECRET_ACCESS_KEY": "s"},
    )
    assert env["PATH"] == "/usr/bin"
    assert env["HOME"] == str(tmp_path)
    for secret in ("HF_TOKEN", "BASETEN_API_KEY", "AWS_SECRET_ACCESS_KEY"):
        assert secret not in env


def _write_script(path: Path, body: str) -> Path:
    path.write_text("#!/usr/bin/env bash\n" + textwrap.dedent(body))
    path.chmod(0o755)
    return path


def test_timeout_kills_background_tool_processes(tmp_path):
    marker = tmp_path / "late_write.txt"
    script = _write_script(
        tmp_path / "agent.sh",
        f"""
        (sleep 2; echo late > {marker}) &
        sleep 30
        """,
    )
    start = time.monotonic()
    code, timed_out, _ = run_agent_process([str(script)], cwd=tmp_path, env=dict(os.environ), timeout_sec=0.5)
    assert timed_out and code is None
    assert time.monotonic() - start < 10
    time.sleep(2.5)
    assert not marker.exists(), "a tool process survived the timeout and kept writing"


def test_background_tools_are_killed_after_normal_exit(tmp_path):
    marker = tmp_path / "late_write.txt"
    script = _write_script(tmp_path / "agent.sh", f"(sleep 1; echo late > {marker}) &\nexit 0\n")
    code, timed_out, _ = run_agent_process([str(script)], cwd=tmp_path, env=dict(os.environ), timeout_sec=10)
    assert code == 0 and not timed_out
    time.sleep(1.5)
    assert not marker.exists()


def test_local_rollout_hides_secrets_from_agent(tmp_path, monkeypatch):
    monkeypatch.setenv("HF_TOKEN", "hf_should_not_leak")
    fake_pi = _write_script(tmp_path / "fake_pi.sh", 'env\necho "HOME_IS=$HOME"\n')
    task = REPO_ROOT / "tasks" / "repo_cli.log-window"
    proxy = CaptureProxyServer("http://127.0.0.1:9", port=0)
    rec = run_colab_pi_rollout(task, 0, 0, proxy, "m", timeout_sec=30, pi_bin=str(fake_pi))
    assert "HOME_IS=" in rec.agent_output_tail
    assert "hf_should_not_leak" not in rec.agent_output_tail
    assert rec.env_reward == 0.0  # unmodified buggy task still fails its hidden verifier


def test_docker_argv_mounts_only_workspace_and_model_config(tmp_path):
    app = tmp_path / "app"
    models = tmp_path / "models.json"
    argv = build_docker_agent_argv(
        container_name="c", image="pi-rl-base:1.5.2", app_dir=app, models_json=models, pi_args=["--print", "x"]
    )
    mounts = [argv[i + 1] for i, a in enumerate(argv) if a == "--volume"]
    assert mounts == [f"{app}:/app:rw", f"{models}:/home/agent/.pi/agent/models.json:ro"]
    joined = " ".join(argv)
    assert "/tests" not in joined and "solution" not in joined
    envs = [argv[i + 1] for i, a in enumerate(argv) if a == "--env"]
    assert all(not e.startswith(("HF_TOKEN", "BASETEN", "TINKER")) for e in envs)
    assert "--env-file" not in argv


@pytest.mark.skipif(shutil.which("docker") is None, reason="docker CLI not installed")
def test_docker_rollout_smoke(tmp_path):
    probe = subprocess.run(["docker", "image", "inspect", "pi-rl-base:1.5.2"], capture_output=True, check=False)
    if probe.returncode != 0:
        pytest.skip("Docker daemon or pi-rl-base:1.5.2 image not available")
    task = REPO_ROOT / "tasks" / "repo_cli.log-window"
    proxy = CaptureProxyServer("http://127.0.0.1:9", port=0)
    rec = run_colab_pi_rollout(task, 0, 0, proxy, "m", timeout_sec=60, sandbox="docker")
    assert rec.env_reward == 0.0


# --- Finding: log-window contract counts blank lines as malformed ---------------------------


def test_log_window_instruction_matches_verifier():
    text = (REPO_ROOT / "tasks" / "repo_cli.log-window" / "instruction.md").read_text(encoding="utf-8")
    assert "are **not** counted" in text
    assert "Blank lines or malformed JSON lines" not in text
