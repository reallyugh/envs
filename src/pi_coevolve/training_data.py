"""Turn captured rollout traces into GRPO training samples, with explicit drop accounting.

Rules (see SPEC.md sections 4 and 6):
  - A turn is trained with the sampling temperature it was sampled under, because vLLM's
    `processed_logprobs` are post-temperature. Turns with an unknown temperature, a temperature
    <= 0, or nucleus sampling (`top_p < 1`) are dropped: their old log probabilities cannot be
    reproduced from raw logits.
  - Over-length turns are dropped, never left-truncated. Truncating the prompt changes the context
    the old log probabilities were computed under.
  - If any task group has a learning signal but no turn survives, that is a capture or config bug,
    not a no-signal round, and `require_trainable_samples` raises.
  - When a `model_family` is given, rollouts tagged with another family, or untagged legacy rollouts,
    are dropped before advantages are computed. Token IDs from one tokenizer are meaningless to
    another model, so Qwen traces never reach an Inkling run.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .coevolve import compute_group_advantages

DROP_MISSING_TOKENS = "missing_tokens"
DROP_LOGP_MISMATCH = "logprob_length_mismatch"
DROP_OVER_LENGTH = "over_max_seq_len"
DROP_UNKNOWN_TEMPERATURE = "unknown_temperature"
DROP_NUCLEUS_SAMPLING = "top_p_below_1"
DROP_MODEL_FAMILY = "model_family_mismatch"


class NoTrainableSamplesError(RuntimeError):
    """Active (non-zero advantage) groups exist but every one of their turns was dropped."""


@dataclass
class TrainingBatch:
    samples: list[dict[str, Any]] = field(default_factory=list)
    trained_groups: int = 0
    dropped: Counter = field(default_factory=Counter)

    def to_metrics(self) -> dict[str, Any]:
        return {
            "trained_groups": self.trained_groups,
            "trainable_turns": len(self.samples),
            "dropped_turns": dict(self.dropped),
        }


def _turn_drop_reason(turn: dict[str, Any], max_seq_len: int) -> str | None:
    prompt_ids = turn.get("prompt_token_ids") or []
    comp_ids = turn.get("completion_token_ids") or []
    old_logps = turn.get("per_token_logps") or []
    if not prompt_ids or not comp_ids:
        return DROP_MISSING_TOKENS
    if len(comp_ids) != len(old_logps):
        return DROP_LOGP_MISMATCH
    if len(prompt_ids) + len(comp_ids) > max_seq_len:
        return DROP_OVER_LENGTH
    temperature = turn.get("sampling_temperature")
    if temperature is None or float(temperature) <= 0.0:
        return DROP_UNKNOWN_TEMPERATURE
    top_p = turn.get("sampling_top_p")
    if top_p is not None and float(top_p) < 1.0:
        return DROP_NUCLEUS_SAMPLING
    return None


def build_training_batch(
    rows: Iterable[dict[str, Any]],
    max_seq_len: int,
    model_family: str | None = None,
) -> TrainingBatch:
    """Group rollouts by task, compute group advantages and extract valid trainable turns."""
    batch = TrainingBatch()
    by_task: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        if model_family is not None and row.get("model_family") != model_family:
            batch.dropped[DROP_MODEL_FAMILY] += len(row.get("turns") or [])
            continue
        by_task[str(row["task_name"])].append(row)

    for task_name, group in by_task.items():
        advantages = compute_group_advantages([row.get("shaped_reward") for row in group])
        if not any(a is not None and abs(a) > 1e-8 for a in advantages):
            continue
        batch.trained_groups += 1

        for row, adv in zip(group, advantages, strict=True):
            if adv is None or abs(adv) <= 1e-8:
                continue
            for turn in row.get("turns") or []:
                reason = _turn_drop_reason(turn, max_seq_len)
                if reason is not None:
                    batch.dropped[reason] += 1
                    continue
                batch.samples.append(
                    {
                        "task_name": task_name,
                        "prompt_token_ids": [int(x) for x in turn["prompt_token_ids"]],
                        "completion_token_ids": [int(x) for x in turn["completion_token_ids"]],
                        "old_logps": [float(x) for x in turn["per_token_logps"]],
                        "temperature": float(turn["sampling_temperature"]),
                        "advantage": float(adv),
                    }
                )
    return batch


def load_training_batch(
    traces_jsonl: str | Path, max_seq_len: int, model_family: str | None = None
) -> TrainingBatch:
    rows = [
        json.loads(line)
        for line in Path(traces_jsonl).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    return build_training_batch(rows, max_seq_len=max_seq_len, model_family=model_family)


def require_trainable_samples(batch: TrainingBatch) -> bool:
    """Return False for a genuine no-signal round; raise if active groups yielded no samples."""
    if batch.trained_groups == 0:
        return False
    if not batch.samples:
        raise NoTrainableSamplesError(
            f"{batch.trained_groups} task group(s) had a learning signal but every turn was dropped: "
            f"{dict(batch.dropped)}. Check token/logprob capture and sampling parameters."
        )
    return True
