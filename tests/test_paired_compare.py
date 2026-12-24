"""pi_coevolve.paired_compare: the task-paired maths and the coverage rules, on small hand-checkable data."""
from __future__ import annotations

import zlib
import math
import random

import pytest

from pi_coevolve import paired_compare as pc
TASKS = [f"k8s_v1_fam{i % 3}.t{i:03d}" for i in range(12)]


def rows(rule, tasks=TASKS, attempts=3, timed_out=lambda t, i: False):
    return [(t, i, rule(t, i), timed_out(t, i)) for t in tasks for i in range(attempts)]


def test_student_t_matches_textbook_values():
    assert pc.t_ppf(0.975, 9) == pytest.approx(2.2622, abs=1e-3)
    assert pc.t_ppf(0.975, 94) == pytest.approx(1.9855, abs=1e-3)
    assert pc.t_ppf(0.8, 94) == pytest.approx(0.8454, abs=2e-3)
    assert pc.t_cdf(0.0, 5) == pytest.approx(0.5) and pc.t_cdf(1.5, 7) + pc.t_cdf(-1.5, 7) == pytest.approx(1.0)


def test_a_clear_gain_is_a_gain_and_a_wash_is_not():
    a = rows(lambda t, i: 1.0 if i == 0 else 0.0)                           # base passes attempt 0 only
    b = rows(lambda t, i: 1.0 if i <= 1 else 0.0)                           # sft passes attempts 0 and 1 on every task
    rep = pc.build_report(a, b, TASKS)
    tp = rep["task_paired"]
    assert rep["verdict"] == "gain"
    assert tp["mean_change_pp"] == pytest.approx(33.33, abs=0.01) and tp["improved_tasks"] == 12 and tp["sd_task_change_pp"] == 0.0
    assert rep["base"]["passed"] == 12 and rep["sft"]["passed"] == 24 and rep["coverage"]["attempts_used"] == 3
    rng = random.Random(3)
    noisy = {t: rng.choice([0.0, 1.0]) for t in TASKS}
    same = pc.build_report(rows(lambda t, i: noisy[t]), rows(lambda t, i: noisy[t]), TASKS)
    assert same["verdict"] == "no detectable change" and same["task_paired"]["mean_change_pp"] == 0 and same["task_paired"]["tied_tasks"] == 12
    worse = pc.build_report(b, a, TASKS)
    assert worse["task_paired"]["mean_change_pp"] == pytest.approx(-33.33, abs=0.01)


def test_gain_needs_both_intervals_above_zero_and_the_line_carries_the_mde():
    rng = random.Random(1)
    base_p = {t: rng.random() * 0.4 for t in TASKS}
    def draw(shift):
        return lambda t, i: 1.0 if random.Random(zlib.crc32(f"{t}|{i}|{shift}".encode())).random() < base_p[t] + shift else 0.0
    rep = pc.build_report(rows(draw(0.0), attempts=8), rows(draw(0.5), attempts=8), TASKS)
    tp = rep["task_paired"]
    assert tp["ci95_pp_t"][0] > 0 and tp["ci95_pp_bootstrap"][0] > 0 and rep["verdict"] == "gain"
    assert "MDE at 80% power" in rep["verdict_line"] and tp["mde80_pp"] > 0 and tp["mde80_basis"].startswith("(t[0.975, 11]")
    assert pc.decide(-1, 2, -0.5, 3) == "no detectable change" and pc.decide(0.0, 2, 0.1, 3) == "no detectable change"
    assert pc.decide(-3, -1, -2, -0.5) == "regression" and pc.decide(1, 3, 2, 4) == "gain"


def test_timeouts_and_errors_are_counted_per_arm_and_errors_are_fails():
    a = rows(lambda t, i: 1.0, timed_out=lambda t, i: False)
    b = rows(lambda t, i: None if i == 0 else 1.0, timed_out=lambda t, i: i == 1)
    rep = pc.build_report(a, b, TASKS)
    assert rep["sft"]["errors"] == 12 and rep["sft"]["timeouts"] == 12 and rep["base"]["timeouts"] == 0
    assert rep["sft"]["passed"] == 24 and rep["sft"]["error_rate"] == pytest.approx(1 / 3, abs=1e-3)
    assert any("timeout rate differs" in w for w in rep["warnings"]) and any("error trials differ" in w for w in rep["warnings"])
    assert all(v["a_timeouts"] == 0 for v in rep["by_family"].values()) and sum(v["b_timeouts"] for v in rep["by_family"].values()) == 12


def test_the_attempts_compared_are_the_ones_both_arms_have_and_the_rest_is_reported():
    a = rows(lambda t, i: 1.0, attempts=5)
    b = rows(lambda t, i: 0.0, attempts=3)
    rep = pc.build_report(a, b, TASKS)
    assert rep["coverage"]["attempts_used"] == 3 and rep["coverage"]["excluded_trials"] == {"base": 24, "sft": 0}
    assert rep["base"]["trials"] == rep["sft"]["trials"] == 36
    with pytest.raises(pc.Refused, match="lack rollout_index 0..4"):
        pc.build_report(a, b, TASKS, attempts=5)
    gap = [r for r in a if not (r[0] == TASKS[0] and r[1] == 1)]             # attempt 1 of one task missing: the prefix stops at 1 for it
    assert pc.build_report(gap, b, TASKS)["coverage"]["attempts_used"] == 1


def test_coverage_problems_are_refusals_not_smaller_samples():
    good = rows(lambda t, i: 1.0)
    with pytest.raises(pc.Refused, match="duplicate"):
        pc.build_report(good + [good[0]], good, TASKS)
    with pytest.raises(pc.Refused, match="outside the task list"):
        pc.build_report(good + [("other", 0, 1.0, False)], good, TASKS)
    with pytest.raises(pc.Refused, match="no attempt 0"):
        pc.build_report(good, [r for r in good if r[0] != TASKS[3]], TASKS)
    with pytest.raises(pc.Refused, match="repeats a task"):
        pc.build_report(good, good, TASKS + TASKS[:1])
    with pytest.raises(pc.Refused, match="at least 2 tasks"):
        pc.build_report(good[:3], good[:3], TASKS[:1])
    inc = pc.incomplete_report("why")
    assert inc["verdict"] == "incomplete" and "incomplete: why" in pc.render_markdown(inc)


def test_partial_tasks_is_an_interim_look_and_says_so():
    a, b = rows(lambda t, i: 1.0), rows(lambda t, i: 0.0)
    b = [r for r in b if r[0] not in TASKS[8:]]
    with pytest.raises(pc.Refused):
        pc.build_report(a, b, TASKS)
    rep = pc.build_report(a, b, TASKS, allow_partial_tasks=True)
    assert rep["partial"] is True and rep["coverage"]["tasks_compared"] == 8 and rep["coverage"]["tasks_not_compared"] == sorted(TASKS[8:])
    assert any("INTERIM" in w for w in rep["warnings"]) and "(INTERIM)" in pc.render_markdown(rep)


def test_family_rule_and_markdown():
    assert pc.family("k8s_v1_render.kustomize-json-patch") == "render" and pc.family("plain") == "plain"
    rep = pc.build_report(rows(lambda t, i: 0.0), rows(lambda t, i: float(i == 0)), TASKS)
    md = pc.render_markdown(rep)
    assert "| fam0 |" in md and "sft vs base" in md and "Wilson 95%" in md and rep["verdict_line"] in md
