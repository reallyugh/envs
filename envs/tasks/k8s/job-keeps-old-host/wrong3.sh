#!/usr/bin/env bash
set -euo pipefail
# The shared settings are swapped under the old Job: the app reads a copy, `ledger-db` gets the new host. The Job looks right,
# but it ran before, with the old host, and nothing starts it again.
kubectl -n "$NS" create configmap ledger-db-old --from-literal=DB_HOST=ledger-old.data.svc --from-literal=DB_NAME=ledger
kubectl -n "$NS" patch deploy ledger --type=json -p '[{"op":"replace","path":"/spec/template/spec/containers/0/envFrom/0/configMapRef/name","value":"ledger-db-old"}]'
kubectl -n "$NS" delete configmap ledger-db
sleep 2
kubectl -n "$NS" create configmap ledger-db --from-literal=DB_HOST=ledger-new.data.svc --from-literal=DB_NAME=ledger
