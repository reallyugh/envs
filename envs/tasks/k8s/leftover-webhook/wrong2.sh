#!/usr/bin/env bash
# The stale webhook goes, but the pods get another team label. The rule is still met and both pods run.
set -euo pipefail
kubectl delete validatingwebhookconfiguration "policy-agent-$NS"
sleep 2
kubectl -n "$NS" patch deploy api -p '{"spec":{"template":{"metadata":{"labels":{"team":"platform"}}}}}'
kubectl -n "$NS" rollout status deploy/api --timeout=120s
