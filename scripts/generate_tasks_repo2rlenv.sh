#!/usr/bin/env bash
# Generate additional Harbor RL tasks from any GitHub repository using Hugging Face Repo2RLEnv,
# then validate them into ./tasks for coevolution training.
#
# Usage:
#   ./scripts/generate_tasks_repo2rlenv.sh pallets/click 5 pr_diff
#   ./scripts/generate_tasks_repo2rlenv.sh encode/httpx 5 tasksmith

set -euo pipefail

REPO="${1:-pallets/click}"
LIMIT="${2:-5}"
PIPELINE="${3:-pr_diff}"
OUT_DIR="${4:-tasks}"

if ! command -v repo2rlenv >/dev/null 2>&1; then
  echo "repo2rlenv is not installed. Run: pip install 'repo2rlenv[harbor]'" >&2
  exit 1
fi

echo "Generating up to ${LIMIT} Harbor task(s) from ${REPO} via pipeline=${PIPELINE} -> ${OUT_DIR}"
repo2rlenv generate \
  --repo "${REPO}" \
  --pipeline "${PIPELINE}" \
  --pipeline-opt "limit=${LIMIT}" \
  --out "${OUT_DIR}"

echo "Validating generated tasks ..."
repo2rlenv validate "${OUT_DIR}" --oracle
