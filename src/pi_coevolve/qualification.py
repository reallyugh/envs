"""Difficulty qualification for GRPO and coevolution frontier selection.

GRPO compares rollouts within each task group. Tasks that the current policy solves on
100% of attempts (`mastered`) or 0% of attempts (`unsolved`) yield zero advantage gradient.
Only tasks in the qualified frontier (`min_solve_rate <= solve_rate <= max_solve_rate`,
defaulting to strictly between 0 and 1) carry active RL learning signal.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Sequence


@dataclass
class TaskScore:
    task_name: str
    task_index: int
    rewards: list[float]
    mean_tool_calls: float | None = None

    @property
    def attempts(self) -> int:
        return len(self.rewards)

    @property
    def solved_count(self) -> int:
        return sum(1 for r in self.rewards if r >= 1.0)

    @property
    def solve_rate(self) -> float:
        if not self.rewards:
            return 0.0
        return self.solved_count / len(self.rewards)

    def bucket(self, min_solve_rate: float = 0.01, max_solve_rate: float = 0.99) -> str:
        rate = self.solve_rate
        if rate < min_solve_rate:
            return "unsolved"
        if rate > max_solve_rate:
            return "mastered"
        return "qualified"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["solved_count"] = self.solved_count
        d["solve_rate"] = round(self.solve_rate, 4)
        return d


@dataclass
class QualificationSummary:
    qualified: list[TaskScore] = field(default_factory=list)
    mastered: list[TaskScore] = field(default_factory=list)
    unsolved: list[TaskScore] = field(default_factory=list)

    @property
    def qualified_indices(self) -> list[int]:
        return [t.task_index for t in self.qualified]

    @property
    def qualified_names(self) -> list[str]:
        return [t.task_name for t in self.qualified]

    def to_dict(self) -> dict:
        return {
            "counts": {
                "qualified": len(self.qualified),
                "mastered": len(self.mastered),
                "unsolved": len(self.unsolved),
            },
            "qualified_indices": self.qualified_indices,
            "qualified_names": self.qualified_names,
            "qualified": [t.to_dict() for t in self.qualified],
            "mastered": [t.to_dict() for t in self.mastered],
            "unsolved": [t.to_dict() for t in self.unsolved],
        }


def qualify_tasks(
    scores: Sequence[TaskScore],
    min_solve_rate: float = 0.01,
    max_solve_rate: float = 0.99,
) -> QualificationSummary:
    """Partition evaluated tasks into qualified (active GRPO frontier), mastered, and unsolved."""
    summary = QualificationSummary()
    for score in scores:
        bucket = score.bucket(min_solve_rate=min_solve_rate, max_solve_rate=max_solve_rate)
        if bucket == "qualified":
            summary.qualified.append(score)
        elif bucket == "mastered":
            summary.mastered.append(score)
        else:
            summary.unsolved.append(score)
    return summary
