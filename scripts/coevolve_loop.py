#!/usr/bin/env python3
"""Multi-round Coevolution Driver for Qwen/Qwen3.8-27B + Earendil minimal Pi harness.

Supports Google Colab single-GPU phased mode (`--mode colab`, zero AWS/GCP spend):
  For each round r:
    1. Validate Harbor tasks locally (`--backend local`, no Docker needed).
    2. Start vLLM serving the base model + latest LoRA adapter (if round > 0).
    3. Start local `CaptureProxyServer` (records exact engine token IDs + processed logprobs
       and screens every tool call through `safeagents/pi_rl_guard.py`).
    4. Run G Pi rollouts per active task via Docker-free isolated workspaces (`colab_sandbox`).
    5. Shut down vLLM to release 100% of Colab GPU VRAM.
    6. Qualify tasks, retire mastered (100%) tasks into holdout, interleave active frontier.
    7. Run `scripts/train_colab_qlora_grpo.py` (4-bit NF4 QLoRA clipped GRPO) on exact traces.
    8. Persist `coevolution_state.json`, `metrics.csv` and `metrics.md`. The Colab notebook pushes
       them with the adapters to a private Hugging Face repo between rounds (no Google Drive).
"""

from __future__ import annotations

import argparse
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import json
import os
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from pi_coevolve.capture_proxy import CaptureProxyServer
from pi_coevolve.coevolve import (
    CoevolutionState,
    RoundMetrics,
    initial_curriculum,
    select_next_curriculum,
    summarize_rollouts_by_task,
    sync_dir,
    write_metrics,
)
from pi_coevolve.colab_sandbox import run_colab_pi_rollout
from pi_coevolve.config import load_recipe_config
from pi_coevolve.reward import RewardConfig
from pi_coevolve.validation import discover_harbor_tasks, validate_harbor_task


def _wait_for_http(url: str, proc: subprocess.Popen, log_path: Path, timeout_s: float = 900.0) -> None:
    started = time.monotonic()
    while time.monotonic() - started < timeout_s:
        if proc.poll() is not None:
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-2000:] if log_path.exists() else ""
            raise RuntimeError(f"vLLM exited early (rc={proc.returncode}):\n{tail}")
        try:
            with urllib.request.urlopen(url, timeout=3) as resp:
                if resp.status == 200:
                    return
        except Exception:
            pass
        time.sleep(3)
    raise RuntimeError(f"Timed out waiting for vLLM at {url}")


def _stop_proc(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait(timeout=5)


def _start_vllm(
    cfg_model: dict,
    adapter_path: str | None,
    port: int,
    log_path: Path,
) -> tuple[subprocess.Popen, str]:
    """Launch vLLM for rollout collection; returns `(proc, served_model_id)`."""
    model_name = str(cfg_model["name"])
    cmd = [
        "vllm",
        "serve",
        model_name,
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--trust-remote-code",
        "--max-model-len",
        str(cfg_model.get("max_model_len", 32768)),
        "--enable-auto-tool-choice",
        "--tool-call-parser",
        str(cfg_model.get("tool_call_parser", "qwen3_xml")),
        "--reasoning-parser",
        str(cfg_model.get("reasoning_parser", "qwen3")),
        "--default-chat-template-kwargs",
        json.dumps({"enable_thinking": bool(cfg_model.get("enable_thinking", False))}),
        "--gpu-memory-utilization",
        str(cfg_model.get("vllm_gpu_memory_utilization", 0.85)),
    ]

    quant = str(cfg_model.get("vllm_quantization", "")).strip()
    if quant:
        cmd.extend(["--quantization", quant])
        if quant == "bitsandbytes":
            cmd.extend(["--load-format", "bitsandbytes"])

    for arg in cfg_model.get("vllm_extra_args") or []:
        cmd.append(str(arg))

    served_model_id = model_name
    if adapter_path and Path(adapter_path).exists():
        served_model_id = "qwen3.8-pi"
        cmd.extend(["--lora-modules", f"{served_model_id}={Path(adapter_path).resolve()}"])

    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_fh = log_path.open("w", encoding="utf-8")
    proc = subprocess.Popen(cmd, stdout=log_fh, stderr=subprocess.STDOUT, start_new_session=True)
    _wait_for_http(f"http://127.0.0.1:{port}/health", proc, log_path)
    return proc, served_model_id


def _sync_to_drive(work_dir: Path, drive_root: Path | None) -> None:
    dest = sync_dir(work_dir, drive_root)
    if dest is not None:
        print(f"[coevolve] synced artifacts -> {dest}")


def collect_rollouts(
    task_dirs: list[Path],
    num_generations: int,
    max_concurrent_rollouts: int,
    traces_path: Path,
    **rollout_kwargs,
) -> list[dict]:
    """Run bounded independent attempts; only the coordinator writes traces.

    Completed rows are flushed immediately, including successful attempts that finish after
    another worker fails. On failure no new attempts are submitted, and running attempts are
    allowed to finish their existing timeout/cleanup path before the caller stops vLLM.
    """
    if max_concurrent_rollouts < 1:
        raise ValueError("grpo.max_concurrent_rollouts must be at least 1")
    jobs = iter(
        (task_dir, task_index, rollout_index)
        for task_index, task_dir in enumerate(task_dirs)
        for rollout_index in range(num_generations)
    )
    rollouts = []
    first_error = None
    with traces_path.open("w", encoding="utf-8") as trace_file:
        with ThreadPoolExecutor(max_workers=max_concurrent_rollouts) as executor:
            pending = set()

            def submit_next() -> None:
                job = next(jobs, None)
                if job is not None:
                    task_dir, task_index, rollout_index = job
                    pending.add(executor.submit(
                        run_colab_pi_rollout,
                        task_dir=task_dir,
                        task_index=task_index,
                        rollout_index=rollout_index,
                        **rollout_kwargs,
                    ))

            for _ in range(max_concurrent_rollouts):
                submit_next()
            while pending:
                completed, pending = wait(pending, return_when=FIRST_COMPLETED)
                for future in completed:
                    try:
                        record = future.result()
                    except Exception as exc:
                        if first_error is None:
                            first_error = exc
                        continue
                    row = record.to_dict()
                    rollouts.append(row)
                    trace_file.write(json.dumps(row) + "\n")
                    trace_file.flush()
                    print(
                        f"  [{record.task_name}] g={record.rollout_index + 1}/{num_generations} "
                        f"reward={record.env_reward} shaped={record.shaped_reward} "
                        f"tools={record.tool_call_count} blocked={record.blocked_tool_call_count}",
                        flush=True,
                    )
                if first_error is None:
                    for _ in completed:
                        submit_next()
    if first_error is not None:
        raise first_error
    # Completion order varies under concurrency; retain the serial ordering for training.
    return sorted(rollouts, key=lambda row: (row["task_index"], row["rollout_index"]))


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", type=Path, default=Path("configs/colab_single_gpu.yaml"))
    p.add_argument("--work-dir", type=Path, default=Path("runs/colab_coevolve"))
    p.add_argument("--rounds", type=int, default=None, help="Override number of coevolution rounds")
    p.add_argument("--vllm-port", type=int, default=8000)
    p.add_argument("--proxy-port", type=int, default=8100)
    p.add_argument("--skip-validation", action="store_true")
    p.add_argument("--drive-root", type=Path, default=None,
                   help="Optional directory to mirror the work dir into after each round. The Colab notebook "
                        "does not use it: it pushes to a private Hugging Face repo instead of mounting Drive.")
    p.add_argument(
        "--eval-only",
        action="store_true",
        help="Roll out and score tasks without training (always on for Inkling models)",
    )
    return p.parse_args()


def main() -> int:
    args = parse_args()
    cfg = load_recipe_config(args.config)
    work_dir = args.work_dir.resolve()
    work_dir.mkdir(parents=True, exist_ok=True)

    drive_root = args.drive_root
    if drive_root is None and cfg.coevolution.get("drive_root"):
        candidate = Path(str(cfg.coevolution["drive_root"]))
        if candidate.parent.exists():
            drive_root = candidate

    state_path = work_dir / "coevolution_state.json"
    if state_path.is_file():
        state = CoevolutionState.load(state_path)
        print(f"[coevolve] resumed from round {state.current_round}, adapter={state.latest_adapter_path}")
    else:
        state = CoevolutionState(model_name=str(cfg.model["name"]), harness=str(cfg.harness.get("name", "pi")))

    model_family = cfg.model_family
    if "inkling" in str(cfg.model.get("name", "")).lower():
        model_family = "inkling"
    eval_only = bool(args.eval_only) or model_family == "inkling"
    if model_family == "inkling":
        print(
            "[coevolve] Inkling model: the Colab path is eval-only. Train with scripts/hosted_rl_loop.py on Tinker. "
            "Set model.tool_call_parser / reasoning_parser / vllm_extra_args for Inkling yourself; the Qwen "
            "defaults do not apply and local vLLM support for Inkling 2 Mini is unconfirmed."
        )

    task_roots = cfg.dataset.get("local_tasks_dirs") or [cfg.dataset.get("local_tasks_dir", "tasks")]
    all_tasks = [t for root in task_roots for t in discover_harbor_tasks(Path(str(root)))]
    if not all_tasks:
        print(f"[coevolve] no Harbor tasks found in {task_roots}", file=sys.stderr)
        return 2

    if not args.skip_validation:
        valid_tasks = []
        for tdir in all_tasks:
            vres = validate_harbor_task(tdir, backend="local")
            if vres.passed:
                valid_tasks.append(tdir)
            else:
                print(f"[coevolve] skipping invalid task {tdir.name}: {vres.errors}")
        all_tasks = valid_tasks

    by_name = {t.name: t for t in all_tasks}
    active_names = initial_curriculum(
        state,
        list(by_name.keys()),
        max_per_family=int(cfg.dataset.get("max_tasks_per_repo", 40)),
    )

    rollout_sandbox = "docker" if str(cfg.harness.get("sandbox", "colab_local")) == "docker" else "colab_local"
    if rollout_sandbox == "colab_local":
        print(
            "[coevolve] WARNING: colab_local rollouts are not isolated; the agent can read any file the "
            "host user can. Set harness.sandbox: docker where a Docker daemon is available."
        )

    total_rounds = args.rounds or int(cfg.coevolution.get("rounds", 3))
    num_gen = int(cfg.grpo.get("num_generations", 4))
    concurrency = int(cfg.grpo.get("max_concurrent_rollouts", 1))
    if concurrency < 1:
        raise ValueError("grpo.max_concurrent_rollouts must be at least 1")
    reward_cfg = RewardConfig(
        w_tool_efficiency=float(cfg.reward.get("w_tool_efficiency", 0.1)),
        tool_budget=float(cfg.reward.get("tool_budget", 30.0)),
        min_correctness_for_bonus=float(cfg.reward.get("min_correctness_for_bonus", 1.0)),
    )

    for round_idx in range(state.current_round, total_rounds):
        round_dir = work_dir / f"round_{round_idx:02d}"
        round_dir.mkdir(parents=True, exist_ok=True)
        traces_path = round_dir / "traces.jsonl"
        print(f"\n=== Coevolution Round {round_idx + 1}/{total_rounds} ({len(active_names)} active tasks) ===")

        # Phase 1: Boot vLLM + CaptureProxyServer and collect Pi rollouts
        vllm_proc, served_model_id = _start_vllm(
            cfg.model,
            adapter_path=state.latest_adapter_path,
            port=args.vllm_port,
            log_path=round_dir / "vllm.log",
        )
        rollouts: list[dict] = []
        try:
            with CaptureProxyServer(
                upstream_vllm_url=f"http://127.0.0.1:{args.vllm_port}",
                port=args.proxy_port,
                enable_safeagents=True,
                temperature_override=float(cfg.grpo.get("temperature", 0.8)),
                top_p_override=float(cfg.grpo.get("top_p", 1.0)),
                request_token_ids=True,
            ) as proxy:
                print(f"[coevolve] collecting rollouts with concurrency={concurrency}", flush=True)
                rollouts = collect_rollouts(
                    [by_name[name] for name in active_names],
                    num_generations=num_gen,
                    max_concurrent_rollouts=concurrency,
                    traces_path=traces_path,
                    proxy=proxy,
                    model_id=served_model_id,
                    timeout_sec=float(cfg.harness.get("agent_timeout_sec", 600.0)),
                    reward_config=reward_cfg,
                    sandbox=rollout_sandbox,
                    agent_image=str(cfg.harness.get("agent_image", "pi-rl-base:1.5.2")),
                    model_family=model_family,
                )
        finally:
            print("[coevolve] shutting down vLLM to free Colab GPU VRAM for QLoRA GRPO update ...")
            _stop_proc(vllm_proc)
            time.sleep(3)

        # Phase 2: Qualify tasks & compute round statistics
        scores = summarize_rollouts_by_task(rollouts)
        next_curriculum, summary = select_next_curriculum(
            scores,
            min_solve_rate=float(cfg.coevolution.get("min_solve_rate", 0.01)),
            max_solve_rate=float(cfg.coevolution.get("max_solve_rate", 0.99)),
            max_per_family=int(cfg.dataset.get("max_tasks_per_repo", 40)),
        )
        mean_solve = sum(s.solve_rate for s in scores) / len(scores) if scores else 0.0
        tool_vals = [r["tool_call_count"] for r in rollouts if r.get("tool_call_count") is not None]
        mean_tools = sum(tool_vals) / len(tool_vals) if tool_vals else None
        blocked_total = sum(int(r.get("blocked_tool_call_count", 0)) for r in rollouts)
        env_rewards = [float(r["env_reward"]) for r in rollouts if r.get("env_reward") is not None]
        mean_reward = sum(env_rewards) / len(env_rewards) if env_rewards else None
        pass_rate = sum(1 for x in env_rewards if x >= 1.0) / len(env_rewards) if env_rewards else None

        # Phase 3: Run 4-bit QLoRA GRPO update on captured traces
        adapter_out = round_dir / "adapter"
        metrics_out = round_dir / "train_metrics.json"
        train_cmd = [
            sys.executable,
            str(Path("scripts/train_colab_qlora_grpo.py").resolve()),
            "--model",
            str(cfg.model["name"]),
            "--traces-jsonl",
            str(traces_path),
            "--output-dir",
            str(adapter_out),
            "--lora-r",
            str(cfg.lora.get("r", 32)),
            "--lora-alpha",
            str(cfg.lora.get("alpha", 64)),
            "--lora-target-modules",
            str(cfg.lora.get("target_modules", "all-linear")),
            "--learning-rate",
            str(cfg.grpo.get("learning_rate", 2e-5)),
            "--clip-eps",
            str(cfg.grpo.get("clip_eps", 0.2)),
            "--grad-accum-steps",
            str(cfg.grpo.get("grad_accum_steps", 4)),
            "--max-seq-len",
            str(cfg.grpo.get("max_seq_len", 16384)),
            "--epochs",
            str(cfg.grpo.get("epochs_per_round", 1)),
            "--metrics-out",
            str(metrics_out),
            "--lora-report",
            str(round_dir / "lora_modules.json"),
        ]
        if not cfg.model.get("load_in_4bit", True):
            train_cmd.append("--no-4bit")
        if state.latest_adapter_path:
            train_cmd.extend(["--init-adapter", state.latest_adapter_path])

        if eval_only:
            print("[coevolve] eval-only: skipping the training step")
            train_metrics = {}
        else:
            subprocess.run(train_cmd, check=True)
            train_metrics = json.loads(metrics_out.read_text(encoding="utf-8")) if metrics_out.exists() else {}

        if adapter_out.exists() and (adapter_out / "adapter_config.json").is_file():
            state.latest_adapter_path = str(adapter_out)

        for m in summary.mastered:
            if m.task_name not in state.mastered_holdout:
                state.mastered_holdout.append(m.task_name)

        state.history.append(
            RoundMetrics(
                round_index=round_idx,
                adapter_path=state.latest_adapter_path,
                evaluated_tasks=len(scores),
                qualified_tasks=[t.task_name for t in summary.qualified],
                mastered_tasks=[t.task_name for t in summary.mastered],
                unsolved_tasks=[t.task_name for t in summary.unsolved],
                mean_solve_rate=round(mean_solve, 4),
                mean_tool_calls=round(mean_tools, 2) if mean_tools is not None else None,
                blocked_tool_calls=blocked_total,
                trained_groups=int(train_metrics.get("trained_groups", 0)),
                mean_loss=train_metrics.get("mean_loss"),
                mean_reward=round(mean_reward, 4) if mean_reward is not None else None,
                pass_rate=round(pass_rate, 4) if pass_rate is not None else None,
            )
        )
        active_names = next_curriculum or active_names
        state.next_curriculum = list(active_names)
        state.current_round = round_idx + 1
        state.save(state_path)
        csv_path, _ = write_metrics(state, work_dir)
        print(f"[coevolve] round {round_idx + 1}: pass rate {pass_rate}, mean reward {mean_reward} -> {csv_path}")
        _sync_to_drive(work_dir, drive_root)

    print(f"\n[coevolve] completed {state.current_round} round(s). Latest adapter: {state.latest_adapter_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

