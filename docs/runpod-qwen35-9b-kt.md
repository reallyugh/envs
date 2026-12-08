# Runpod Qwen3.5-9B training handoff

Updated December 6, 2026. This document records the interactive setup and user-supplied terminal evidence. Full GPU training validation remains pending.

## Goal and current status

Run the existing phased Pi rollout and BF16 LoRA GRPO recipe on Qwen/Qwen3.5-9B using one RTX PRO 6000 Blackwell Server Edition. Retain the existing 9B baseline for comparison. First complete one round, inspect trained turns and adapter artifacts, then resume toward three total rounds.

The API baseline records 45.8 overall and 41.7 test across eight coding tasks with three attempts each. A local pre-training baseline with matching decoding and harness settings is still needed for a controlled before/after comparison. The current training config includes all eight tasks, including the existing test tasks. Once used for training, those tasks cannot serve as a held-out evaluation of the trained adapter. Establish a separate held-out task set before claiming generalization.

The first round has started. vLLM is serving requests and the first two attempts have completed. Training and adapter persistence remain unverified.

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
| Memory usage at first observation | 15,363,235,840 bytes, approximately 14.3 GiB |
| Memory usage during rollouts | 39.0 GiB of 200.2 GiB |
| User-reported GPU rental rate | $2.60/hour, December 5, 2026 |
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

This verifies the vLLM import and a synchronized BF16 operation in the virtual environment. Subsequent logs establish model loading and successful HTTP serving. Captured token/logprob correctness and training remain unverified.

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

The first-round command below has been launched. On a rebuilt environment, stop at any failed verification and capture its error before launching the full round.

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

Review raw runtime traces for credentials, prompts, filesystem content and other private data before publication. Preserve failed runs for diagnosis. The driver has reported completed GPU rollouts, but the raw traces.jsonl contents have not yet been inspected.

Verify nonzero trained turns and the saved adapter before increasing --rounds to 3 with the same work directory. That requests three total rounds, resuming from saved completed-round state. Interrupted rounds may rerun their rollouts. Ensure checkpoint writes work on /workspace before relying on it for recovery.

## Evidence still pending

- Captured rollout tokens/logprobs accepted by training.
- Nonzero training update, adapter save and subsequent reload.
- Matching local pre/post evaluations on a separate held-out set.
- Verified checkpoint export or Hugging Face synchronization from this pod.

## First-round progress evidence

The active process uses checkout 09b93c7 and the sequential driver it loaded at launch. Pulling a concurrency change into the checkout does not change the running Python process. This round requests eight tasks with four attempts each, for 32 attempts.

Observed vLLM startup excerpts on December 5, 2026:

```text
Loading weights took 2.06 seconds
Using PunicaWrapperGPU.
Model loading took 16.93 GiB memory and 16.983047 seconds
Using FlashInfer for top-p & top-k sampling.
```

The log also warned about casting linear-attention normalization weights from FP32 to BF16 and using default LoRA kernel configurations. The process proceeded to successful serving. This establishes that those messages did not stop startup. It does not validate numerical equivalence with other dtypes or configurations.

User-supplied server logs around 20:30–20:31 UTC showed HTTP 200 responses from /v1/chat/completions, generation throughput of approximately 72–80 tokens/second, one running request, no waiting requests, KV occupancy of 0.3–0.5%, and prefix-cache hit rates rising from approximately 74% to 82%. These are interval averages from the server logger. Prompt throughput of approximately 150–302 tokens/second is an interval average and does not measure peak prefill performance.

A GPU snapshot showed 80,017 MiB allocated out of 97,887 MiB, 100% GPU utilization, and 340 W out of a 600 W power limit. The recipe reserves a vLLM budget of 0.85 of GPU memory. This reservation includes model/runtime/cache allocations. The model itself loaded into 16.93 GiB and the recipe uses BF16 with quantization disabled. The GPU utilization snapshot alone cannot distinguish compilation, warmup and inference.

First two completed rollout summaries:

```text
=== Coevolution Round 1/1 (8 active tasks) ===
[repo_cli.log-window] g=1/4 reward=0.0 shaped=0.0 tools=9 blocked=0
[repo_cli.log-window] g=2/4 reward=0.0 shaped=0.0 tools=16 blocked=0
```

Zero-reward attempts establish verifier failures for those attempts. Mixed rewards within a task group are needed for relative learning signal. These two attempts do not establish the eventual group distribution, complete-round score or successful training.

The intended remaining phases are rollout completion, task scoring/selection, vLLM shutdown, BF16 LoRA training, then adapter/metrics/state persistence. Release of the serving allocation before training is implemented in the driver and has not yet been observed in this session.

## Reproduction helper for an existing pod

[scripts/setup_runpod.sh](../scripts/setup_runpod.sh) captures the Python environment installation, pinned Pi installation, BF16 GPU check and eight task validations. It assumes a disposable existing GPU pod and a container-local checkout. Provision Node.js 22, npm and Python 3.12+ first using the manual commands above.

```bash
cd /root/envs
bash scripts/setup_runpod.sh --help
bash scripts/setup_runpod.sh
```

The helper installs Pi under /root/pi-harness rather than into the global npm prefix, and prints the PATH and environment activation commands to use before launching training. TRAIN_VENV, PI_PREFIX and PYTHON_BIN can override its defaults. It reuses an existing virtual environment and lets pip/npm satisfy the declared packages. It does not provide a full dependency lock. Save packages.txt from a successful run to establish exact resolved versions.

The helper was checked with bash -n and its --help path was executed locally. Its installation and GPU checks have not been run as a script on the pod. The equivalent manual commands and observations above are the current evidence.

This captures software setup for an existing pod. Provider resource provisioning, billing, stop/start operations and secrets remain manual. No Terraform or Runpod resource creation is included. GPU, CPU quota, RAM limit, template and storage layout are recorded in the machine table above.

## Monitoring and persistence

Use a second terminal while the tmux session continues:

```bash
tail -n 30 /workspace/runs/qwen35-9b/round1-console.log
tail -n 30 /workspace/runs/qwen35-9b/round_00/vllm.log
nvidia-smi
cat /sys/fs/cgroup/cpu.max
cat /sys/fs/cgroup/memory.current
cat /sys/fs/cgroup/memory.max
```

The current GPU run has no measured completed-round duration. Per-attempt timeout is 900 seconds. Time estimates discussed during setup are planning estimates, not performance measurements.

The command requests one total round. A successful exit should be followed by inspection of train_metrics.json, lora_modules.json, adapter/ and coevolution_state.json. Only then request three total rounds using the same work directory. Preserve the work directory before terminating or migrating the pod. Local disk caches and environments are rebuildable. A stopped pod releases its GPU allocation and may not immediately reacquire one.

Bounded parallel rollouts were committed on envs-dev at f5166991b1d85dd95994c9c39bd70ca6aeedc877. The driver now honors grpo.max_concurrent_rollouts (4 in the 9B recipe). This source change does not alter the older running process. GPU execution of this concurrency path remains unverified in this handoff. GPU batching can increase aggregate throughput while changing per-request latency and memory use, so record concurrency alongside future timing comparisons.

## Infrastructure baseline and recorded launches

[infra/runpod/profile.json](../infra/runpod/profile.json) records the observed hardware,
software, storage paths and local service ports as machine-readable configuration.
Secure Cloud is the requirement for future provisioning; the historical pod's cloud
classification was not captured. The profile is an inventory and desired setup contract,
not an executable provider resource definition. Volume ID, datacenter, purchased capacity,
image digest and a complete dependency lock remain missing. Do not infer those from df
or substitute guessed values into a provisioning request.

After setup, use [scripts/run_runpod.sh](../scripts/run_runpod.sh) inside tmux:

```bash
cd /root/envs
bash scripts/run_runpod.sh --help
bash scripts/run_runpod.sh 1
# After inspecting the first round's training/checkpoint evidence:
bash scripts/run_runpod.sh 3
```

Each invocation creates a separate launch directory under the work directory, containing
the copied recipe/profile, Git revision, working-tree status, resolved Python packages,
GPU identity, requested total rounds, console log and driver exit code. The driver reads
that copied recipe. Relative task paths still resolve from the repository root.
Keep the checkout clean for reproducibility; working-tree status records changed paths,
not their contents. Runtime records stay outside Git and require review before sharing.

The wrapper checks that /workspace is a mount point. That does not establish the volume's
persistence lifecycle or backup status. It locks the work directory against a second
wrapper launch; it cannot detect a manually started driver or protect different work
directories sharing the GPU and ports. Check tmux and processes before starting.
Interrupted rounds can overwrite their existing trace/server files when rerun. Copy
the entire work directory to an archival location before retrying a failed round.

The shell syntax, help path and rejection of invalid round counts were checked locally.
The wrapper has not run on a GPU pod. No provisioning, paid GPU launch, pod stop or
checkpoint export was performed as part of this commit.

For shutdown, let the round finish if the remaining budget permits, inspect the training
metrics and adapter files, and copy the work directory to independently retained storage.
Verify that copy by listing and reading the checkpoint and state at its destination.
Then stop the pod in the provider console and confirm its displayed stopped state.
Do not terminate or delete the pod/volume based solely on a local path existing.
The wrapper does not stop billing automatically or enforce a dollar budget.

The 9B recipe is BF16 LoRA, with quantization disabled in both phases. Despite the trainer's
QLoRA filename, this particular profile is not a 4-bit QLoRA run. Successful launch or a
saved adapter alone is insufficient to claim learning: inspect accepted groups, nonzero
trained turns, finite loss, adapter attachment and reload, then compare matched
before/after runs. Existing training tasks cannot measure held-out generalization.
