# envs: agent environments, evals and RL post-training plumbing

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/reallyugh/envs/blob/main/notebooks/colab_qwen38_27b_pi_coevolve.ipynb)

Sandboxed tasks that a coding agent can be run, scored and trained against, plus the pieces
around them: a trace pipeline for SFT data, a scored evaluation runner, and GRPO training paths
(local vLLM + QLoRA, or Tinker's hosted LoRA training). The training design follows Hugging
Face's [Harness Adapters at Scale](https://huggingface.co/blog/harness-adapters-at-scale) recipe:
the agent harness (Earendil's minimal `pi`) runs unmodified and the trainer learns from what it
actually did.

| Path | What it is |
|---|---|
| `envs/` | 20 ops tasks (5 sysadmin, 5 Docker/OCI, 6 Kubernetes, 4 coding) with hidden verifiers and reference fixes; Docker, docker-in-docker, Kubernetes and Docker-free sandboxes; a cluster monitor for the k8s tasks. See [envs/README.md](envs/README.md). |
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
  nothing fails). The 6 Kubernetes tasks were checked against a k3s API server, but no pod started
  in the sandbox they were built in.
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
- **Not run yet:** the sysadmin, Docker and Kubernetes tasks against a model (they need Docker),
  any Tinker call, and any training.
- 76 offline tests pass (2 need optional extras and are skipped).

---

## Architecture Overview

Instead of re-implementing the agent loop inside the trainer, **Earendil's minimal `pi` harness (`@earendil-works/pi-coding-agent@1.5.2`) runs unmodified** against real Harbor tasks, while a transparent capture + `safeagents` proxy records the exact engine `prompt_token_ids`, `completion_token_ids`, and `processed_logprobs` from vLLM:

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
  ├── Google Colab (1×GPU): Phased vLLM -> unload -> LoRA GRPO (BF16 at 9B, 4-bit at 27B) -> push to a private HF repo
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

## GRPO on Google Colab (Qwen3.5-9B by default)

**Not run end to end yet.** Expect the first session to need debugging.

1. Open [`notebooks/colab_qwen38_27b_pi_coevolve.ipynb`](notebooks/colab_qwen38_27b_pi_coevolve.ipynb) in Colab and pick a GPU:
   - **A100 80GB / H100 80GB**: [`configs/colab_qwen35_9b.yaml`](configs/colab_qwen35_9b.yaml), `Qwen/Qwen3.5-9B` in BF16 with LoRA r=32/alpha=64 on q/k/v/o/gate/up/down (the settings of the released `harness-hub/Qwen3.8-27B-pi-adapted` adapter). The 8 coding tasks × 4 rollouts per round, 3 rounds.
   - **T4 / L4**: [`configs/colab_t4_smoke.yaml`](configs/colab_t4_smoke.yaml), `Qwen/Qwen3.5-2B`, a cheap smoke test of the loop.
   - Qwen3.8-27B ([`configs/colab_single_gpu.yaml`](configs/colab_single_gpu.yaml), 4-bit QLoRA) is the next step up. Qwen3.5 and Qwen3.8 are both `model_type: qwen3_5` (hybrid full/linear attention), so they share vLLM flags such as `--mamba-cache-mode align`.
2. **Checkpoints go to a private Hugging Face repo, not Google Drive.** Mounting Drive in Colab exposes your whole My Drive to the agent's shell. Create a private model repo and a fine-grained token with write access to that repo only, add it as the Colab secret `HF_TOKEN`, and set `HF_REPO` in the notebook. After every round the notebook pushes the adapter, `coevolution_state.json`, `metrics.csv` and `metrics.md` ([`src/pi_coevolve/hub_sync.py`](src/pi_coevolve/hub_sync.py)), and it pulls them back first so a disconnected session resumes. The token stays in the notebook's memory: never in an environment variable, a command line or a file.
3. The agent's tool calls are screened for `/content/drive`, stored Hugging Face tokens and `/proc/*/environ|cmdline|mem`, and both the agent and the hidden-test run get an environment without credentials.
4. Each training step writes `round_*/lora_modules.json`, listing which modules LoRA attached to. On these hybrid models the linear-attention layers may have no `q/k/v_proj`, so only the full-attention layers get attention LoRA while every layer's MLP does.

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

Every task passes all 4 semantic checks mirroring `openenv validate`:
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

When you activate GCP free credits (e.g., a 2×H100 / 2×A100 VM with Docker) or Hugging Face Jobs, the exact same `tasks/` and LoRA adapters plug straight into TRL's live `HarnessAsyncGRPOTrainer`:

```bash
pip install -e ".[harbor,train,safeagents]"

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
- **[Harbor](https://github.com/laude-institute/harbor) / [OpenEnv](https://github.com/meta-pytorch/OpenEnv)**: the task format (`instruction.md`, environment, hidden `tests/test.sh`, reward file) and validation conventions.
- **[TRL](https://github.com/huggingface/trl)**: `HarnessAsyncGRPOTrainer` for the 2×GPU path, plus GRPO training with [PEFT](https://github.com/huggingface/peft) (LoRA/QLoRA).
- **[vLLM](https://github.com/vllm-project/vllm)**: policy serving and the token/logprob capture.
- **[Qwen](https://huggingface.co/Qwen)** models.

What this repository adds on top: the ops task environments and sandboxes in `envs/`, the evaluation runner in `evals/`, the trace pipeline in `traces/`, the Tinker port, the phased single-GPU Colab path (vLLM ↔ 4-bit QLoRA GRPO), the capture proxy and `safeagents` guard, the Docker-free task backend, the coevolution loop and task qualification scripts, the trace viewer, and the coding tasks in `tasks/` and `envs/tasks/swe/`.

None of these projects or organizations endorse or maintain this repository.
