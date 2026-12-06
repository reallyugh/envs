#!/usr/bin/env bash
# Launch on an existing pod after setup_runpod.sh; never provisions resources.
set -euo pipefail
if [[ "${1:-}" == "--help" ]]; then
  cat <<'EOF'
Usage: bash scripts/run_runpod.sh [TOTAL_ROUNDS]
Default: one total round. Resume uses the driver's completed-round state.
Environment: WORK_DIR, RECIPE, TRAIN_VENV, PI_PREFIX.
Run inside tmux. This script does not stop the pod or upload checkpoints.
Do not launch alongside an existing manually started driver.
EOF
  exit 0
fi
[[ $# -le 1 && "${1:-1}" =~ ^[1-9][0-9]*$ ]] || { echo "Expected positive total rounds; use --help" >&2; exit 2; }
rounds="${1:-1}"
repo_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
work_dir="${WORK_DIR:-/workspace/runs/qwen35-9b}"
recipe="${RECIPE:-configs/colab_qwen35_9b.yaml}"
venv_dir="${TRAIN_VENV:-/root/train-venv}"
pi_prefix="${PI_PREFIX:-/root/pi-harness}"
cd "$repo_dir"
[[ -x "$venv_dir/bin/python" && -f "$recipe" ]] || { echo "Run setup first; verify recipe path" >&2; exit 2; }
command -v flock >/dev/null
command -v mountpoint >/dev/null
mountpoint -q /workspace || { echo "/workspace is not a mount point; verify persistent storage" >&2; exit 2; }
export PATH="$venv_dir/bin:$pi_prefix/node_modules/.bin:$PATH"
export HF_HOME="${HF_HOME:-/root/.cache/huggingface}"
command -v pi >/dev/null
mkdir -p "$work_dir"
work_dir="$(cd "$work_dir" && pwd)"
exec 9>"$work_dir/.launch.lock"
flock -n 9 || { echo "Another wrapper holds this work directory" >&2; exit 2; }
record_dir="$(mktemp -d "$work_dir/launch-$(date -u +%Y%m%dT%H%M%SZ)-XXXXXX")"
cp "$recipe" "$record_dir/recipe.yaml"
cp infra/runpod/profile.json "$record_dir/profile.json"
git rev-parse HEAD > "$record_dir/code-commit.txt"
git status --porcelain > "$record_dir/working-tree-status.txt"
"$venv_dir/bin/python" -m pip freeze > "$record_dir/packages.txt"
nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv > "$record_dir/gpu.csv"
printf '%s\n' "$rounds" > "$record_dir/total-rounds.txt"
printf 'Launch provenance: %s\n' "$record_dir"
# Use the recorded recipe so later checkout edits cannot change this invocation.
set +e
"$venv_dir/bin/python" -u scripts/coevolve_loop.py \
  --config "$record_dir/recipe.yaml" --work-dir "$work_dir" --rounds "$rounds" \
  2>&1 | tee "$record_dir/console.log"
run_status=${PIPESTATUS[0]}
set -e
printf '%s\n' "$run_status" > "$record_dir/exit-code.txt"
exit "$run_status"
