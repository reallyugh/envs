# SFT traces and debug rollouts for pi

Tooling and seed tasks for collecting **SFT teacher traces** from models stronger than Qwen3.8-27B and **RL rollouts** on Tinker, across three cases:

| case | family | tasks | where it runs |
|---|---|---|---|
| SWE-harness bug fixes | `swe` | 8 (4 in `tasks/`, 4 in `envs/tasks/swe/`) | Docker, or no Docker at all (`--backend local`, e.g. Colab) |
| Kubernetes repairs on a live cluster, with the `kmon` monitor | `k8s` | 15 | Colima k3s, kind, k3s, any kubeconfig |
| Linux sysadmin | `sysadmin` | 5 | Docker |
| Docker / OCI containerization | `docker` | 5 | Docker (each task gets its own docker-in-docker daemon) |

```
envs/
  taskfmt.py          task format + loader (Harbor layout for swe, ops layout for the rest)
  sandbox.py          DockerSandbox, DindSandbox, KubeSandbox (toolbox + namespace), LocalSandbox (Colab)
  runner.py           list / validate / shell
  monitor/kmon.py     k8s health monitor (stdlib only; also installed as `kmon` in the toolbox)
  monitor/summarize.py  LLM summary of kmon findings behind any client
  toolbox/Dockerfile  kubectl + python + kmon image the agent's shell uses for k8s tasks
  images/sysadmin.Dockerfile  Debian + procps/iproute2/lsof for sysadmin tasks
  tasks/{swe,k8s,sysadmin,docker}/<slug>/
traces/
  schema.py, trajectory.schema.json   trajectory format (one JSON object per line)
  agent.py            agent loop with pi's tools: read, bash, edit, write (+ safeagents guard)
  clients.py          Tinker (OpenAI-compatible and native SDK), any OpenAI-compatible endpoint, scripted oracle
  budget.py, prices.json   cost estimate and hard spend cap
  generate.py         run tasks x attempts -> raw.jsonl.gz + manifest.json
  filter.py           verified passes only -> sft.jsonl.gz (+ rl.jsonl.gz with token ids)
  storage.py, STORAGE.md   gzip JSONL, run layout, manifest, INDEX.jsonl, key/token redaction
  examples/           one HAND-WRITTEN example trajectory (format illustration, never training data)
notebooks/colab_tinker_swe_traces.ipynb   SWE case on Tinker from Colab, output to Drive
```

## Task format

**Ops tasks** (`k8s`, `sysadmin`, `docker`) are one directory each:

| file | purpose |
|---|---|
| `task.toml` | `[task]` family, title, difficulty, backend, `images` to preload, `expected_signals` (k8s: what kmon should flag), step/time limits |
| `instruction.md` | what the agent sees; `$NS` is replaced with the k8s namespace |
| `setup.sh` | breaks the environment; runs as root in the sandbox, then is deleted |
| `verify.sh` | exit 0 = pass; copied in only after the agent stops |
| `solution.sh` | reference fix, used by `validate` |
| `wrong*.sh`, `right*.sh` | k8s, optional: tempting fixes that must be rejected, and other right fixes that must be accepted |
| `files/` | optional; copied to `/task` before setup (k8s manifests, Dockerfiles) |

**SWE tasks** use the repo's existing Harbor layout (`environment/Dockerfile` + `app/`, hidden `tests/test.sh`, `solution/solve.sh`), so `tasks/` and `envs/tasks/swe/` load the same way.

The agent never sees `task.toml`, the verifier, the solution, or hidden tests, and the safeagents guard blocks tool calls that reach for them.

A task is usable only if `validate` shows its reference fix passes and doing nothing fails:

```bash
python -m envs.runner list
python -m envs.runner validate --family sysadmin
python -m envs.runner validate --family docker
python -m envs.runner validate --family k8s --context colima      # or --backend kind
python -m envs.runner shell k8s/oom-limit --context colima         # broken env + a shell, verifier runs on exit
```

## Running on a MacBook

### Colima (Docker + its built-in k3s)

```bash
brew install colima docker kubectl
colima start --cpu 4 --memory 8 --kubernetes      # Docker and a k3s cluster in one VM; kube context "colima"

python3 --version        # 3.11+ (uses tomllib); no other packages needed to run tasks
pip install pytest       # only for the offline tests
python -m envs.runner validate --family sysadmin --family docker
python -m envs.runner validate --family k8s --context colima
```

For k8s tasks the toolbox container runs with `--network host` inside the Colima VM, where k3s's API is on 127.0.0.1:6443, matching Colima's kubeconfig. Images the tasks use (`busybox:1.36`) are pulled by the cluster itself.

### kind (on Colima's Docker, Docker Desktop, or Linux)

```bash
kind create cluster --name tb
python -m envs.runner validate --family k8s --backend kind --kind-name tb
```

The three additional dev tasks exercise live NetworkPolicy enforcement (use a policy-capable cluster), ServiceAccount permissions and mounted ConfigMap/Secret data. Each includes a hidden `wrong.sh` negative control. Validation uses a fresh namespace for each of the no-op, every `wrong*.sh`, every `right*.sh` and the reference fix. `leftover-webhook` needs Kubernetes 1.30 or newer and `sidecar-job-never-finishes` 1.29. Kubernetes verifiers return 0 for success, 1 for a rejected state and 2 for infrastructure errors. Keep synthetic fixtures separate from private holdouts.

With `--backend kind` the toolbox joins the `kind` Docker network, uses `kind get kubeconfig --internal`, and the runner `kind load`s each task's images, so pods never need registry access.

### k3s on Linux

```bash
curl -sfL https://get.k3s.io | sh -
sudo cp /etc/rancher/k3s/k3s.yaml ~/.kube/k3s.yaml && sudo chown $USER ~/.kube/k3s.yaml
python -m envs.runner validate --family k8s --kubeconfig ~/.kube/k3s.yaml
```

**Use a throwaway cluster.** The agent's shell gets whatever permissions the kubeconfig has. Each attempt runs in its own namespace, `tb-<task>-<random>`, which is deleted afterwards, but nothing stops a model from touching other namespaces.

### Cloud, cheapest path

The environments are tiny (busybox images, Python one-file apps), so model calls are where the money goes. The cheapest setup is to run the sandboxes on your laptop or on Colab and send model calls to Tinker or another hosted endpoint. If you want a remote box, any 4 vCPU / 8 GB Linux VM with Docker and k3s runs all four families. Use `--workers N` for parallel attempts. No cloud resources are created by anything in this repo.

## Generating traces

Always dry-run first. It prints the plan and an estimate, and makes no calls:

```bash
python -m traces.generate --family swe --provider tinker-oai --model Qwen/Qwen3-8B --n 2 --dry-run
```

Then run with a hard cap (default `--max-usd 3`). The run refuses to start if the estimate is over the cap (unless you pass `--allow-partial`). During the run, no new step or trajectory starts once the estimated spend would cross it:

```bash
export TINKER_API_KEY=...            # read from the environment only; never written to traces
python -m traces.generate --family swe --family sysadmin --provider tinker-oai \
  --model deepseek-ai/DeepSeek-V4.1-Flash --n 2 --max-usd 3 --out traces/out/teacher-v1
python -m traces.generate --family k8s --context colima --provider tinker-oai --model ... --out traces/out/k8s-v1
python -m traces.filter traces/out/teacher-v1
```

To keep traces in the private Drive folder (`My Drive/demo-traces`), pass `--store-root /path/to/demo-traces` instead of `--out`. Runs then land in `<family>/<source>/<model>/<run-id>/` with a `manifest.json`, every run is listed in `INDEX.jsonl`, and `python -m traces.filter <run-dir>` writes `sft.jsonl.gz` next to the raw file. Files are gzip by default (`--compress zstd|none`), and keys and tokens are redacted before writing. [`traces/STORAGE.md`](../traces/STORAGE.md) describes the format and how another assistant can read it with plain Python.

Providers:

- `tinker-oai`: Tinker's OpenAI-compatible endpoint (beta). It sends native `tools` first and falls back to Qwen-style `<tool_call>` text if the endpoint rejects them. Override the URL with `TINKER_OAI_BASE_URL` or `--base-url`.
- `tinker`: Tinker's native SDK (`pip install tinker tinker-cookbook`). It records **token ids and sampler logprobs** per turn, which is what RL needs (`filter --rl` writes them to `rl.jsonl.gz`). Use `--source rollout` and `--temperature 0.8` to match the GRPO config.
- `openai-compatible`: any endpoint, such as Baseten, OpenRouter, vLLM or a hosted teacher, with `--base-url` and `--api-key-env`.
- `scripted-oracle`: replays each task's reference fix through the same loop. It's for testing the pipeline at $0; those traces are never kept for SFT.

For k8s tasks the generator runs `kmon` before the agent starts and puts its summary in the prompt as a monitoring alert (`--no-monitor-in-prompt` to turn that off). It runs kmon again after the agent stops. Both snapshots are saved in `monitor[]`, with `expected_signals_hit/missed` so you can grade the monitor and its summarizer. `--summarizer same` has the model under test write the summary, at extra cost under the same cap.

### What the SFT filter keeps

Only trajectories where the verifier passed, the agent stopped on its own (`stop_reason == "completed"`), the source is a teacher (or `--include-rollouts` for rejection sampling), no tool call was blocked by the guard, length is within limits, and the transcript isn't a duplicate. `filter_report.json` gives drop reasons and pass rate per task and family. `sft.jsonl.gz` rows are `{"messages", "tools", "meta"}` in OpenAI chat format with pi's tool schemas.

## Cost per 100 traces (estimate)

These are Tinker list prices (USD per 1M tokens, as of 2026-10-19, read 2026-11-22). They assume 15 steps per trajectory with about 8,000 prompt tokens resent per step and 350 completion tokens, with no prefix-cache discount, so real runs with caching should cost less. Steps vary a lot by task and model, so treat these as upper-end planning numbers and calibrate with a 2-task run.

| model | prompt / completion per 1M | per 100 trajectories |
|---|---|---|
| Qwen/Qwen3-8B (cheapest Qwen) | $0.195 / $0.60 | ~$2.66 |
| Qwen/Qwen3.6-35B-A3B | $0.45 / $1.335 | ~$6.10 |
| deepseek-ai/DeepSeek-V4.1-Flash | $0.60 / $3.60 | ~$9.09 |
| Qwen/Qwen3.8-27B (the policy) | $0.6975 / $5.595 | ~$11.31 |
| Qwen/Qwen3.5-397B-A17B | $1.65 / $7.50 | ~$23.74 |
| moonshotai/Kimi-K3.1-Pro | $6.00 / $25.00 | ~$85.12 |

Only passing traces become SFT data, so the cost per kept trace is this figure divided by the teacher's pass rate. `python -m traces.generate ... --dry-run` prints the same calculation for any model in `traces/prices.json` (`--price-in/--price-out` for others).

## What was and wasn't tested (in the cloud sandbox this was built in)

- **Tested:** all 5 sysadmin and 5 Docker/OCI tasks validate (reference fix passes, no-op fails) in Docker and docker-in-docker. All 8 SWE tasks validate in local mode. kmon, the clients (against a mock OpenAI endpoint, native and text tool protocols), the spend cap, the guard and the filter have offline tests (`pytest tests/test_traces_pipeline.py`). A scripted-oracle end-to-end run of generate → verify → filter passes on sysadmin, SWE and Docker.
- **Partly tested:** the original 6 k8s tasks. The sandbox couldn't run pods (kind, k3s in Docker and k3s on the host all failed with a nested-container runtime error), so setup scripts and reference fixes were applied against a k3s API server and kmon was run against it, but no pod ever started. The first real run on Colima or kind is their first full validation; run `validate --family k8s` before generating.
- **Not tested:** any call to Tinker or another paid endpoint (no keys were used), the `tinker` SDK client, SWE tasks under Docker (pip couldn't reach PyPI from a Docker build there), the toolbox's host-network mode on Colima, and the `tb-sysadmin` image build (tests used the bare `python:3.12-slim` image, which every sysadmin task's fix and verifier works without).

## Safety notes

- Keys come only from environment variables (`TINKER_API_KEY`, `--api-key-env`). They are stripped from the agent's shell in local mode and never written to traces.
- Docker/OCI tasks run a **privileged** docker-in-docker container. That's needed for a nested daemon, but it's not a security boundary against a hostile model. Run on a machine you don't mind resetting.
- Local mode (`--backend local`) rewrites `/app` and runs agent commands directly on the machine. It refuses to run unless it detects Colab or `TB_ALLOW_LOCAL=1` is set.
- The repo's safeagents guard screens every tool call (hidden tests, verifier output, task files, `/proc/*/environ`, `git fetch`).
