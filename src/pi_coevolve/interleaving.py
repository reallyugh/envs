"""Family-based round-robin task interleaving and per-repository capping.

Follows the `harness-adapters-at-scale` data mixture strategy:
  - A task's family is its repository prefix up to the first `.` (e.g. `repo_stream.chunked-parser`
    -> `repo_stream`). Tasks without a dot (such as TermGrade tasks) each form their own family.
  - Each repository family is capped at `max_per_family` (default 40) so no single repo dominates.
  - Tasks are ordered by interleaving across families round-robin so every GRPO step sees maximum
    repository diversity.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from typing import TypeVar

T = TypeVar("T")


def task_family(task_name: str) -> str:
    """Extract the repository family from a Harbor task name."""
    name = task_name.strip()
    if "." in name:
        prefix = name.split(".", 1)[0].strip()
        if prefix:
            return prefix
    return name


def cap_per_family(
    task_names: Iterable[str],
    max_per_family: int = 40,
) -> list[str]:
    """Keep at most `max_per_family` tasks per repository family, preserving order."""
    if max_per_family <= 0:
        raise ValueError("max_per_family must be positive")
    counts: dict[str, int] = defaultdict(int)
    kept: list[str] = []
    for name in task_names:
        fam = task_family(name)
        if counts[fam] < max_per_family:
            counts[fam] += 1
            kept.append(name)
    return kept


def interleave_tasks_by_family(
    task_names: Sequence[str],
    max_per_family: int | None = 40,
) -> list[str]:
    """Deterministically interleave tasks across families so adjacent tasks come from distinct repos.

    Families with more tasks are scheduled first in each round (tie-broken alphabetically)
    so large and small families mix evenly across the entire curriculum.
    """
    filtered = cap_per_family(task_names, max_per_family) if max_per_family is not None else list(task_names)

    buckets: dict[str, list[str]] = defaultdict(list)
    for name in sorted(filtered):
        buckets[task_family(name)].append(name)

    ordered_families = sorted(buckets.keys(), key=lambda f: (-len(buckets[f]), f))
    result: list[str] = []
    depth = 0
    while True:
        added = False
        for fam in ordered_families:
            bucket = buckets[fam]
            if depth < len(bucket):
                result.append(bucket[depth])
                added = True
        if not added:
            break
        depth += 1
    return result
