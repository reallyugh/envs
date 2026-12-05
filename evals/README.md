# evals

Scored, comparable runs of a policy (a model, or a baseline) over the seed tasks in
`envs/tasks/` and `tasks/`: 24 tasks across four families (sysadmin, Docker, Kubernetes, SWE).
It uses the same agent loop, sandboxes and hidden verifiers as `traces/`, and adds what is
needed to compare models fairly: fixed splits, baselines, repeated attempts, guardrails on
what counts as a score, resumable runs, multi-model sweeps and readable reports.

## Method

- **Splits** (`splits.json`, from `splits.py`): within each family, tasks alternate between
  `dev` (13) and `test` (11). Tune prompts and settings on dev and read its transcripts; keep
  test held out. Test is the headline number. New tasks are assigned without moving old ones.
- **Baselines**: `--policy oracle` replays each task's reference fix and should score 100;
  `--policy null` changes nothing and should score 0. Run both before any model, on the same
  backend: they show the tasks and verifiers work and bound what a model can score.
- **Score**: the verifier's reward × 100 (0–100). Each (task, rep) is one attempt in a fresh
  sandbox; use `--reps` ≥ 2 to see variance.
- **What counts as a score**:
  - `ok`, `turn_limit`, `timeout` are scored. Running out of steps or time is the policy's failure.
  - `refused` (finish reason `content_filter`/`refusal`) and `truncated` (`length` with no tool
    call) are recorded but left out of means and counted on their own.
  - Infrastructure failures go to `errors.jsonl`, never into a mean: `client_error`, `budget`,
    `served_model_mismatch`, `verifier_error`, `sandbox_error`, `crash`. They're retried the next
    time the run is started with the same `--out`.
- **Served-model check**: every model call's served model name and finish reason are recorded.
  The first served name is pinned for the run (or set with `--expect-served-model`); a different
  one later is an error, so a silent fallback to another model can't reach the numbers.
- **Resume**: finished (task, rep) pairs in `rollouts.jsonl` are skipped.
- **Spend**: `--max-usd` caps each run (prices from `traces/prices.json`, or `--price-in/--price-out`);
  `evals.sweep` adds a total cap across runs.
- **Reasoning effort**: `--effort low|medium|high`, sent as `reasoning_effort` (OpenAI style) or
  `reasoning.effort` (`--effort-style openrouter`). Not available with `--provider tinker`.

## Commands

```bash
# Baselines (SWE tasks can run without Docker on a throwaway VM or Colab):
TB_ALLOW_LOCAL=1 python -m evals.run --policy oracle --family swe --split all --backend local --out runs/baseline-oracle
TB_ALLOW_LOCAL=1 python -m evals.run --policy null   --family swe --split all --backend local --out runs/baseline-null

# Sysadmin and Docker tasks need Docker; Kubernetes tasks need kind, Colima or k3s (see envs/README.md):
python -m evals.run --policy oracle --family sysadmin --family docker --split all --out runs/baseline-oracle-ops

# A model:
TINKER_API_KEY=... python -m evals.run --policy model --provider tinker-oai --model Qwen/Qwen3-8B \
    --split test --reps 2 --max-usd 3 --out runs/qwen3-8b
python -m evals.run --policy model --provider openai-compatible --base-url http://localhost:8080/v1 \
    --model qwen --price-in 0 --price-out 0 --split dev --out runs/local-qwen

# Several models x efforts under one total cap (copy and edit the example first):
python -m evals.sweep evals/sweep.example.json --dry-run

# Reports: RUN.md per run (summary, by split, by family, every attempt) and INDEX.md across runs.
python -m evals.report runs/
```

Each run directory holds `rollouts.jsonl` (one row per scored or excluded attempt), `errors.jsonl`,
`run.json` (settings without keys, served-model pin, estimated spend), `RUN.md` and
`traces/<family>__<slug>__rep<k>.json`: the full redacted trajectory in the `traces/` schema, so
eval rollouts can feed the SFT filter or RL training later.

## Results so far

[`results/INDEX.md`](results/INDEX.md): baselines on the 8 SWE tasks, run without Docker
(`--backend local`):

| run | scored | mean | test | dev |
|---|---|---|---|---|
| oracle | 8 | 100.0 | 100.0 | 100.0 |
| null | 8 | 0.0 | 0.0 | 0.0 |

So every SWE task's reference fix passes its hidden tests, and leaving the repo alone fails them.
The trace files aren't committed (`runs/` is git-ignored), so the `json` links in the copied
`RUN.md` files are dead.

## What was and wasn't tested

- **Tested:** the runner, reports and sweep planner with offline tests (`tests/test_evals.py`:
  resume, error retry, refused/truncated exclusion, served-model pin, budget stop, report numbers,
  splits). Real oracle and null baselines on the 8 SWE tasks with `--backend local`, and a re-run
  that resumed with nothing to do.
- **Not tested:** any model run. No endpoint or key was used, so the effort settings and the
  served-model check have only been exercised against fakes. Sysadmin, Docker and Kubernetes
  baselines: the machine this was built on had no Docker daemon.
