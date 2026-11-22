"""Keep only verified-passing trajectories and export them for SFT (and RL).

    python -m traces.filter traces/out/run/raw.jsonl --out traces/out/run
      -> sft.jsonl   {"messages": [...], "tools": [...pi tools...], "meta": {...}}  one per kept trace
      -> rl.jsonl    (only with --rl) every rollout that has token ids, with its reward, grouped by task
      -> filter_report.json  counts per drop reason, pass rate per task and per family

A trajectory is kept for SFT only if all of these hold:
  verifier passed; stop_reason == "completed"; source == "teacher" (or --include-rollouts);
  not hand-written or a scripted oracle replay; no tool call blocked by the safeagents guard;
  at most --max-steps steps and --max-chars characters of transcript;
  not a duplicate of an already-kept transcript for the same task.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

from traces.agent import PI_TOOLS
from traces.schema import Trajectory


def read_jsonl(paths: Iterable[Path]) -> Iterable[Trajectory]:
    for p in paths:
        for line in Path(p).read_text().splitlines():
            if line.strip():
                yield Trajectory.from_dict(json.loads(line))


def drop_reason(t: Trajectory, include_rollouts: bool, max_steps: int, max_chars: int) -> str | None:
    if t.source == "hand_written" or t.model.provider in ("hand_written", "scripted"):
        return "not_model_output"
    if t.source == "rollout" and not include_rollouts:
        return "rollout_not_teacher"
    if not t.passed:
        return "verifier_failed"
    if t.stop_reason != "completed":
        return f"stop_{t.stop_reason}"
    if any(c.blocked_by for s in t.steps for c in s.tool_calls):
        return "guard_blocked_call"
    if len(t.steps) > max_steps:
        return "too_many_steps"
    if len(json.dumps(t.messages)) > max_chars:
        return "too_long"
    return None


def sft_record(t: Trajectory) -> dict[str, Any]:
    msgs = []
    for m in t.messages:
        m = {k: v for k, v in m.items() if k in ("role", "content", "tool_calls", "tool_call_id")}
        msgs.append(m)
    return {"messages": msgs, "tools": PI_TOOLS,
            "meta": {"trajectory_id": t.id, "task_id": t.task.id, "family": t.task.family, "model": t.model.name,
                     "provider": t.model.provider, "steps": len(t.steps), "reward": t.verifier.reward if t.verifier else 0.0}}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m traces.filter")
    ap.add_argument("inputs", nargs="+", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--include-rollouts", action="store_true", help="also keep passing policy rollouts (rejection sampling)")
    ap.add_argument("--max-steps", type=int, default=40)
    ap.add_argument("--max-chars", type=int, default=400_000)
    ap.add_argument("--rl", action="store_true", help="also write rl.jsonl from trajectories that carry token ids")
    a = ap.parse_args(argv)

    a.out.mkdir(parents=True, exist_ok=True)
    reasons: Counter = Counter()
    per_task: dict[str, list[bool]] = defaultdict(list)
    seen: set[tuple[str, str]] = set()
    kept = 0
    rl_rows = 0
    with (a.out / "sft.jsonl").open("w") as sft, (a.out / "rl.jsonl").open("w") if a.rl else open("/dev/null", "w") as rl:
        for t in read_jsonl(a.inputs):
            if t.model.provider not in ("hand_written", "scripted"):
                per_task[t.task.id].append(t.passed)
            if a.rl and t.tokens:
                rl.write(json.dumps({"task_id": t.task.id, "trajectory_id": t.id, "reward": t.verifier.reward if t.verifier else 0.0,
                                     "turns": [tt.__dict__ for tt in t.tokens]}) + "\n")
                rl_rows += 1
            r = drop_reason(t, a.include_rollouts, a.max_steps, a.max_chars)
            if r is None:
                h = hashlib.sha256(json.dumps(t.messages[2:], sort_keys=True).encode()).hexdigest()
                if (t.task.id, h) in seen:
                    r = "duplicate"
                else:
                    seen.add((t.task.id, h))
            if r:
                reasons[r] += 1
                continue
            sft.write(json.dumps(sft_record(t), ensure_ascii=False) + "\n")
            kept += 1
    fam: dict[str, list[bool]] = defaultdict(list)
    for tid, v in per_task.items():
        fam[tid.split("/")[0]].extend(v)
    report = {"kept_for_sft": kept, "dropped": dict(reasons), "rl_rows": rl_rows,
              "pass_rate_by_task": {k: f"{sum(v)}/{len(v)}" for k, v in sorted(per_task.items())},
              "pass_rate_by_family": {k: f"{sum(v)}/{len(v)}" for k, v in sorted(fam.items())}}
    (a.out / "filter_report.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
