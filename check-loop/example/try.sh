#!/usr/bin/env bash
# One try of the example task with a real model:  try.sh --provider NAME --model ID
# WARNING: the model runs shell commands on this machine, as you. Use a throwaway VM or container.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
cluster
new_loop_task
code=0
run_loop "$@" || code=$?
echo "exit code $code (0 passed, 3 not fixed, 4 not checked, 5 check broken)"
echo "Delete the cluster when you are done: kind delete cluster --name $CLUSTER"
exit "$code"
