# envs: test and improve AI agents on infra and SecOps work

Coding agents often say "done" when the problem is still there. This repo has small, checkable infra and SecOps tasks to catch that
(Kubernetes, Docker, Linux, dependency and pipeline fixes), and tools to score agents on them and train models on the results.

## Start here: the finish check

An agent fixes the YAML file, never applies it, and reports success. The cluster is as broken as before.
[`finish-check/`](finish-check/README.md) is a 26-line extension for the [Pi](https://www.npmjs.com/package/@earendil-works/pi-coding-agent)
coding agent. The first time the model says it is done, it is asked once to look at the live cluster and fix what is missing.

Tries solved on four Kubernetes practice tasks, 12 tries each, graded by code on a real cluster:

| Model (stock, not fine-tuned) | Without the check | With the check |
|---|---|---|
| Qwen3.5-9B | 15 of 48 | 47 of 48 |
| Qwen3.6-35B-A3B (FP8) | 24 of 48 | 47 of 48 |

**Limits:** only four tasks, the message was written after seeing this failure, and it costs about 1.6 to 2 times the model turns.
A repeat on tasks it was not tuned on is still to be done.
[Full numbers and limits](finish-check/README.md#what-we-measured) · [Try it on kind](finish-check/README.md#try-it-on-kind)

## Six broken clusters to try

Each task starts with something broken in a real cluster. You or an agent repair it, then a script checks the cluster itself. What the
agent says does not count.

| Task | What is broken | The tempting wrong fix |
|---|---|---|
| `merged-not-deployed` | The file has the new price list, the cluster still serves last year's. | Restart the pods. They come back with the old version. |
| `config-not-picked-up` | An upload limit must go up, and running pods read it only when they start. | Change the setting and stop there. |
| `leftover-webhook` | A removed add-on left a rule behind that blocks every new pod. | Remove all the rules, the good one too. |
| `sidecar-job-never-finishes` | A job wrote its report, but its log helper never stops, so the job never ends. | Throw the log helper out. |
| `job-keeps-old-host` | A copy job points at the old database, and neither the job nor its settings can be edited. | Swap the shared settings. The app that must stay on the old database moves too. |
| `fix-keeps-reverting` | A fix is undone every few minutes, because a sync writes the old value back. | Make the same fix again. |

You need Docker, [kind](https://kind.sigs.k8s.io) and Python 3.12. This gives you a broken cluster and a shell. Fix it, leave with `exit`, and
the check runs:

```bash
kind create cluster --name tb
python -m envs.runner shell k8s/merged-not-deployed --backend kind --kind-name tb
kind delete cluster --name tb
```

**What a pass means:** the script found the problem gone in the live cluster, and, where it restarts the pods, still gone after that. It does
not mean that the repair is the best one. To see that the checks work, without any model, use `python -m envs.runner validate --family k8s --backend kind`:
doing nothing and every tempting wrong fix must be rejected, every right fix accepted. CI does the same for each change to a task.

These tasks are public, so treat scores on them as a demo, not proof.

## What is in this repo

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/reallyugh/envs/blob/main/notebooks/colab_qwen38_27b_pi_coevolve.ipynb)

Sandboxed tasks that a coding agent can be run, scored and trained against, plus the pieces
around them: a trace pipeline for SFT data, a scored evaluation runner, and GRPO training paths
(local vLLM + QLoRA, or Tinker's hosted LoRA training). The training design follows Hugging
Face's [Harness Adapters at Scale](https://huggingface.co/blog/harness-adapters-at-scale) recipe:
the agent harness (Earendil's minimal `pi`) runs unmodified and the trainer learns from what it
actually did.

| Path | What it is |
|---|---|
| `finish-check/` | The Pi extension above, with an example task and tests that need no model. See [finish-check/README.md](finish-check/README.md). |
| `envs/` | 57 tasks (5 sysadmin, 5 Docker/OCI, 15 live Kubernetes, 10 offline Kubernetes, 8 Kubernetes/ops code, 9 DevSecOps, 1 ops, 4 coding) with hidden verifiers and reference fixes; Docker, docker-in-docker, Kubernetes and Docker-free sandboxes; a cluster monitor for the k8s tasks. See [envs/README.md](envs/README.md). |
| `tasks/` | 4 more coding tasks in Harbor format (buggy repo + hidden `tests/test.sh`). |
| `evals/` | Scored runs: fixed dev/test split, oracle and no-op baselines, reasoning-effort settings, served-model checks, resumable runs with a spend cap, reports. See [evals/README.md](evals/README.md). |
| `traces/` | Agent loop, Tinker/OpenAI-compatible clients, trajectory schema, SFT filter, redacted trace storage. See [traces/README.md](traces/README.md). |
| `src/pi_coevolve/`, `scripts/` | GRPO/QLoRA training (TRL, vLLM) and the Tinker port; design in [SPEC.md](SPEC.md). |
| `safeagents/` | Guard that screens the agent's tool calls (no reading hidden tests, reward files or secrets). |
| `viewer/` | Step-by-step HTML, images and videos of agent runs. See [viewer/README.md](viewer/README.md). |

**RL recipe:** [docs/RL_RECIPE.md](docs/RL_RECIPE.md) describes SFT followed by GRPO in plain terms, what this repository
still lacks for it, and why it is still unproven.

## Status

- **Tasks:** every sysadmin, Docker and coding task validates (the reference fix passes, doing
  nothing fails). The live Kubernetes tasks are validated on a
  kind cluster in CI ([live-kind.yml](.github/workflows/live-kind.yml)).
- **Evals (coding tasks, 3 attempts each, dev + test):** [evals/results](evals/results/INDEX.md)

  | run | mean | test | dev | cost |
  |---|---|---|---|---|
  | reference fix (oracle) | 100.0 | 100.0 | 100.0 | – |
  | do nothing (null) | 0.0 | 0.0 | 0.0 | – |
  | DeepSeek V4.1 Flash (1017), medium effort, via OpenRouter | 83.3 | 83.3 | 83.3 | $0.018 for 24 attempts |

  All four failures are consistent, not random: twice on `repo_cli.log-window` (blank and
  malformed lines are counted differently from the spec) and twice on
  `repo_stream.chunked-parser` (the decoder waits for the trailing CRLF instead of emitting the
  chunk's bytes as soon as they arrive). In every failure the model ended in 5–6 steps and
  reported the fix as verified without exercising that edge case.
- **No published results yet:** the sysadmin, Docker and Kubernetes tasks in this repo's own evaluation runner,
  Tinker runs, and training. The finish check numbers above come from a separate setup, described in its README.
- 257 offline tests are collected and run in CI.

---

## Architecture Overview

Instead of re-implementing the agent loop inside the trainer, **Earendil's minimal `pi` harness (`@earendil-works/pi-coding-agent@1.5.2`) runs unmodified** against tasks in [Harbor](https://github.com/harbor-framework/harbor)'s folder format, while a transparent capture + `safeagents` proxy records the exact engine `prompt_token_ids`, `completion_token_ids`, and `processed_logprobs` from vLLM:

```text
Harbor Task (tasks/<repo>.<slug>/)
  │  instruction.md + buggy repo + hidden tests/test.sh
  ▼
Earendil Pi Harness (pi 1.5.2, api="openai-completions")
  │  read · bash · edit · write
  ▼
Capture Proxy + SafeAgents Guard (safeagents/pi_rl_guard.py)
  │  1. Screens every tool call (blocks /tests, /logs/verifier/reward.txt, secrets, git fetch)
  │  2. Records exact vLLM prompt_token_ids + completion_token_ids + processed_logprobs
  ▼
vLLM Policy (Qwen/Qwen3.8-27B + LoRA r=32 alpha=64, thinking=OFF, temp=0.8)
  ▼
Hidden Verifier (tests/test.sh -> reward.txt) + 0.1 Tool-Efficiency Bonus
  ▼
Coevolution GRPO Update
  ├── Google Colab (1×GPU): Phased vLLM -> unload -> 4-bit NF4 QLoRA GRPO -> Google Drive sync
  └── GCP / HF Jobs (2×GPU): Live TRL HarnessAsyncGRPOTrainer (GPU 0 vLLM, GPU 1 Trainer)
```

---

## Hosted RL on Tinker: Inkling 2 Mini (primary target)

RL runs on Tinker's hosted LoRA training and sampling, so no GPU, vLLM or Colab runtime is needed.
The driver runs on any machine with Docker, and Qwen3.8-27B on the local path stays as the baseline.
See `SPEC.md` for the design.

```bash
pip install -e ".[tinker,dev]"          # tml-renderers needs PyTorch 2.11 or newer
export TINKER_API_KEY=...               # driver only; rollout containers never see it

# 1. Free: list Tinker's Inkling models, confirm the model ID in the config, render offline.
python scripts/tinker_preflight.py --config configs/hosted_tinker_inkling2_mini.yaml
#    Optional, still token-free: confirm Tinker accepts a LoRA training client on that model.
python scripts/tinker_preflight.py --check-lora

# 2. Small paid check (SPEC.md 4.3): sampled vs re-scored logprobs on the MoE + looped layers.
python scripts/check_logprob_agreement.py --confirm

# 3. RL rounds, stopped before backend.spend_cap_usd.
python scripts/hosted_rl_loop.py --config configs/hosted_tinker_inkling2_mini.yaml
```

The Colab path below is eval-only for Inkling models: `scripts/train_colab_qlora_grpo.py` refuses
them, because bitsandbytes QLoRA can't train Inkling's NVFP4/MXFP8 experts.

The diagram above is the Colab path, which uses the Harbor folder format but imports neither Harbor nor OpenEnv. The 2×GPU path is different (see [below](#upgrade-path-gcp-free-credits-2gpu-live-asyncgrpo)).

## Quickstart on Google Colab (Zero AWS/GCP Spend)

1. Open [`notebooks/colab_qwen38_27b_pi_coevolve.ipynb`](notebooks/colab_qwen38_27b_pi_coevolve.ipynb) directly in Google Colab.
2. Pick a GPU runtime:
   - **Free T4 (16 GB) / L4 (24 GB)**: auto-selects [`configs/colab_t4_smoke.yaml`](configs/colab_t4_smoke.yaml) (`Qwen/Qwen3.5-2B`) to verify the full Pi + CaptureProxy + SafeAgents + QLoRA GRPO coevolution loop at \$0 cost.
   - **Colab Pro A100 (40/80 GB) / H100 (80 GB)**: auto-selects [`configs/colab_single_gpu.yaml`](configs/colab_single_gpu.yaml) (`Qwen/Qwen3.8-27B`, 4-bit NF4 QLoRA, phased vLLM ↔ Trainer so VRAM never OOMs).
3. Run the cells to:
   - Mount Google Drive (`/content/drive/MyDrive/qwen38-pi-coevolve`) so checkpoints and `coevolution_state.json` survive disconnects.
   - Install Node.js 22 + `@earendil-works/pi-coding-agent@1.5.2`.
   - Validate all Harbor tasks locally without Docker (`python scripts/validate_envs.py --tasks-dir tasks --backend local`).
   - Run multi-round coevolution (`python scripts/coevolve_loop.py`).

### Why No Docker Is Needed in Colab

Google Colab VMs do not run a Docker daemon. Each Harbor task in `tasks/` supports both:
- **Standard Harbor Docker paths** (`/app`, `/tests`, `/logs/verifier/reward.txt`), and
- **Colab Docker-free local isolation** (`APP_DIR`, `TESTS_DIR`, `VERIFIER_LOG_DIR`) via `src/pi_coevolve/colab_sandbox.py`, staging each rollout in a fresh temporary git repo with an isolated `~/.pi/agent/models.json`.

---

## Included Harbor RL Environments (`tasks/`)

Named `<repo_family>.<task_slug>` to match the family-interleaved data mixture strategy:

| Task | Skill Family | Bugs Tested |
|---|---|---|
| `tasks/repo_stream.chunked-parser` | HTTP streaming | RFC 9112 chunk extensions, split CRLF boundaries, trailer headers |
| `tasks/repo_fs.atomic-journal` | Filesystem / WAL | CRC32 validation, truncated tail recovery, delete ops, atomic `os.replace` compaction |
| `tasks/repo_codec.canonical-json` | Serialization | Recursive UTF-8 key sort, NaN/Inf rejection, `-0.0` / integral float normalization |
| `tasks/repo_cli.log-window` | Multi-file CLI | Sliding-window watermark eviction, malformed JSONL accounting, alert exit codes |

Validate all tasks locally (Colab) or inside Docker:

```bash
# Docker-free (Google Colab):
python scripts/validate_envs.py --tasks-dir tasks --backend local

# Full Docker isolation (local machine / GCP VM):
python scripts/validate_envs.py --tasks-dir tasks --backend docker
```

Every task passes 4 checks modelled on [OpenEnv](https://github.com/openenv/OpenEnv)'s `openenv validate`. They are this repo's own code (`src/pi_coevolve/validation.py`); `openenv validate` itself (1.2.0) fails these tasks because they have no `validation/openenv.json`, so `validate_envs.py --openenv-sandbox` does not work yet.
- `semantic.oracle_max` (`solution/solve.sh` -> `1.0`)
- `semantic.floor_gap` (noop -> `0.0`)
- `semantic.canary_floor` (known-wrong edit -> `0.0`)
- `runtime.episode_determinism` (replay oracle -> `1.0`)

Add more tasks from any GitHub repository using **Repo2RLEnv**:

```bash
./scripts/generate_tasks_repo2rlenv.sh pallets/click 5 pr_diff
```

---

## Upgrade Path: GCP Free Credits (2×GPU Live AsyncGRPO)

**This path has not been run.** It is written against TRL's [`examples/async_grpo_harbor`](https://github.com/huggingface/trl/tree/main/examples/async_grpo_harbor) and differs from the Colab path:

- It trains a new LoRA adapter; there is no option to resume from a Colab adapter.
- Rollouts go through OpenEnv's capture proxy and pi wrapper, which installs the latest pi (not the pinned 1.5.2). The `safeagents` guard is not in this path.
- `HarborSessionFactory` is not in the `openenv` package on PyPI. It needs a source checkout of OpenEnv on `PYTHONPATH`, matching the installed version.

```bash
pip install -e ".[harbor,train]"

# harbor_env (HarborSessionFactory) ships only in the OpenEnv source tree
git clone --depth 1 --branch "v$(python -c 'from importlib.metadata import version; print(version("openenv"))')" https://github.com/openenv/OpenEnv.git ../OpenEnv
export PYTHONPATH="$PWD/../OpenEnv/envs${PYTHONPATH:+:$PYTHONPATH}"
# CPU check: stop here if this fails; the launcher starts vLLM on the GPU before the trainer imports it
python -c 'from harbor_env.harness import HarborSessionFactory'

# Optional: build pre-baked Pi 1.5.2 base image
docker build -f docker/Dockerfile.pi-base -t pi-rl-base:1.5.2 .

# Validate tasks in Docker
python scripts/validate_envs.py --tasks-dir tasks --backend docker

# Launch GPU 0 (vLLM) + GPU 1 (TRL HarnessAsyncGRPOTrainer) + CPU (openenv harbor serve)
python scripts/launch_hf_job.py \
  --model Qwen/Qwen3.8-27B \
  --split tasks \
  --harness pi \
  --sandbox docker \
  --expose direct \
  --max-steps 200 \
  --learning-rate 2e-5 \
  --lora-r 32 --lora-alpha 64
```

---

## Serving Your Trained Adapter with Pi & Merging

Serve any checkpoint (or Hugging Face's released `harness-hub/Qwen3.8-27B-pi-adapted`) with the exact required vLLM flags (`--mamba-cache-mode align`, `--enable-thinking false`, `api: "openai-completions"`):

```bash
./scripts/serve_pi_vllm.sh runs/colab_coevolve/round_02/adapter 8000
pi --provider local --model qwen3.8-pi --print "Find and fix the failing tests."
```

Merge a LoRA checkpoint into standalone BF16 weights or combine orthogonal harness adapters (Pi + OpenCode + Hermes at weight `0.5` with `combination_type="cat"`):

```python
from pi_coevolve.merge import merge_adapter_into_base, merge_super_adapter

merge_adapter_into_base("Qwen/Qwen3.8-27B", "runs/colab_coevolve/round_02/adapter", "Qwen3.8-27B-pi-merged")
```

---

## Running Unit & Integration Tests

```bash
pip install -e ".[dev]"
pytest -q
```
---

## Credits

This project follows Hugging Face's [**Harness Adapters at Scale**](https://huggingface.co/blog/harness-adapters-at-scale) recipe and builds on these open-source projects:

- **[Hugging Face](https://huggingface.co/blog/harness-adapters-at-scale)**: the overall approach of training a model against an unmodified agent harness, and the released `harness-hub/Qwen3.8-27B-pi-adapted` adapter used as a reference point.
- **Earendil's minimal `pi` harness** (`@earendil-works/pi-coding-agent`): the coding agent. It is installed as a dependency and runs unmodified.
- **[Harbor](https://github.com/harbor-framework/harbor) / [OpenEnv](https://github.com/openenv/OpenEnv)**: the task format (`instruction.md`, environment, hidden `tests/test.sh`, reward file) and validation conventions.
- **[TRL](https://github.com/huggingface/trl)**: `HarnessAsyncGRPOTrainer` for the 2×GPU path, plus GRPO training with [PEFT](https://github.com/huggingface/peft) (LoRA/QLoRA).
- **[vLLM](https://github.com/vllm-project/vllm)**: policy serving and the token/logprob capture.
- **[Qwen](https://huggingface.co/Qwen)** models.

What this repository adds on top: the ops task environments and sandboxes in `envs/`, the evaluation runner in `evals/`, the trace pipeline in `traces/`, the Tinker port, the phased single-GPU Colab path (vLLM ↔ 4-bit QLoRA GRPO), the capture proxy and `safeagents` guard, the Docker-free task backend, the coevolution loop and task qualification scripts, the trace viewer, and the coding tasks in `tasks/` and `envs/tasks/swe/`.

None of these projects or organizations endorse or maintain this repository.
