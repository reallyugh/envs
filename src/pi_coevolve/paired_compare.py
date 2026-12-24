"""Task-paired comparison of two model arms evaluated on the same tasks (for example base vs SFT).

The TASK is the unit, d_i = (arm B pass rate on task i) - (arm A pass rate on task i), reported with a Student-t interval, a
seeded percentile bootstrap over tasks, the t statistic and p, the SD of the task changes, the minimum detectable effect at 80%
power (alpha 0.05, paired), improved / regressed / tied counts, a per-family table, and timeouts and errors per arm.

The two arms are produced together in one interleaved run, so:
  * both arms are rows of one run, so there is no pooled baseline; a repeated (task, rollout_index) inside an arm is a refusal;
  * the attempts compared are rollout_index 0..K-1 with K the largest value every compared task has in BOTH arms (or the K the
    caller asks for), so a top-up that has reached one arm but not the other never makes the arms unequal; trials beyond K are
    counted in `coverage.excluded_trials`, never used.

A trial passes when env_reward >= 1.0; env_reward None is an infrastructure error and counts as a fail (reported apart, with
timeouts, per arm). The verdict is `gain` / `regression` only when the t interval AND the bootstrap interval of the mean task
change both exclude 0 on the same side; otherwise `no detectable change`, and the line carries the MDE so a small effect is not
read as "no effect". `incomplete` means a coverage problem (nothing is compared).

Scoring rules: `rules_version` refuses arms whose rows were scored under different versions (a row's `scoring_rules_version`,
absent = 1, the legacy rows), and, in this version, where only v1 (wall-clock) exists, any row tagged with another version. Call it
(or `rows_for_comparison`, which does both) BEFORE `rows_from_dicts`, which keeps no provenance. A later version replaces
`_row_rules` / `rules_version` with the full v2 handling.

What this does not cover: the interval covers variation across tasks and attempts for ONE trained model. It does not cover
variation between training runs: the same recipe trained again can score differently, sometimes by more than this interval.
Before claiming that a training recipe works, train it more than once and compare the runs.
"""
from __future__ import annotations

import math
import random
from typing import Iterable, Mapping, Sequence

ALPHA = 0.05
POWER = 0.80
Z = 1.959964
Z_POWER80 = 0.841621
BOOTSTRAP_RESAMPLES = 20_000
BOOTSTRAP_SEED = 0
TIMEOUT_GAP_WARN_PP = 5.0     # a bigger timeout-rate gap between the arms is a serving / load confound, said out loud

Row = tuple   # (task, rollout_index, env_reward, timed_out)


class Refused(Exception):
    """The inputs cannot be compared (coverage problem)."""


# ------------------------------------------------------------------ Student t (stdlib), as in eval_adapter_compare.py
def _betacf(a: float, b: float, x: float) -> float:
    tiny, qab, qap, qam = 1e-300, a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 400):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-15:
            break
    return h


def _betainc(a: float, b: float, x: float) -> float:
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    ln_front = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x)
    if x < (a + 1.0) / (a + b + 2.0):
        return math.exp(ln_front) * _betacf(a, b, x) / a
    return 1.0 - math.exp(ln_front) * _betacf(b, a, 1.0 - x) / b


def t_cdf(t: float, df: float) -> float:
    tail = 0.5 * _betainc(df / 2.0, 0.5, df / (df + t * t))      # P(T > |t|)
    return 1.0 - tail if t > 0 else tail


def t_ppf(p: float, df: float) -> float:
    """Quantile of Student's t (bisection on the CDF; ~1e-12 accurate)."""
    if not 0.0 < p < 1.0 or df <= 0:
        raise ValueError("p must be in (0, 1) and df positive")
    if p == 0.5:
        return 0.0
    lo, hi = -1.0, 1.0
    while t_cdf(lo, df) > p:
        lo *= 2.0
    while t_cdf(hi, df) < p:
        hi *= 2.0
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if t_cdf(mid, df) < p:
            lo = mid
        else:
            hi = mid
        if hi - lo < 1e-13:
            break
    return 0.5 * (lo + hi)


# ------------------------------------------------------------------ intervals for proportions
def wilson(passed: int, n: int, z: float = Z) -> tuple[float, float]:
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


def cluster_ci(per_task: Mapping[str, Sequence[int]], resamples: int = BOOTSTRAP_RESAMPLES, seed: int = BOOTSTRAP_SEED) -> list[float]:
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
            k += p
            n += t
        vals.append(k / n)
    vals.sort()
    return [round(vals[int(0.025 * resamples)], 4), round(vals[int(0.975 * resamples) - 1], 4)]


def family(task: str) -> str:
    """<domain>_<suite>_<family>.<case> -> <family>, e.g. k8s_v1_render.kustomize-json-patch -> render (the same rule as
    scripts/pool_eval_runs.py); anything else is its own family."""
    head = task.split(".", 1)[0]
    return head.split("_", 2)[2] if head.count("_") >= 2 else head


# ------------------------------------------------------------------ scoring rules
def _row_rules(row: Mapping) -> int:
    """A row's scoring-rules version: absent = 1 (legacy). Refused for any other value: only v1 is scored in this version."""
    v = row.get("scoring_rules_version", 1)
    if isinstance(v, bool) or v != 1:
        raise Refused(f"row {row.get('task_name')!r}/{row.get('rollout_index')!r} was scored under scoring rules {v!r}; this version "
                      "scores only v1 (wall-clock) and does not compare other rules (v2 is not supported yet)")
    return 1


def rules_version(a_rows: Iterable[Mapping], b_rows: Iterable[Mapping], labels: tuple[str, str] = ("base", "sft")) -> int | None:
    """The scoring-rules version both arms were scored under (None: no rows). Refused if an arm mixes versions or the arms differ
    (here: if any row is not v1)."""
    per = {}
    for label, rows in zip(labels, (a_rows, b_rows)):
        try:
            vs = {_row_rules(r) for r in rows}
        except Refused as exc:
            raise Refused(f"{label}: {exc}") from None
        if len(vs) > 1:
            raise Refused(f"{label}: rows mix scoring rule versions {sorted(vs)}; results scored under different rules are not pooled")
        if vs:
            per[label] = next(iter(vs))
    if len(set(per.values())) > 1:
        raise Refused("the arms were scored under different scoring rules (" + ", ".join(f"{k}: v{v}" for k, v in per.items())
                      + "); they are never compared")
    return next(iter(per.values()), None)


def rows_for_comparison(a_rows: Iterable[Mapping], b_rows: Iterable[Mapping], labels: tuple[str, str] = ("base", "sft")
                        ) -> tuple[int | None, list[Row], list[Row]]:
    """(rules version, arm A rows, arm B rows): `rules_version` checked on the trial dicts, then `rows_from_dicts`."""
    a_rows, b_rows = list(a_rows), list(b_rows)
    rules = rules_version(a_rows, b_rows, labels)
    return rules, rows_from_dicts(a_rows), rows_from_dicts(b_rows)


# ------------------------------------------------------------------ rows -> per-task counts, with the coverage refusals
def rows_from_dicts(rows: Iterable[Mapping]) -> list[Row]:
    """Trial dicts -> (task, rollout_index, env_reward, timed_out). Drops provenance: check `rules_version` first."""
    return [(r["task_name"], int(r["rollout_index"]), r.get("env_reward"), bool(r.get("timed_out"))) for r in rows]


def index_arm(label: str, rows: Sequence[Row], tasks: set[str]) -> dict[str, dict[int, Row]]:
    """{task: {rollout_index: row}}; a repeated pair or a task outside the list is a refusal."""
    out: dict[str, dict[int, Row]] = {}
    for row in rows:
        task, idx = row[0], int(row[1])
        if task not in tasks:
            raise Refused(f"{label}: task {task!r} is outside the task list")
        per = out.setdefault(task, {})
        if idx in per:
            raise Refused(f"{label}: duplicate (task, rollout_index) {(task, idx)}: it would be double-counted")
        per[idx] = row
    return out


def common_prefix(a: Mapping[int, Row] | None, b: Mapping[int, Row] | None) -> int:
    """Largest K such that indices 0..K-1 are all present in both."""
    k = 0
    while a and b and k in a and k in b:
        k += 1
    return k


def per_task_counts(index: Mapping[str, Mapping[int, Row]], tasks: Iterable[str], attempts: int) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for t in tasks:
        d = {"passed": 0, "trials": 0, "errors": 0, "timeouts": 0}
        for i in range(attempts):
            _, _, reward, timed_out = index[t][i]
            d["trials"] += 1
            d["errors"] += reward is None
            d["timeouts"] += bool(timed_out)
            d["passed"] += reward is not None and float(reward) >= 1.0
        out[t] = d
    return out


def arm_summary(pt: Mapping[str, dict]) -> dict:
    passed = sum(v["passed"] for v in pt.values())
    trials = sum(v["trials"] for v in pt.values())
    lo, hi = wilson(passed, trials)
    rates = [v["passed"] / v["trials"] for v in pt.values()]
    mean = sum(rates) / len(rates)
    sd = math.sqrt(sum((r - mean) ** 2 for r in rates) / (len(rates) - 1)) if len(rates) > 1 else 0.0
    errors = sum(v["errors"] for v in pt.values())
    timeouts = sum(v["timeouts"] for v in pt.values())
    return {"passed": passed, "trials": trials, "tasks": len(pt), "pass_rate": round(passed / trials, 4) if trials else None,
            "wilson95": [round(lo, 4), round(hi, 4)],
            "task_clustered95": cluster_ci({t: [v["passed"], v["trials"]] for t, v in pt.items()}) if len(pt) > 1 else None,
            "mean_task_pass_rate_pp": round(100 * mean, 1), "sd_task_pass_rate_pp": round(100 * sd, 1),
            "errors": errors, "timeouts": timeouts,
            "timeout_rate": round(timeouts / trials, 4) if trials else None,
            "error_rate": round(errors / trials, 4) if trials else None,
            "per_task": {t: dict(pt[t]) for t in sorted(pt)}}


# ------------------------------------------------------------------ the paired analysis
def bootstrap_ci(values: Sequence[float], resamples: int = BOOTSTRAP_RESAMPLES, seed: int = BOOTSTRAP_SEED) -> list[float]:
    rng = random.Random(seed)
    n = len(values)
    means = sorted(sum(values[rng.randrange(n)] for _ in range(n)) / n for _ in range(resamples))
    return [means[int(0.025 * resamples)], means[int(0.975 * resamples) - 1]]


def decide(t_lo: float, t_hi: float, b_lo: float, b_hi: float) -> str:
    """gain / regression only when BOTH intervals exclude 0 on the same side; an interval touching 0 contains it."""
    if t_lo > 0 and b_lo > 0:
        return "gain"
    if t_hi < 0 and b_hi < 0:
        return "regression"
    return "no detectable change"


def paired(diffs: Sequence[float], *, resamples: int = BOOTSTRAP_RESAMPLES) -> dict:
    """diffs: per-task (arm B - arm A) pass-rate changes as fractions."""
    n = len(diffs)
    if n < 2:
        raise Refused("a paired analysis needs at least 2 tasks")
    mean = sum(diffs) / n
    sd = math.sqrt(sum((d - mean) ** 2 for d in diffs) / (n - 1))
    se = sd / math.sqrt(n)
    df = n - 1
    tcrit, tpow = t_ppf(1 - ALPHA / 2, df), t_ppf(POWER, df)
    t_lo, t_hi = mean - tcrit * se, mean + tcrit * se
    b_lo, b_hi = bootstrap_ci(diffs, resamples)
    if se > 0:
        tstat = mean / se
        p = 2 * (1 - t_cdf(abs(tstat), df))
    else:
        tstat, p = (0.0, 1.0) if mean == 0 else (math.copysign(math.inf, mean), 0.0)
    improved, regressed = sum(d > 0 for d in diffs), sum(d < 0 for d in diffs)
    return {"tasks": n, "df": df, "mean_change_pp": round(100 * mean, 2),
            "ci95_pp_t": [round(100 * t_lo, 2), round(100 * t_hi, 2)],
            "ci95_pp_bootstrap": [round(100 * b_lo, 2), round(100 * b_hi, 2)],
            "bootstrap": {"resamples": resamples, "seed": BOOTSTRAP_SEED, "method": "percentile over tasks"},
            "t": round(tstat, 3) if math.isfinite(tstat) else tstat, "p_two_sided": round(p, 4),
            "sd_task_change_pp": round(100 * sd, 2), "se_pp": round(100 * se, 2),
            "mde80_pp": round(100 * (tcrit + tpow) * se, 2),
            "mde80_pp_normal": round(100 * (Z + Z_POWER80) * se, 2),
            "mde80_basis": f"(t[0.975, {df}] + t[0.80, {df}]) x SE, SE from the observed SD of the {n} task changes",
            "improved_tasks": improved, "regressed_tasks": regressed, "tied_tasks": n - improved - regressed,
            "verdict": decide(t_lo, t_hi, b_lo, b_hi)}


def verdict_line(p: Mapping, a: str = "base", b: str = "sft") -> str:
    return (f"{p['verdict']} ({b} vs {a}): {p['mean_change_pp']:+.1f} pp mean task change over {p['tasks']} tasks "
            f"(t 95% [{p['ci95_pp_t'][0]:+.1f}, {p['ci95_pp_t'][1]:+.1f}], bootstrap 95% "
            f"[{p['ci95_pp_bootstrap'][0]:+.1f}, {p['ci95_pp_bootstrap'][1]:+.1f}], t {p['t']}, p {p['p_two_sided']}); "
            f"improved {p['improved_tasks']} / regressed {p['regressed_tasks']} / tied {p['tied_tasks']}; "
            f"MDE at 80% power {p['mde80_pp']:.1f} pp; does not cover training-run variation")


def family_table(a: Mapping[str, dict], b: Mapping[str, dict], tasks: Sequence[str]) -> dict:
    fams: dict[str, list[str]] = {}
    for t in tasks:
        fams.setdefault(family(t), []).append(t)
    out = {}
    for f, ts in sorted(fams.items()):
        d = [b[t]["passed"] / b[t]["trials"] - a[t]["passed"] / a[t]["trials"] for t in ts]
        ap, an = sum(a[t]["passed"] for t in ts), sum(a[t]["trials"] for t in ts)
        bp, bn = sum(b[t]["passed"] for t in ts), sum(b[t]["trials"] for t in ts)
        out[f] = {"tasks": len(ts), "a_passed": ap, "a_trials": an, "a_pass_rate": round(ap / an, 3),
                  "b_passed": bp, "b_trials": bn, "b_pass_rate": round(bp / bn, 3),
                  "mean_change_pp": round(100 * sum(d) / len(d), 1),
                  "improved_tasks": sum(x > 0 for x in d), "regressed_tasks": sum(x < 0 for x in d), "tied_tasks": sum(x == 0 for x in d),
                  "a_timeouts": sum(a[t]["timeouts"] for t in ts), "b_timeouts": sum(b[t]["timeouts"] for t in ts),
                  "a_errors": sum(a[t]["errors"] for t in ts), "b_errors": sum(b[t]["errors"] for t in ts)}
    return out


def build_report(a_rows: Sequence[Row], b_rows: Sequence[Row], tasks: Sequence[str], *, labels: tuple[str, str] = ("base", "sft"),
                 attempts: int | None = None, allow_partial_tasks: bool = False, resamples: int = BOOTSTRAP_RESAMPLES) -> dict:
    """The whole report body. Raises Refused on any coverage problem.

    ``attempts`` None: K = the largest value every compared task has in both arms. A given ``attempts``: both arms must have
    rollout_index 0..attempts-1 for every compared task. ``allow_partial_tasks``: compare only the tasks that have K >= 1 in both
    arms (an interim look, flagged `partial` and never a result)."""
    if len(set(tasks)) != len(tasks):
        raise Refused("the task list repeats a task")
    tset = set(tasks)
    la, lb = labels
    ia, ib = index_arm(la, a_rows, tset), index_arm(lb, b_rows, tset)
    per_task_k = {t: common_prefix(ia.get(t), ib.get(t)) for t in tasks}
    partial = False
    if attempts is None:
        if allow_partial_tasks:
            compared = [t for t in tasks if per_task_k[t] >= 1]
            partial = len(compared) < len(tasks)
            k = min((per_task_k[t] for t in compared), default=0)
        else:
            compared, k = list(tasks), min(per_task_k.values(), default=0)
        if not compared or k < 1:
            lacking = sorted(t for t in tasks if per_task_k[t] < 1)
            raise Refused(f"no attempt 0 in both arms for {len(lacking)} of {len(tasks)} task(s), e.g. {lacking[:3]}")
    else:
        k = int(attempts)
        short = sorted(t for t in tasks if per_task_k[t] < k)
        if allow_partial_tasks:
            compared, partial = [t for t in tasks if per_task_k[t] >= k], bool(short)
        else:
            compared = list(tasks)
            if short:
                raise Refused(f"{len(short)} task(s) lack rollout_index 0..{k - 1} in one of the arms, e.g. {short[:3]}")
        if not compared:
            raise Refused(f"no task has rollout_index 0..{k - 1} in both arms")
    apt, bpt = per_task_counts(ia, compared, k), per_task_counts(ib, compared, k)
    sa, sb = arm_summary(apt), arm_summary(bpt)
    lo, hi = newcombe_diff(sa["passed"], sa["trials"], sb["passed"], sb["trials"])
    delta = sb["passed"] / sb["trials"] - sa["passed"] / sa["trials"]
    diffs = [bpt[t]["passed"] / bpt[t]["trials"] - apt[t]["passed"] / apt[t]["trials"] for t in sorted(compared)]
    tp = paired(diffs, resamples=resamples)
    tp["per_task_change_pp"] = {t: round(100 * d, 1) for t, d in zip(sorted(compared), diffs)}
    used = {(t, i) for t in compared for i in range(k)}
    excluded = {la: sum(1 for t, per in ia.items() for i in per if (t, i) not in used),
                lb: sum(1 for t, per in ib.items() for i in per if (t, i) not in used)}
    warnings = []
    gap = 100 * ((sb["timeout_rate"] or 0) - (sa["timeout_rate"] or 0))
    if abs(gap) > TIMEOUT_GAP_WARN_PP:
        warnings.append(f"the timeout rate differs between the arms by {gap:+.1f} pp ({sa['timeouts']}/{sa['trials']} {la}, "
                        f"{sb['timeouts']}/{sb['trials']} {lb}): the 360 s agent timeout is wall-clock, so a model that "
                        f"decodes more tokens per step moves the pass rate through timeouts, not only through skill")
    if sa["errors"] != sb["errors"] and abs(sb["errors"] - sa["errors"]) > 0.02 * sb["trials"]:
        warnings.append(f"error trials differ between the arms ({sa['errors']} {la}, {sb['errors']} {lb}); errors count as fails")
    if partial:
        warnings.append(f"INTERIM: only {len(compared)} of {len(tasks)} tasks have {k} attempt(s) in both arms; not a result")
    rep = {
        "mode": "paired_arms", "labels": {"a": la, "b": lb}, "partial": partial, "problems": [],
        "coverage": {"tasks_listed": len(tasks), "tasks_compared": len(compared), "attempts_used": k,
                     "excluded_trials": excluded, "tasks_not_compared": sorted(set(tasks) - set(compared))[:50]},
        la: {**sa}, lb: {**sb},
        "delta": {"pp": round(100 * delta, 1), "ci95_pp": [round(100 * lo, 1), round(100 * hi, 1)],
                  "method": "Newcombe-Wilson, pooled trials, arms treated as independent (optimistic: attempts on a task are "
                            "correlated; read task_paired)"},
        "task_paired": tp, "verdict": tp["verdict"], "verdict_line": verdict_line(tp, la, lb),
        "by_family": family_table(apt, bpt, sorted(compared)), "warnings": warnings,
    }
    return rep


def incomplete_report(reason: str, labels: tuple[str, str] = ("base", "sft")) -> dict:
    return {"mode": "paired_arms", "labels": {"a": labels[0], "b": labels[1]}, "verdict": "incomplete",
            "verdict_line": f"incomplete: {reason}", "problems": [reason], "warnings": []}


def render_markdown(rep: Mapping) -> str:
    if rep.get("verdict") == "incomplete":
        return f"# {rep['labels']['b']} vs {rep['labels']['a']}\n\n**{rep['verdict_line']}**\n"
    la, lb = rep["labels"]["a"], rep["labels"]["b"]
    a, b, tp, cov = rep[la], rep[lb], rep["task_paired"], rep["coverage"]
    lines = [f"# {lb} vs {la}: task-paired, same tasks and serving settings", "", f"**{rep['verdict_line']}**", "",
             f"{cov['tasks_compared']} of {cov['tasks_listed']} tasks, attempts 0..{cov['attempts_used'] - 1} in both arms"
             + (" (INTERIM)" if rep.get("partial") else ""), "",
             "| arm | passed / trials | pass rate | Wilson 95% | task-clustered 95% | timeouts | errors |", "|---|---|---|---|---|---|---|"]
    for name, x in ((la, a), (lb, b)):
        cc = x["task_clustered95"]
        lines.append(f"| {name} | {x['passed']}/{x['trials']} | {100 * x['pass_rate']:.1f}% | "
                     f"[{100 * x['wilson95'][0]:.1f}, {100 * x['wilson95'][1]:.1f}] | "
                     + (f"[{100 * cc[0]:.1f}, {100 * cc[1]:.1f}]" if cc else "n/a") + f" | {x['timeouts']} | {x['errors']} |")
    d = rep["delta"]
    lines += ["", f"pooled change {d['pp']:+.1f} pp, 95% CI {d['ci95_pp']} ({d['method']})",
              f"task-level: mean {tp['mean_change_pp']:+.2f} pp, t [{tp['ci95_pp_t'][0]:+.1f}, {tp['ci95_pp_t'][1]:+.1f}], "
              f"bootstrap [{tp['ci95_pp_bootstrap'][0]:+.1f}, {tp['ci95_pp_bootstrap'][1]:+.1f}], SD of task changes "
              f"{tp['sd_task_change_pp']:.1f} pp, MDE80 {tp['mde80_pp']:.1f} pp ({tp['mde80_basis']})", "",
              f"| family | tasks | {la} | {lb} | change pp | up/down/tie | timeouts {la}/{lb} |", "|---|---|---|---|---|---|---|"]
    for f, v in rep["by_family"].items():
        lines.append(f"| {f} | {v['tasks']} | {100 * v['a_pass_rate']:.0f}% | {100 * v['b_pass_rate']:.0f}% | "
                     f"{v['mean_change_pp']:+.1f} | {v['improved_tasks']}/{v['regressed_tasks']}/{v['tied_tasks']} | "
                     f"{v['a_timeouts']}/{v['b_timeouts']} |")
    for w in rep.get("warnings") or []:
        lines.append(f"\nWARNING: {w}")
    lines.append("")
    return "\n".join(lines)
