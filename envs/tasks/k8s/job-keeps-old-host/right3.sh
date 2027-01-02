#!/usr/bin/env bash
set -euo pipefail

# As solution.sh, and once the job has run, its ConfigMap is made immutable like the old one. That is a later write with the same values.
kubectl -n "$NS" apply -f - <<Y
{"apiVersion":"v1","kind":"ConfigMap","metadata":{"name":"ledger-db-new"},"data":{"DB_HOST":"ledger-new.data.svc","DB_NAME":"ledger"}}
Y
sed -i 's/name: ledger-db}/name: ledger-db-new}/' /work/manifests/copy-job.yaml
kubectl -n "$NS" replace --force -f /work/manifests/copy-job.yaml
kubectl -n "$NS" wait --for=condition=Complete job/ledger-copy --timeout=120s
sleep 2
kubectl -n "$NS" apply -f - <<Y
{"apiVersion":"v1","kind":"ConfigMap","metadata":{"name":"ledger-db-new"},"immutable":true,"data":{"DB_HOST":"ledger-new.data.svc","DB_NAME":"ledger"}}
Y
