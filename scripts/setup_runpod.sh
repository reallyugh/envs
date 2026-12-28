#!/usr/bin/env bash
# Bootstrap the existing disposable GPU pod. Run from a checked-out repository.
set -euo pipefail

if [[ "${1:-}" == "--help" ]]; then
  cat <<'EOF'
Usage: bash scripts/setup_runpod.sh

Requires Python 3.12+, Node.js 22, npm, and an NVIDIA GPU visible to PyTorch.
Creates or reuses TRAIN_VENV (default /root/train-venv), installs the experimental
vLLM 0.34.0 recipe, installs Pi 1.5.2 under PI_PREFIX (default /root/pi-harness),
and checks the GPU and all eight coding tasks. It does not launch training.

Use a container-local checkout and environment. The Runpod global volume used
in the first session rejected Git's permission changes.
EOF
  exit 0
fi
if [[ $# -ne 0 ]]; then
  printf 'Unknown argument. Use --help.\n' >&2
  exit 2
fi

repo_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
venv_dir="${TRAIN_VENV:-/root/train-venv}"
pi_prefix="${PI_PREFIX:-/root/pi-harness}"
python_bin="${PYTHON_BIN:-python}"

"$python_bin" -c 'import sys; assert sys.version_info >= (3, 12), "Python 3.12+ required"'
node -e 'if (process.versions.node.split(".")[0] !== "22") throw Error("Node.js 22 required")'
command -v npm >/dev/null
nvidia-smi --query-gpu=name,memory.total --format=csv

if [[ ! -x "$venv_dir/bin/python" ]]; then
  "$python_bin" -m venv "$venv_dir"
fi
export PIP_CACHE_DIR="${PIP_CACHE_DIR:-/root/.cache/pip}"
export HF_HOME="${HF_HOME:-/root/.cache/huggingface}"
export PATH="$venv_dir/bin:$pi_prefix/node_modules/.bin:$PATH"

"$venv_dir/bin/python" -m pip install --upgrade pip
# Keep the .[train] extra out of this experiment; it currently pins vLLM <0.26.
"$venv_dir/bin/python" -m pip install \
  'vllm==0.34.0' 'peft>=0.15.0' 'accelerate>=1.5' -e "$repo_dir[dev]"
npm install --prefix "$pi_prefix" --ignore-scripts @earendil-works/pi-coding-agent@1.5.2
"$venv_dir/bin/python" -m pip check
"$pi_prefix/node_modules/.bin/pi" --version

"$venv_dir/bin/python" - <<'PY'
import torch
import vllm

print("PyTorch", torch.__version__, "CUDA build", torch.version.cuda)
print("vLLM", vllm.__version__)
print("GPU", torch.cuda.get_device_name(0))
x = torch.randn(512, 512, device="cuda", dtype=torch.bfloat16)
y = x @ x
torch.cuda.synchronize()
print("BF16 matrix multiply passed", tuple(y.shape))
PY

cd "$repo_dir"
"$venv_dir/bin/python" scripts/validate_envs.py --tasks-dir tasks --backend local
"$venv_dir/bin/python" scripts/validate_envs.py --tasks-dir envs/tasks/swe --backend local

printf '\nSetup checks passed. In your training shell, run\n'
printf 'source %q\n' "$venv_dir/bin/activate"
printf 'export PATH=%q:"$PATH"\n' "$pi_prefix/node_modules/.bin"
printf 'export HF_HOME=%q\n' "$HF_HOME"
printf 'cd %q\n' "$repo_dir"
