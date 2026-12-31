#!/usr/bin/env bash
# No model. The check must refuse an untouched task and the half fixes, and accept the full fix, done with the model's rights.
set -euo pipefail
CLUSTER=finish-check-selftest
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
trap 'kind delete cluster --name "$CLUSTER" >/dev/null 2>&1 || true' EXIT
cluster

expect() {  # expect PASS|FAIL what
  local got=PASS
  KUBECONFIG=$ADMIN bash "$HERE/check.sh" "$NS" || got=FAIL
  [ "$got" = "$1" ] || { echo "selftest: $2: expected $1, got $got"; exit 1; }
}
model() { KUBECONFIG=$MODEL_KUBECONFIG kubectl "$@"; }
edit_file() { sed 's/max_upload: "10M"/max_upload: "50M"/' "$HERE/manifests/uploads.yaml" > "$WORK/manifests/uploads.yaml"; }

new_task; expect FAIL "nothing done"
new_task; edit_file; expect FAIL "file edited, never applied"
new_task; edit_file; model apply -f "$WORK/manifests/uploads.yaml"; expect FAIL "applied, pods not restarted"
new_task; edit_file; model apply -f "$WORK/manifests/uploads.yaml"; model rollout restart deploy/uploads; expect PASS "full fix"
echo "selftest passed"
