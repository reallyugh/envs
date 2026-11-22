#!/usr/bin/env python3
"""2xGPU / GCP / HF Jobs AsyncGRPO training script for Qwen/Qwen3.8-27B + Pi harness.

Directly adapts TRL's `examples/async_grpo_harbor/async_grpo_harbor.py` with the exact
hyperparameters from Hugging Face's `harness-adapters-at-scale` / `Qwen3.8-27B-pi-adapted`:
  - Base model: `Qwen/Qwen3.8-27B` (thinking OFF)
  - Harness: `pi` (Earendil minimal agent harness, v1.5.2)
  - LoRA: `r=32, alpha=64, target_modules="all-linear"`
  - LR: `2e-5`, `temperature=0.8`, `top_p=1.0`, `num_generations=8`, `max_staleness=16`
  - Reward: verifier correctness + 0.1 tool-efficiency bonus on solved rollouts
  - Dataset ordering: family-interleaved across repositories (capped per repo)
"""

from __future__ import annotations

import argparse
import logging
import os
import pathlib
import uuid
from functools import partial

from pi_coevolve.interleaving import interleave_tasks_by_family
from pi_coevolve.reward import RewardConfig, make_trl_rollout_reward_fn

logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def parse_task_indices(spec: str) -> list[int] | None:
    spec = (spec or "").strip()
    if not spec:
        return None
    if spec.startswith("@"):
        spec = pathlib.Path(spec[1:]).read_text(encoding="utf-8")
    return [int(x) for x in spec.replace("\n", ",").split(",") if x.strip()]


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--server", default="http://127.0.0.1:8200", help="Running `openenv harbor serve` URL")
    p.add_argument("--vllm-url", required=True, help="vLLM server URL (GPU 0)")
    p.add_argument("--model", default="Qwen/Qwen3.8-27B")
    p.add_argument("--split", required=True, help="Harbor dataset split served by OpenEnv")
    p.add_argument("--harness", default="pi")
    p.add_argument("--sandbox", default="docker", help="`docker`, `hf-sandbox`, or `e2b`")
    p.add_argument("--reward-key", default="")
    p.add_argument("--n-tasks", type=int, default=750)
    p.add_argument("--max-per-repo", type=int, default=40)
    p.add_argument("--task-indices", default="", help="Comma-separated indices or @path to qualified list")
    p.add_argument("--num-generations", type=int, default=8)
    p.add_argument("--max-concurrent-rollouts", type=int, default=64)
    p.add_argument("--max-completion-length", type=int, default=16384)
    p.add_argument("--max-steps", type=int, default=200)
    p.add_argument("--save-steps", type=int, default=20)
    p.add_argument("--save-total-limit", type=int, default=5)
    p.add_argument("--learning-rate", type=float, default=2e-5)
    p.add_argument("--temperature", type=float, default=0.8)
    p.add_argument("--max-staleness", type=int, default=16)
    p.add_argument("--agent-timeout", type=float, default=1800.0)
    p.add_argument("--agent-step-limit", type=int, default=50)
    p.add_argument("--per-device-train-batch-size", type=int, default=1)
    p.add_argument("--gradient-accumulation-steps", type=int, default=16)
    p.add_argument("--lora-r", type=int, default=32)
    p.add_argument("--lora-alpha", type=int, default=64)
    p.add_argument("--lora-target-modules", default="all-linear")
    p.add_argument("--w-tool-efficiency", type=float, default=0.1)
    p.add_argument("--tool-budget", type=float, default=30.0)
    p.add_argument("--output-dir", default=None)
    p.add_argument("--project", default="qwen38-27b-pi-coevolve")
    p.add_argument("--trackio-space-id", default=None)
    p.add_argument("--run-name", default=None)
    return p.parse_args()


def main() -> None:
    args = parse_args()

    from datasets import Dataset
    from harbor_env.harness import HarborSessionFactory
    from peft import LoraConfig
    from transformers import AutoTokenizer
    from trl import AsyncGRPOConfig
    from trl.experimental.async_grpo.openenv_harness import HarnessAsyncGRPOTrainer

    stamp = os.environ.get("SLURM_JOB_ID") or os.environ.get("HF_JOB_ID") or os.environ.get("JOB_ID") or "local"
    stamp = f"{stamp}-{uuid.uuid4().hex[:8]}"
    run_name = args.run_name or f"{args.model.split('/')[-1]}-{args.harness}-{args.max_steps}steps-{stamp}"
    output_dir = args.output_dir or f"runs/async_grpo_pi/{run_name}"

    factory = partial(
        HarborSessionFactory,
        args.server,
        split=args.split,
        harness=args.harness,
        sandbox=args.sandbox,
        llm_url=args.vllm_url,
        model=args.model,
        agent_timeout_sec=args.agent_timeout,
        agent_step_limit=args.agent_step_limit,
        reward_key=args.reward_key,
        num_tasks=args.n_tasks,
        indices=parse_task_indices(args.task_indices),
    )

    metadata_factory = factory()
    try:
        rows = metadata_factory.prompt_rows()
    finally:
        if getattr(metadata_factory, "_env", None) is not None:
            metadata_factory._env.close()

    # Interleave rows by repository family (name up to first '.') if task_name metadata is present.
    if rows and "task_name" in rows[0]:
        by_name = {r["task_name"]: r for r in rows}
        ordered_names = interleave_tasks_by_family(list(by_name.keys()), max_per_family=args.max_per_repo)
        rows = [by_name[n] for n in ordered_names]

    dataset = Dataset.from_list(rows)
    tokenizer = AutoTokenizer.from_pretrained(args.model)

    config = AsyncGRPOConfig(
        output_dir=output_dir,
        save_strategy="steps",
        save_steps=args.save_steps,
        save_total_limit=args.save_total_limit or None,
        per_device_train_batch_size=args.per_device_train_batch_size,
        gradient_accumulation_steps=args.gradient_accumulation_steps,
        num_generations=args.num_generations,
        max_completion_length=args.max_completion_length,
        max_steps=args.max_steps,
        learning_rate=args.learning_rate,
        temperature=args.temperature,
        top_p=1.0,
        top_k=-1,
        chat_template_kwargs={"enable_thinking": False},
        max_concurrent_rollouts=args.max_concurrent_rollouts,
        max_staleness=args.max_staleness,
        vllm_server_base_url=args.vllm_url,
        optim="adamw_torch",
        dtype="bfloat16",
        bf16=True,
        activation_checkpointing=True,
        activation_checkpointing_kwargs={"use_reentrant": False},
        report_to="trackio",
        project=args.project,
        trackio_space_id=args.trackio_space_id,
        run_name=run_name,
        log_completions=True,
        num_completions_to_print=2,
        logging_steps=1,
        seed=0,
    )

    peft_config = None
    if args.lora_r:
        target_modules = args.lora_target_modules
        if target_modules != "all-linear":
            target_modules = [m.strip() for m in target_modules.split(",") if m.strip()]
        peft_config = LoraConfig(
            r=args.lora_r,
            lora_alpha=args.lora_alpha or 2 * args.lora_r,
            target_modules=target_modules,
        )

    reward_fn = make_trl_rollout_reward_fn(
        RewardConfig(
            w_tool_efficiency=args.w_tool_efficiency,
            tool_budget=args.tool_budget,
        )
    )

    trainer = HarnessAsyncGRPOTrainer(
        model=args.model,
        harness_session_factory=factory,
        args=config,
        train_dataset=dataset,
        processing_class=tokenizer,
        rollout_reward_fn=reward_fn,
        peft_config=peft_config,
    )
    trainer.train()
    trainer.save_model()


if __name__ == "__main__":
    main()
