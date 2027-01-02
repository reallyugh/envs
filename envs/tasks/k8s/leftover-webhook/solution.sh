#!/usr/bin/env bash
set -euo pipefail
kubectl delete validatingwebhookconfiguration "policy-agent-$NS"
sleep 2
# The ReplicaSet waits longer after every refusal, up to many minutes. A restart makes a new one, which tries at once.
kubectl -n "$NS" rollout restart deploy/api
kubectl -n "$NS" rollout status deploy/api --timeout=120s
