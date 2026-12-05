# Runpod Qwen3.5-9B training handoff

Updated December 5, 2026. This document records the interactive setup and user-supplied terminal evidence. Full GPU training validation remains pending.

## Goal and current status

Run the existing phased Pi rollout and BF16 LoRA GRPO recipe on Qwen/Qwen3.5-9B using one RTX PRO 6000 Blackwell Server Edition. Retain the existing 9B baseline for comparison. First complete one round, inspect trained turns and adapter artifacts, then resume toward three total rounds.

The API baseline records 45.8 overall and 41.7 test across eight coding tasks with three attempts each. A local pre-training baseline with matching decoding and harness settings is still needed for a controlled before/after comparison. The current training config includes all eight tasks, including the existing test tasks. Once used for training, those tasks cannot serve as a held-out evaluation of the trained adapter. Establish a separate held-out task set before claiming generalization.

The first end-to-end training run has not been verified.

## Pod and storage

| Component | Observed value |
|---|---|
| GPU | NVIDIA RTX PRO 6000 Blackwell Server Edition |
| GPU memory | 97,887 MiB reported by nvidia-smi |
| MIG | Disabled |
| Host driver | 595.112.07 |
| Driver-reported CUDA compatibility | 13.2 |
| Template image | runpod/pytorch:2.2.0-cu1320-torch2150-ubuntu2404 |
| Python | 3.12.3 |
| Template PyTorch | 2.15.0+cu132 |
| CPU quota | 1,530,000 / 100,000 = 15.3 CPU equivalents |
| Memory cgroup limit | 214,999,998,464 bytes, approximately 200.2 GiB |
| Memory usage at observation | 15,363,235,840 bytes, approximately 14.3 GiB |
| Container disk | 100 GB, approximately 85 GB available before environment installation |
| Persistent volume mount | /workspace |
| Code checkout | /root/envs, branch envs-dev |
| Python environment | /root/train-venv |
| Environment PyTorch | 2.14.0+cu130 |
| Environment vLLM | 0.34.0 |
| Node.js | 22.23.5 |
| Pi harness | 1.5.2 |

The 128 CPUs and 1.5 TiB printed by nproc/free described host visibility. The cgroup values give the observed quota and limit at the inspected level. The 1 PB filesystem size shown by df for /workspace does not establish the purchased volume allocation.

The template README's PyTorch version differed from the installed version. Use actual interpreter output when diagnosing dependencies.

## Setup decisions

1. Keep Qwen3.5-9B as the experiment target. Switching to 4B requires its own baseline and configuration.
2. Use the existing 96 GB GPU pod after Colab G4/A100 80 GB allocation delays.
3. Use the coding task backend configured as colab_local. It runs on this disposable pod without a Docker daemon. The name does not require Google Colab.
4. Keep code, virtual environments and compilation caches on the container filesystem. Preserve results under /workspace and export them before terminating the pod.
5. The current terminal path does not perform the notebook's automatic Hugging Face uploads. Runpod persistent storage and notebook HF synchronization are separate persistence paths.

Container-local code and environments must be treated as rebuildable. The local task backend runs agent commands with the pod user's filesystem access. The tool guard reduces accidental access but does not establish an OS sandbox. Use a disposable environment with scoped credentials.

## Observed setup trace

These excerpts are transcribed from the setup session. Host identifiers and SSH fingerprints are omitted.

### Startup

```text
Status: Image is up to date for runpod/pytorch:2.2.0-cu1320-torch2150-ubuntu2404
Global volume mounted at /workspace (read-write)
Starting Jupyter Lab...
Jupyter Lab started (pid=122)
Start script(s) finished, Pod is ready to use.
```

### Git on the global volume

```text
git clone --branch envs-dev https://github.com/reallyugh/envs.git
error: chmod on /workspace/envs/.git/config.lock failed: Operation not permitted
fatal: could not set 'core.filemode' to 'false'
```

Cloning into /root/envs succeeded at commit 09b93c7. Creating /workspace/runs/qwen35-9b and touching a test file succeeded. Those observations establish basic file creation, not full filesystem compatibility for checkpoint tools.

### Dependency resolution and installation

A dry run of vllm>=0.22 selected vLLM 0.34.0 and torch 2.14.0. Installation was moved to a separate virtual environment.

```bash
cd /root/envs
python -m venv /root/train-venv
source /root/train-venv/bin/activate
export PIP_CACHE_DIR=/root/.cache/pip
python -m pip install --upgrade pip
python -m pip install "vllm==0.34.0" "peft>=0.15.0" "accelerate>=1.5" -e ".[dev]"
```

Latest user-supplied verification output:

```text
Name: vllm
Version: 0.34.0
Location: /root/train-venv/lib/python3.12/site-packages
Name: torch
Version: 2.14.0
Location: /root/train-venv/lib/python3.12/site-packages
No broken requirements found.
```

Package metadata and dependency checks passed. A subsequent user-supplied check imported vLLM and completed a BF16 CUDA matrix multiplication:

```text
PyTorch: 2.14.0+cu130
vLLM: 0.34.0
GPU: NVIDIA RTX PRO 6000 Blackwell Server Edition
BF16 GPU check passed: (512, 512)
```

This verifies the vLLM import and a synchronized BF16 operation in the virtual environment. vLLM serving, model loading, token/logprob capture and training remain unverified.

## Version discrepancy to resolve

pyproject.toml's train extra currently requires vllm>=0.22,<0.26. The manually installed experiment uses vLLM 0.34.0 with the dev extra and explicit training dependencies. Installing .[train] later can change this environment.

The 0.34.0 environment is experimental until the serving flags, token/logprob capture and LoRA reload have been exercised. No compatibility claim or change to the supported train-extra range is made here. Record the successful versions before deciding which range to support.

## Verification commands

The dependency check, vLLM import and BF16 GPU operation below passed in the pod. These commands are retained for reproduction after rebuilding the environment.

```bash
source /root/train-venv/bin/activate
cd /root/envs
python -m pip check
python - <<'PY'
import torch
import vllm
print("PyTorch", torch.__version__)
print("CUDA build", torch.version.cuda)
print("vLLM", vllm.__version__)
print("GPU", torch.cuda.get_device_name(0))
x = torch.randn(512, 512, device="cuda", dtype=torch.bfloat16)
y = x @ x
torch.cuda.synchronize()
print("BF16 matrix multiply passed", tuple(y.shape))
PY
```

Node.js 22.23.5 and Pi 1.5.2 were installed successfully. Both task validation commands below passed. The commands are retained for reproduction.

```bash
apt-get update
apt-get install -y curl ca-certificates tmux
curl -fsSL https://deb.nodesource.com/setup_22.x | bash -
apt-get install -y nodejs
npm install -g --ignore-scripts @earendil-works/pi-coding-agent@1.5.2
node --version
pi --version
python scripts/validate_envs.py --tasks-dir tasks --backend local
python scripts/validate_envs.py --tasks-dir envs/tasks/swe --backend local
```

User-confirmed validation results:

| Task root | Tasks | Result for every task |
|---|---|---|
| tasks/ | 4 | PASS, oracle=1.0, noop=0.0, canary=0.0, replay=1.0 |
| envs/tasks/swe/ | 4 | PASS, oracle=1.0, noop=0.0, canary=0.0, replay=1.0 |

The next action is the first-round launch below. It has not yet run. On a rebuilt environment, stop at any failed verification and capture its error before launching the full round.

## First round and trace collection

Launch in tmux so a terminal disconnect does not end the foreground shell.

```bash
tmux new -s train
source /root/train-venv/bin/activate
cd /root/envs
export HF_HOME=/root/.cache/huggingface
mkdir -p /workspace/runs/qwen35-9b
set -o pipefail
python -m pip freeze > /workspace/runs/qwen35-9b/packages.txt
git rev-parse HEAD > /workspace/runs/qwen35-9b/code-commit.txt
cp configs/colab_qwen35_9b.yaml /workspace/runs/qwen35-9b/recipe.yaml
python -u scripts/coevolve_loop.py \
  --config configs/colab_qwen35_9b.yaml \
  --work-dir /workspace/runs/qwen35-9b \
  --rounds 1 \
  2>&1 | tee /workspace/runs/qwen35-9b/round1-console.log
```

Detach with Ctrl+B, then D. Reattach with tmux attach -t train. Closing the browser does not stop GPU billing.

Expected artifacts from the driver and trainer, subject to successful execution:

| Relative path under the work directory | Purpose |
|---|---|
| round_00/vllm.log | Server startup, compatibility and runtime diagnostics |
| round_00/traces.jsonl | Rollout records with tool/reward information and captured token IDs/logprobs |
| round_00/train_metrics.json | Trained groups, turns, loss and filtering metrics |
| round_00/lora_modules.json | Actual adapter attachment report |
| round_00/adapter/ | Saved LoRA adapter and tokenizer files |
| coevolution_state.json | Completed round and adapter resume state |
| metrics.csv, metrics.md | Round summaries |
| packages.txt, code-commit.txt, recipe.yaml | Environment and recipe provenance |
| round1-console.log | Console trace for the first attempted round |

Do not commit raw runtime traces automatically. Review them for credentials, prompts, filesystem content and other private data before publication. Preserve failed runs for diagnosis. No GPU rollout or training traces have been produced or inspected in this setup session yet.

Verify nonzero trained turns and the saved adapter before increasing --rounds to 3 with the same work directory. That requests three total rounds, resuming from saved completed-round state. Interrupted rounds may rerun their rollouts. Ensure checkpoint writes work on /workspace before relying on it for recovery.

## Evidence still pending

- Successful vLLM startup with this recipe on Blackwell.
- Captured rollout tokens/logprobs accepted by training.
- Nonzero training update, adapter save and subsequent reload.
- Matching local pre/post evaluations on a separate held-out set.
- Verified checkpoint export or Hugging Face synchronization from this pod.
