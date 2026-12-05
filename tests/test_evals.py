"""Offline tests for evals/ (no Docker, no network, no keys): attempts are faked."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import pytest

from envs import taskfmt
from evals import report, splits, sweep
from evals.run import AttemptError, ConfigMismatch, ServedModelPin, effort_body, run


@dataclass
class FakeTask:
    id: str

    @property
    def family(self) -> str:
        return self.id.split("/", 1)[0]


CFG = {"policy": "model", "model": "m", "effort": None, "reps": 2, "workers": 1}


def ok_row(score: float, status: str = "ok") -> dict:
    return {"status": status, "passed": score >= 100, "score": score, "steps": 3, "usd": 0.001}


def test_splits_cover_every_task_with_both_splits_per_family():
    table = splits.load()
    ids = {t.id for t in taskfmt.discover()}
    assert set(table) == ids
    for fam in {i.split("/")[0] for i in ids}:
        assert {v for k, v in table.items() if k.startswith(fam + "/")} == {"dev", "test"}


def test_split_assignment_keeps_existing_and_balances_new():
    out = splits.assign(["a/1", "a/2", "a/3"], {"a/1": "test"})
    assert out == {"a/1": "test", "a/2": "dev", "a/3": "dev"}


def test_resume_skips_finished_attempts_and_retries_errors(tmp_path: Path):
    tasks = [FakeTask("sysadmin/x"), FakeTask("swe/y")]
    calls, state = [], {"down": True}

    def flaky(task, rep, cfg, budget, pin, out):
        calls.append((task.id, rep))
        if task.id == "swe/y" and rep == 1 and state["down"]:
            raise AttemptError("client_error", "HTTP 503")
        return ok_row(100)

    first = run(tasks, CFG, tmp_path, attempt=flaky)
    assert first == {"attempted": 4, "rows": 3, "errors": 1, "skipped": 0, "already_done": 0}
    calls.clear()
    state["down"] = False
    second = run(tasks, CFG, tmp_path, attempt=flaky)
    assert calls == [("swe/y", 1)] and second["rows"] == 1 and second["already_done"] == 3
    _, rows, errors = report.load(tmp_path)
    assert len(rows) == 4 and errors == []  # the retried error is resolved


def test_refused_and_truncated_are_excluded_from_the_mean(tmp_path: Path):
    scores = iter([ok_row(100), ok_row(0, "turn_limit"), ok_row(0, "refused"), ok_row(0, "truncated")])
    run([FakeTask("k8s/a"), FakeTask("k8s/b")], CFG, tmp_path, attempt=lambda *a: next(scores),
        split_of={"k8s/a": "dev", "k8s/b": "test"})
    _, rows, errors = report.load(tmp_path)
    s = report.summarize(rows, errors)
    assert s["scored"] == 2 and s["mean"] == 50.0 and s["refused"] == 1 and s["truncated"] == 1
    assert s["by_split"]["dev"]["mean"] == 50.0 and "test" not in s["by_split"]


def test_served_model_pin():
    pin = ServedModelPin()
    pin.check([{"served_model": "qwen-a"}, {"served_model": None}])
    with pytest.raises(AttemptError) as e:
        pin.check([{"served_model": "qwen-b"}])
    assert e.value.kind == "served_model_mismatch"
    pinned = ServedModelPin("expected")
    with pytest.raises(AttemptError):
        pinned.check([{"served_model": "other"}])


def test_served_model_mismatch_lands_in_errors_not_rows(tmp_path: Path):
    def attempt(task, rep, cfg, budget, pin, out):
        pin.check([{"served_model": "a" if rep == 0 else "b"}])
        return ok_row(100)

    run([FakeTask("docker/z")], CFG, tmp_path, attempt=attempt)
    _, rows, errors = report.load(tmp_path)
    assert len(rows) == 1 and errors[0]["kind"] == "served_model_mismatch"
    assert json.loads((tmp_path / "run.json").read_text())["served_model_pin"] == "a"


def test_budget_error_stops_the_run(tmp_path: Path):
    def attempt(task, rep, cfg, budget, pin, out):
        raise AttemptError("budget", "cap")

    res = run([FakeTask("swe/a"), FakeTask("swe/b")], CFG, tmp_path, attempt=attempt)
    assert res["errors"] == 1 and res["skipped"] == 3


def test_reports_write_run_and_index(tmp_path: Path):
    for name, score in (("base-oracle", 100), ("base-null", 0)):
        d = tmp_path / name
        run([FakeTask("sysadmin/a")], {**CFG, "policy": name.split("-")[1], "reps": 1}, d,
            attempt=lambda *a, s=score: ok_row(s), split_of={"sysadmin/a": "test"})
        report.write_run(d)
    idx = report.write_index(tmp_path).read_text()
    assert "baseline: oracle" in idx and "| 100.0 | 100.0 |" in idx and "| 0.0 | 0.0 |" in idx
    assert "sysadmin" in (tmp_path / "base-oracle" / "RUN.md").read_text()


def test_effort_body_styles():
    assert effort_body("high", "openai") == {"reasoning_effort": "high"}
    assert effort_body("low", "openrouter") == {"reasoning": {"effort": "low"}}
    assert effort_body(None, "openai") == {}


def test_sweep_plan_expands_models_and_efforts(tmp_path: Path):
    cfg = json.loads(Path("evals/sweep.example.json").read_text())
    cfg["runs_root"] = str(tmp_path)
    p = sweep.plan(cfg)
    names = [d.name for d, _, _ in p]
    assert names == ["qwen3-8b", "qwen3.6-35b-a3b-low", "qwen3.6-35b-a3b-high", "local-llama-cpp"]
    argv = p[1][1]
    assert argv[argv.index("--effort") + 1] == "low" and argv.count("--family") == 2


def test_resume_with_different_settings_is_refused(tmp_path: Path):
    run([FakeTask("swe/a")], CFG, tmp_path, attempt=lambda *a: ok_row(100))
    with pytest.raises(ConfigMismatch, match="effort"):
        run([FakeTask("swe/a")], {**CFG, "effort": "high"}, tmp_path, attempt=lambda *a: ok_row(100))
    # reps may grow between resumes
    res = run([FakeTask("swe/a")], {**CFG, "reps": 3}, tmp_path, attempt=lambda *a: ok_row(100))
    assert res["rows"] == 1 and res["already_done"] == 2


def test_resumed_run_counts_earlier_spend_against_the_cap(tmp_path: Path):
    from traces.budget import Budget, BudgetExceeded, Price

    price = Price(1_000_000.0, 0.0)  # $1 per prompt token keeps the arithmetic obvious

    def spend(task, rep, cfg, budget, pin, out):
        budget.charge(1, 0)
        return ok_row(100)

    first = Budget(2.5, price)  # two reps at $1 each
    run([FakeTask("swe/a")], CFG, tmp_path, attempt=spend, budget=first)
    assert json.loads((tmp_path / "run.json").read_text())["estimated_spend_usd"] == 2.0

    def guarded(task, rep, cfg, budget, pin, out):
        try:
            budget.check(1)  # the next call would cost $1: allowed only if spent <= $1.50
        except BudgetExceeded as e:
            raise AttemptError("budget", str(e)) from None
        return spend(task, rep, cfg, budget, pin, out)

    resumed = Budget(2.5, price)  # a fresh process: zero spend until run() restores it
    res = run([FakeTask("swe/a"), FakeTask("swe/b")], CFG, tmp_path, attempt=guarded, budget=resumed)
    assert resumed.spent >= 2.0 and res["rows"] == 0 and res["errors"] >= 1


def test_killed_run_spend_counts_on_resume(tmp_path: Path):
    """A run killed before it wrote run.json still has per-attempt spend in its rows."""
    from evals.run import recorded_spend
    from traces.budget import Budget, Price

    (tmp_path / "rollouts.jsonl").write_text(
        json.dumps({"task": "swe/a", "rep": 0, **ok_row(100), "usd": 0.30}) + "\n")
    (tmp_path / "errors.jsonl").write_text(
        json.dumps({"task": "swe/b", "rep": 0, "kind": "client_error", "usd": 0.15}) + "\n")
    assert not (tmp_path / "run.json").exists() and recorded_spend(tmp_path) == pytest.approx(0.45)

    budget = Budget(0.5, Price(1_000_000.0, 0.0))  # $1 per prompt token
    seen = []

    def attempt(task, rep, cfg, b, pin, out):
        seen.append(b.spent)
        return ok_row(100)

    run([FakeTask("swe/a"), FakeTask("swe/b")], {**CFG, "reps": 1}, tmp_path, attempt=attempt, budget=budget)
    assert seen and seen[0] == pytest.approx(0.45)


def test_errored_attempts_record_their_spend(tmp_path: Path):
    def attempt(task, rep, cfg, budget, pin, out):
        raise AttemptError("client_error", "HTTP 500", [], usd=0.0123)

    run([FakeTask("swe/a")], {**CFG, "reps": 1}, tmp_path, attempt=attempt)
    err = json.loads((tmp_path / "errors.jsonl").read_text().splitlines()[0])
    assert err["usd"] == pytest.approx(0.0123)


def test_report_never_blanks_a_run_without_rows(tmp_path: Path):
    good, bare = tmp_path / "good", tmp_path / "bare"
    run([FakeTask("swe/a")], {**CFG, "reps": 1}, good, attempt=lambda *a: ok_row(100))
    bare.mkdir()
    (bare / "run.json").write_text(json.dumps({"policy": "model", "model": "m"}))
    (bare / "RUN.md").write_text("original report\n")
    report.write_index(tmp_path)
    assert (bare / "RUN.md").read_text() == "original report\n"
    assert "bare" not in (tmp_path / "INDEX.md").read_text() and "good" in (tmp_path / "INDEX.md").read_text()
    assert report.main([str(bare)]) == 1 and (bare / "RUN.md").read_text() == "original report\n"
