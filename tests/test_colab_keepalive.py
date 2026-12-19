"""scripts/colab/keepalive.py with the Colab calls stubbed: stop conditions, logging, failure handling, redaction."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("keepalive", ROOT / "scripts" / "colab" / "keepalive.py")
ka = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ka)

RT = "runtimes/r-test"


class Fake:
    """Stub for call/text and the clock. `script` is a list of per-tick probe dicts (or an Exception / raw string)."""

    def __init__(self, script):
        self.script, self.calls, self.now = list(script), [], 1000.0

    def call(self, name, args, timeout=0):
        self.calls.append((name, args))
        item = self.script.pop(0) if self.script else {"marker": False}
        if isinstance(item, Exception):
            raise item
        return item

    def text(self, res):
        if isinstance(res, str):
            return res
        return "noise\n" + ka.PREFIX + json.dumps({"now": self.now, **res})

    def clock(self):
        return self.now

    def sleep(self, s):
        self.now += s


def go(script, tmp_path, **kw):
    f = Fake(script)
    log = tmp_path / "ka.jsonl"
    kw.setdefault("interval_s", 60)
    kw.setdefault("max_s", 3600)
    reason, ticks = ka.run(RT, f.call, f.text, log_path=str(log), clock=f.clock, sleep=f.sleep, say=lambda s: None, **kw)
    recs = [json.loads(line) for line in log.read_text().splitlines()]
    return f, reason, ticks, recs


def test_stops_when_marker_appears(tmp_path):
    f, reason, ticks, recs = go([{"marker": False}, {"marker": False}, {"marker": True}], tmp_path, marker="/m")
    assert (reason, ticks) == ("marker", 3)
    assert recs[0]["event"] == "start" and [r for r in recs if "stop" in r][-1]["stop"] == "marker"
    assert {c[0] for c in f.calls} == {"execute_code", "delete_session"}  # heartbeats, then closing its own session
    assert len({c[1]["session"] for c in f.calls if c[0] == "execute_code"}) == 1 and f.calls[0][1]["session"].startswith(RT + "/sessions/s-")
    assert ka.EXIT[reason] == 0


def test_stops_when_job_log_goes_stale(tmp_path):
    script = [{"log_age_s": 10}, {"log_age_s": 20}, {"log_age_s": 1800}]
    f, reason, ticks, recs = go(script, tmp_path, job_log="/j.log", stale_s=1800)
    assert (reason, ticks) == ("stale", 3)


def test_fresh_log_keeps_going_until_max(tmp_path):
    f, reason, ticks, recs = go([{"log_age_s": 5}] * 100, tmp_path, job_log="/j", stale_s=600, interval_s=600, max_s=3000)
    assert reason == "max" and ticks == 6  # heartbeats at 0..3000 s; the next would land past max_s
    assert [r for r in recs if "stop" in r][-1]["stop"] == "max"


def test_missing_log_counts_from_loop_start(tmp_path):
    f, reason, ticks, _ = go([{"log_age_s": None}] * 10, tmp_path, job_log="/j", stale_s=150, interval_s=60)
    assert reason == "stale" and ticks == 4  # ages 0, 60, 120, 180


def test_failures_are_counted_and_reset(tmp_path):
    script = [RuntimeError("boom"), {"marker": False}, RuntimeError("boom"), RuntimeError("boom"), RuntimeError("boom")]
    f, reason, ticks, recs = go(script, tmp_path, marker="/m", max_failures=3)
    assert (reason, ticks) == ("unreachable", 5)
    assert [r["ok"] for r in recs if r["event"] == "tick"] == [False, True, False, False, False]
    assert "boom" in recs[1]["error"]


def test_unparseable_output_is_a_failure_with_error_text(tmp_path):
    f, reason, ticks, recs = go(["The runtime was not found."] * 3, tmp_path, marker="/m", max_failures=3)
    assert reason == "unreachable" and "not found" in recs[1]["error"]


def test_tokens_never_reach_the_log_or_stdout(tmp_path, capsys):
    f = Fake([RuntimeError('{"token": "SECRETVALUE123", "x": 1}')] * 2)
    log = tmp_path / "ka.jsonl"
    ka.run(RT, f.call, f.text, max_failures=2, log_path=str(log), clock=f.clock, sleep=f.sleep)
    assert "SECRETVALUE123" not in log.read_text() and "SECRETVALUE123" not in capsys.readouterr().out
    assert "REDACTED" in log.read_text()


def test_probe_code_is_valid_python_and_read_only():
    code = ka.PROBE.format(marker="/content/DONE", job_log="/content/job.log", prefix=ka.PREFIX)
    compile(code, "<probe>", "exec")
    for banned in ("open(", "remove", "unlink", "write", "subprocess", "rmtree"):
        assert banned not in code


def test_probe_runs_locally_and_reports_marker_and_log_age(tmp_path, capsys):
    marker, log = tmp_path / "DONE", tmp_path / "job.log"
    log.write_text("x")
    code = ka.PROBE.format(marker=str(marker), job_log=str(log), prefix=ka.PREFIX)
    exec(compile(code, "<probe>", "exec"), {})
    p = ka.parse_probe(capsys.readouterr().out)
    assert p["marker"] is False and p["log_age_s"] < 60 and p["log_size"] == 1
    marker.write_text("")
    exec(compile(code, "<probe>", "exec"), {})
    assert ka.parse_probe(capsys.readouterr().out)["marker"] is True


def test_parse_probe_handles_the_real_execute_code_reply():
    # What execute_code returns: a JSON object with the print output in "stdout", so the probe's JSON is escaped.
    reply = ('{"executionCount":1,"session":"runtimes/r/sessions/s-1","stdout":"KEEPALIVE_PROBE '
             '{\\"now\\": 1796778959.8, \\"marker\\": false, \\"log_age_s\\": null}\\n"}')
    assert ka.parse_probe(reply) == {"now": 1796778959.8, "marker": False, "log_age_s": None}
    assert ka.parse_probe(json.loads(reply)["stdout"]) == {"now": 1796778959.8, "marker": False, "log_age_s": None}
    assert ka.parse_probe("noise only") is None


def test_one_session_for_all_ticks_and_it_is_closed_on_stop(tmp_path):
    f, reason, ticks, recs = go([{"marker": False}] * 3 + [{"marker": True}], tmp_path, marker="/m")
    execs = [c for c in f.calls if c[0] == "execute_code"]
    assert len(execs) == 4 and len({c[1]["session"] for c in execs}) == 1
    assert all("runtime" not in c[1] for c in execs)  # a `runtime` target would open a new session per call
    assert f.calls[-1] == ("delete_session", {"name": execs[0][1]["session"]})
    assert recs[-1]["event"] == "session_closed"


def test_close_retries_and_failure_is_not_fatal(tmp_path):
    f = Fake([{"marker": True}])
    orig, n = f.call, []
    def flaky(name, args, timeout=0):
        if name == "delete_session":
            n.append(1)
            raise RuntimeError("The service is currently unavailable.")
        return orig(name, args, timeout)
    reason, _ = ka.run(RT, flaky, f.text, marker="/m", log_path=str(tmp_path / "l"), clock=f.clock, sleep=f.sleep, say=lambda s: None)
    assert reason == "marker" and len(n) == 3
    assert json.loads((tmp_path / "l").read_text().splitlines()[-1])["event"] == "session_close_failed"


def test_parse_probe_handles_json_escaped_output():
    assert ka.parse_probe('stdout: KEEPALIVE_PROBE {"now": 1.0, "marker": true}\\n"') == {"now": 1.0, "marker": True}


def test_cli_wires_the_helper_and_exit_code(tmp_path):
    helper = tmp_path / "h.py"
    helper.write_text("import json\nPFX=%r\ndef call(n,a,timeout=0):\n    return {'t': PFX+json.dumps({'now':1.0,'marker':True})}\n"
                      "def text(r):\n    return r['t']\n" % ka.PREFIX)
    rc = ka.main(["--runtime", RT, "--marker", "/m", "--helper", str(helper), "--log", str(tmp_path / "l.jsonl")])
    assert rc == 0 and any(json.loads(l).get("stop") == "marker" for l in (tmp_path / "l.jsonl").read_text().splitlines())


def test_stale_minutes_requires_job_log():
    with pytest.raises(SystemExit):
        ka.main(["--runtime", RT, "--stale-minutes", "5", "--helper", __file__])
