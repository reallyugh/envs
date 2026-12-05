"""Tests for the trace viewer pipeline. Run from the repo root: python -m pytest viewer/tests -q"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from viewer.tracecap import adapter, sampler
from viewer.tracecap.__main__ import main
from viewer.tracecap.capture import _embed_json, dwell_seconds, write_viewer

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


def _all():
    return adapter.load_traces([FIXTURES])


def test_fixtures_load_and_are_labeled_examples():
    traces = _all()
    assert len(traces) == 8
    assert all(t.meta.get("example") for t in traces)
    assert {t.category for t in traces} == {"swe", "k8s", "sysadmin", "docker"}
    assert {t.source for t in traces} == {"teacher", "rollout"}
    assert {t.outcome for t in traces} == {"pass", "fail"}
    for t in traces:
        assert t.steps[0].kind == "instruction"
        assert t.steps[-1].kind == "verifier"
        assert all(s.kind in adapter.STEP_KINDS for s in t.steps)


def test_tracecap_messages_become_steps():
    obj = {
        "schema": "tracecap.v1",
        "id": "t1",
        "meta": {"task": "x", "category": "k8s", "source": "teacher"},
        "messages": [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "do it"},
            {
                "role": "assistant",
                "content": "ok",
                "reasoning": "think",
                "tool_calls": [{"id": "a", "function": {"name": "bash", "arguments": json.dumps({"command": "kubectl get pods"})}}],
            },
            {"role": "tool", "tool_call_id": "a", "content": "pod-1 Running", "exit_code": 0},
        ],
        "verifier": {"reward": 1.0},
    }
    t = adapter.normalize(obj)
    kinds = [s.kind for s in t.steps]
    assert kinds == ["instruction", "assistant", "tool_call", "tool_result", "verifier"]
    assert t.steps[1].reasoning == "think"
    assert t.steps[2].command == "kubectl get pods"
    assert t.steps[3].tool == "bash" and t.steps[3].exit_code == 0
    assert t.steps[4].passed is True and t.meta["passed"] is True


def test_edit_and_write_calls_get_diffs():
    s = adapter.tool_call_step("edit", {"path": "/app/a.py", "oldText": "x = 1\n", "newText": "x = 2\n"})
    assert "-x = 1" in s.diff and "+x = 2" in s.diff and "a/app/a.py" in s.diff
    s = adapter.tool_call_step("str_replace_editor", {"command": "str_replace", "path": "b.py", "old_str": "a", "new_str": "b"})
    assert "-a" in s.diff and "+b" in s.diff
    s = adapter.tool_call_step("write", json.dumps({"path": "c.txt", "content": "hello\n"}))
    assert "+hello" in s.diff
    s = adapter.tool_call_step("read", {"path": "/app/x.py", "offset": 10, "limit": 20})
    assert s.command.startswith("read /app/x.py") and not s.diff


def test_colab_rollout_record_adapter():
    rec = {
        "task_name": "repo_fs.atomic-journal",
        "session_id": "s1",
        "env_reward": 0.0,
        "turns": [
            {
                "model": "m",
                "assistant_content": "hi",
                "tool_calls": [{"function": {"name": "bash", "arguments": "{\"command\": \"ls\"}"}}],
                "blocked_tool_calls": [{"name": "bash", "arguments": "{\"command\": \"cat /tests/x\"}", "rules": ["pi_rl.hidden_tests_access"]}],
            }
        ],
        "verifier_output": "0 passed",
    }
    t = adapter.normalize(rec)
    assert t.source == "rollout" and t.outcome == "fail" and t.meta["model"] == "m"
    blocked = [s for s in t.steps if s.blocked]
    assert blocked and blocked[0].blocked == ["pi_rl.hidden_tests_access"]


def test_bare_messages_list():
    t = adapter.normalize([{"role": "user", "content": "q"}, {"role": "assistant", "content": "a"}], "x.json")
    assert [s.kind for s in t.steps] == ["instruction", "assistant"]
    assert t.outcome == "unscored"


def test_unknown_format_raises():
    with pytest.raises(ValueError):
        adapter.normalize({"foo": 1})


@pytest.mark.parametrize(
    "secret",
    [
        "hf_" + "A" * 34,
        "sk-ant-" + "b" * 30,
        "ghp_" + "c" * 36,
        "AKIA" + "D" * 16,
        "Authorization: Bearer " + "e" * 40,
        "HF_TOKEN=abcdef123456",
    ],
)
def test_redaction(secret):
    out = adapter.redact(f"before {secret} after")
    assert "[REDACTED]" in out
    assert secret.split()[-1].split("=")[-1] not in out


def test_fixture_fake_token_is_redacted_everywhere():
    t = next(x for x in _all() if x.id == "example-k8s-crashloop-rollout-fail")
    blob = json.dumps(t.to_dict())
    assert "hf_EXAMPLE" not in blob and "[REDACTED]" in blob


def test_sampler_is_balanced_and_deterministic():
    traces = _all() * 3  # three copies of each bucket
    for i, t in enumerate(traces):
        t = adapter.Trace.from_dict(t.to_dict())
        t.id = f"{t.id}-{i}"
        traces[i] = t
    a = sampler.sample(traces, per_cell=2, seed=7)
    b = sampler.sample(traces, per_cell=2, seed=7)
    assert [t.id for t in a] == [t.id for t in b]
    counts = sampler.summary(a)
    assert counts and all(v == 2 for v in counts.values())
    only = sampler.sample(traces, per_cell=5, categories=["k8s"], sources=["rollout"], outcomes=["fail"])
    assert only and all((t.category, t.source, t.outcome) == ("k8s", "rollout", "fail") for t in only)
    assert len(sampler.sample(traces, per_cell=5, max_total=3)) == 3


def test_embed_json_cannot_close_script():
    s = _embed_json({"x": "</script><script>alert(1)</script> & <!--"})
    assert "</script" not in s and "<!--" not in s
    assert json.loads(s)["x"].startswith("</script>")


def test_viewer_page_embeds_trace(tmp_path):
    t = _all()[0]
    p = write_viewer(t, tmp_path / t.id)
    html = p.read_text()
    assert "__TRACE_JSON__" not in html and t.id in html
    assert json.loads((tmp_path / t.id / "trace.json").read_text())["id"] == t.id


def test_dwell_bounds():
    assert dwell_seconds(adapter.Step(kind="verifier")) == 2.5
    assert 0.9 <= dwell_seconds(adapter.Step(kind="assistant", text="hi")) < 1.0
    assert dwell_seconds(adapter.Step(kind="tool_result", text="x" * 10000)) == 4.0


def test_pil_frames(tmp_path):
    from viewer.tracecap.render_pil import H, W, render_trace

    t = next(x for x in _all() if x.id == "example-swe-log-window-teacher-pass")
    paths = render_trace(t, tmp_path / "frames")
    assert len(paths) == len(t.steps)
    from PIL import Image

    assert Image.open(paths[0]).size == (W, H)


def test_end_to_end_pil(tmp_path, capsys):
    rc = main(["run", "--traces", str(FIXTURES), "--per-cell", "1", "--renderer", "pil", "--no-webm", "--out", str(tmp_path)])
    assert rc == 0
    manifest = json.loads((tmp_path / "manifest.json").read_text())
    assert manifest["renderer"] == "pil" and len(manifest["items"]) == 8
    assert (tmp_path / "index.html").exists()
    for it in manifest["items"]:
        d = tmp_path / it["dir"]
        assert (d / "index.html").exists() and (d / "contact.png").exists()
        assert it["frames"] == it["steps"]
        if shutil.which("ffmpeg"):
            assert (d / "video.mp4").stat().st_size > 1000


def test_sample_command_prints_ids(capsys):
    assert main(["sample", "--traces", str(FIXTURES), "--per-cell", "1", "--source", "teacher"]) == 0
    out = capsys.readouterr().out.strip().splitlines()
    assert out and all("\tteacher\t" in line for line in out)


def test_traces_v1_schema_adapter():
    """The schema on the traces branch (traces/schema.py, schema_version 1)."""
    obj = {
        "schema_version": 1,
        "id": "tv1",
        "task": {"id": "k8s/x", "family": "k8s", "title": "X", "instruction": "fix it"},
        "model": {"provider": "tinker", "name": "Qwen/Qwen3.8-27B"},
        "env": {"backend": "kind", "cluster": "tb", "namespace": "ns"},
        "source": "rollout",
        "messages": [],
        "steps": [
            {
                "index": 0,
                "t_start": 0,
                "t_end": 1,
                "assistant_text": "look",
                "tool_calls": [{"id": "c1", "name": "bash", "arguments": {"command": "kubectl get po"}, "blocked_by": []}],
                "tool_results": [{"call_id": "c1", "output": "x", "exit_code": 1, "duration_s": 0.4, "truncated": True}],
            }
        ],
        "monitor": [{"phase": "before", "findings": [{"severity": "critical", "object": "pod/a", "message": "OOMKilled"}], "summary": "a is OOMKilled"}],
        "verifier": {"passed": False, "reward": 0.0, "output": "nope"},
    }
    t = adapter.normalize(obj)
    assert [s.kind for s in t.steps] == ["instruction", "monitor", "assistant", "tool_call", "tool_result", "verifier"]
    assert "OOMKilled" in t.steps[1].text
    r = t.steps[4]
    assert r.exit_code == 1 and r.duration_s == 0.4 and r.truncated
    assert t.meta["model"] == "tinker / Qwen/Qwen3.8-27B" and t.meta["category"] == "k8s"
    assert t.outcome == "fail" and not t.meta.get("example")


def test_gzip_run_folder_layout(tmp_path):
    """Layout from traces/STORAGE.md: <root>/<family>/<source>/<model>/<run>/raw.jsonl.gz + bookkeeping."""
    import gzip

    src = json.loads((FIXTURES / "example-k8s-crashloop-teacher-pass.json").read_text())
    run = tmp_path / "k8s" / "teacher" / "m" / "run1"
    run.mkdir(parents=True)
    # two gzip members, as while a run is still being written
    with open(run / "raw.jsonl.gz", "wb") as f:
        for i in range(2):
            d = dict(src, id=f"t{i}")
            f.write(gzip.compress((json.dumps(d) + "\n").encode()))
    with gzip.open(run / "sft.jsonl.gz", "wt") as f:  # derived: must not double-count
        f.write(json.dumps(dict(src, id="t0")) + "\n")
    (run / "manifest.json").write_text(json.dumps({"counts": {"raw": 2}}))
    (run / "run.json").write_text("{}")
    (run / "filter_report.json").write_text("{}")
    (tmp_path / "INDEX.jsonl").write_text(json.dumps({"run_id": "run1"}) + "\n")
    (tmp_path / "stray.json").write_text(json.dumps({"not": "a trace"}))
    traces = adapter.load_traces([tmp_path])
    assert sorted(t.id for t in traces) == ["t0", "t1"]
    assert adapter.load_trace(run / "raw.jsonl.gz").category == "k8s"
