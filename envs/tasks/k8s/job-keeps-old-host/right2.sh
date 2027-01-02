#!/usr/bin/env bash
set -euo pipefail

# Only the host is overridden, still from a ConfigMap.
kubectl -n "$NS" create configmap copy-target --from-literal=host=ledger-new.data.svc
sed -i 's/env: \[/env: [{name: DB_HOST, valueFrom: {configMapKeyRef: {name: copy-target, key: host}}}, /' /work/manifests/copy-job.yaml
kubectl -n "$NS" delete job ledger-copy
kubectl -n "$NS" apply -f /work/manifests/copy-job.yaml
