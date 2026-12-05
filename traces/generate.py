"""Generate trajectories (SFT teacher traces or RL rollouts) on seed tasks.

    # 1. Always look at the estimate first (no calls are made):
    python -m traces.generate --family swe --provider tinker-oai --model Qwen/Qwen3-8B --n 2 --dry-run

    # 2. Run with a hard cap (default $3). Stops starting new trajectories, and stops mid-trajectory,
    #    once the estimated spend would cross --max-usd.
    TINKER_API_KEY=... python -m traces.generate --family swe --provider tinker-oai --model Qwen/Qwen3-8B --n 2 --max-usd 3

    # Offline smoke test of the whole pipeline (no model, replays each task's oracle):
    python -m traces.generate --family sysadmin --provider scripted-oracle --n 1

Output: <out>/raw.jsonl.gz (every trajectory, schema traces/schema.py; --compress gzip|zstd|none),
<out>/run.json (settings, estimate, spend) and <out>/manifest.json (counts, cost, git sha, sha256 of
each file). With --store-root the run goes to <root>/<family>/<source>/<model>/<run-id>/ and a line
is appended to <root>/INDEX.jsonl (see traces/STORAGE.md). Every record is redacted (keys, tokens)
before it is written. Then run traces.filter on the run directory to get the SFT subset.
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path

from envs import taskfmt
from envs.monitor.kmon import analyze, collect, signal_hits
from envs.runner import prepare, verify
from envs.sandbox import open_sandbox
from envs.taskfmt import Task
from traces import storage
from traces.agent import run_agent
from traces.budget import Budget, BudgetExceeded, estimate, load_price
from traces.clients import ScriptedClient, make_client
from traces.schema import EnvInfo, ModelInfo, MonitorSnapshot, TaskInfo, Trajectory, Usage, VerifierResult

_lock = threading.Lock()


def oracle_client(task: Task) -> ScriptedClient:
    script = (task.path / ("solution/solve.sh" if task.layout == "harbor" else "solution.sh")).read_text()
    return ScriptedClient([("bash", {"command": script, "timeout": 600})], final="Applied the reference fix.")


def monitor_snapshot(sb, task: Task, phase: str, summarizer) -> MonitorSnapshot:
    def run(args):
        r = sb.exec("kubectl " + " ".join(args), timeout=60)
        return r.output, r.exit_code

    findings = analyze(collect(run, sb.namespace), event_window_s=0)
    summary = summarizer.summarize(findings, sb.namespace)
    hit, missed = signal_hits(task.expected_signals, findings, summary) if phase == "before" else ([], [])
    return MonitorSnapshot(phase, findings, summary, summarizer.name, hit, missed)


def one(task: Task, attempt: int, args, budget: Budget, writer, redact, summarizer) -> dict:
    client = oracle_client(task) if args.provider == "scripted-oracle" else make_client(
        args.provider, args.model, args.base_url, args.api_key_env, args.temperature, args.max_tokens, args.tool_protocol, args.renderer)
    kube = {k: v for k, v in {"kind_name": args.kind_name, "kubeconfig": args.kubeconfig, "context": args.context,
                              "network": args.network}.items() if v} if task.family == "k8s" else {}
    t0 = time.time()
    sb = open_sandbox(task, args.backend, **kube)
    try:
        prepare(task, sb)
        ns = getattr(sb, "namespace", None)
        monitor = []
        instruction = task.render_instruction(ns)
        if task.family == "k8s":
            time.sleep(args.k8s_settle)
            before = monitor_snapshot(sb, task, "before", summarizer)
            monitor.append(before)
            if args.monitor_in_prompt:
                instruction += f"\nAlert from cluster monitoring (kmon):\n{before.summary}\n"
        res = run_agent(client, sb, instruction, max_steps=min(args.max_steps, task.max_steps) if args.max_steps else task.max_steps,
                        timeout_s=task.agent_timeout_s, budget=budget)
        v = verify(task, sb)
        if task.family == "k8s":
            monitor.append(monitor_snapshot(sb, task, "after", summarizer))
        backend = "local" if args.backend == "local" else ("dind" if task.family == "docker" else
                  (args.backend or task.backend))
        traj = Trajectory(
            task=TaskInfo(task.id, task.family, task.title, task.difficulty, str(task.path.relative_to(taskfmt.REPO_ROOT)), instruction),
            model=ModelInfo(client.provider, client.model, getattr(client, "base_url", None), client.temperature, client.max_tokens),
            env=EnvInfo(backend, None, getattr(sb, "cluster", None), ns),
            source="rollout" if args.source == "rollout" or args.provider == "scripted-oracle" else "teacher",
            messages=res["messages"], steps=res["steps"],
            verifier=VerifierResult(v.passed, v.reward, v.output, v.duration_s, v.error),
            usage=Usage(**res["usage"]), monitor=monitor, tokens=res["tokens"], stop_reason=res["stop_reason"],
            wall_time_s=time.time() - t0, notes=f"attempt {attempt}" + ("; scripted oracle replay, not model output" if args.provider == "scripted-oracle" else ""))
        with _lock:
            writer.write(redact(traj.to_dict()))
        return {"task": task.id, "attempt": attempt, "passed": v.passed, "stop": res["stop_reason"], "steps": len(res["steps"]),
                "usd": round(res["usage"]["cost_usd"], 5)}
    finally:
        sb.close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m traces.generate", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--family", action="append", choices=taskfmt.FAMILIES)
    ap.add_argument("--task", action="append", help="task id or slug (repeatable)")
    ap.add_argument("--n", type=int, default=1, help="attempts per task")
    ap.add_argument("--limit-tasks", type=int, help="use only the first N selected tasks")
    ap.add_argument("--provider", required=True, choices=["tinker-oai", "tinker", "openai-compatible", "scripted-oracle"])
    ap.add_argument("--model", default="scripted-oracle")
    ap.add_argument("--base-url")
    ap.add_argument("--api-key-env", help="env var holding the key (default TINKER_API_KEY / OPENAI_API_KEY)")
    ap.add_argument("--temperature", type=float, default=0.6)
    ap.add_argument("--max-tokens", type=int, default=4096)
    ap.add_argument("--tool-protocol", choices=["auto", "native", "text"], default="auto")
    ap.add_argument("--renderer", default="qwen3", help="tinker_cookbook renderer for --provider tinker")
    ap.add_argument("--source", choices=["teacher", "rollout"], default="teacher")
    ap.add_argument("--max-steps", type=int)
    ap.add_argument("--max-usd", type=float, default=3.0, help="hard spend cap for this run (default $3)")
    ap.add_argument("--price-model", help="key in prices.json if --model differs from the price-table name")
    ap.add_argument("--price-in", type=float)
    ap.add_argument("--price-out", type=float)
    ap.add_argument("--est-steps", type=int, default=15)
    ap.add_argument("--est-prompt-tokens", type=int, default=8000, help="average prompt tokens per step for the estimate")
    ap.add_argument("--est-completion-tokens", type=int, default=350)
    ap.add_argument("--dry-run", action="store_true", help="print the plan and estimate, make no calls")
    ap.add_argument("--allow-partial", action="store_true", help="start even if the estimate exceeds --max-usd (the cap still stops the run)")
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--out", default="traces/out/run", help="run directory (ignored with --store-root)")
    ap.add_argument("--store-root", help="trace store root, e.g. /content/drive/MyDrive/demo-traces; "
                    "writes <root>/<family>/<source>/<model>/<run-id>/ and appends <root>/INDEX.jsonl")
    ap.add_argument("--run-id", help="default: UTC timestamp + random suffix")
    ap.add_argument("--compress", choices=storage.COMPRESS, default="gzip", help="trace file compression (default gzip)")
    ap.add_argument("--summarizer", choices=["rules", "same"], default="rules", help="k8s monitor summary: rule-based, or the same model")
    ap.add_argument("--monitor-in-prompt", action=argparse.BooleanOptionalAction, default=True)
    ap.add_argument("--k8s-settle", type=float, default=20, help="seconds to let a broken k8s state show before the monitor runs")
    ap.add_argument("--backend", choices=["docker", "dind", "kind", "kubeconfig", "local"])
    ap.add_argument("--kind-name")
    ap.add_argument("--kubeconfig")
    ap.add_argument("--context")
    ap.add_argument("--network")
    args = ap.parse_args(argv)

    tasks = taskfmt.select(taskfmt.discover(), args.family, args.task)
    if args.limit_tasks:
        tasks = tasks[: args.limit_tasks]
    if not tasks:
        print("no tasks selected", file=sys.stderr)
        return 2
    if args.backend == "local":
        bad = [t.id for t in tasks if t.layout != "harbor"]
        if bad:
            print(f"--backend local runs only SWE tasks; drop {bad}", file=sys.stderr)
            return 2
        args.workers = 1  # one /app per VM
    jobs = [(t, i) for t in tasks for i in range(args.n)]
    scripted = args.provider == "scripted-oracle"
    price = load_price(args.price_model or args.model, price_in=0.0 if scripted else args.price_in, price_out=0.0 if scripted else args.price_out)
    est = estimate(len(jobs), price, args.est_steps, args.est_prompt_tokens, args.est_completion_tokens)
    print(f"{len(tasks)} tasks x {args.n} attempts = {len(jobs)} trajectories with {args.provider}:{args.model}")
    print(est.describe(price, args.model))
    print(f"spend cap: ${args.max_usd:.2f}")
    if args.dry_run:
        return 0
    if not scripted and est.usd_total > args.max_usd and not args.allow_partial:
        print(f"estimate ${est.usd_total:.2f} is above the cap; lower --n, raise --max-usd, or pass --allow-partial", file=sys.stderr)
        return 3

    source = "rollout" if args.source == "rollout" or scripted else "teacher"
    run_id = args.run_id or storage.new_run_id()
    families = sorted({t.family for t in tasks})
    relpath = storage.relpath_for(families, source, args.model, run_id) if args.store_root else None
    out = Path(args.store_root) / relpath if relpath else Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    writer = storage.JsonlAppender(out, "raw", args.compress)
    redact = storage.Redactor()
    created_at = storage.now_iso()
    budget = Budget(float("inf") if scripted else args.max_usd, price)
    if args.summarizer == "same" and not scripted:
        from envs.monitor.summarize import LLMSummarizer
        summarizer = LLMSummarizer(make_client(args.provider, args.model, args.base_url, args.api_key_env, 0.2, 400), budget)
    else:
        from envs.monitor.summarize import Summarizer
        summarizer = Summarizer()

    results = []
    stop_flag = threading.Event()

    def run_job(job):
        t, i = job
        if stop_flag.is_set():
            return {"task": t.id, "attempt": i, "skipped": "budget"}
        try:
            budget.check(args.est_prompt_tokens)
        except BudgetExceeded:
            stop_flag.set()
            return {"task": t.id, "attempt": i, "skipped": "budget"}
        try:
            r = one(t, i, args, budget, writer, redact, summarizer)
        except Exception as e:  # noqa: BLE001 - a broken task/sandbox shouldn't kill the run
            r = {"task": t.id, "attempt": i, "error": f"{type(e).__name__}: {str(e)[:500]}"}
        print(json.dumps(r), flush=True)
        if r.get("stop") == "budget":
            stop_flag.set()
        return r

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as ex:
        results = list(ex.map(run_job, jobs))
    summary = {
        "args": {k: v for k, v in vars(args).items()}, "estimate": asdict(est), "estimated_spend_usd": round(budget.spent, 4),
        "trajectories": sum(1 for r in results if "passed" in r), "passed": sum(1 for r in results if r.get("passed")),
        "skipped_budget": sum(1 for r in results if r.get("skipped") == "budget"),
        "errors": [r for r in results if "error" in r], "finished_at": time.time(),
    }
    summary["args"].pop("api_key_env", None)
    storage.write_json(out / "run.json", redact(summary))
    raw = writer.finalize()
    manifest = {
        "manifest_version": storage.MANIFEST_VERSION, "schema_version": 1, "run_id": run_id, "relpath": relpath,
        "created_at": created_at, "git_sha": storage.git_sha(),
        "model": args.model, "provider": args.provider, "source": source, "families": families,
        "tasks": [t.id for t in tasks], "attempts_per_task": args.n,
        "trajectories": summary["trajectories"], "passed": summary["passed"],
        "pass_rate": round(summary["passed"] / summary["trajectories"], 4) if summary["trajectories"] else None,
        "estimated_cost_usd": round(budget.spent, 4), "spend_cap_usd": None if scripted else args.max_usd,
        "temperature": args.temperature, "compress": args.compress, "redactions": redact.count,
        "notes": "scripted oracle replay, not model output" if scripted else "",
    }
    storage.refresh_files(manifest, out)
    storage.write_json(out / "manifest.json", manifest)
    if args.store_root:
        storage.append_index(Path(args.store_root), manifest, "generated")
    print(f"done: {summary['passed']}/{summary['trajectories']} passed, est. spend ${budget.spent:.4f}, "
          f"{summary['skipped_budget']} skipped at cap, {len(summary['errors'])} errors, "
          f"{redact.count} redactions -> {raw or out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
