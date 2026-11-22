"""Reward shaping for Qwen3.8-27B + Pi harness RL rollouts.

Matches the `harness-adapters-at-scale` reward formulation:
    reward = correctness + w_tool_efficiency * clip(1 - n_tool_calls / tool_budget, 0, 1)
where the tool-efficiency bonus (weight 0.1) is only awarded on solved rollouts
(`correctness >= min_correctness_for_bonus`), preventing reward hacking via short failed rollouts.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RewardConfig:
    w_tool_efficiency: float = 0.1
    tool_budget: float = 30.0
    min_correctness_for_bonus: float = 1.0


def tool_efficiency(n_tool_calls: int | None, tool_budget: float = 30.0) -> float | None:
    """Return `clip(1 - n_tool_calls / tool_budget, 0, 1)`, or `None` if unavailable."""
    if n_tool_calls is None or tool_budget <= 0:
        return None
    if n_tool_calls < 0:
        return 1.0
    return max(0.0, min(1.0, 1.0 - (n_tool_calls / tool_budget)))


def compute_harbor_reward(
    env_reward: float | None,
    tool_call_count: int | None = None,
    timed_out: bool = False,
    config: RewardConfig | None = None,
) -> float | None:
    """Compute scalar GRPO reward from verifier score and tool call count.

    Returns `None` when the verifier failed to grade (`env_reward is None`), so GRPO
    excludes the rollout from the group baseline instead of penalizing infrastructure errors.
    """
    if env_reward is None:
        logger.warning("Verifier did not produce a score (tool_calls=%s); excluding rollout", tool_call_count)
        return None

    cfg = config or RewardConfig()
    correctness = float(env_reward)
    if timed_out:
        logger.info("Agent timed out; retaining verifier correctness=%.3f", correctness)

    reward = correctness
    if correctness >= cfg.min_correctness_for_bonus and cfg.w_tool_efficiency > 0:
        eff = tool_efficiency(tool_call_count, tool_budget=cfg.tool_budget)
        if eff is not None:
            reward += cfg.w_tool_efficiency * eff

    return reward


def make_trl_rollout_reward_fn(config: RewardConfig | None = None):
    """Build a `rollout_reward_fn(outcome: HarnessRolloutOutcome) -> float | None` for TRL."""
    cfg = config or RewardConfig()

    def _reward_fn(outcome: Any) -> float | None:
        return compute_harbor_reward(
            env_reward=getattr(outcome, "env_reward", None),
            tool_call_count=getattr(outcome, "tool_call_count", None),
            timed_out=bool(getattr(outcome, "timed_out", False)),
            config=cfg,
        )

    return _reward_fn
