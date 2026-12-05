"""Pick a small, balanced subset of traces worth looking at.

Traces are bucketed by (category, source, outcome), e.g. ("k8s", "teacher", "fail"), and up to
``per_cell`` traces are drawn from each bucket with a fixed seed, so the same corpus always gives
the same subset. Optional filters narrow the corpus first.
"""

from __future__ import annotations

import random
from collections import defaultdict
from typing import Iterable, Sequence

from .adapter import Trace


def bucket_key(t: Trace) -> tuple[str, str, str]:
    return (t.category, t.source, t.outcome)


def sample(
    traces: Sequence[Trace],
    per_cell: int = 2,
    seed: int = 0,
    categories: Iterable[str] | None = None,
    sources: Iterable[str] | None = None,
    outcomes: Iterable[str] | None = None,
    max_total: int | None = None,
    pair_by_task: bool = False,
) -> list[Trace]:
    """Return a deterministic, balanced subset.

    ``pair_by_task`` prefers tasks that have both a teacher and a rollout trace, so the gallery can
    show them side by side.
    """
    cats = set(categories or [])
    srcs = set(sources or [])
    outs = set(outcomes or [])
    pool = [
        t
        for t in traces
        if (not cats or t.category in cats)
        and (not srcs or t.source in srcs)
        and (not outs or t.outcome in outs)
    ]

    paired_tasks: set[str] = set()
    if pair_by_task:
        by_task: dict[str, set[str]] = defaultdict(set)
        for t in pool:
            by_task[str(t.meta.get("task"))].add(t.source)
        paired_tasks = {k for k, v in by_task.items() if {"teacher", "rollout"} <= v}

    buckets: dict[tuple[str, str, str], list[Trace]] = defaultdict(list)
    for t in sorted(pool, key=lambda x: x.id):
        buckets[bucket_key(t)].append(t)

    rng = random.Random(seed)
    picked: list[Trace] = []
    for key in sorted(buckets):
        items = buckets[key]
        rng.shuffle(items)
        if paired_tasks:
            items.sort(key=lambda x: str(x.meta.get("task")) not in paired_tasks)  # stable
        picked.extend(items[:per_cell])

    picked.sort(key=lambda t: (t.category, str(t.meta.get("task")), t.source, t.outcome, t.id))
    if max_total is not None:
        picked = picked[:max_total]
    return picked


def summary(traces: Sequence[Trace]) -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for t in traces:
        counts["/".join(bucket_key(t))] += 1
    return dict(sorted(counts.items()))
