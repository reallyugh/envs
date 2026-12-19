#!/usr/bin/env bash
# Environment hook for k8s_v1_policy-hardening.privileged-hostaccess: runs once after environment/app/ is copied to $APP_DIR (pi_coevolve.task_setup).
# Nothing to prepare: the workspace is plain files. It only warns early when the pinned toolchain is not installed,
# because without it neither the agent's ./check.sh nor the grader can run (see _toolchain/install.sh).
set -uo pipefail
T="${K8S_TOOLS_DIR:-${XDG_CACHE_HOME:-$HOME/.cache}/k8s-offline-tools}"
for t in kubeconform conftest kustomize; do
  [ -x "$T/bin/$t" ] || echo "[k8s] warning: $t is not installed under $T/bin (run envs/tasks/k8s_offline/_toolchain/install.sh)" >&2
done
exit 0
