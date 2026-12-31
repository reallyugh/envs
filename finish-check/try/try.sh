#!/usr/bin/env bash
# One try of the example task:  try.sh stock|check [pi options, e.g. --provider NAME --model ID]
# WARNING: the model runs shell commands on this machine, as you. Use a throwaway VM or container.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
mode=${1:-}
case $mode in stock) extra=() ;; check) extra=(-e "$HERE/../finish_check.ts") ;; *) echo "usage: try.sh stock|check [pi options]"; exit 2 ;; esac
shift
cluster
new_task
task=$(sed "s/\$NS/$NS/g" "$HERE/instruction.md")
# -ne -ns -nc: none of your own extensions, skills or AGENTS.md files, so the two modes differ only in the finish check.
(cd "$WORK" && KUBECONFIG=$MODEL_KUBECONFIG pi -ne -ns -nc ${extra[@]+"${extra[@]}"} "$@" --print "$task" </dev/null) || echo "pi ended with an error"
echo "--- check ($mode)"
KUBECONFIG=$ADMIN bash "$HERE/check.sh" "$NS" || true
echo "Delete the cluster when you are done: kind delete cluster --name $CLUSTER"
