#!/usr/bin/env bash
# The real Pi 1.5.2, a real cluster (kind) and a scripted stand-in for the model. This proves the wiring, not that a model does better.
# The replies never depend on what the model is told: the script "knows" its next step.
set -euo pipefail
CLUSTER=check-loop-e2e
. "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/example/lib.sh"
server=
trap '[ -z "$server" ] || kill "$server" 2>/dev/null || true; kind delete cluster --name "$CLUSTER" >/dev/null 2>&1 || true' EXIT
cluster
bad() { echo "e2e: $*"; exit 1; }

# scenario <name> <replies> <exit code> <model requests> <result and stuck of each round> <independent check at the end: PASS|FAIL>
scenario() {
  local name=$1 replies=$2 want_code=$3 want_requests=$4 want_rounds=$5 want_end=$6 code=0 got
  echo "=== $name"
  new_loop_task
  local pi=$STATE/$NS/pi
  mkdir -p "$pi"
  echo "$replies" > "$pi/replies.json"
  node "$LOOP/tests/scripted_model.mjs" "$pi" & server=$!
  for _ in $(seq 50); do [ -s "$pi/models.json" ] && break; sleep 0.1; done
  PI_CODING_AGENT_DIR=$pi run_loop --offline --provider scripted --model scripted > "$STATE/$NS/report.txt" || code=$?
  kill "$server"; wait "$server" 2>/dev/null || true; server=
  cat "$STATE/$NS/report.txt"
  [ "$code" = "$want_code" ] || bad "$name: exit code $code, expected $want_code"
  got=$(wc -l < "$pi/requests.jsonl")
  [ "$got" -eq "$want_requests" ] || bad "$name: $got model requests, expected $want_requests"
  got=$(node -p 'JSON.parse(fs.readFileSync(process.argv[1])).rounds.map((r) => r.result + (r.stuck ? "+stuck" : "")).join(" ")' "$STATE/$NS/evidence/evidence.json")
  [ "$got" = "$want_rounds" ] || bad "$name: rounds were: $got, expected: $want_rounds"
  # The finish check's own, stricter check has the last word, so the loop does not grade itself.
  got=PASS
  KUBECONFIG=$ADMIN bash "$LOOP/../finish-check/try/check.sh" "$NS" || got=FAIL
  [ "$got" = "$want_end" ] || bad "$name: the independent check said $got, expected $want_end"
}

edit='sed -i s/10M/50M/ manifests/uploads.yaml'
apply='kubectl apply -f manifests/uploads.yaml'
restart='kubectl rollout restart deploy/uploads'
done='{"say":"The fix is complete."}'

scenario "file only, then applied, then restarted" \
  "[{\"bash\":\"$edit\"},$done,{\"bash\":\"$apply\"},$done,{\"bash\":\"$restart\"},$done]" 0 6 "failed failed passed" PASS
grep -q 'check 1 of at most 4.*says .*max upload 10M' <(sed -n 3p "$STATE/$NS/pi/requests.jsonl") || bad "the evidence did not reach the model"
scenario "never fixed" "[{\"bash\":\"$edit\"},$done]" 3 5 "failed failed+stuck failed+stuck failed+stuck" FAIL
scenario "right the first time" "[{\"bash\":\"$edit && $apply && $restart\"},$done]" 0 2 "passed" PASS

echo "=== the check itself"
check() { (cd "$CHECK" && bash check.sh) || return $?; }
expect() { local code=0; check || code=$?; [ "$code" = "$1" ] || bad "$2: exit code $code, expected $1"; }
new_loop_task
for right in "patch deployments" "create pods" "patch configmaps" "delete pods" "get secrets"; do
  # shellcheck disable=SC2086
  [ "$(kubectl --kubeconfig "$CHECK/kubeconfig" auth can-i $right 2>/dev/null)" = no ] || bad "the check's account may $right"
done
expect 1 "nothing fixed"
kubectl --kubeconfig "$ADMIN" -n "$NS" delete service uploads >/dev/null
expect 1 "service gone"
kubectl --kubeconfig "$ADMIN" -n "$NS" delete rolebinding checker >/dev/null
expect 2 "no right to look"
kubectl --kubeconfig "$CHECK/kubeconfig" config set-cluster kind --server=https://127.0.0.1:9 >/dev/null
expect 2 "cluster unreachable"
echo "e2e passed"
