"""Offline tests for traces/ and envs/ (no Docker, no cluster, no network, no API keys)."""

from __future__ import annotations

import gzip
import json
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from envs import taskfmt
from envs.monitor.kmon import analyze, rules_summary, signal_hits
from envs.sandbox import ExecResult, Sandbox
from traces import filter as tfilter
from traces.agent import run_agent
from traces.budget import Budget, BudgetExceeded, Price, estimate, load_price
from traces.clients import OpenAICompatClient, parse_text_tool_calls, to_text_protocol
from traces.schema import Trajectory

ROOT = Path(__file__).resolve().parents[1]


def test_example_trace_roundtrips_and_matches_json_schema():
    d = json.loads((ROOT / "traces/examples/hand_written_k8s_image_pull.json").read_text())
    t = Trajectory.from_dict(d)
    assert t.to_dict() == d and t.passed and t.source == "hand_written"
    jsonschema = pytest.importorskip("jsonschema")
    jsonschema.validate(d, json.loads((ROOT / "traces/trajectory.schema.json").read_text()))


def test_all_seed_tasks_load_with_required_files():
    tasks = taskfmt.discover()
    fams = {f: [t for t in tasks if t.family == f] for f in taskfmt.FAMILIES}
    assert len(fams["swe"]) >= 8 and len(fams["k8s"]) >= 5 and len(fams["sysadmin"]) >= 5 and len(fams["docker"]) >= 5
    for t in tasks:
        assert t.instruction.strip() and "harbor-canary" not in t.instruction
        if t.layout == "ops":
            for f in ("setup.sh", "verify.sh", "solution.sh"):
                assert subprocess.run(["bash", "-n", str(t.path / f)]).returncode == 0, (t.id, f)
        if t.family == "k8s":
            # Empty only where the file says why, e.g. when the pods are healthy and only their answer is wrong.
            assert t.expected_signals or "expected_signals = []   # " in (t.path / "task.toml").read_text(), t.id
            assert "$NS" in t.instruction


def _pod(name, waiting=None, last=None, phase="Running", ready="True", restarts=0, sched=None):
    cs = {"name": "c", "image": "img", "restartCount": restarts, "state": {}, "lastState": {}}
    if waiting:
        cs["state"]["waiting"] = {"reason": waiting, "message": f"{waiting} msg"}
    if last:
        cs["lastState"]["terminated"] = {"reason": last, "exitCode": 137}
    conds = [{"type": "Ready", "status": ready}]
    if sched:
        conds.append({"type": "PodScheduled", "status": "False", "message": sched})
    return {"metadata": {"name": name, "namespace": "ns"}, "status": {"phase": phase, "conditions": conds, "containerStatuses": [cs]}}


def test_kmon_flags_the_usual_failures():
    # Hand-built fixture (not captured from a live cluster).
    data = {
        "namespace": "ns", "errors": [],
        "pods": [
            _pod("web-1", waiting="ImagePullBackOff", ready="False"),
            _pod("cache-1", waiting="CrashLoopBackOff", last="OOMKilled", ready="False", restarts=5),
            _pod("api-1", phase="Pending", ready="False", sched="0/1 nodes are available: 1 node(s) didn't match Pod's node affinity/selector."),
            _pod("probe-1", ready="False"),
        ],
        "deployments": [{"metadata": {"name": "web", "namespace": "ns"}, "spec": {"replicas": 2}, "status": {}}],
        "services": [{"metadata": {"name": "frontend", "namespace": "ns"}, "spec": {"selector": {"app": "front-end"}}}],
        "endpoints": [{"metadata": {"name": "frontend", "namespace": "ns"}, "subsets": []}],
        "nodes": [{"metadata": {"name": "n1"}, "status": {"conditions": [{"type": "Ready", "status": "True"}, {"type": "MemoryPressure", "status": "True"}]}}],
        "events": [{"type": "Warning", "reason": "FailedScheduling", "message": "0/1 nodes", "count": 3,
                    "involvedObject": {"kind": "Pod", "name": "api-1", "namespace": "ns"}}],
    }
    f = analyze(data, event_window_s=0)
    reasons = {x["reason"] for x in f}
    assert {"ImagePullBackOff", "CrashLoopBackOff", "OOMKilled", "Unschedulable", "NotReady", "NoEndpoints",
            "ReplicasUnavailable", "MemoryPressure", "FailedScheduling"} <= reasons
    assert f[0]["severity"] == "error"
    s = rules_summary(f, "ns")
    assert "ImagePullBackOff" in s and "NoEndpoints" in s
    hit, missed = signal_hits(["OOMKilled", "Evicted"], f, s)
    assert hit == ["OOMKilled"] and missed == ["Evicted"]
    assert rules_summary([], "ns") == "No problems found in namespace ns."


def test_text_tool_protocol_roundtrip():
    text = 'Let me look.\n<think>hmm</think><tool_call>\n{"name": "bash", "arguments": {"command": "ls /app"}}\n</tool_call>'
    content, calls, reasoning = parse_text_tool_calls(text)
    assert content == "Let me look." and reasoning == "hmm"
    assert calls[0].name == "bash" and calls[0].arguments == {"command": "ls /app"}
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"},
            {"role": "assistant", "content": "x", "tool_calls": [{"id": "1", "type": "function", "function": {"name": "bash", "arguments": '{"command": "ls"}'}}]},
            {"role": "tool", "tool_call_id": "1", "content": "a.txt"}]
    wire = to_text_protocol(msgs, [{"type": "function", "function": {"name": "bash", "parameters": {}}}])
    assert "<tools>" in wire[0]["content"] and "<tool_call>" in wire[2]["content"]
    assert wire[3] == {"role": "user", "content": "<tool_response>\na.txt\n</tool_response>"}


def test_budget_estimate_and_cap():
    p = load_price("Qwen/Qwen3-8B")
    assert p.known and p.prefill == 0.195
    assert not load_price("some/unknown-model").known
    e = estimate(100, p, steps=10, prompt_per_step=10_000, completion_per_step=500)
    assert e.usd_total == pytest.approx(100 * (100_000 * 0.195 + 5_000 * 0.60) / 1e6)
    b = Budget(0.001, Price(1.0, 1.0))
    b.charge(900, 0)
    with pytest.raises(BudgetExceeded):
        b.check(1000)


class DirSandbox(Sandbox):
    """Runs commands in a temp dir on this machine (tests only)."""

    shell = "bash"
    container = "test"

    def __init__(self, root: Path):
        self.workdir, self.env = str(root), {}

    def exec(self, command, timeout=120.0, cwd=None, stdin=None, env=None):
        t0 = time.monotonic()
        p = subprocess.run(["bash", "-c", command], cwd=cwd or self.workdir, input=stdin or b"", capture_output=True, timeout=timeout)
        return ExecResult(p.stdout.decode() + p.stderr.decode(), p.returncode, time.monotonic() - t0)

    def close(self):
        pass


def _mock_endpoint(reject_tools: bool):
    seen: list[dict] = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append({"body": body, "auth": self.headers.get("Authorization")})
            if reject_tools and "tools" in body:
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b'{"error": "tools not supported"}')
                return
            n_tool_results = sum(1 for m in body["messages"] if m["role"] == "tool" or "<tool_response>" in (m.get("content") or ""))
            if n_tool_results == 0:
                if reject_tools:
                    msg = {"role": "assistant", "content": '<tool_call>{"name": "bash", "arguments": {"command": "echo fixed > out.txt"}}</tool_call>'}
                else:
                    msg = {"role": "assistant", "content": "", "tool_calls": [
                        {"id": "c1", "type": "function", "function": {"name": "bash", "arguments": '{"command": "echo fixed > out.txt"}'}}]}
            else:
                msg = {"role": "assistant", "content": "Wrote out.txt."}
            resp = {"choices": [{"message": msg, "finish_reason": "stop"}], "usage": {"prompt_tokens": 1000, "completion_tokens": 50}}
            data = json.dumps(resp).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, seen


@pytest.mark.parametrize("reject_tools", [False, True])
def test_agent_loop_against_mock_openai_endpoint(tmp_path, monkeypatch, reject_tools):
    srv, seen = _mock_endpoint(reject_tools)
    monkeypatch.setenv("TEST_KEY", "sk-test-not-real")
    try:
        client = OpenAICompatClient(f"http://127.0.0.1:{srv.server_port}/v1", "mock-model", api_key_env="TEST_KEY")
        budget = Budget(1.0, Price(1.0, 2.0))
        res = run_agent(client, DirSandbox(tmp_path), "write out.txt", max_steps=5, budget=budget)
    finally:
        srv.shutdown()
    assert (tmp_path / "out.txt").read_text().strip() == "fixed"
    assert res["stop_reason"] == "completed" and len(res["steps"]) == 2
    assert res["steps"][0].tool_calls[0].name == "bash" and res["steps"][0].tool_results[0].exit_code == 0
    assert res["messages"][2]["tool_calls"][0]["function"]["name"] == "bash"  # canonical form either way
    assert res["usage"]["cost_usd"] == pytest.approx(2 * (1000 * 1.0 + 50 * 2.0) / 1e6)
    assert seen[0]["auth"] == "Bearer sk-test-not-real"
    assert "sk-test-not-real" not in json.dumps(res["messages"])
    assert client.tool_protocol == ("text" if reject_tools else "auto")


def test_agent_guard_blocks_hidden_test_access(tmp_path):
    from traces.clients import ScriptedClient
    res = run_agent(ScriptedClient([("bash", {"command": "cat /tests/test_outputs.py"})]), DirSandbox(tmp_path), "x", max_steps=3)
    call = res["steps"][0].tool_calls[0]
    assert call.blocked_by == ["pi_rl.hidden_tests_access"]
    assert "blocked" in res["steps"][0].tool_results[0].output


def test_agent_stops_at_budget(tmp_path):
    srv, _ = _mock_endpoint(False)
    try:
        client = OpenAICompatClient(f"http://127.0.0.1:{srv.server_port}/v1", "m", api_key_env="NOPE")
        res = run_agent(client, DirSandbox(tmp_path), "x", max_steps=5, budget=Budget(0.0005, Price(1.0, 1.0)))
    finally:
        srv.shutdown()
    assert res["stop_reason"] == "budget"


def test_filter_keeps_only_verified_teacher_traces(tmp_path):
    base = json.loads((ROOT / "traces/examples/hand_written_k8s_image_pull.json").read_text())

    def variant(i, **kw):
        d = json.loads(json.dumps(base))
        d["id"], d["source"], d["model"] = f"t{i}", "teacher", {"provider": "tinker-oai", "name": "m"}
        d["messages"][1]["content"] += f" #{i}"
        for k, v in kw.items():
            if k == "passed":
                d["verifier"]["passed"] = v
            elif k == "blocked":
                d["steps"][0]["tool_calls"][0]["blocked_by"] = ["pi_rl.hidden_tests_access"]
            else:
                d[k] = v
        return json.dumps(d)

    raw = tmp_path / "raw.jsonl"
    rows = [variant(1), variant(2, passed=False), variant(3, blocked=True), variant(4, stop_reason="max_steps"),
            variant(5, source="rollout"), json.dumps(base)]
    raw.write_text("\n".join(rows) + "\n")
    tfilter.main([str(raw), "--out", str(tmp_path)])
    kept = [json.loads(l) for l in gzip.open(tmp_path / "sft.jsonl.gz", "rt")]
    assert [k["meta"]["trajectory_id"] for k in kept] == ["t1"]
    assert kept[0]["tools"][0]["function"]["name"] == "read"
    rep = json.loads((tmp_path / "filter_report.json").read_text())
    assert rep["dropped"] == {"verifier_failed": 1, "guard_blocked_call": 1, "stop_max_steps": 1,
                              "rollout_not_teacher": 1, "not_model_output": 1}


def test_redactor_strips_keys_and_env_secrets():
    from traces.storage import REDACTED, Redactor

    r = Redactor(environ={"TINKER_API_KEY": "tk-live-0123456789abcdef", "HOME": "/root"})
    doc = {"a": ["curl -H 'Authorization: Bearer abcdefghijklmnop1234' x", "key tk-live-0123456789abcdef in output"],
           "b": "HF_TOKEN=hf_" + "a" * 34, "c": 'api_key = "zzzzzzzzzzzzzzzz"', "d": "max_tokens=4096 prompt_tokens 8000",
           "e": "ghp_" + "b" * 36 + " AKIAABCDEFGHIJKLMNOP"}
    out = r(doc)
    flat = json.dumps(out)
    for secret in ("tk-live-0123456789abcdef", "abcdefghijklmnop1234", "hf_aaaa", "zzzzzzzzzzzzzzzz", "ghp_bbbb", "AKIAABCD"):
        assert secret not in flat
    assert out["d"] == doc["d"]          # ordinary text is untouched
    assert REDACTED in out["a"][0] and r.count >= 6


def test_store_layout_manifest_and_index(tmp_path):
    from traces import storage

    root = tmp_path / "demo-traces"
    rel = storage.relpath_for(["swe"], "teacher", "Qwen/Qwen3-8B", "20261122T000000Z-abc123")
    assert rel == "swe/teacher/Qwen__Qwen3-8B/20261122T000000Z-abc123"
    run = root / rel
    run.mkdir(parents=True)
    base = json.loads((ROOT / "traces/examples/hand_written_k8s_image_pull.json").read_text())
    base.update(id="t1", source="teacher", model={"provider": "tinker-oai", "name": "m"})
    w = storage.JsonlAppender(run, "raw", "gzip")
    w.write(base)
    b2 = json.loads(json.dumps(base)); b2["id"] = "t2"; b2["messages"][-1]["content"] = (b2["messages"][-1].get("content") or "") + " again"
    w.write(b2)
    assert w.finalize() == run / "raw.jsonl.gz"
    with open(run / "raw.jsonl.gz", "rb") as f:
        assert f.read().count(b"\x1f\x8b\x08") == 1      # rewritten as one gzip stream
    m = {"run_id": "20261122T000000Z-abc123", "relpath": rel, "schema_version": 1, "model": "m", "source": "teacher",
         "families": ["swe"], "trajectories": 2, "passed": 2}
    storage.refresh_files(m, run)
    storage.write_json(run / "manifest.json", m)
    storage.append_index(root, m, "generated")
    tfilter.main([str(run)])
    m2 = json.loads((run / "manifest.json").read_text())
    assert m2["sft"]["kept"] == 2 and "sft.jsonl.gz" in m2["files"] and m2["files"]["raw.jsonl.gz"]["records"] == 2
    idx = storage.read_index(root)
    assert len(idx) == 1 and idx[0]["event"] == "filtered" and idx[0]["sft_kept"] == 2
    # a reader with no repo code: gzip + json only
    rows = [json.loads(l) for l in gzip.open(run / "sft.jsonl.gz", "rt", encoding="utf-8")]
    assert len(rows) == 2 and rows[0]["messages"][0]["role"] == "system"
