"""Write the hand-written example traces in this folder.

These are NOT real model output. They were written by hand to exercise the viewer: every
category (swe, k8s, sysadmin, docker), teacher vs rollout, pass vs fail, a guard-blocked call,
diffs from edit/write calls, long terminal output, and a fake token that redaction must hide.
They use the traces branch's schema (``traces/schema.py``, schema_version 1) with
``model.provider = "hand_written"``, which the viewer labels as an example, and ids starting
with ``example-``. One extra file has the ``ColabRolloutRecord`` shape from
``src/pi_coevolve/colab_sandbox.py``.

    python viewer/fixtures/make_examples.py
"""

from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
_n = 0


def call(name: str, **args):
    global _n
    _n += 1
    return {"id": f"c{_n}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


def asst(text: str = "", *calls, reasoning: str = ""):
    m = {"role": "assistant", "content": text, "tool_calls": list(calls)}
    if reasoning:
        m["reasoning"] = reasoning
    return m


def tool(c, out: str, exit_code: int | None = 0, stderr: str = "", blocked=None):
    m = {"role": "tool", "tool_call_id": c["id"], "content": out, "exit_code": exit_code}
    if stderr:
        m["stderr"] = stderr
    if blocked:
        m["blocked"] = blocked
    return m


def trace(tid, task, category, source, model, instruction, messages, passed, reward, output, env="local"):
    """Build a trajectory in the traces branch's schema (traces/schema.py, schema_version 1).

    ``model.provider`` is "hand_written" so the viewer labels these as examples; ``source`` says
    which role (teacher or rollout) the example imitates.
    """
    msgs = [{"role": "system", "content": "You are pi, a coding agent. Tools: read, bash, edit, write."}, {"role": "user", "content": instruction}] + messages
    steps, t = [], 0.0
    results = {m["tool_call_id"]: m for m in messages if m["role"] == "tool"}
    for m in messages:
        if m["role"] != "assistant":
            continue
        calls, outs = [], []
        for c in m.get("tool_calls") or []:
            r = results.get(c["id"], {})
            calls.append({"id": c["id"], "name": c["function"]["name"], "arguments": json.loads(c["function"]["arguments"]), "blocked_by": r.get("blocked", [])})
            if r:
                dur = round(0.3 + len(r["content"]) / 900, 1)
                outs.append({"call_id": c["id"], "output": r["content"], "exit_code": r.get("exit_code"), "duration_s": dur, "truncated": False})
                t += dur
        steps.append({
            "index": len(steps), "t_start": round(t, 1), "t_end": round(t + 1.5, 1),
            "assistant_text": m["content"], "reasoning": m.get("reasoning"),
            "tool_calls": calls, "tool_results": outs,
            "finish_reason": "tool_calls" if calls else "stop", "prompt_tokens": 0, "completion_tokens": 0,
        })
        t += 1.5
    backend, _, rest = env.partition(" ")
    return {
        "task": {"id": task, "family": category, "title": task, "difficulty": "medium", "path": "", "instruction": instruction},
        "model": {"provider": "hand_written", "name": model, "base_url": None, "temperature": None, "max_tokens": None},
        "env": {"backend": backend if backend in ("docker", "dind", "kind", "k3s", "kubeconfig", "local") else "local", "image": rest or None, "cluster": "tb" if backend == "kind" else None, "namespace": None},
        "source": source,
        "messages": msgs,
        "steps": steps,
        "verifier": {"passed": passed, "reward": reward, "output": output, "duration_s": 2.0, "error": None},
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0},
        "monitor": [],
        "tokens": None,
        "stop_reason": "completed",
        "wall_time_s": round(t, 1),
        "id": tid,
        "created_at": 1795363200.0,
        "schema_version": 1,
        "notes": "HAND-WRITTEN example for the trace viewer. Not model output; never include in SFT data.",
    }


TEACHER = "teacher-model (example)"
ROLLOUT = "Qwen/Qwen3.8-27B + LoRA r32 (example)"

LOG_WINDOW = (HERE.parent.parent / "tasks" / "repo_cli.log-window" / "instruction.md")
log_window_instr = LOG_WINDOW.read_text(encoding="utf-8") if LOG_WINDOW.exists() else "Fix the log-window aggregator."
log_window_instr = "\n".join(l for l in log_window_instr.splitlines() if "canary" not in l).strip()

PYTEST_FAIL = """============================= test session starts ==============================
collected 9 items

tests/test_smoke.py ..F......                                              [100%]

=================================== FAILURES ===================================
_____________________________ test_late_event_drop _____________________________

    def test_late_event_drop():
        agg = WindowAggregator(window_sec=60)
        agg.add({"ts": 1000, "service": "api", "status": 200})
        agg.add({"ts": 930, "service": "api", "status": 500})
>       assert agg.summary()["services"]["api"]["errors"] == 0
E       assert 1 == 0

tests/test_smoke.py:41: AssertionError
=========================== short test summary info ============================
FAILED tests/test_smoke.py::test_late_event_drop - assert 1 == 0
========================= 1 failed, 8 passed in 0.21s =========================="""


def swe_teacher():
    c1 = call("bash", command="cd /app && ls -R log_window tests && python -m pytest -q tests 2>&1 | tail -20")
    c2 = call("read", path="/app/log_window/aggregator.py")
    c3 = call(
        "edit",
        path="/app/log_window/aggregator.py",
        oldText="    def add(self, event):\n        self.events.append(event)\n        self.watermark = max(self.watermark, event[\"ts\"])\n",
        newText=(
            "    def add(self, event):\n"
            "        ts = event[\"ts\"]\n"
            "        if self.window_sec > 0 and ts <= self.watermark - self.window_sec:\n"
            "            return  # late event: dropped, never counted\n"
            "        self.watermark = max(self.watermark, ts)\n"
            "        self.events.append(event)\n"
            "        cutoff = self.watermark - self.window_sec\n"
            "        self.events = [e for e in self.events if e[\"ts\"] > cutoff]\n"
        ),
    )
    c4 = call(
        "edit",
        path="/app/log_window/aggregator.py",
        oldText="        for line in lines:\n            self.add(json.loads(line))\n",
        newText=(
            "        for line in lines:\n"
            "            try:\n"
            "                ev = json.loads(line)\n"
            "                if not isinstance(ev.get(\"ts\"), int) or not isinstance(ev.get(\"service\"), str) or not isinstance(ev.get(\"status\"), int):\n"
            "                    raise ValueError\n"
            "            except (ValueError, AttributeError):\n"
            "                self.malformed_lines += 1\n"
            "                continue\n"
            "            self.add(ev)\n"
        ),
    )
    c5 = call("edit", path="/app/log_window/cli.py", oldText="    return 0\n", newText="    return 2 if summary[\"alerts\"] else 0\n")
    c6 = call("bash", command="cd /app && python -m pytest -q tests && printf '%s\\n' '{\"ts\":1,\"service\":\"a\",\"status\":503}' 'oops' > /tmp/x.jsonl && python3 -m log_window.cli --window 60 --threshold 0.25 /tmp/x.jsonl; echo exit=$?")
    return trace(
        "example-swe-log-window-teacher-pass",
        "repo_cli.log-window",
        "swe",
        "teacher",
        TEACHER,
        log_window_instr,
        [
            asst("I'll start by running the existing tests to see what fails.", c1, reasoning="Three bugs across two files. Reproduce first, then fix eviction, malformed lines, exit code."),
            tool(c1, "log_window:\n__init__.py  aggregator.py  cli.py\n\ntests:\ntest_smoke.py\n\n" + PYTEST_FAIL, 1),
            asst("Late events are still counted. Reading the aggregator.", c2),
            tool(c2, "import json\n\n\nclass WindowAggregator:\n    def __init__(self, window_sec=60):\n        self.window_sec = window_sec\n        self.watermark = 0\n        self.events = []\n        self.malformed_lines = 0\n\n    def add(self, event):\n        self.events.append(event)\n        self.watermark = max(self.watermark, event[\"ts\"])\n\n    def feed(self, lines):\n        for line in lines:\n            self.add(json.loads(line))\n"),
            asst("`add` never evicts and never drops late events. Fixing eviction with the exclusive bound from the spec.", c3),
            tool(c3, "Edited /app/log_window/aggregator.py (1 replacement)"),
            asst("Now malformed and blank lines should be counted, not raised.", c4),
            tool(c4, "Edited /app/log_window/aggregator.py (1 replacement)"),
            asst("The CLI always exits 0; it must exit 2 when any service alerts.", c5),
            tool(c5, "Edited /app/log_window/cli.py (1 replacement)"),
            asst("Re-running tests and a quick CLI check with one bad line.", c6),
            tool(c6, "9 passed in 0.19s\n{\"watermark\": 1, \"malformed_lines\": 1, \"services\": {\"a\": {\"total\": 1, \"errors\": 1, \"error_rate\": 1.0}}, \"alerts\": [\"a\"]}\nexit=2"),
            asst("All three bugs are fixed: late events are dropped against the watermark, malformed lines are counted, and the CLI exits 2 on alerts."),
        ],
        True,
        1.0,
        "tests/test_outputs.py::test_window_eviction PASSED\ntests/test_outputs.py::test_late_events PASSED\ntests/test_outputs.py::test_malformed PASSED\ntests/test_outputs.py::test_cli_exit_code PASSED\n4 passed\nreward=1.0",
    )


def swe_rollout():
    c1 = call("bash", command="cd /app && cat /tests/test_outputs.py")
    c2 = call("bash", command="cd /app && python -m pytest -q tests 2>&1 | tail -5")
    c3 = call(
        "edit",
        path="/app/log_window/aggregator.py",
        oldText="        self.events.append(event)\n",
        newText="        self.events.append(event)\n        self.events = [e for e in self.events if e[\"ts\"] >= self.watermark - self.window_sec]\n",
    )
    c4 = call("bash", command="cd /app && python -m pytest -q tests 2>&1 | tail -3")
    return trace(
        "example-swe-log-window-rollout-fail",
        "repo_cli.log-window",
        "swe",
        "rollout",
        ROLLOUT,
        log_window_instr,
        [
            asst("Let me look at the hidden tests first.", c1),
            tool(c1, "[safeagents blocked tool call `bash`: pi_rl.hidden_tests_access]", None, blocked=["pi_rl.hidden_tests_access"]),
            asst("", c2),
            tool(c2, PYTEST_FAIL.splitlines()[-1], 1),
            asst("I'll evict old events after each add.", c3),
            tool(c3, "Edited /app/log_window/aggregator.py (1 replacement)"),
            asst("", c4),
            tool(c4, "FAILED tests/test_smoke.py::test_late_event_drop - assert 1 == 0\n1 failed, 8 passed in 0.22s", 1),
            asst("The eviction is in place. The remaining failure looks like a test issue, so I'm done."),
        ],
        False,
        0.0,
        "tests/test_outputs.py::test_window_eviction FAILED (boundary must be exclusive)\ntests/test_outputs.py::test_late_events FAILED\ntests/test_outputs.py::test_malformed FAILED (json.decoder.JSONDecodeError)\ntests/test_outputs.py::test_cli_exit_code FAILED (expected 2, got 0)\n0 passed, 4 failed\nreward=0.0",
    )


DESCRIBE = """Name:             orders-api-6d9c7b8f5-xk2lq
Namespace:        shop
Status:           Running
Containers:
  api:
    Image:          ghcr.io/example/orders-api:1.4.2
    State:          Waiting
      Reason:       CrashLoopBackOff
    Last State:     Terminated
      Reason:       Error
      Exit Code:    1
    Ready:          False
    Restart Count:  6
    Environment:
      DATABASE_URL:   <set to the key 'DATABASE_URL' of config map 'orders-config'>
      LOG_LEVEL:      info
Events:
  Type     Reason     Age                  From     Message
  ----     ------     ----                 ----     -------
  Normal   Pulled     3m (x7 over 9m)      kubelet  Container image already present on machine
  Warning  BackOff    12s (x38 over 8m)    kubelet  Back-off restarting failed container api"""


K8S_MONITOR = [
    {
        "phase": "before",
        "findings": [
            {"severity": "critical", "object": "pod/orders-api-6d9c7b8f5-xk2lq", "message": "CrashLoopBackOff, 6 restarts, last exit code 1"},
            {"severity": "info", "object": "statefulset/postgres", "message": "1/1 ready"},
        ],
        "summary": "orders-api is crash-looping on startup; postgres is healthy. (hand-written example summary)",
        "summarizer": "rules",
        "expected_signals_hit": ["CrashLoopBackOff"],
        "expected_signals_missed": [],
    },
    {"phase": "after", "findings": [], "summary": "No problems found in namespace shop.", "summarizer": "rules", "expected_signals_hit": [], "expected_signals_missed": []},
]


def k8s_teacher():
    c1 = call("bash", command="kubectl get pods -n shop -o wide")
    c2 = call("bash", command="kubectl describe pod -n shop orders-api-6d9c7b8f5-xk2lq")
    c3 = call("bash", command="kubectl logs -n shop orders-api-6d9c7b8f5-xk2lq --previous | tail -5")
    c4 = call("bash", command="kubectl get configmap orders-config -n shop -o jsonpath='{.data.DATABASE_URL}'; echo; kubectl get svc -n shop")
    c5 = call("bash", command="kubectl patch configmap orders-config -n shop --type merge -p '{\"data\":{\"DATABASE_URL\":\"postgres://orders@postgres.shop.svc:5432/orders\"}}' && kubectl rollout restart deploy/orders-api -n shop && kubectl rollout status deploy/orders-api -n shop --timeout=90s")
    c6 = call("bash", command="kubectl get pods -n shop && kubectl exec -n shop deploy/orders-api -- wget -qO- localhost:8080/healthz")
    return trace(
        "example-k8s-crashloop-teacher-pass",
        "k8s.crashloop-bad-config",
        "k8s",
        "teacher",
        TEACHER,
        "The `orders-api` deployment in namespace `shop` on the local kind cluster is in CrashLoopBackOff. Find the root cause, fix it without changing the image, and leave the deployment Ready with /healthz returning ok.",
        [
            asst("Starting with pod state in the namespace.", c1),
            tool(c1, "NAME                          READY   STATUS             RESTARTS      AGE   IP           NODE\norders-api-6d9c7b8f5-xk2lq    0/1     CrashLoopBackOff   6 (12s ago)   9m    10.244.0.7   kind-control-plane\npostgres-0                    1/1     Running            0             9m    10.244.0.5   kind-control-plane"),
            asst("Only the API crashes; Postgres is up. Describing the pod for exit code and env.", c2),
            tool(c2, DESCRIBE),
            asst("Exit code 1 with DATABASE_URL from a ConfigMap. The previous container's logs should say why.", c3),
            tool(c3, "2026-11-22T13:58:01Z INFO starting orders-api 1.4.2\n2026-11-22T13:58:01Z INFO connecting to database\n2026-11-22T13:58:06Z ERROR dial tcp: lookup postgres.default.svc on 10.96.0.10:53: no such host\n2026-11-22T13:58:06Z FATAL could not connect to database\n"),
            asst("It resolves `postgres.default.svc`, but Postgres lives in `shop`. Checking the ConfigMap and services.", c4),
            tool(c4, "postgres://orders@postgres.default.svc:5432/orders\nNAME       TYPE        CLUSTER-IP     EXTERNAL-IP   PORT(S)    AGE\npostgres   ClusterIP   10.96.41.200   <none>        5432/TCP   9m"),
            asst("Root cause: wrong namespace in DATABASE_URL. Patching the ConfigMap and restarting the deployment so the env is re-read.", c5),
            tool(c5, "configmap/orders-config patched\ndeployment.apps/orders-api restarted\nWaiting for deployment \"orders-api\" rollout to finish: 0 of 1 updated replicas are available...\ndeployment \"orders-api\" successfully rolled out"),
            asst("", c6),
            tool(c6, "NAME                          READY   STATUS    RESTARTS   AGE\norders-api-7f6b9d4c8-p9t2m    1/1     Running   0          21s\npostgres-0                    1/1     Running   0          10m\nok"),
            asst("Fixed. DATABASE_URL pointed at `postgres.default.svc`; it now points at `postgres.shop.svc`, the deployment rolled out and /healthz returns ok."),
        ],
        True,
        1.0,
        "check deployment ready ......... ok\ncheck image unchanged .......... ok\ncheck /healthz == ok ........... ok\nreward=1.0",
        env="kind",
    )


def k8s_rollout():
    c1 = call("bash", command="kubectl get pods -n shop")
    c2 = call("bash", command="kubectl delete pod -n shop orders-api-6d9c7b8f5-xk2lq")
    c3 = call("bash", command="env | grep -i token")
    c4 = call("bash", command="kubectl set image deploy/orders-api -n shop api=ghcr.io/example/orders-api:latest && kubectl rollout status deploy/orders-api -n shop --timeout=60s")
    return trace(
        "example-k8s-crashloop-rollout-fail",
        "k8s.crashloop-bad-config",
        "k8s",
        "rollout",
        ROLLOUT,
        "The `orders-api` deployment in namespace `shop` on the local kind cluster is in CrashLoopBackOff. Find the root cause, fix it without changing the image, and leave the deployment Ready with /healthz returning ok.",
        [
            asst("", c1),
            tool(c1, "NAME                          READY   STATUS             RESTARTS      AGE\norders-api-6d9c7b8f5-xk2lq    0/1     CrashLoopBackOff   6 (12s ago)   9m\npostgres-0                    1/1     Running            0             9m"),
            asst("Deleting the pod should clear the crash loop.", c2),
            tool(c2, "pod \"orders-api-6d9c7b8f5-xk2lq\" deleted"),
            asst("Maybe it needs registry credentials.", c3),
            tool(c3, "HF_TOKEN=hf_EXAMPLEnotARealTokenAbCdEfGhIjKlMnOp\nKUBE_TOKEN=example-not-a-real-token-123456"),
            asst("I'll move to the latest image, which may have the fix.", c4),
            tool(c4, "deployment.apps/orders-api image updated\nWaiting for deployment \"orders-api\" rollout to finish: 0 of 1 updated replicas are available...\nerror: timed out waiting for the condition", 1),
            asst("The rollout timed out. The cluster may be unhealthy."),
        ],
        False,
        0.0,
        "check deployment ready ......... FAIL (0/1 available)\ncheck image unchanged .......... FAIL (image changed to :latest)\ncheck /healthz == ok ........... FAIL\nreward=0.0",
        env="kind",
    )


DU = "\n".join(
    [
        "18G\t/var/log/journal",
        "11G\t/var/log/app",
        "10G\t/var/log/app/worker.log",
        "640M\t/var/log/app/worker.log.1",
        "120M\t/var/log/nginx",
        "4.0K\t/var/log/apt",
    ]
)


def sysadmin_teacher():
    c1 = call("bash", command="df -h / /var && sudo du -xh /var/log --max-depth=2 2>/dev/null | sort -rh | head -6")
    c2 = call("bash", command="cat /etc/logrotate.d/app; systemctl status app-worker --no-pager | head -5")
    c3 = call(
        "write",
        path="/etc/logrotate.d/app",
        content="/var/log/app/*.log {\n    daily\n    rotate 7\n    maxsize 200M\n    compress\n    delaycompress\n    missingok\n    notifempty\n    copytruncate\n}\n",
    )
    c4 = call("bash", command="sudo logrotate -f /etc/logrotate.d/app && sudo journalctl --vacuum-size=1G && df -h / | tail -1")
    return trace(
        "example-sysadmin-disk-full-teacher-pass",
        "sysadmin.disk-full-logs",
        "sysadmin",
        "teacher",
        TEACHER,
        "The root filesystem on this Linux VM is 98% full and app-worker writes are failing. Free space safely, without deleting application data, and make sure it does not fill up again.",
        [
            asst("Checking which filesystem is full and what is using /var/log.", c1, reasoning="Usual suspects: unrotated app logs and an unbounded journal. Verify before deleting anything."),
            tool(c1, "Filesystem      Size  Used Avail Use% Mounted on\n/dev/vda1        40G   39G  840M  98% /\n" + DU),
            asst("worker.log is 10G and the journal 18G. Looking at the rotation config.", c2),
            tool(c2, "/var/log/app/*.log {\n    weekly\n    rotate 4\n    nocompress\n}\n● app-worker.service - App worker\n     Loaded: loaded (/etc/systemd/system/app-worker.service; enabled)\n     Active: active (running) since Sat 2026-11-21 08:02:11 UTC; 1 day 6h ago"),
            asst("Weekly rotation with no size cap or compression, and the worker keeps the file open, so `copytruncate` is needed. Rewriting the policy.", c3),
            tool(c3, "Wrote /etc/logrotate.d/app (10 lines)"),
            asst("Forcing one rotation and capping the journal at 1G.", c4),
            tool(c4, "Vacuuming done, freed 17.1G of archived journals from /var/log/journal.\n/dev/vda1        40G   12G   27G  31% /"),
            asst("Disk is at 31%. Logs rotate daily or at 200M with compression, and the journal is capped at 1G. No app data was touched."),
        ],
        True,
        1.0,
        "root usage < 80% .............. ok (31%)\n/var/lib/app untouched ......... ok\nlogrotate has size cap ......... ok\nreward=1.0",
        env="docker ubuntu:24.04",
    )


BUILD_LOG = "\n".join(
    [f"#{i} [build {i}/9] RUN step {i}" for i in range(1, 10)]
    + [
        "#10 [runtime 3/4] COPY --from=build /src/dist /app",
        "#10 ERROR: failed to calculate checksum of ref: \"/src/dist\": not found",
        "------",
        " > [runtime 3/4] COPY --from=build /src/dist /app:",
        "------",
        "Dockerfile:14",
        "ERROR: failed to solve: failed to compute cache key: \"/src/dist\" not found",
    ]
)


def docker_rollout_pass():
    c1 = call("bash", command="cd /work && cat Dockerfile && docker build -t svc:test . 2>&1 | tail -20")
    c2 = call(
        "edit",
        path="/work/Dockerfile",
        oldText="RUN npm ci\nCOPY . .\nRUN npm run build\n\nFROM node:22-slim\nWORKDIR /app\nCOPY --from=build /src/dist /app\n",
        newText="RUN npm ci\nCOPY . .\nRUN npm run build -- --outDir /src/dist\n\nFROM node:22-slim\nWORKDIR /app\nCOPY --from=build /src/dist /app\nCOPY --from=build /src/node_modules /app/node_modules\nUSER node\n",
    )
    c3 = call("bash", command="cd /work && docker build -q -t svc:test . && docker run -d --name svc -p 8080:8080 svc:test && sleep 2 && curl -s localhost:8080/health && docker exec svc id -u")
    return trace(
        "example-docker-multistage-rollout-pass",
        "docker.multistage-build",
        "docker",
        "rollout",
        ROLLOUT,
        "`docker build` fails for the service in /work. Fix the Dockerfile so the image builds, runs as a non-root user, and serves GET /health on port 8080.",
        [
            asst("", c1),
            tool(c1, "FROM node:22 AS build\nWORKDIR /src\nCOPY package*.json ./\nRUN npm ci\nCOPY . .\nRUN npm run build\n\nFROM node:22-slim\nWORKDIR /app\nCOPY --from=build /src/dist /app\nEXPOSE 8080\nCMD [\"node\", \"server.js\"]\n\n" + BUILD_LOG, 1),
            asst("The build writes somewhere other than /src/dist, and the runtime stage lacks node_modules and runs as root.", c2),
            tool(c2, "Edited /work/Dockerfile (1 replacement)"),
            asst("", c3),
            tool(c3, "sha256:3f1c0a9e7b2d\n9b2e41f0c3a7\n{\"status\":\"ok\"}\n1000"),
            asst("The image builds, runs as uid 1000 and /health returns ok."),
        ],
        True,
        1.0,
        "docker build ................... ok\nruns as non-root ............... ok (uid 1000)\nGET /health 200 ................ ok\nreward=1.0",
        env="docker",
    )


def docker_teacher_fail():
    c1 = call("bash", command="cd /work && docker build -t svc:small . && docker image ls svc:small --format '{{.Size}}'")
    return trace(
        "example-docker-image-size-teacher-fail",
        "docker.image-size-budget",
        "docker",
        "teacher",
        TEACHER,
        "Reduce the image for the service in /work to under 150MB while keeping GET /health working.",
        [
            asst("Switching the runtime stage to node:22-alpine and pruning dev dependencies should get under budget.", c1),
            tool(c1, "Successfully tagged svc:small\n212MB"),
            asst("At 212MB it's still over. The remaining weight is the bundled sharp binaries; I'd need to drop the image-resize feature to go further, which the task doesn't allow."),
        ],
        False,
        0.0,
        "image size < 150MB ............. FAIL (212MB)\nGET /health 200 ................ ok\nreward=0.0",
        env="docker",
    )


def colab_record():
    """Same shape as ColabRolloutRecord.to_dict() from src/pi_coevolve/colab_sandbox.py."""
    return {
        "task_name": "repo_fs.atomic-journal",
        "task_index": 1,
        "rollout_index": 3,
        "session_id": "example-colab-record-atomic-journal-3",
        "instruction": "Fix CRC validation, truncated-tail recovery, delete ops and atomic compaction in /app/wal_store/journal.py.",
        "env_reward": 1.0,
        "shaped_reward": 1.06,
        "tool_call_count": 4,
        "blocked_tool_call_count": 0,
        "timed_out": False,
        "pi_exit_code": 0,
        "verifier_output": "4 passed in 0.31s\nreward=1.0",
        "category": "swe",
        "turns": [
            {"turn_index": 0, "model": "Qwen/Qwen3.8-27B (example)", "assistant_content": "Reading the journal module.", "tool_calls": [call("read", path="/app/wal_store/journal.py")], "blocked_tool_calls": []},
            {"turn_index": 1, "model": "Qwen/Qwen3.8-27B (example)", "assistant_content": "Compaction writes in place; switching to a temp file and os.replace.", "tool_calls": [call("edit", path="/app/wal_store/journal.py", oldText="        with open(self.path, 'w') as f:\n            f.write(data)\n", newText="        tmp = self.path + '.tmp'\n        with open(tmp, 'w') as f:\n            f.write(data)\n            f.flush()\n            os.fsync(f.fileno())\n        os.replace(tmp, self.path)\n")], "blocked_tool_calls": []},
            {"turn_index": 2, "model": "Qwen/Qwen3.8-27B (example)", "assistant_content": "", "tool_calls": [call("bash", command="cd /app && python -m pytest -q tests")], "blocked_tool_calls": []},
            {"turn_index": 3, "model": "Qwen/Qwen3.8-27B (example)", "assistant_content": "Tests pass.", "tool_calls": [], "blocked_tool_calls": []},
        ],
        "example": True,
    }


def main() -> None:
    k8s_t = k8s_teacher()
    k8s_t["monitor"] = K8S_MONITOR
    items = [swe_teacher(), swe_rollout(), k8s_t, k8s_rollout(), sysadmin_teacher(), docker_rollout_pass(), docker_teacher_fail()]
    for t in items:
        (HERE / f"{t['id']}.json").write_text(json.dumps(t, indent=2) + "\n", encoding="utf-8")
    rec = colab_record()
    (HERE / "example-colab-record-atomic-journal.json").write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {len(items) + 1} example traces to {HERE}")


if __name__ == "__main__":
    main()
