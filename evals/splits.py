"""Fixed dev/test split over every seed task.

* ``dev``: read the transcripts, tune prompts and settings against these.
* ``test``: held out. Never read while tuning; it is the headline number.

Within each family, tasks are sorted by id and alternate dev, test, dev, ... so both splits
cover every family. The split is committed in ``evals/splits.json`` so it can't drift when
tasks are added; ``--check`` fails if a task is missing from it, and ``--write`` assigns new
tasks without moving existing ones.

    python -m evals.splits --check
    python -m evals.splits --write
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from envs import taskfmt

SPLITS_PATH = Path(__file__).with_name("splits.json")
SPLITS = ("dev", "test")


def assign(task_ids: list[str], existing: dict[str, str] | None = None) -> dict[str, str]:
    """Keep existing assignments; give new tasks the split that keeps their family balanced."""
    out = dict(existing or {})
    by_family: dict[str, list[str]] = {}
    for tid in sorted(task_ids):
        by_family.setdefault(tid.split("/", 1)[0], []).append(tid)
    for family, ids in by_family.items():
        for tid in ids:
            if tid in out:
                continue
            counts = {s: sum(1 for t, v in out.items() if v == s and t.startswith(family + "/")) for s in SPLITS}
            out[tid] = min(SPLITS, key=lambda s: (counts[s], SPLITS.index(s)))
    return dict(sorted(out.items()))


def load() -> dict[str, str]:
    return json.loads(SPLITS_PATH.read_text())["tasks"]


def select(tasks: list[taskfmt.Task], split: str) -> list[taskfmt.Task]:
    if split == "all":
        return tasks
    table = load()
    missing = [t.id for t in tasks if t.id not in table]
    if missing:
        raise SystemExit(f"tasks not in evals/splits.json: {missing}; run python -m evals.splits --write")
    return [t for t in tasks if table[t.id] == split]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m evals.splits", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true")
    g.add_argument("--write", action="store_true")
    args = ap.parse_args(argv)
    ids = [t.id for t in taskfmt.discover()]
    existing = load() if SPLITS_PATH.exists() else {}
    if args.check:
        missing = sorted(set(ids) - set(existing))
        stale = sorted(set(existing) - set(ids))
        if missing or stale:
            print(f"missing: {missing}\nno longer exist: {stale}", file=sys.stderr)
            return 1
        for s in SPLITS:
            print(f"{s}: {sum(1 for v in existing.values() if v == s)} tasks")
        return 0
    table = assign(ids, {k: v for k, v in existing.items() if k in ids})
    SPLITS_PATH.write_text(json.dumps({"_doc": "dev = tune against; test = held out, the headline. See evals/splits.py.",
                                       "tasks": table}, indent=2) + "\n")
    print(f"wrote {SPLITS_PATH} ({len(table)} tasks)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
