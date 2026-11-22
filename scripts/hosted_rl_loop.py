#!/usr/bin/env python3
"""Hosted coevolution driver: Pi rollouts sampled and trained on a hosted LoRA backend (Tinker).

Runs on any CPU machine with Docker. No local GPU, vLLM or Colab runtime (SPEC.md sections 1, 6).

Per round:
  1. Start the capture proxy with the hosted shim as its upstream (SPEC.md 3).
  2. Run G Pi rollouts per active task, each in a fresh Docker container (SPEC.md 5).
  3. Qualify tasks and pick the next frontier (unchanged from the Colab loop).
  4. Build a batch of this model family's turns only, then one `train_step` (SPEC.md 6).
  5. Refresh the sampler, save a checkpoint, save state atomically (SPEC.md 7).

On a fresh run, the logprob agreement check (SPEC.md 4.3) runs before the first training step and
stops the run if it fails. The spend cap in `backend.spend_cap_usd` stops the run before it is
exceeded, and the hosted session is always closed on exit.
"""

from __future__ import annotations

import argparse
import json
import signal
import sys
from itertools import cycle, islice
from pathlib import Path

from pi_coevolve.backends.base import SamplingSpec, SpendCapExceeded, datums_from_samples
from pi_coevolve.backends.factory import backend_from_config
from pi_coevolve.capture_proxy import CaptureProxyServer
from pi_coevolve.coevolve import (
    CoevolutionState,
    RoundMetrics,
    initial_curriculum,
    select_next_curriculum,
    summarize_rollouts_by_task,
)
from pi_coevolve.colab_sandbox import run_colab_pi_rollout
from pi_coevolve.config import load_recipe_config
from pi_coevolve.logprob_check import check_logprob_agreement
from pi_coevolve.reward import RewardConfig
from pi_coevolve.shim import HostedChatUpstream, make_render_adapter
from pi_coevolve.training_data import NoTrainableSamplesError, build_training_batch, require_trainable_samples
from pi_coevolve.validation import discover_harbor_tasks, validate_harbor_task


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--config", type=Path, default=Path("configs/hosted_tinker_inkling2_mini.yaml"))
    p.add_argument("--work-dir", type=Path, default=Path("runs/hosted_inkling2_mini"))
    p.add_argument("--rounds", type=int, default=None)
    p.add_argument("--proxy-port", type=int, default=8100)
    p.add_argument("--skip-validation", action="store_true")
    return p.parse_args()


def _raise_interrupt(signum: int, _frame: object) -> None:
    raise KeyboardInterrupt(f"signal {signum}")


def _run_logprob_check(cfg, backend, adapter, tasks: list[Path]) -> dict:
    check_cfg = cfg.raw.get("logprob_check", {})
    n = int(check_cfg.get("samples", 16))
    prompts = []
    for tdir in islice(cycle(tasks), n):
        instruction = (tdir / "instruction.md").read_text(encoding="utf-8")
        ids, _ = adapter.render([{"role": "user", "content": instruction}], None)
        prompts.append(ids)
    spec = SamplingSpec(
        max_tokens=int(check_cfg.get("max_tokens", 256)),
        temperature=float(cfg.grpo.get("temperature", 1.0)),
        top_p=float(cfg.grpo.get("top_p", 1.0)),
        stop=adapter.stop(),
    )
    report = check_logprob_agreement(
        backend.sampler(),
        prompts,
        spec,
        mean_abs_tol=float(check_cfg.get("mean_abs_tol_nats", 0.02)),
        max_abs_tol=float(check_cfg.get("max_abs_tol_nats", 0.5)),
    )
    return report.to_dict()


def main() -> int:
    args = parse_args()
    cfg = load_recipe_config(args.config)
    if not cfg.is_hosted:
        print("[hosted] config has no backend block; use scripts/coevolve_loop.py for local vLLM", file=sys.stderr)
        return 2
    if str(cfg.harness.get("sandbox")) != "docker":
        print("[hosted] hosted runs require harness.sandbox: docker (SPEC.md 5.2)", file=sys.stderr)
        return 2

    work_dir = args.work_dir.resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    state_path = work_dir / "coevolution_state.json"
    base_model = str(cfg.backend["base_model"])
    if state_path.is_file():
        state = CoevolutionState.load(state_path)
        if state.model_name != base_model:
            print(f"[hosted] state in {work_dir} is for {state.model_name}, not {base_model}", file=sys.stderr)
            return 2
        print(f"[hosted] resuming at round {state.current_round} from {state.latest_adapter_path}")
    else:
        state = CoevolutionState(model_name=base_model, harness=str(cfg.harness.get("name", "pi")))

    tasks_root = Path(str(cfg.dataset.get("local_tasks_dir", "tasks")))
    all_tasks = discover_harbor_tasks(tasks_root)
    if not args.skip_validation:
        all_tasks = [t for t in all_tasks if validate_harbor_task(t, backend="local").passed]
    if not all_tasks:
        print(f"[hosted] no valid Harbor tasks in {tasks_root}", file=sys.stderr)
        return 2
    by_name = {t.name: t for t in all_tasks}
    active_names = initial_curriculum(
        state, list(by_name), max_per_family=int(cfg.dataset.get("max_tasks_per_repo", 40))
    )

    family = cfg.model_family
    adapter = make_render_adapter(family, cfg.model.get("reasoning_effort"))
    backend = backend_from_config(cfg)
    max_seq_len = int(cfg.backend.get("max_seq_len", 32768))
    temperature = float(cfg.grpo.get("temperature", 1.0))
    top_p = float(cfg.grpo.get("top_p", 1.0))
    num_gen = int(cfg.grpo.get("num_generations", 4))
    total_rounds = args.rounds or int(cfg.coevolution.get("rounds", 2))
    served_model_id = str(cfg.model.get("served_model_id", "inkling2-mini-pi"))
    reward_cfg = RewardConfig(
        w_tool_efficiency=float(cfg.reward.get("w_tool_efficiency", 0.1)),
        tool_budget=float(cfg.reward.get("tool_budget", 30.0)),
        min_correctness_for_bonus=float(cfg.reward.get("min_correctness_for_bonus", 1.0)),
    )

    signal.signal(signal.SIGTERM, _raise_interrupt)
    resume_from = state.latest_adapter_path if (state.latest_adapter_path or "").startswith("tinker://") else None
    exit_code = 0
    try:
        backend.start(resume_from=resume_from)
        print(f"[hosted] backend={cfg.backend.get('kind')} model={base_model} family={family} resume={resume_from}")

        if resume_from is None:
            check = _run_logprob_check(cfg, backend, adapter, all_tasks)
            (work_dir / "logprob_check.json").write_text(json.dumps(check, indent=2), encoding="utf-8")
            print(f"[hosted] logprob check: {json.dumps(check)}")
            if not check["passed"]:
                print("[hosted] logprob agreement check failed; not training (SPEC.md 4.3)", file=sys.stderr)
                exit_code = 1
                return exit_code

        upstream = HostedChatUpstream(
            adapter=adapter,
            sampler_provider=backend.sampler,
            max_seq_len=max_seq_len,
            default_max_tokens=int(cfg.grpo.get("max_completion_tokens", 8192)),
            max_concurrency=int(cfg.grpo.get("max_concurrent_rollouts", 4)),
            model_name=served_model_id,
        )

        for round_idx in range(state.current_round, total_rounds):
            round_dir = work_dir / f"round_{round_idx:02d}"
            round_dir.mkdir(parents=True, exist_ok=True)
            traces_path = round_dir / "traces.jsonl"
            sampler_name = backend.sampler().name
            print(f"\n=== Hosted round {round_idx + 1}/{total_rounds}: {len(active_names)} tasks, sampler {sampler_name} ===")

            rollouts: list[dict] = []
            with CaptureProxyServer(
                upstream_vllm_url="http://unused.invalid",
                port=args.proxy_port,
                enable_safeagents=True,
                temperature_override=temperature,
                top_p_override=top_p,
                upstream=upstream,
            ) as proxy, traces_path.open("w", encoding="utf-8") as fh:
                for t_idx, name in enumerate(active_names):
                    for g_idx in range(num_gen):
                        rec = run_colab_pi_rollout(
                            task_dir=by_name[name],
                            task_index=t_idx,
                            rollout_index=g_idx,
                            proxy=proxy,
                            model_id=served_model_id,
                            timeout_sec=float(cfg.harness.get("agent_timeout_sec", 600.0)),
                            reward_config=reward_cfg,
                            sandbox="docker",
                            agent_image=str(cfg.harness.get("agent_image", "pi-rl-base:1.5.2")),
                            model_family=family,
                        )
                        upstream.forget_session(rec.session_id)
                        row = rec.to_dict()
                        rollouts.append(row)
                        fh.write(json.dumps(row) + "\n")
                        fh.flush()
                        print(
                            f"  [{name}] g={g_idx + 1}/{num_gen} reward={rec.env_reward} "
                            f"shaped={rec.shaped_reward} tools={rec.tool_call_count} blocked={rec.blocked_tool_call_count}"
                        )

            turns = [t for r in rollouts for t in (r.get("turns") or [])]
            later_turns = [t for t in turns if t.get("prefix_mismatch") is not None]
            shim_stats = {
                "turns": len(turns),
                "parse_errors": sum(1 for t in turns if t.get("parse_error")),
                "prefix_mismatch_rate": (
                    sum(1 for t in later_turns if t["prefix_mismatch"]) / len(later_turns) if later_turns else None
                ),
            }

            scores = summarize_rollouts_by_task(rollouts)
            next_curriculum, summary = select_next_curriculum(
                scores,
                min_solve_rate=float(cfg.coevolution.get("min_solve_rate", 0.01)),
                max_solve_rate=float(cfg.coevolution.get("max_solve_rate", 0.99)),
                max_per_family=int(cfg.dataset.get("max_tasks_per_repo", 40)),
            )

            batch = build_training_batch(rollouts, max_seq_len=max_seq_len, model_family=family)
            step = None
            try:
                if require_trainable_samples(batch):
                    step = backend.train_step(
                        datums_from_samples(batch.samples),
                        loss=str(cfg.grpo.get("loss", "ppo")),  # type: ignore[arg-type]
                        learning_rate=float(cfg.grpo.get("learning_rate", 2e-5)),
                    )
                    backend.refresh_sampler(f"round_{round_idx:02d}")
                    state.latest_adapter_path = backend.save(f"round_{round_idx:02d}")
                else:
                    print("[hosted] no_signal: no task group had a non-zero advantage; skipping the step")
            except NoTrainableSamplesError as exc:
                print(f"[hosted] round failed, state not advanced: {exc}", file=sys.stderr)
                exit_code = 3
                return exit_code

            metrics = {
                **batch.to_metrics(),
                "shim": shim_stats,
                "step": None if step is None else {"datums": step.datums, "tokens": step.tokens, "loss": step.loss},
                "spend": backend.meter.to_dict(),
                "checkpoint": state.latest_adapter_path,
                "sampler_at_rollout": sampler_name,
            }
            (round_dir / "train_metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")

            for m in summary.mastered:
                if m.task_name not in state.mastered_holdout:
                    state.mastered_holdout.append(m.task_name)
            tool_vals = [r["tool_call_count"] for r in rollouts if r.get("tool_call_count") is not None]
            state.history.append(
                RoundMetrics(
                    round_index=round_idx,
                    adapter_path=state.latest_adapter_path,
                    evaluated_tasks=len(scores),
                    qualified_tasks=[t.task_name for t in summary.qualified],
                    mastered_tasks=[t.task_name for t in summary.mastered],
                    unsolved_tasks=[t.task_name for t in summary.unsolved],
                    mean_solve_rate=round(sum(s.solve_rate for s in scores) / len(scores), 4) if scores else 0.0,
                    mean_tool_calls=round(sum(tool_vals) / len(tool_vals), 2) if tool_vals else None,
                    blocked_tool_calls=sum(int(r.get("blocked_tool_call_count", 0)) for r in rollouts),
                    trained_groups=batch.trained_groups,
                    mean_loss=None if step is None else step.loss,
                )
            )
            active_names = next_curriculum or active_names
            state.next_curriculum = list(active_names)
            state.current_round = round_idx + 1
            state.save(state_path)
            print(f"[hosted] round {round_idx + 1} done: {json.dumps(metrics['spend'])}")
    except SpendCapExceeded as exc:
        print(f"[hosted] stopped at the spend cap, state not advanced for this round: {exc}", file=sys.stderr)
        exit_code = 4
    except KeyboardInterrupt:
        print("[hosted] interrupted; closing the hosted session", file=sys.stderr)
        exit_code = 130
    except Exception:
        exit_code = 1
        raise
    finally:
        backend.close({0: "success", 130: "interrupted", 4: "interrupted"}.get(exit_code, "errored"))
        print(f"[hosted] spend estimate: {json.dumps(backend.meter.to_dict())}")

    if exit_code == 0:
        print(f"\n[hosted] completed {state.current_round} round(s). Latest checkpoint: {state.latest_adapter_path}")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
