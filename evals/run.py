"""Scored eval runs: N attempts per task by one policy, written so runs can be compared.

    # Baselines first: the reference fix should score ~100, doing nothing ~0.
    python -m evals.run --policy oracle --split all --out runs/baseline-oracle
    python -m evals.run --policy null --split all --out runs/baseline-null

    # A model behind an OpenAI-compatible endpoint (llama.cpp, vLLM, Tinker's OAI API, OpenRouter):
    python -m evals.run --policy model --provider openai-compatible --base-url http://localhost:8080/v1 \\
        --model qwen --split dev --reps 2 --out runs/qwen-local
    TINKER_API_KEY=... python -m evals.run --policy model --provider tinker-oai --model Qwen/Qwen3-8B \\
        --split test --reps 2 --max-usd 3 --out runs/qwen3-8b

Each (task, rep) is one attempt in a fresh sandbox: prepare the task, run the agent, run the
hidden verifier. Results go to <out>/rollouts.jsonl as they finish, one row per attempt;
attempts that produced no trustworthy score go to <out>/errors.jsonl and are retried on the
next run with the same --out. Finished (task, rep) pairs are skipped, so re-running resumes.

Status of an attempt:
  ok, turn_limit, timeout   scored (running out of steps or time is the policy's failure)
  refused, truncated        recorded, but left out of means and counted on their own
  errors.jsonl              client_error, budget, served_model_mismatch, verifier_error,
                            sandbox_error: infrastructure, never a score

Every model call's served model and finish reason are recorded. The first served model name
is pinned for the run (or set with --expect-served-model); a different one later is an
error, so a silent server-side fallback can't end up in the numbers.
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

STATUS_FROM_STOP = {"completed": "ok", "max_steps": "turn_limit", "timeout": "timeout",
                    "refused": "refused", "truncated": "truncated"}
SCORED = frozenset({"ok", "turn_limit", "timeout"})
EXCLUDED = frozenset({"refused", "truncated"})
EFFORTS = ("low", "medium", "high")


class AttemptError(Exception):
    """An attempt with no trustworthy score. ``kind`` names the failure class."""

    def __init__(self, kind: str, msg: str, calls: list | None = None, usd: float = 0.0):
        super().__init__(msg)
        self.kind, self.calls, self.usd = kind, calls or [], usd


class ConfigMismatch(Exception):
    """A resume whose evaluation-defining settings differ from the saved run."""


# Settings that define what a run measures. Resuming with any of them changed would mix two
# experiments under one label, so it is refused. Reps, workers, task selection and the spend
# cap may change between resumes.
IDENTITY_KEYS = ("policy", "provider", "model", "base_url", "effort", "effort_style", "temperature",
                 "max_tokens", "tool_protocol", "renderer", "max_steps")


def check_resume(prev: dict, cfg: dict) -> None:
    if not prev:
        return
    diff = {k: (prev.get(k), cfg.get(k)) for k in IDENTITY_KEYS if prev.get(k) != cfg.get(k)}
    if diff:
        shown = ", ".join(f"{k}: saved {a!r}, now {b!r}" for k, (a, b) in diff.items())
        raise ConfigMismatch(f"this --out holds a run with different settings ({shown}); use a new --out")


class ServedModelPin:
    """Pins the first served model name of a run; any other name later is an error."""

    def __init__(self, expected: str | None = None):
        self.value, self._lock = expected, threading.Lock()

    def check(self, calls: list[dict]) -> None:
        with self._lock:
            for c in calls:
                served = c.get("served_model")
                if not served:
                    continue
                if self.value is None:
                    self.value = served
                elif served != self.value:
                    raise AttemptError("served_model_mismatch", f"served {served!r}, run is pinned to {self.value!r}", calls)


def recorded_spend(out: Path) -> float:
    """Spend written so far by attempts in ``out`` (rows and errors), in USD."""
    total = 0.0
    for name in ("rollouts.jsonl", "errors.jsonl"):
        for r in read_jsonl(out / name):
            total += float(r.get("usd") or 0.0)
    return total


def key(task_id: str, rep: int) -> str:
    return f"{task_id}#{rep}"


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()]


def effort_body(effort: str | None, style: str) -> dict[str, Any]:
    if not effort:
        return {}
    return {"reasoning": {"effort": effort}} if style == "openrouter" else {"reasoning_effort": effort}


def make_policy_client(policy: str, task, cfg: dict):
    from traces.clients import ScriptedClient, make_client
    from traces.generate import oracle_client

    if policy == "oracle":
        return oracle_client(task)
    if policy == "null":
        return ScriptedClient([], final="No changes made.", model="null")
    client = make_client(cfg["provider"], cfg["model"], cfg.get("base_url"), cfg.get("api_key_env"),
                         cfg["temperature"], cfg["max_tokens"], cfg["tool_protocol"], cfg["renderer"])
    body = effort_body(cfg.get("effort"), cfg["effort_style"])
    if body:
        client.extra_body = {**getattr(client, "extra_body", {}), **body}
    return client


def real_attempt(task, rep: int, cfg: dict, budget, pin: ServedModelPin, out: Path) -> dict:
    """One attempt in a fresh sandbox. Returns a row or raises AttemptError."""
    from envs import taskfmt
    from envs.monitor.summarize import Summarizer
    from envs.runner import prepare, verify
    from envs.sandbox import open_sandbox
    from traces import storage
    from traces.agent import run_agent
    from traces.generate import monitor_snapshot
    from traces.schema import EnvInfo, ModelInfo, TaskInfo, Trajectory, Usage, VerifierResult

    client = make_policy_client(cfg["policy"], task, cfg)
    kube = {k: cfg[k] for k in ("kind_name", "kubeconfig", "context", "network") if cfg.get(k)} if task.family == "k8s" else {}
    t0 = time.time()
    try:
        sb = open_sandbox(task, cfg.get("backend"), **kube)
    except Exception as e:  # noqa: BLE001
        raise AttemptError("sandbox_error", f"{type(e).__name__}: {e}") from None
    try:
        try:
            prepare(task, sb)
        except Exception as e:  # noqa: BLE001 - a broken task, not a policy failure
            raise AttemptError("sandbox_error", f"prepare: {type(e).__name__}: {e}") from None
        ns = getattr(sb, "namespace", None)
        instruction = task.render_instruction(ns)
        monitor = []
        if task.family == "k8s":
            time.sleep(cfg["k8s_settle"])
            before = monitor_snapshot(sb, task, "before", Summarizer())
            monitor.append(before)
            instruction += f"\nAlert from cluster monitoring (kmon):\n{before.summary}\n"
        max_steps = min(cfg["max_steps"], task.max_steps) if cfg.get("max_steps") else task.max_steps
        res = run_agent(client, sb, instruction, max_steps=max_steps, timeout_s=task.agent_timeout_s, budget=budget)
        calls = res.get("calls", [])
        if res["stop_reason"] == "error":
            detail = res["steps"][-1].assistant_text if res["steps"] else ""
            raise AttemptError("client_error", detail[:500] or "model call failed", calls, res["usage"]["cost_usd"])
        if res["stop_reason"] == "budget":
            raise AttemptError("budget", "spend cap reached mid-attempt", calls, res["usage"]["cost_usd"])
        pin.check(calls)
        v = verify(task, sb)
        if v.error:
            raise AttemptError("verifier_error", v.error, calls, res["usage"]["cost_usd"])
        traj = Trajectory(
            task=TaskInfo(task.id, task.family, task.title, task.difficulty, str(task.path.relative_to(taskfmt.REPO_ROOT)), instruction),
            model=ModelInfo(client.provider, client.model, getattr(client, "base_url", None), client.temperature, client.max_tokens),
            env=EnvInfo(cfg.get("backend") or task.backend, None, getattr(sb, "cluster", None), ns),
            source="rollout", messages=res["messages"], steps=res["steps"],
            verifier=VerifierResult(v.passed, v.reward, v.output, v.duration_s, v.error),
            usage=Usage(**res["usage"]), monitor=monitor, tokens=res["tokens"], stop_reason=res["stop_reason"],
            wall_time_s=time.time() - t0, notes=f"evals rep {rep}; policy {cfg['policy']}")
        tdir = out / "traces"
        tdir.mkdir(parents=True, exist_ok=True)
        storage.write_json(tdir / f"{task.family}__{task.slug}__rep{rep}.json", storage.Redactor()(traj.to_dict()))
        return {
            "status": STATUS_FROM_STOP.get(res["stop_reason"], res["stop_reason"]),
            "passed": v.passed, "score": round(v.reward * 100, 1), "steps": len(res["steps"]),
            "prompt_tokens": res["usage"]["prompt_tokens"], "completion_tokens": res["usage"]["completion_tokens"],
            "usd": round(res["usage"]["cost_usd"], 5), "wall_s": round(time.time() - t0, 1),
            "served_model": next((c["served_model"] for c in calls if c.get("served_model")), None),
            "finish_reasons": [c.get("finish_reason") for c in calls],
        }
    finally:
        sb.close()


def run(tasks: list, cfg: dict, out: Path, attempt: Callable | None = None, budget=None,
        split_of: dict[str, str] | None = None) -> dict:
    """Run every missing (task, rep). ``attempt(task, rep, cfg, budget, pin, out)`` is injectable for tests."""
    attempt = attempt or real_attempt
    out.mkdir(parents=True, exist_ok=True)
    rows_path, err_path = out / "rollouts.jsonl", out / "errors.jsonl"
    done = {key(r["task"], r["rep"]) for r in read_jsonl(rows_path)}
    prev = json.loads((out / "run.json").read_text()) if (out / "run.json").exists() else {}
    check_resume(prev, cfg)
    if budget is not None:
        # --max-usd caps the run as a whole, so a resume starts from what was already spent.
        # Every finished or errored attempt records its own spend as it is written, so a run
        # that was killed before it could update run.json still counts what it spent. Only an
        # attempt that was in flight at the moment of the kill is lost.
        budget.spent = max(float(budget.spent), recorded_spend(out), float(prev.get("estimated_spend_usd") or 0.0))
    pin = ServedModelPin(cfg.get("expect_served_model") or prev.get("served_model_pin"))
    lock = threading.Lock()
    stop = threading.Event()
    jobs = [(t, r) for t in tasks for r in range(cfg["reps"]) if key(t.id, r) not in done]

    def one(job) -> str:
        task, rep = job
        if stop.is_set():
            return "skipped"
        base = {"task": task.id, "family": task.family, "split": (split_of or {}).get(task.id), "rep": rep,
                "policy": cfg["policy"], "model": cfg.get("model"), "effort": cfg.get("effort")}
        try:
            row = {**base, **attempt(task, rep, cfg, budget, pin, out)}
            path, kind = rows_path, "row"
        except AttemptError as e:
            row = {**base, "kind": e.kind, "error": str(e)[:1000], "calls": e.calls, "usd": round(e.usd, 5),
                   "at": time.time()}
            path, kind = err_path, "error"
            if e.kind == "budget":
                stop.set()
        except Exception as e:  # noqa: BLE001 - a crash in one attempt must not stop the run
            row = {**base, "kind": "crash", "error": f"{type(e).__name__}: {e}"[:1000], "at": time.time()}
            path, kind = err_path, "error"
        with lock:
            with path.open("a") as f:
                f.write(json.dumps(row) + "\n")
        print(json.dumps({k: row.get(k) for k in ("task", "rep", "status", "score", "kind")}), flush=True)
        return kind

    with ThreadPoolExecutor(max_workers=max(1, cfg.get("workers", 1))) as ex:
        results = list(ex.map(one, jobs))
    meta = {k: v for k, v in cfg.items() if k != "api_key_env"}
    meta.update({"served_model_pin": pin.value, "updated_at": time.time(),
                 "estimated_spend_usd": round(getattr(budget, "spent", 0.0), 4) if budget is not None
                 else prev.get("estimated_spend_usd", 0.0),
                 "tasks": [t.id for t in tasks]})
    from traces.storage import write_json
    write_json(out / "run.json", meta)
    return {"attempted": len(jobs), "rows": results.count("row"), "errors": results.count("error"),
            "skipped": results.count("skipped"), "already_done": len(done)}


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m evals.run", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--policy", required=True, choices=["oracle", "null", "model"])
    ap.add_argument("--provider", choices=["tinker-oai", "openai-compatible", "tinker"])
    ap.add_argument("--model")
    ap.add_argument("--base-url")
    ap.add_argument("--api-key-env")
    ap.add_argument("--temperature", type=float, default=0.6)
    ap.add_argument("--max-tokens", type=int, default=4096)
    ap.add_argument("--tool-protocol", choices=["auto", "native", "text"], default="auto")
    ap.add_argument("--renderer", default="qwen3")
    ap.add_argument("--effort", choices=EFFORTS)
    ap.add_argument("--effort-style", choices=["openai", "openrouter"], default="openai",
                    help="openai: reasoning_effort; openrouter: reasoning.effort")
    ap.add_argument("--expect-served-model", help="pin the served model name instead of taking the first one seen")
    ap.add_argument("--split", choices=["dev", "test", "all"], default="dev")
    ap.add_argument("--family", action="append")
    ap.add_argument("--task", action="append")
    ap.add_argument("--reps", type=int, default=1)
    ap.add_argument("--max-steps", type=int)
    ap.add_argument("--max-usd", type=float, default=3.0)
    ap.add_argument("--price-in", type=float)
    ap.add_argument("--price-out", type=float)
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--k8s-settle", type=float, default=20)
    ap.add_argument("--out", required=True)
    ap.add_argument("--backend", choices=["docker", "dind", "kind", "kubeconfig", "local"])
    ap.add_argument("--kind-name")
    ap.add_argument("--kubeconfig")
    ap.add_argument("--context")
    ap.add_argument("--network")
    return ap


def main(argv: list[str] | None = None) -> int:
    from envs import taskfmt
    from evals import report, splits
    from traces.budget import Budget, load_price

    args = build_parser().parse_args(argv)
    if args.policy == "model" and not (args.provider and args.model):
        print("--policy model needs --provider and --model", file=sys.stderr)
        return 2
    if args.effort and args.provider == "tinker":
        print("--effort is not supported with --provider tinker (the SDK sampler has no effort setting)", file=sys.stderr)
        return 2
    tasks = splits.select(taskfmt.select(taskfmt.discover(), args.family, args.task), args.split)
    if args.backend == "local":
        tasks = [t for t in tasks if t.layout == "harbor"]
        args.workers = 1  # one /app per machine
    if not tasks:
        print("no tasks selected", file=sys.stderr)
        return 2
    cfg = {k: v for k, v in vars(args).items() if k != "out"}
    if args.policy != "model":
        cfg["model"] = args.policy
        budget = Budget(float("inf"), load_price("scripted", price_in=0.0, price_out=0.0))
    else:
        budget = Budget(args.max_usd, load_price(args.model, price_in=args.price_in, price_out=args.price_out))
    out = Path(args.out)
    split_of = splits.load()
    print(f"{len(tasks)} tasks x {args.reps} reps, policy {args.policy}" + (f" {args.provider}:{args.model}" if args.model else ""))
    try:
        summary = run(tasks, cfg, out, budget=budget, split_of=split_of)
    except ConfigMismatch as e:
        print(str(e), file=sys.stderr)
        return 2
    print(json.dumps(summary))
    report.write_run(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
