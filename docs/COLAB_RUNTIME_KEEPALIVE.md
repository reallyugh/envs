# Keeping a Colab GPU runtime alive (API-created runtimes)

Scope: runtimes created through the Colab API (create_runtime / execute_code / delete_runtime), which have no browser
tab. Helper: `scripts/colab/keepalive.py`.

## Known (documented) vs measured

Known, from Colab's FAQ: idle timeouts and the maximum VM lifetime are not published; VMs are deleted when idle for a
while and have a maximum lifetime enforced by the service. Third-party summaries say about 24 h for Pro. Treat these
as unconfirmed.

Measured (one L4 runtime, one run, so a floor and not a distribution):

- Window: about 5 h on 2026-12-09.
- The runtime (L4) was still alive at the end of the window: 30 checks were logged about every 10 min, all with `get_runtime` ok, listed in `list_runtimes`, and `execute_code` answering.
  Last check 05:23 UTC: VM uptime 310 min (about 5 h 10 min, created about 00:13 UTC). Nothing killed it.
- Gap: the monitor process died around 03:57-04:02 UTC when the agent session restarted; it was restarted at 04:02
  with the same schedule. No check ran in that gap (about 6 min late, not a missed interval).
- Activity: a training job used the GPU throughout. nvidia-smi alternated between 0 % / 0 MiB and 100 % / ~19.7 GB
  (busy/idle cycles of that job). Between checks the only activity from the monitor was a small
  `execute_code` every 10 min (more often than the 20 min recommended below, so this does not show 20 min is enough).
- `get_runtime` connectionInfo `expireTime` is a rolling token expiry about 60 min after each call, not a VM
  deadline. It does not mark the runtime lifetime.
- Colab also answered "The service is currently unavailable." to single `list_sessions` and `delete_session` calls;
  retry once or twice before concluding anything.

What the measurement can and cannot say: the runtime was never idle, because another job used the GPU for most of
the window. It shows what survives under activity plus a 10-minute probe. It does NOT show the idle timeout of an
unused runtime (an earlier, unlogged observation: an idle API runtime was still alive after about 30 min), and it
cannot show the max lifetime unless the runtime reached it.

## Rules

1. A GPU runtime is kept only while it has queued work. When a Colab GPU is obtained, start the next proposed run on
   it immediately. Do not leave it idle and do not delete it unused.
2. Run long jobs as detached processes (nohup/setsid) that write a log and incremental results under a known
   directory, and write a marker file (for example `DONE`) when finished. Do not depend on an `execute_code` call
   staying open.
3. Heartbeat from OUTSIDE the sandbox that orchestrates the job, from a process that survives a sandbox restart, and make the
   heartbeat do useful work where possible (for example, pull new results on every tick). At minimum, one small `execute_code`
   about every 20 min while the job runs:
   `python scripts/colab/keepalive.py --runtime runtimes/r-... --marker /content/run/DONE --job-log /content/run/job.log --stale-minutes 30 --interval 1200 --max-hours 5 --log keepalive.jsonl`
   It stops on the marker (exit 0), a stale job log (3), max duration (4), or repeated failures (5). It never
   deletes the runtime.
4. Plan for the max lifetime AND for losing the runtime at any time: make jobs resumable, split evals into attempt ranges,
   and get results OFF the runtime continuously (a pull from outside every few minutes, or Hub / Drive uploads), so that
   losing the VM costs one chunk. "Resumable" is worth nothing if the state it resumes from was on the lost VM.
5. Browser-attached notebooks are different: keeping the local machine awake (e.g. `caffeinate -dims` on macOS) keeps the
   tab running, but the tab must stay open. It does nothing for an API-created runtime.
6. Colab secrets (userdata) are available only in a browser-attached notebook. API runtimes cannot read them.
7. Release: when there is no queued work for N minutes (default 15; the heartbeat's stale-log stop gives the
   signal), copy out results, then `delete_runtime`. Confirm with `list_runtimes` (the name must be gone) and
   `get_runtime` (an error). Only the owner of the runtime decides this; a helper agent must not delete a
   runtime another job is using.

## Session leak (found during this measurement)

`list_sessions` on the runtime grew from 37 to 92 sessions. Cause: `execute_code` with `runtime=` opens a NEW session
that stays open on every call. Reproduced: one `runtime=` call added exactly one session. Repeated calls with a
fixed `session=` add none. A helper whose CLI passes `runtime=` leaks one session per use. Heartbeat loops that used one fixed session each did not
leak.

Fix and rule: always pass `session=runtimes/r-.../sessions/s-<uuid>` (a new id creates it on first use), reuse
it for all calls, and close it with `delete_session` when finished (`keepalive.py` does this, with retries, since the
service sometimes answers "currently unavailable" once). Close only sessions you opened. An unbounded session count
is a risk to the runtime; whether it affects the kill timing was not tested, and the count stayed at 92 without
ill effect during the window.

## Probe output parsing

`execute_code` returns a JSON object whose `stdout` field holds the printed text, so JSON printed by the probe arrives
escaped. `keepalive.parse_probe` reads `stdout` from the object and also accepts escaped or plain text; the tests use
the real reply shape.
