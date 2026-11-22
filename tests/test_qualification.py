import pytest

from pi_coevolve.coevolve import (
    CoevolutionState,
    RoundMetrics,
    compute_group_advantages,
    select_next_curriculum,
    summarize_rollouts_by_task,
)
from pi_coevolve.qualification import TaskScore, qualify_tasks


def test_qualify_tasks_partitions_frontier():
    scores = [
        TaskScore("repoA.easy", 0, [1.0, 1.0, 1.0, 1.0]),
        TaskScore("repoB.frontier", 1, [1.0, 0.0, 1.0, 0.0]),
        TaskScore("repoC.hard", 2, [0.0, 0.0, 0.0, 0.0]),
    ]
    summary = qualify_tasks(scores)
    assert [t.task_name for t in summary.mastered] == ["repoA.easy"]
    assert [t.task_name for t in summary.qualified] == ["repoB.frontier"]
    assert [t.task_name for t in summary.unsolved] == ["repoC.hard"]
    assert summary.qualified_indices == [1]


def test_compute_group_advantages_zero_variance_and_none():
    # Zero variance -> all zeros
    assert compute_group_advantages([1.0, 1.0, 1.0, 1.0]) == [0.0, 0.0, 0.0, 0.0]
    # Unscored None is excluded from mean/std
    advs = compute_group_advantages([1.0, 0.0, None])
    assert advs[2] is None
    assert advs[0] == pytest.approx(1.0, abs=1e-4)
    assert advs[1] == pytest.approx(-1.0, abs=1e-4)


def test_coevolution_curriculum_and_state_roundtrip(tmp_path):
    rollouts = [
        {"task_name": "repoA.t1", "task_index": 0, "env_reward": 1.0, "tool_call_count": 6},
        {"task_name": "repoA.t1", "task_index": 0, "env_reward": 0.0, "tool_call_count": 12},
        {"task_name": "repoB.t1", "task_index": 1, "env_reward": 1.0, "tool_call_count": 4},
        {"task_name": "repoB.t1", "task_index": 1, "env_reward": 1.0, "tool_call_count": 5},
    ]
    scores = summarize_rollouts_by_task(rollouts)
    curriculum, summary = select_next_curriculum(scores)
    assert curriculum == ["repoA.t1"]
    assert [t.task_name for t in summary.mastered] == ["repoB.t1"]

    state = CoevolutionState(
        model_name="Qwen/Qwen3.8-27B",
        current_round=1,
        latest_adapter_path="/tmp/adapter_r0",
        mastered_holdout=["repoB.t1"],
        history=[
            RoundMetrics(
                round_index=0,
                adapter_path="/tmp/adapter_r0",
                evaluated_tasks=2,
                qualified_tasks=["repoA.t1"],
                mastered_tasks=["repoB.t1"],
                unsolved_tasks=[],
                mean_solve_rate=0.75,
                mean_tool_calls=6.75,
                trained_groups=1,
                mean_loss=-0.12,
            )
        ],
    )
    out = tmp_path / "coevolution_state.json"
    state.save(out)
    loaded = CoevolutionState.load(out)
    assert loaded == state
