#!/usr/bin/env python3
"""Held-out pass rate before and after training, with Wilson 95% intervals; writes eval.json.

Layout under --run-dir (written by the training launcher):
  train/coevolution_state.json      CoevolutionState of the training run (history[].pass_rate = train trend)
  train/heldout_tasks.json          the seeded split (written by scripts/coevolve_loop.py)
  eval_before/round_00/traces.jsonl held-out rollouts of the base model
  eval_after/round_00/traces.jsonl  held-out rollouts with the trained adapter

A rollout passes when its verifier reward env_reward >= 1.0 (same rule as pi_coevolve.qualification).
Trials are pooled over tasks and attempts. The before-to-after change gets a Newcombe-Wilson 95%
interval for a difference of two proportions. Attempts on one task are not independent, so the
interval is optimistic; `verdict` is a flag, not a test. Missing inputs are reported, not guessed.

Coverage: a delta is computed only when both evaluations cover every recorded held-out task with exactly
--attempts trials each (when given), each (task, attempt) once. A missing split, a missing task, a short task,
an extra trial or a repeated (task, attempt) (a resumed eval appended twice) makes the report "incomplete" and
the CLI exit 1, so a partial or double-counted evaluation can never read as "improved".

Paired analysis (the comparison to read): `task_paired` is the mean over held-out tasks of
(after pass rate - before pass rate), the task being the unit that varies, with a normal 95% interval and a
seeded percentile bootstrap over tasks (20,000 resamples), and `mde80_pp`: the smallest true change this many
tasks would detect with 80% power at alpha 0.05 given the observed spread of the task deltas,
(1.96 + 0.84) x sd / sqrt(tasks). For example, with 50 tasks and an SD of task deltas of 15 pp that is about 6 pp:
a smaller observed change is not distinguishable from zero.

The baseline may be a copy from an earlier run (a launcher that reuses an earlier eval_before/): the report
carries eval_before/eval_before_source.json and baseline_check.json (source run, both commits, per-field
settings comparison, package versions, warnings) as `eval_before_source` and `baseline_check`.

  python scripts/eval_heldout.py --run-dir <run dir> --attempts 8        # writes <run dir>/eval.json

What this does not cover: the interval covers variation across tasks and attempts for ONE trained model. It does not cover
variation between training runs: the same recipe trained again can score differently, sometimes by more than this interval.
Before claiming that a training recipe works, train it more than once and compare the runs.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
from pathlib import Path

Z = 1.959964
Z_POWER80 = 0.841621
BOOTSTRAP_RESAMPLES = 20_000
BOOTSTRAP_SEED = 0


def wilson(passed: int, n: int, z: float = Z) -> tuple[float, float]:
    """Wilson score interval for a binomial proportion; (0, 1) when n == 0."""
    if n <= 0:
        return 0.0, 1.0
    p = passed / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def newcombe_diff(p1: int, n1: int, p2: int, n2: int, z: float = Z) -> tuple[float, float]:
    """Newcombe (method 10) interval for p2 - p1 from the two Wilson intervals."""
    l1, u1 = wilson(p1, n1, z)
    l2, u2 = wilson(p2, n2, z)
    d = (p2 / n2 if n2 else 0.0) - (p1 / n1 if n1 else 0.0)
    lo = d - math.sqrt((p2 / n2 - l2) ** 2 + (u1 - p1 / n1) ** 2) if n1 and n2 else -1.0
    hi = d + math.sqrt((u2 - p2 / n2) ** 2 + (p1 / n1 - l1) ** 2) if n1 and n2 else 1.0
    return lo, hi


def read_traces(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def summarize(rows: list[dict], tasks: set[str] | None) -> dict:
    """Pooled and per-task pass counts. Rows without a verifier reward are counted as errors, not passes."""
    per_task: dict[str, dict[str, int]] = {}
    seen: set = set()
    duplicates: list = []
    for row in rows:
        name = str(row["task_name"])
        if tasks is not None and name not in tasks:
            continue
        key = (name, row.get("rollout_index"))
        if key[1] is not None and key in seen:
            duplicates.append(list(key))
        seen.add(key)
        t = per_task.setdefault(name, {"passed": 0, "trials": 0, "errors": 0})
        t["trials"] += 1
        reward = row.get("env_reward")
        if reward is None:
            t["errors"] += 1
        elif float(reward) >= 1.0:
            t["passed"] += 1
    passed = sum(t["passed"] for t in per_task.values())
    trials = sum(t["trials"] for t in per_task.values())
    lo, hi = wilson(passed, trials)
    return {
        "passed": passed, "trials": trials, "tasks": len(per_task),
        "errors": sum(t["errors"] for t in per_task.values()),
        "pass_rate": round(passed / trials, 4) if trials else None,
        "wilson95": [round(lo, 4), round(hi, 4)],
        "per_task": {k: per_task[k] for k in sorted(per_task)},
        "duplicate_trials": duplicates,
    }


def bootstrap_mean_ci(values: list[float], resamples: int = BOOTSTRAP_RESAMPLES, seed: int = BOOTSTRAP_SEED) -> list[float]:
    """Percentile 95% interval of the mean, resampling the values (tasks) with replacement; seeded, stdlib only."""
    rng = random.Random(seed)
    n = len(values)
    means = sorted(sum(values[rng.randrange(n)] for _ in range(n)) / n for _ in range(resamples))
    return [means[int(0.025 * resamples)], means[int(0.975 * resamples) - 1]]


def paired_task_analysis(diffs: list[float]) -> dict:
    n = len(diffs)
    mean = sum(diffs) / n
    sd = math.sqrt(sum((d - mean) ** 2 for d in diffs) / (n - 1)) if n > 1 else 0.0
    se = sd / math.sqrt(n) if n > 1 else float("nan")
    lo, hi = bootstrap_mean_ci(diffs) if n > 1 else [float("nan"), float("nan")]
    return {"tasks": n, "mean_change_pp": round(100 * mean, 1),
            "ci95_pp_normal": [round(100 * (mean - Z * se), 1), round(100 * (mean + Z * se), 1)],
            "ci95_pp_bootstrap": [round(100 * lo, 1), round(100 * hi, 1)],
            "bootstrap": {"resamples": BOOTSTRAP_RESAMPLES, "seed": BOOTSTRAP_SEED, "method": "percentile over tasks"},
            "sd_task_change_pp": round(100 * sd, 1),
            "mde80_pp": round(100 * (Z + Z_POWER80) * se, 1) if n > 1 else None,
            "improved_tasks": sum(d > 0 for d in diffs), "regressed_tasks": sum(d < 0 for d in diffs),
            "tied_tasks": sum(d == 0 for d in diffs),
            "verdict": ("improved" if lo > 0 and mean - Z * se > 0 else "regressed" if hi < 0 and mean + Z * se < 0
                        else "inconclusive (interval contains 0)")}


def _family(task: str) -> str:
    """<domain>_<suite>_<family>.<case> -> <family> (k8s_v1_render.kustomize-json-patch -> render); anything else is its own family."""
    head = task.split(".", 1)[0]
    return head.split("_", 2)[2] if head.count("_") >= 2 else head


def build_report(run_dir: Path, attempts: int | None = None, before_only: bool = False, first_attempt_index: int = 0) -> dict:
    """before_only (EVAL_BASE_ONLY runs): a base-model eval with no train/ and no eval_after/. The held-out list is read from
    eval_before/heldout_tasks.json, only `before` is summarized and checked, and the verdict is "baseline complete" or "incomplete"."""
    report: dict = {"run_dir": str(run_dir), "problems": [], "mode": "before_only" if before_only else "before_after"}
    heldout: set[str] | None = None
    split_file = run_dir / ("eval_before" if before_only else "train") / "heldout_tasks.json"
    if split_file.is_file():
        split = json.loads(split_file.read_text(encoding="utf-8"))
        heldout = set(split["heldout"])
        cohorts = split.get("cohorts")
        if cohorts:  # manifest split: the verdict is on the primary cohort; diagnostic siblings are reported apart
            heldout = set(cohorts["primary"])
        report["split"] = {"fraction": split.get("fraction"), "seed": split.get("seed"),
                           "manifest": split.get("manifest"), "pilot": split.get("pilot"),
                           "train_tasks": len(split["train"]), "heldout_tasks": sorted(heldout)}
        if cohorts:
            report["split"]["diagnostic_tasks"] = sorted(cohorts.get("diagnostic", []))
    else:
        report["problems"].append(f"missing {split_file}: held-out coverage cannot be checked")

    labels = ("before",) if before_only else ("before", "after")
    for label in labels:
        tp = run_dir / f"eval_{label}" / "round_00" / "traces.jsonl"
        if tp.is_file():
            report[label] = summarize(read_traces(tp), heldout)
        else:
            report[label] = None
            report["problems"].append(f"missing {tp}")

    b, a = report["before"], report.get("after")
    complete = heldout is not None
    for label in labels:
        s = report[label]
        if not s or heldout is None:
            continue
        missing = sorted(heldout - set(s["per_task"]))
        short = sorted(t for t, c in s["per_task"].items() if attempts and c["trials"] < attempts)
        over = sorted(t for t, c in s["per_task"].items() if attempts and c["trials"] > attempts)
        s["coverage"] = {"heldout_tasks": len(heldout), "missing_tasks": missing,
                         "short_tasks": short, "over_tasks": over, "expected_attempts": attempts}
        if over:
            complete = False
            report["problems"].append(f"{label}: more than {attempts} trials for {over}")
        if s["duplicate_trials"]:
            complete = False
            report["problems"].append(f"{label}: repeated (task, attempt) trials {s['duplicate_trials'][:5]}")
        if missing:
            complete = False
            report["problems"].append(f"{label}: no trials for held-out tasks {missing}")
        if short:
            complete = False
            report["problems"].append(f"{label}: fewer than {attempts} trials for {short}")
    if before_only and first_attempt_index and b and attempts:
        # a top-up run: every held-out task must carry exactly the attempt indices first..first+attempts-1
        want = set(range(first_attempt_index, first_attempt_index + attempts))
        seen: dict[str, set] = {}
        for row in read_traces(run_dir / "eval_before" / "round_00" / "traces.jsonl"):
            seen.setdefault(str(row["task_name"]), set()).add(row.get("rollout_index"))
        wrong = sorted(t for t in (heldout or seen) if seen.get(t) != want)
        report["first_attempt_index"] = first_attempt_index
        if wrong:
            complete = False
            report["problems"].append(f"top-up: attempt indices are not {sorted(want)} for {wrong[:5]}")
    if before_only:
        report["verdict"] = "baseline complete" if complete and b and b["trials"] else "incomplete"
        if b:
            fam = {}
            for t, c in b["per_task"].items():
                f = _family(t)
                d = fam.setdefault(f, {"passed": 0, "trials": 0, "errors": 0, "tasks": 0})
                d["passed"] += c["passed"]; d["trials"] += c["trials"]; d["errors"] += c["errors"]; d["tasks"] += 1
            report["by_family"] = dict(sorted(fam.items()))
    elif complete and b and a and b["trials"] and a["trials"]:
        lo, hi = newcombe_diff(b["passed"], b["trials"], a["passed"], a["trials"])
        delta = a["passed"] / a["trials"] - b["passed"] / b["trials"]
        report["delta"] = {"pp": round(100 * delta, 1), "ci95_pp": [round(100 * lo, 1), round(100 * hi, 1)],
                           "method": "Newcombe-Wilson, pooled trials, arms treated as independent (optimistic: attempts on a "
                                     "task are correlated; read task_paired)"}
        report["verdict"] = ("improved" if lo > 0 else "regressed" if hi < 0
                             else "inconclusive (interval contains 0)")
    else:
        report["verdict"] = "incomplete"

    if complete and b and a and not before_only:
        # Task-level paired change (macro average over held-out tasks): the unit that varies is the task.
        diffs = [a["per_task"][t]["passed"] / a["per_task"][t]["trials"] - b["per_task"][t]["passed"] / b["per_task"][t]["trials"]
                 for t in sorted(heldout) if b["per_task"].get(t, {}).get("trials") and a["per_task"].get(t, {}).get("trials")]
        if diffs:
            report["task_paired"] = paired_task_analysis(diffs)
    diag = (report.get("split") or {}).get("diagnostic_tasks")
    if diag:
        report["diagnostic"] = {}
        for label in labels:
            tp = run_dir / f"eval_{label}" / "round_00" / "traces.jsonl"
            report["diagnostic"][label] = summarize(read_traces(tp), set(diag)) if tp.is_file() else None

    src_file = run_dir / "eval_before" / "eval_before_source.json"
    if src_file.is_file():   # eval_before/ was copied from an earlier run (a reused baseline): say which
        report["eval_before_source"] = json.loads(src_file.read_text(encoding="utf-8"))
    partial_file = run_dir / "eval_after" / "partial_adapter_eval.json"
    if partial_file.is_file():   # eval_after evaluated a PARTIAL adapter (--allow-partial-adapter): say so, and how partial
        report["adapter_partial"] = json.loads(partial_file.read_text(encoding="utf-8"))
    check_file = run_dir / "baseline_check.json"
    if check_file.is_file():  # a resumed training run: this run's eval_after against that baseline
        report["baseline_check"] = json.loads(check_file.read_text(encoding="utf-8"))
    for rec in (report.get("eval_before_source"), report.get("baseline_check")):
        for w in (rec or {}).get("warnings") or []:
            report.setdefault("warnings", []).append(w)
    state_file = run_dir / "train" / "coevolution_state.json"
    if before_only:
        report["train_trend"] = None
    elif state_file.is_file():
        history = json.loads(state_file.read_text(encoding="utf-8")).get("history", [])
        report["train_trend"] = [
            {"round": h.get("round_index"), "pass_rate": h.get("pass_rate"),
             "mean_reward": h.get("mean_reward"), "mean_loss": h.get("mean_loss"),
             "trained_groups": h.get("trained_groups")} for h in history]
    else:
        report["train_trend"] = None
        report["problems"].append(f"missing {state_file}")
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-dir", type=Path, required=True)
    ap.add_argument("--out", type=Path, default=None, help="default: <run-dir>/eval.json")
    ap.add_argument("--attempts", type=int, default=None,
                    help="expected trials per held-out task in each evaluation (EVAL_ATTEMPTS)")
    ap.add_argument("--before-only", action="store_true",
                    help="base-model eval (EVAL_BASE_ONLY): no train/ and no eval_after/; checks coverage of eval_before only")
    ap.add_argument("--first-attempt-index", type=int, default=0,
                    help="with --before-only: the run was a top-up numbered from this attempt index (coevolve_loop.py --first-attempt-index)")
    args = ap.parse_args(argv)
    report = build_report(args.run_dir, args.attempts, before_only=args.before_only, first_attempt_index=args.first_attempt_index)
    out = args.out or args.run_dir / "eval.json"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    d = report.get("delta")
    print(f"held-out before {report['before'] and report['before']['pass_rate']} "
          f"after {report.get('after') and report['after']['pass_rate']} "
          f"delta {d and d['pp']} pp CI {d and d['ci95_pp']}: {report['verdict']} (does not cover training-run variation) -> {out}")
    for p in report["problems"]:
        print(f"problem: {p}", file=sys.stderr)
    return 0 if report["verdict"] != "incomplete" else 1


if __name__ == "__main__":
    sys.exit(main())
