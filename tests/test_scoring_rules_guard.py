"""Trials scored under different scoring rules are never pooled or paired.

Only v1 (wall-clock) exists in this version: a row tagged with another version (v2 budgets) is refused before the rows are
converted (the converters keep no provenance), and so is a mix of versions. Untagged rows are v1 (legacy). A later version
replaces the guards with the full v2 handling under the same names."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))
import pool_eval_runs as pool  # noqa: E402
from pi_coevolve import paired_compare as pc  # noqa: E402

TASKS = [f"k8s_v1_render.t{i}" for i in range(6)]


def _rows(first: int, reward: float, version=None, n=2):
    out = []
    for t in TASKS:
        for k in range(first, first + n):
            r = {"task_name": t, "rollout_index": k, "env_reward": reward, "timed_out": False}
            if version is not None:
                r["scoring_rules_version"] = version
            out.append(r)
    return out


def _traces(path: Path, rows) -> str:
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return str(path)


# ------------------------------------------------------------------ pool_eval_runs
def test_pool_refuses_v1_and_v2_runs(tmp_path, capsys):
    a = _traces(tmp_path / "a.jsonl", _rows(0, 1.0, 1))
    b = _traces(tmp_path / "b.jsonl", _rows(2, 0.0, 2))          # distinct attempt indexes: these used to pool, exit 0
    assert pool.main([f"a={a}", f"b={b}", "--brief"]) == 1
    assert "refusing to pool" in capsys.readouterr().err
    with pytest.raises(ValueError, match="run b"):
        pool.common_rules_version({"a": a, "b": b})


def test_pool_refuses_untagged_mixed_with_explicit_v2(tmp_path):
    legacy = _traces(tmp_path / "legacy.jsonl", _rows(0, 1.0))
    v2 = _traces(tmp_path / "v2.jsonl", _rows(2, 1.0, 2))
    assert pool.main([f"a={legacy}", f"b={v2}"]) == 1
    mixed = _traces(tmp_path / "mixed.jsonl", _rows(0, 1.0) + _rows(2, 1.0, 2))
    with pytest.raises(ValueError, match="mixes"):
        pool.rules_version(mixed)
    assert pool.main([f"a={mixed}"]) == 1


def test_pool_refuses_a_v2_compact_list_and_odd_tags(tmp_path):
    c = tmp_path / "c.json"
    c.write_text(json.dumps([[t, 5, 1.0, False, 2] for t in TASKS]))
    assert pool.main([f"c={c}"]) == 1
    for bad in ("2", "v1", True, 2.0):
        p = _traces(tmp_path / "bad.jsonl", _rows(0, 1.0, bad))
        with pytest.raises(ValueError):
            pool.rules_version(p)


def test_pool_accepts_legacy_and_explicit_v1_together(tmp_path, capsys):
    a = _traces(tmp_path / "a.jsonl", _rows(0, 1.0))
    b = _traces(tmp_path / "b.jsonl", _rows(2, 0.0, 1))
    c = tmp_path / "c.json"
    c.write_text(json.dumps([[t, 4, 1.0, False] for t in TASKS]))
    assert pool.main([f"a={a}", f"b={b}", f"c={c}", "--brief"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["scoring_rules_version"] == 1 and out["pooled"]["trials"] == 30


# ------------------------------------------------------------------ paired_compare
def test_paired_refuses_v1_against_v2():
    a, b = _rows(0, 1.0, 1), _rows(0, 0.0, 2)
    with pytest.raises(pc.Refused, match="sft"):
        pc.rules_version(a, b)
    with pytest.raises(pc.Refused):
        pc.rows_for_comparison(a, b)


def test_paired_refuses_untagged_against_explicit_v2_and_a_mixed_arm():
    with pytest.raises(pc.Refused):
        pc.rules_version(_rows(0, 1.0), _rows(0, 1.0, 2))
    with pytest.raises(pc.Refused, match="base"):
        pc.rules_version(_rows(0, 1.0) + _rows(2, 1.0, 2), _rows(0, 1.0))


def test_paired_accepts_v1_and_converts():
    rules, a, b = pc.rows_for_comparison(_rows(0, 1.0), _rows(0, 0.0, 1))
    assert rules == 1 and len(a) == len(b) == 12 and a[0] == (TASKS[0], 0, 1.0, False)
    assert pc.rules_version([], []) is None
