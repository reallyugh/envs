#!/usr/bin/env python3
"""Difficulty-qualify Harbor tasks with base Qwen/Qwen3.8-27B inside the Pi harness.

Runs k attempts per task (default 4, temp 0.8, thinking off) and keeps only tasks in the
active GRPO frontier (0 < solve_rate < 1) where group-relative advantages are non-zero.

Supports:
  - `--backend colab`: uses local `CaptureProxyServer` + Docker-free `colab_sandbox` against a running vLLM URL.
  - `--backend openenv`: invokes `openenv harbor rollout --harness pi` against any Harbor dataset/sandbox.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from pi_coevolve.capture_proxy import CaptureProxyServer
from pi_coevolve.coevolve import summarize_rollouts_by_task
from pi_coevolve.colab_sandbox import run_colab_pi_rollout
from pi_coevolve.interleaving import interleave_tasks_by_family
from pi_coevolve.qualification import TaskScore, qualify_tasks
from pi_coevolve.validation import discover_harbor_tasks


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--llm-url", required=True, help="OpenAI-compatible vLLM endpoint (e.g. http://127.0.0.1:8000)")
    p.add_argument("--model", default="Qwen/Qwen3.8-27B")
    p.add_argument("--tasks-dir", type=Path, default=Path("tasks"))
    p.add_argument("--dataset", default="", help="Optional Hub/Harbor dataset name for --backend openenv")
    p.add_argument("--backend", choices=("colab", "openenv"), default="colab")
    p.add_argument("--sandbox", default="hf-sandbox", help="Harbor sandbox when using --backend openenv")
    p.add_argument("--attempts", type=int, default=4, help="Rollouts per task (4 or 8 in HF recipe)")
    p.add_argument("--temperature", type=float, default=0.8)
    p.add_argument("--timeout-sec", type=float, default=600.0)
    p.add_argument("--min-solve-rate", type=float, default=0.01)
    p.add_argument("--max-solve-rate", type=float, default=0.99)
    p.add_argument("--report-out", type=Path, default=Path("runs/qualification_report.json"))
    p.add_argument("--indices-out", type=Path, default=Path("runs/qualified_indices.txt"))
    return p.parse_args()


def _qualify_colab(args: argparse.Namespace) -> list[TaskScore]:
    tasks = discover_harbor_tasks(args.tasks_dir)
    if not tasks:
        raise SystemExit(f"No Harbor tasks found under {args.tasks_dir}")
    ordered_names = interleave_tasks_by_family([t.name for t in tasks])
    by_name = {t.name: t for t in tasks}

    rollouts: list[dict] = []
    with CaptureProxyServer(
        upstream_vllm_url=args.llm_url,
        port=0,
        enable_safeagents=True,
        temperature_override=args.temperature,
        request_token_ids=False,
    ) as proxy:
        for idx, name in enumerate(ordered_names):
            for k in range(args.attempts):
                rec = run_colab_pi_rollout(
                    task_dir=by_name[name],
                    task_index=idx,
                    rollout_index=k,
                    proxy=proxy,
                    model_id=args.model,
                    timeout_sec=args.timeout_sec,
                )
                rollouts.append(rec.to_dict())
                print(f"[{name}] attempt {k + 1}/{args.attempts}: reward={rec.env_reward} tools={rec.tool_call_count}")
    return summarize_rollouts_by_task(rollouts)


def _qualify_openenv(args: argparse.Namespace) -> list[TaskScore]:
    dataset = args.dataset or str(args.tasks_dir.resolve())
    tasks = discover_harbor_tasks(args.tasks_dir)
    n_tasks = len(tasks) if not args.dataset else 32
    scores: list[TaskScore] = []

    with tempfile.TemporaryDirectory(prefix="openenv_qual_") as tmp:
        for idx in range(n_tasks):
            rewards: list[float] = []
            task_name = tasks[idx].name if idx < len(tasks) else f"task_{idx}"
            for k in range(args.attempts):
                out_file = Path(tmp) / f"t{idx}_k{k}.json"
                cmd = [
                    "openenv",
                    "harbor",
                    "rollout",
                    "--llm-url",
                    args.llm_url,
                    "--model",
                    args.model,
                    "--dataset",
                    dataset,
                    "--task-index",
                    str(idx),
                    "-n",
                    "1",
                    "--harness",
                    "pi",
                    "--sandbox",
                    args.sandbox,
                    "--out",
                    str(out_file),
                ]
                proc = subprocess.run(cmd, check=False)
                if proc.returncode == 0 and out_file.is_file():
                    payload = json.loads(out_file.read_text(encoding="utf-8"))
                    if isinstance(payload, list) and payload:
                        payload = payload[0]
                    if payload.get("reward") is not None:
                        rewards.append(float(payload["reward"]))
            scores.append(TaskScore(task_name=task_name, task_index=idx, rewards=rewards))
    return scores


def main() -> int:
    args = parse_args()
    scores = _qualify_colab(args) if args.backend == "colab" else _qualify_openenv(args)
    summary = qualify_tasks(
        scores,
        min_solve_rate=args.min_solve_rate,
        max_solve_rate=args.max_solve_rate,
    )

    args.report_out.parent.mkdir(parents=True, exist_ok=True)
    args.report_out.write_text(json.dumps(summary.to_dict(), indent=2), encoding="utf-8")

    args.indices_out.parent.mkdir(parents=True, exist_ok=True)
    args.indices_out.write_text(
        ",".join(str(i) for i in summary.qualified_indices) + "\n",
        encoding="utf-8",
    )

    print(
        f"\nQualification complete: qualified={len(summary.qualified)}, "
        f"mastered={len(summary.mastered)}, unsolved={len(summary.unsolved)}"
    )
    print(f"Report:  {args.report_out}")
    print(f"Indices: {args.indices_out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
