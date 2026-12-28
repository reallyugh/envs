"""Coevolution state machine and GRPO group advantage computation.

Coordinates iterative coevolution rounds between:
  - The policy LoRA adapter (`Qwen/Qwen3.8-27B` + Pi LoRA, or a smaller dry-run model on Colab T4)
  - The task curriculum (retiring saturated tasks, keeping active frontier tasks with non-zero GRPO
    variance, interleaving by repository family, and optionally replenishing via Repo2RLEnv)

State persists cleanly to JSON (`coevolution_state.json`, e.g., on Google Drive in Colab) so
sessions can resume seamlessly after Colab timeouts.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Sequence

from .interleaving import interleave_tasks_by_family
from .qualification import QualificationSummary, TaskScore, qualify_tasks


@dataclass
class RoundMetrics:
    round_index: int
    adapter_path: str | None
    evaluated_tasks: int
    qualified_tasks: list[str]
    mastered_tasks: list[str]
    unsolved_tasks: list[str]
    mean_solve_rate: float
    mean_tool_calls: float | None
    blocked_tool_calls: int = 0
    trained_groups: int = 0
    mean_loss: float | None = None
    mean_reward: float | None = None  # mean verifier reward over this round's rollouts (0..1)
    pass_rate: float | None = None  # share of rollouts whose verifier passed


@dataclass
class CoevolutionState:
    model_name: str
    harness: str = "pi"
    current_round: int = 0
    latest_adapter_path: str | None = None
    mastered_holdout: list[str] = field(default_factory=list)
    history: list[RoundMetrics] = field(default_factory=list)
    # Curriculum selected at the end of the last completed round. Restored as-is on resume so a
    # disconnect never changes the training schedule. `None` means no round has completed yet.
    next_curriculum: list[str] | None = None

    def save(self, path: str | Path) -> None:
        """Write state atomically so a crash mid-write never leaves a truncated state file."""
        dest = Path(path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.name}.", dir=dest.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(asdict(self), fh, indent=2)
            os.replace(tmp_name, dest)
        except BaseException:
            Path(tmp_name).unlink(missing_ok=True)
            raise

    @classmethod
    def load(cls, path: str | Path) -> "CoevolutionState":
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        history = [RoundMetrics(**item) for item in raw.get("history", [])]
        return cls(
            model_name=raw["model_name"],
            harness=raw.get("harness", "pi"),
            current_round=int(raw.get("current_round", 0)),
            latest_adapter_path=raw.get("latest_adapter_path"),
            mastered_holdout=list(raw.get("mastered_holdout", [])),
            history=history,
            next_curriculum=(
                list(raw["next_curriculum"]) if raw.get("next_curriculum") is not None else None
            ),
        )


def initial_curriculum(
    state: CoevolutionState,
    available_tasks: Sequence[str],
    *,
    max_per_family: int = 40,
) -> list[str]:
    """Curriculum for the next round to run.

    On resume, restores the curriculum saved by the last completed round, dropping only tasks that
    are no longer available. On a fresh run, starts from every non-mastered task.
    """
    available = list(available_tasks)
    if state.next_curriculum is not None:
        present = set(available)
        restored = [name for name in state.next_curriculum if name in present]
        if restored:
            return restored
    mastered = set(state.mastered_holdout)
    return interleave_tasks_by_family(
        [n for n in available if n not in mastered], max_per_family=max_per_family
    ) or interleave_tasks_by_family(available)


METRICS_COLUMNS = ("round", "evaluated_tasks", "rollouts_pass_rate", "mean_reward", "mean_solve_rate",
                   "mean_tool_calls", "blocked_tool_calls", "trained_groups", "mean_loss")


def write_metrics(state: "CoevolutionState", work_dir: str | Path) -> tuple[Path, Path]:
    """Write ``metrics.csv`` and ``metrics.md`` (one row per finished round) into ``work_dir``."""
    import csv

    work = Path(work_dir)
    rows = [{
        "round": m.round_index + 1, "evaluated_tasks": m.evaluated_tasks, "rollouts_pass_rate": m.pass_rate,
        "mean_reward": m.mean_reward, "mean_solve_rate": m.mean_solve_rate, "mean_tool_calls": m.mean_tool_calls,
        "blocked_tool_calls": m.blocked_tool_calls, "trained_groups": m.trained_groups, "mean_loss": m.mean_loss,
    } for m in state.history]
    csv_path, md_path = work / "metrics.csv", work / "metrics.md"
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=METRICS_COLUMNS)
        w.writeheader()
        w.writerows(rows)

    def fmt(v):
        return "–" if v is None else (f"{v:.3f}" if isinstance(v, float) else str(v))

    lines = [f"# {state.model_name}: reward per round", "",
             "| " + " | ".join(METRICS_COLUMNS) + " |", "|" + "---|" * len(METRICS_COLUMNS)]
    lines += ["| " + " | ".join(fmt(r[c]) for c in METRICS_COLUMNS) + " |" for r in rows]
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return csv_path, md_path


def sync_dir(src: str | Path, dest_root: str | Path | None) -> Path | None:
    """Mirror `src` to `dest_root/src.name`, refusing self-copies and recursive copies.

    Returns the destination path, or None when nothing was copied.
    """
    if not dest_root:
        return None
    src_path = Path(src).resolve()
    dest_root_path = Path(dest_root)
    if not dest_root_path.parent.exists():
        return None
    dest = (dest_root_path / src_path.name).resolve()
    if dest == src_path:
        return None  # work dir already lives on the mirror (e.g. Colab run_dir inside Drive)
    if dest.is_relative_to(src_path):
        raise ValueError(f"refusing to mirror {src_path} into its own subdirectory {dest}")
    dest_root_path.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src_path, dest, dirs_exist_ok=True)
    return dest


def compute_group_advantages(
    rewards: Sequence[float | None],
    eps: float = 1e-6,
) -> list[float | None]:
    """Compute GRPO group-relative normalized advantages `(r_i - mean) / (std + eps)`.

    Unscored rollouts (`None`) remain `None` and do not affect the group baseline.
    If all valid rollouts have identical reward (zero variance), returns `0.0` for each valid
    rollout so the caller can skip zero-signal groups cleanly.
    """
    valid = [r for r in rewards if r is not None]
    if len(valid) < 2:
        return [None if r is None else 0.0 for r in rewards]

    mean = sum(valid) / len(valid)
    var = sum((r - mean) ** 2 for r in valid) / len(valid)
    std = math.sqrt(var)
    if std < eps:
        return [None if r is None else 0.0 for r in rewards]

    return [None if r is None else (r - mean) / (std + eps) for r in rewards]


def select_next_curriculum(
    scores: Sequence[TaskScore],
    *,
    min_solve_rate: float = 0.01,
    max_solve_rate: float = 0.99,
    max_per_family: int = 40,
    include_unsolved_fallback: bool = True,
) -> tuple[list[str], QualificationSummary]:
    """Select the next coevolution round's family-interleaved task curriculum.

    Prefers tasks in the qualified frontier (`min_solve_rate <= solve_rate <= max_solve_rate`).
    If no tasks fall strictly in the frontier yet (e.g., on a tiny smoke-test set), falls back
    to unsolved tasks (and finally all tasks) when `include_unsolved_fallback=True`.
    """
    summary = qualify_tasks(scores, min_solve_rate=min_solve_rate, max_solve_rate=max_solve_rate)
    candidates = [t.task_name for t in summary.qualified]

    if not candidates and include_unsolved_fallback:
        candidates = [t.task_name for t in summary.unsolved]
    if not candidates and include_unsolved_fallback:
        candidates = [t.task_name for t in scores]

    ordered = interleave_tasks_by_family(candidates, max_per_family=max_per_family)
    return ordered, summary


def summarize_rollouts_by_task(
    rollouts: Sequence[dict[str, Any]],
) -> list[TaskScore]:
    """Aggregate raw rollout dicts (from ColabRolloutRecord or Harbor JSON) into TaskScore entries."""
    grouped: dict[str, dict[str, Any]] = {}
    for row in rollouts:
        name = str(row["task_name"])
        idx = int(row.get("task_index", 0))
        entry = grouped.setdefault(name, {"index": idx, "rewards": [], "tool_calls": []})
        if row.get("env_reward") is not None:
            entry["rewards"].append(float(row["env_reward"]))
        if row.get("tool_call_count") is not None:
            entry["tool_calls"].append(int(row["tool_call_count"]))

    scores: list[TaskScore] = []
    for name in sorted(grouped, key=lambda n: (grouped[n]["index"], n)):
        data = grouped[name]
        tcs = data["tool_calls"]
        mean_tc = (sum(tcs) / len(tcs)) if tcs else None
        scores.append(
            TaskScore(
                task_name=name,
                task_index=data["index"],
                rewards=data["rewards"],
                mean_tool_calls=mean_tc,
            )
        )
    return scores
