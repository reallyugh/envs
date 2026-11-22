from types import SimpleNamespace

import pytest

from pi_coevolve.reward import RewardConfig, compute_harbor_reward, make_trl_rollout_reward_fn, tool_efficiency


def test_tool_efficiency_bounds():
    assert tool_efficiency(0, tool_budget=30.0) == pytest.approx(1.0)
    assert tool_efficiency(15, tool_budget=30.0) == pytest.approx(0.5)
    assert tool_efficiency(30, tool_budget=30.0) == pytest.approx(0.0)
    assert tool_efficiency(99, tool_budget=30.0) == pytest.approx(0.0)
    assert tool_efficiency(None, tool_budget=30.0) is None


def test_reward_only_adds_efficiency_bonus_when_solved():
    cfg = RewardConfig(w_tool_efficiency=0.1, tool_budget=30.0, min_correctness_for_bonus=1.0)
    # Solved with 6 calls -> 1.0 + 0.1 * (1 - 6/30) = 1.08
    assert compute_harbor_reward(1.0, tool_call_count=6, config=cfg) == pytest.approx(1.08)
    # Failed with 1 call -> NO efficiency bonus (prevents short-failure reward hacking)
    assert compute_harbor_reward(0.0, tool_call_count=1, config=cfg) == pytest.approx(0.0)
    # Unscored verifier -> None (excluded from GRPO baseline)
    assert compute_harbor_reward(None, tool_call_count=5, config=cfg) is None


def test_trl_rollout_reward_adapter():
    fn = make_trl_rollout_reward_fn(RewardConfig(w_tool_efficiency=0.1, tool_budget=20.0))
    outcome = SimpleNamespace(env_reward=1.0, tool_call_count=10, timed_out=False)
    assert fn(outcome) == pytest.approx(1.05)
