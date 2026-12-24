"""Wilson intervals and eval.json (scripts/eval_heldout.py), with small fixture files."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


ev = _load("eval_heldout")


def test_wilson_known_values():
    lo, hi = ev.wilson(8, 10)
    assert (round(lo, 3), round(hi, 3)) == (0.490, 0.943)
    assert ev.wilson(0, 0) == (0.0, 1.0)
    lo, hi = ev.wilson(0, 10)
    assert lo == 0.0 and 0.25 < hi < 0.30


def test_newcombe_interval_contains_difference_and_excludes_zero_when_large():
    lo, hi = ev.newcombe_diff(10, 100, 60, 100)
    assert lo < 0.5 < hi and lo > 0
    lo, hi = ev.newcombe_diff(5, 20, 6, 20)
    assert lo < 0 < hi


def _write_rows(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


def _rows(task, rewards):
    return [{"task_name": task, "task_index": 0, "rollout_index": i, "env_reward": r} for i, r in enumerate(rewards)]


def test_report_before_after(tmp_path):
    (tmp_path / "train").mkdir()
    (tmp_path / "train" / "heldout_tasks.json").write_text(
        json.dumps({"fraction": 0.3, "seed": 0, "train": ["t1", "t2"], "heldout": ["h1", "h2"]}))
    (tmp_path / "train" / "coevolution_state.json").write_text(json.dumps(
        {"history": [{"round_index": 0, "pass_rate": 0.4, "mean_reward": 0.45}, {"round_index": 1, "pass_rate": 0.6}]}))
    _write_rows(tmp_path / "eval_before/round_00/traces.jsonl",
                _rows("h1", [1, 0, 0, 0]) + _rows("h2", [0, 0, 1, None]) + _rows("t1", [1, 1, 1, 1]))
    _write_rows(tmp_path / "eval_after/round_00/traces.jsonl",
                _rows("h1", [1, 1, 1, 0]) + _rows("h2", [1, 1, 0, 1]))
    rep = ev.build_report(tmp_path)
    assert rep["before"]["trials"] == 8 and rep["before"]["passed"] == 2 and rep["before"]["errors"] == 1
    assert "t1" not in rep["before"]["per_task"]  # not held out
    assert rep["after"]["pass_rate"] == 0.75
    assert rep["delta"]["pp"] == 50.0
    assert rep["delta"]["ci95_pp"][0] < 50.0 < rep["delta"]["ci95_pp"][1]
    assert [h["pass_rate"] for h in rep["train_trend"]] == [0.4, 0.6]
    assert not rep["problems"]


def test_cli_writes_eval_json_and_flags_incomplete(tmp_path):
    (tmp_path / "train").mkdir()
    (tmp_path / "train" / "heldout_tasks.json").write_text(json.dumps({"train": [], "heldout": ["h1"]}))
    _write_rows(tmp_path / "eval_before/round_00/traces.jsonl", _rows("h1", [1, 0]))
    proc = subprocess.run([sys.executable, str(ROOT / "scripts/eval_heldout.py"), "--run-dir", str(tmp_path)],
                          capture_output=True, text=True)
    assert proc.returncode == 1 and "missing" in proc.stderr
    out = json.loads((tmp_path / "eval.json").read_text())
    assert out["verdict"] == "incomplete" and out["before"]["trials"] == 2


def _complete_run(tmp_path):
    (tmp_path / "train").mkdir()
    (tmp_path / "train" / "heldout_tasks.json").write_text(json.dumps({"train": ["t1"], "heldout": ["h1", "h2"]}))
    _write_rows(tmp_path / "eval_before/round_00/traces.jsonl", _rows("h1", [0] * 20) + _rows("h2", [0] * 20))


def test_missing_heldout_task_is_incomplete_not_improved(tmp_path):
    _complete_run(tmp_path)
    # after covers only h1, with a large gain: must not read as "improved"
    _write_rows(tmp_path / "eval_after/round_00/traces.jsonl", _rows("h1", [1] * 20))
    rep = ev.build_report(tmp_path, attempts=20)
    assert rep["verdict"] == "incomplete" and "delta" not in rep
    assert rep["after"]["coverage"]["missing_tasks"] == ["h2"]


def test_short_attempts_is_incomplete(tmp_path):
    _complete_run(tmp_path)
    _write_rows(tmp_path / "eval_after/round_00/traces.jsonl", _rows("h1", [1] * 20) + _rows("h2", [1] * 3))
    assert ev.build_report(tmp_path, attempts=20)["verdict"] == "incomplete"
    assert ev.build_report(tmp_path, attempts=None)["verdict"] == "improved"  # coverage of tasks only


def test_missing_split_is_incomplete(tmp_path):
    _write_rows(tmp_path / "eval_before/round_00/traces.jsonl", _rows("h1", [0] * 20))
    _write_rows(tmp_path / "eval_after/round_00/traces.jsonl", _rows("h1", [1] * 20))
    assert ev.build_report(tmp_path)["verdict"] == "incomplete"
