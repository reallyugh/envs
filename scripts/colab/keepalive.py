#!/usr/bin/env python3
"""Heartbeat loop for a Colab runtime created through the Colab API (no browser tab).

Every --interval seconds it runs one small execute_code call in its own session on the runtime. The call is both the
heartbeat and the probe: it reports the runtime clock, whether --marker exists, and how long ago --job-log last changed.
Each tick is appended to --log as one JSON line. The loop stops (and says why, with a distinct exit code) when:

  marker      the marker file appeared on the runtime (the job finished)            exit 0
  stale       the job log has not changed for --stale-minutes (job done or hung)    exit 3
  max         --max-hours of heartbeating elapsed (plan for the max lifetime)       exit 4
  unreachable --max-failures execute_code calls in a row failed                     exit 5 (see the log for the error text)

It opens exactly ONE session (execute_code with `session`, never `runtime`, which opens a new session on every call) and
closes it when it stops. It never deletes or restarts a runtime: deciding to release is the caller's job (see docs/COLAB_RUNTIME_KEEPALIVE.md).
It only reads from the runtime (clock, os.path.exists, os.stat); it writes nothing there. Tokens in tool output are
redacted before anything is printed or logged.

  python scripts/colab/keepalive.py --runtime runtimes/r-XXXX --marker /content/run/DONE \\
      --job-log /content/run/job.log --stale-minutes 30 --interval 1200 --max-hours 5 --log keepalive.jsonl

The Colab calls come from a helper module exposing call(name, args, timeout=...) and text(result), loaded from --helper
(default: $COLAB_MCP_HELPER or ~/.colab-auth/colab_mcp.py). Tests pass stubs to run() instead.
"""
from __future__ import annotations

import argparse
import datetime
import importlib.util
import json
import os
import re
import sys
import time
import uuid
from pathlib import Path
from typing import Callable

EXIT = {"marker": 0, "stale": 3, "max": 4, "unreachable": 5}
PREFIX = "KEEPALIVE_PROBE "

# Runs on the runtime. Read-only: a clock read, os.path.exists and os.stat.
PROBE = """import json, os, time
now = time.time()
marker, job_log = {marker!r}, {job_log!r}
out = {{"now": now}}
if marker:
    out["marker"] = os.path.exists(marker)
if job_log:
    try:
        st = os.stat(job_log)
        out["log_age_s"], out["log_size"] = now - st.st_mtime, st.st_size
    except OSError:
        out["log_age_s"] = None
print({prefix!r} + json.dumps(out))
"""

_TOKEN = re.compile(r'("?(?:token|authorization|access_token)"?\s*[:=]\s*"?)[^"\s,}]+', re.I)


def redact(s: object) -> str:
    return _TOKEN.sub(r"\1REDACTED", str(s))


def load_helper(path: str):
    spec = importlib.util.spec_from_file_location("colab_helper", path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"cannot load Colab helper from {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def parse_probe(out: str) -> dict | None:
    """Find the probe line in execute_code's reply. The reply is usually a JSON object whose "stdout" holds the print
    output, so the probe's own JSON arrives escaped (\\" for "); handle the object, escaped text and plain text."""
    texts = [out]
    try:
        obj = json.loads(out)
        if isinstance(obj, dict) and isinstance(obj.get("stdout"), str):
            texts.insert(0, obj["stdout"])
    except ValueError:
        pass
    texts.append(out.replace('\\"', '"').replace("\\n", "\n"))
    for t in texts:
        for line in reversed(t.splitlines()):
            if PREFIX in line:
                m = re.search(r"\{[^{}]*\}", line.split(PREFIX, 1)[1])  # the probe object is flat
                try:
                    return json.loads(m.group(0)) if m else None
                except ValueError:
                    pass
    return None


def close(call: Callable, session: str, log: Callable) -> None:
    """Close the session this loop opened (never any other). Each open session is kernel state on the runtime; the
    service can answer 'unavailable' once, so retry. Failure is logged, not fatal."""
    for attempt in (1, 2, 3):
        try:
            call("delete_session", {"name": session}, timeout=60)
            log({"event": "session_closed", "attempt": attempt})
            return
        except Exception as e:
            err = redact(repr(e))[:300]
    log({"event": "session_close_failed", "error": err})


def run(runtime: str, call: Callable, text: Callable, *, interval_s: float = 1200, max_s: float = 5 * 3600,
        marker: str | None = None, job_log: str | None = None, stale_s: float | None = None, max_failures: int = 3,
        log_path: str | None = None, session: str | None = None, close_session: bool = True, clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep, say: Callable[[str], None] = print) -> tuple[str, int]:
    """Heartbeat until a stop condition. Returns (reason, number of ticks)."""
    session = session or f"{runtime}/sessions/s-{uuid.uuid4()}"
    start = clock()
    failures = ticks = 0

    def log(rec: dict) -> None:
        rec["ts"] = datetime.datetime.fromtimestamp(clock(), datetime.timezone.utc).isoformat(timespec="seconds")
        rec["elapsed_min"] = round((clock() - start) / 60, 1)
        line = redact(json.dumps(rec))
        if log_path:
            with open(log_path, "a") as f:
                f.write(line + "\n")
        say(line)

    log({"event": "start", "runtime": runtime, "session": session, "interval_s": interval_s, "max_s": max_s,
         "marker": marker, "job_log": job_log, "stale_s": stale_s})
    while True:
        ticks += 1
        rec: dict = {"event": "tick", "n": ticks}
        probe = None
        try:
            res = call("execute_code", {"session": session, "code": PROBE.format(marker=marker, job_log=job_log,
                                                                                   prefix=PREFIX)}, timeout=120)
            out = text(res)
            probe = parse_probe(out)
            if probe is None:
                rec["error"] = redact(out)[:600]
        except Exception as e:  # network or API error: counted, never fatal on its own
            rec["error"] = redact(repr(e))[:600]
        rec["ok"] = probe is not None
        failures = 0 if probe is not None else failures + 1
        reason = None
        if probe is not None:
            rec.update({k: probe[k] for k in ("marker", "log_age_s", "log_size") if k in probe})
            if marker and probe.get("marker"):
                reason = "marker"
            elif job_log and stale_s is not None:
                age = probe.get("log_age_s")
                # A job log that does not exist yet counts from the start of the loop.
                age = age if age is not None else clock() - start
                if age >= stale_s:
                    reason = "stale"
        elif failures >= max_failures:
            reason = "unreachable"
        if reason is None and clock() - start + interval_s > max_s:
            reason = "max"
        if reason:
            rec["stop"] = reason
            log(rec)
            if close_session:
                close(call, session, log)
            return reason, ticks
        log(rec)
        sleep(interval_s)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--runtime", required=True, help="runtimes/r-... (as list_runtimes shows it)")
    ap.add_argument("--interval", type=float, default=1200, help="seconds between heartbeats (default 1200 = 20 min)")
    ap.add_argument("--max-hours", type=float, default=5.0)
    ap.add_argument("--marker", help="path on the runtime; heartbeating stops when it exists")
    ap.add_argument("--job-log", help="path on the runtime of the job's log")
    ap.add_argument("--stale-minutes", type=float, help="stop when --job-log has not changed for this long")
    ap.add_argument("--max-failures", type=int, default=3)
    ap.add_argument("--log", default="colab_keepalive.jsonl")
    ap.add_argument("--helper", default=os.environ.get("COLAB_MCP_HELPER", str(Path.home() / ".colab-auth/colab_mcp.py")))
    a = ap.parse_args(argv)
    if a.stale_minutes is not None and not a.job_log:
        ap.error("--stale-minutes needs --job-log")
    helper = load_helper(a.helper)
    reason, _ = run(a.runtime, helper.call, helper.text, interval_s=a.interval, max_s=a.max_hours * 3600,
                    marker=a.marker, job_log=a.job_log,
                    stale_s=a.stale_minutes * 60 if a.stale_minutes is not None else None,
                    max_failures=a.max_failures, log_path=a.log)
    print(f"stopped: {reason}", file=sys.stderr)
    return EXIT[reason]


if __name__ == "__main__":
    sys.exit(main())
