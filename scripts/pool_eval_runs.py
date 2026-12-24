#!/usr/bin/env python3
"""Pool base-model held-out eval runs of the same tasks (a first run and top-ups numbered with --first-attempt-index).

Inputs are traces.jsonl files (eval_before/round_00/traces.jsonl of each run) or compact JSON lists of
[task, rollout_index, env_reward, timed_out, ...] (what `compact` below writes). Trials are pooled by (task, rollout_index): a
repeated pair is an error (it would double-count), not silently merged. A trial passes when env_reward >= 1.0; env_reward None
is an infrastructure error and counts as a fail but is reported.
Scoring rules: only v1 (the wall-clock rules) exists in this version. A trace row's `scoring_rules_version` (absent = 1, the
legacy rows) or a compact row's 5th item must be 1; any other value (v2 budgets, or a tag that is not an integer) is refused
before pooling, as is a run that mixes versions, so trials scored under different rules never pool into one number. (A later
version replaces these two functions with the full v2 handling.) Reports, for the pooled set and for each run: pass rate with a
Wilson 95% interval (trials treated as independent), a task-clustered 95% interval (percentile bootstrap over tasks, seeded),
per-family counts, per-task passes, timeouts and errors; and the same for the tasks of --subset (a text file, one task per line).

  python scripts/pool_eval_runs.py run1=<traces or json> run2=<traces or json> [--subset <tasks.txt>]
"""
from __future__ import annotations

import argparse
import json
import math
import random
import sys
from pathlib import Path

Z = 1.959964
LEGACY_RULES = 1


def wilson(k: int, n: int) -> list[float]:
    if n <= 0:
        return [0.0, 1.0]
    p = k / n
    d = 1 + Z * Z / n
    c = (p + Z * Z / (2 * n)) / d
    h = Z * math.sqrt(p * (1 - p) / n + Z * Z / (4 * n * n)) / d
    return [round(max(0.0, c - h), 4), round(min(1.0, c + h), 4)]


def _tag(v) -> object:
    """A row's scoring-rules tag as given; an absent tag is the legacy version."""
    return LEGACY_RULES if v is None else v


def rules_version(path: str) -> int:
    """The one scoring-rules version of a traces file or compact list. ValueError if its rows mix versions or carry a version
    this version does not score (anything but 1)."""
    text = Path(path).read_text(encoding="utf-8")
    if text.lstrip().startswith("[["):
        tags = {_tag(r[4]) if len(r) > 4 else LEGACY_RULES for r in json.loads(text)}
    else:
        tags = {_tag(json.loads(line).get("scoring_rules_version")) for line in text.splitlines() if line.strip()}
    if len(tags) > 1:
        raise ValueError(f"{path} mixes scoring rule versions {sorted(map(repr, tags))}: results scored under different rules are not pooled")
    v = next(iter(tags), LEGACY_RULES)
    if v != LEGACY_RULES or isinstance(v, bool):
        raise ValueError(f"{path} was scored under scoring rules {v!r}; this version scores only v1 (wall-clock) and does not pool "
                         "other rules (v2 is not supported yet)")
    return LEGACY_RULES


def common_rules_version(paths: dict[str, str]) -> int:
    """The scoring-rules version every run shares. ValueError naming the run if any differs (here: if any is not v1)."""
    per = {}
    for name, path in paths.items():
        try:
            per[name] = rules_version(path)
        except ValueError as exc:
            raise ValueError(f"run {name}: {exc}") from None
    if len(set(per.values())) > 1:
        raise ValueError("runs were scored under different scoring rule versions ("
                         + ", ".join(f"{n}: v{v}" for n, v in sorted(per.items())) + "); they are never pooled")
    return next(iter(per.values()), LEGACY_RULES)


def load(path: str) -> list[tuple]:
    text = Path(path).read_text(encoding="utf-8")
    if text.lstrip().startswith("[["):
        return [(r[0], r[1], r[2], bool(r[3])) for r in json.loads(text)]
    rows = []
    for line in text.splitlines():
        if line.strip():
            r = json.loads(line)
            rows.append((r["task_name"], r["rollout_index"], r.get("env_reward"), bool(r.get("timed_out"))))
    return rows


def family(task: str) -> str:
    head = task.split(".", 1)[0]
    return head.split("_", 2)[2] if head.count("_") >= 2 else head


def cluster_ci(per_task: dict[str, list[int]], resamples: int = 20000, seed: int = 0) -> list[float]:
    """Percentile bootstrap over tasks of the pooled pass rate (sum passes / sum trials of the resampled tasks)."""
    tasks = sorted(per_task)
    if len(tasks) < 2:
        return [0.0, 1.0]
    rng = random.Random(seed)
    vals = []
    for _ in range(resamples):
        k = n = 0
        for _ in tasks:
            p, t = per_task[tasks[rng.randrange(len(tasks))]]
            k += p; n += t
        vals.append(k / n)
    vals.sort()
    return [round(vals[int(0.025 * resamples)], 4), round(vals[int(0.975 * resamples) - 1], 4)]


def summarize(rows: list[tuple], subset: set[str] | None = None) -> dict:
    per: dict[str, list[int]] = {}
    fam: dict[str, list[int]] = {}
    timeouts = errors = 0
    for task, _, reward, to in rows:
        if subset is not None and task not in subset:
            continue
        ok = reward is not None and float(reward) >= 1.0
        for d, key in ((per, task), (fam, family(task))):
            v = d.setdefault(key, [0, 0])
            v[0] += ok; v[1] += 1
        timeouts += to
        errors += reward is None
    k = sum(v[0] for v in per.values()); n = sum(v[1] for v in per.values())
    return {"tasks": len(per), "trials": n, "passed": k, "pass_rate": round(k / n, 4) if n else None,
            "wilson95": wilson(k, n), "task_clustered95": cluster_ci(per) if per else None,
            "timeouts": timeouts, "errors": errors,
            "by_family": {f: {"passed": v[0], "trials": v[1], "pass_rate": round(v[0] / v[1], 3)} for f, v in sorted(fam.items())},
            "per_task_passes": {t: f"{v[0]}/{v[1]}" for t, v in sorted(per.items())}}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("runs", nargs="+", help="name=path")
    ap.add_argument("--subset", default=None, help="file with one task name per line (a second report on these tasks)")
    ap.add_argument("--brief", action="store_true", help="omit per_task_passes")
    a = ap.parse_args(argv)
    runs, paths = {}, {}
    for spec in a.runs:
        name, _, path = spec.partition("=")
        paths[name] = path
    try:
        rules = common_rules_version(paths)       # before conversion: load() keeps no provenance
    except ValueError as exc:
        print(f"refusing to pool: {exc}", file=sys.stderr)
        return 1
    for name, path in paths.items():
        runs[name] = load(path)
    pooled: dict[tuple, tuple] = {}
    for name, rows in runs.items():
        for row in rows:
            key = (row[0], row[1])
            if key in pooled:
                print(f"duplicate (task, rollout_index) {key} in {name}: refusing to pool", file=sys.stderr)
                return 1
            pooled[key] = row
    subset = None
    if a.subset:
        subset = {l.strip() for l in Path(a.subset).read_text().splitlines() if l.strip() and not l.startswith("#")}
    out = {"scoring_rules_version": rules, "pooled": summarize(list(pooled.values())), "runs": {n: summarize(r) for n, r in runs.items()}}
    attempts = {}
    for t, i in pooled:
        attempts.setdefault(t, set()).add(i)
    out["pooled"]["attempts_per_task"] = sorted({len(v) for v in attempts.values()})
    if subset is not None:
        out["subset"] = {"pooled": summarize(list(pooled.values()), subset),
                         "runs": {n: summarize(r, subset) for n, r in runs.items()}}
    if a.brief:
        def strip(d):
            if isinstance(d, dict):
                return {k: strip(v) for k, v in d.items() if k != "per_task_passes"}
            return d
        out = strip(out)
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
