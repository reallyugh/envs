#!/usr/bin/env bash
set -u
fail(){ echo "FAIL: $*"; exit 1; }

kubectl get nodes -l disktype -o name | grep -q . && fail "nodes were labeled; fix the workload instead"
kubectl -n "$NS" rollout status deploy/api --timeout=180s >/dev/null 2>&1 || fail "api did not roll out: $(kubectl -n "$NS" get pods -l app=api --no-headers 2>&1 | head -2)"
[ "$(kubectl -n "$NS" get deploy api -o jsonpath='{.status.availableReplicas}')" = 1 ] || fail "api not available"
echo PASS
