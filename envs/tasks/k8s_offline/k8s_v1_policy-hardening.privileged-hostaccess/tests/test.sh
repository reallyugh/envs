#!/usr/bin/env bash
# Hidden verifier for k8s_v1_policy-hardening.privileged-hostaccess. Renders the agent's final $APP_DIR (plain YAML or `kustomize build`), then runs the offline
# checks in _toolchain/lib/k8s_verify.py driven by tests/spec.json: kubeconform against vendored schemas, conftest with the
# grader's own policies, an object inventory, field assertions and (for these shapes) a NetworkPolicy / RBAC evaluator.
# Writes $VERIFIER_LOG_DIR/reward.txt: 1.0 when every check passes, else 0.0 (no partial credit; report.json says why).
#
# A missing tool is an infrastructure fault, not the agent's: no reward.txt is written and the script exits 3 (the harness then excludes the
# rollout) instead of scoring a false 0. Env: K8S_TOOLS_DIR (installed tools and schemas), K8S_TOOLCHAIN_DIR (the repo's
# envs/tasks/k8s_offline/_toolchain, for the verifier code and policies; found next to the tasks when run in the repo).
#
# Nothing in the workspace is executed or read as configuration: python runs isolated (-I) from an empty directory, and
# k8s_verify.py runs the tools from an empty directory with a fresh HOME.
set -u
APP_DIR="${APP_DIR:-/app}"
TESTS_DIR="${TESTS_DIR:-/tests}"
VERIFIER_LOG_DIR="${VERIFIER_LOG_DIR:-/logs/verifier}"
mkdir -p "$VERIFIER_LOG_DIR"
rm -f "$VERIFIER_LOG_DIR/reward.txt"

infra() { echo "[k8s] INFRA: $1; no reward written, this rollout is excluded, not scored 0"; exit 3; }

tc="${K8S_TOOLCHAIN_DIR:-$(cd "$TESTS_DIR/../../_toolchain" 2>/dev/null && pwd)}"
[ -f "$tc/lib/k8s_verify.py" ] || infra "no toolchain at '$tc' (set K8S_TOOLCHAIN_DIR)"
scratch="$(mktemp -d)" || infra "mktemp failed"
trap 'rm -rf "$scratch"' EXIT
cd "$scratch" || infra "cannot enter $scratch"
py=""
for c in python3 python; do
  command -v "$c" >/dev/null 2>&1 && "$c" -I -c 'import yaml' 2>/dev/null && { py="$c"; break; }
done
[ -n "$py" ] || infra "no python with PyYAML on PATH"

out=$(timeout -k 5 100 "$py" -I "$tc/lib/k8s_verify.py" --spec "$TESTS_DIR/spec.json" --app "$APP_DIR" --out "$VERIFIER_LOG_DIR")
rc=$?
printf '%s\n' "$out" | sed '$d'
if [ "$rc" -eq 3 ]; then infra "a pinned tool is missing"; fi
if [ "$rc" -ne 0 ]; then
  echo "[k8s] verifier exited $rc (timeout or crash on the agent's files); reward 0"
  echo "0.0" > "$VERIFIER_LOG_DIR/reward.txt"; exit 0
fi
printf '%s\n' "$out" | tail -n 1 > "$VERIFIER_LOG_DIR/reward.txt"
exit 0
