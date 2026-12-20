#!/usr/bin/env python3
"""Map a score.py result (0-100) to the number the harness reads from reward.txt.

The harness reads one float. A rollout PASSES when it is >= 1.0 (pi_coevolve.qualification,
scripts/eval_heldout.py), and GRPO's advantage uses that float (plus a tool-efficiency bonus
only on solved rollouts, pi_coevolve.reward). So:

  score >= pass_threshold              -> 1.0
  mode "graded", cleared AND lock points -> score / 100 (always below 1.0: shaped partial credit)
  otherwise                            -> 0.0           (doing nothing, or not clearing, is 0)

Partial credit is gated on `cleared` because the scorer's other points (tests intact, report
shape) are earned by leaving the repo alone. It is also gated on `lock` (uv lock --check passed):
a hand-edited lockfile that names a patched version it cannot install earns `cleared` from the
scorer, and must not earn reward. Mode "binary" drops the partial credit.

  reward.py <score.json> [--pass-threshold N] [--mode graded|binary] [--config reward.json]
"""
import argparse
import json
import os
import sys


def reward(score: dict, pass_threshold: float, mode: str) -> float:
    total = float(score["total"])
    if total >= pass_threshold:
        return 1.0
    points = score.get("points") or {}
    if mode == "graded" and float(points.get("cleared", 0)) > 0 and float(points.get("lock", 0)) > 0:
        return round(total / 100.0, 4)
    return 0.0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("score_json")
    ap.add_argument("--config", default=None)
    ap.add_argument("--pass-threshold", type=float, default=None)
    ap.add_argument("--mode", choices=("graded", "binary"), default=None)
    a = ap.parse_args()
    cfg = json.load(open(a.config)) if a.config and os.path.isfile(a.config) else {}
    thr = a.pass_threshold if a.pass_threshold is not None else float(cfg.get("pass_threshold", 90))
    mode = a.mode or cfg.get("mode", "graded")
    print(reward(json.load(open(a.score_json)), thr, mode))
    return 0


if __name__ == "__main__":
    sys.exit(main())
