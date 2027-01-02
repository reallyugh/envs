#!/usr/bin/env bash
set -euo pipefail
# A new ConfigMap, but the old Job is left as it was: a Job does not start again.
kubectl -n "$NS" create configmap ledger-db-new --from-literal=DB_HOST=ledger-new.data.svc --from-literal=DB_NAME=ledger
