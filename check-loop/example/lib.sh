# shellcheck shell=bash
# Sourced by try.sh and tests/e2e.sh. Uses the example task and the cluster setup of ../../finish-check/try, and adds the check's own account.
LOOP=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
CLUSTER=${CLUSTER:-check-loop}
. "$LOOP/../finish-check/try/lib.sh"

# A fresh broken namespace, as new_task makes it, plus CHECK: the check folder, with a kubeconfig that may only look.
new_loop_task() {
  new_task
  CHECK=$STATE/$NS/check
  mkdir -p "$CHECK"
  cp "$LOOP/example/check.sh" "$LOOP/example/state.sh" "$CHECK/"
  kubectl --kubeconfig "$ADMIN" -n "$NS" apply -f "$LOOP/example/checker-rbac.yaml" >/dev/null
  local token
  token=$(kubectl --kubeconfig "$ADMIN" -n "$NS" create token checker --duration=1h)
  (umask 077 && cp "$MODEL_KUBECONFIG" "$CHECK/kubeconfig")
  kubectl --kubeconfig "$CHECK/kubeconfig" config set-credentials dev --token="$token" >/dev/null
}

# One run of the real Pi on the task. Pass Pi's options for the provider and the model.
run_loop() {
  local task
  task=$(sed "s/\$NS/$NS/g" "$LOOP/../finish-check/try/instruction.md")
  # -ne -ns -nc: none of your own extensions, skills or AGENTS.md files.
  (cd "$WORK" && CHECK_LOOP=$CHECK CHECK_LOOP_OUT=$STATE/$NS/evidence KUBECONFIG=$MODEL_KUBECONFIG \
    pi -ne -ns -nc -e "$LOOP/check_loop.ts" "$@" --print "$task" </dev/null)
}
