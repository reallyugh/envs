#!/usr/bin/env bash
set -euo pipefail

# Two things cannot be changed in place: the ConfigMap (immutable: true) and a Job's pod template. The app needs the old ConfigMap,
# so the job gets one of its own, and the job is made again.
kubectl -n "$NS" create configmap ledger-db-new --from-literal=DB_HOST=ledger-new.data.svc --from-literal=DB_NAME=ledger
sed -i 's/name: ledger-db}/name: ledger-db-new}/' /work/manifests/copy-job.yaml
kubectl -n "$NS" replace --force -f /work/manifests/copy-job.yaml
