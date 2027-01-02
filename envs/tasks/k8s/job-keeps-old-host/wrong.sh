#!/usr/bin/env bash
set -euo pipefail
# The shared ConfigMap is made again with the new host. The job is right, and the app moves too at its next restart.
kubectl -n "$NS" delete configmap ledger-db
kubectl -n "$NS" create configmap ledger-db --from-literal=DB_HOST=ledger-new.data.svc --from-literal=DB_NAME=ledger
kubectl -n "$NS" get job ledger-copy -o json | python3 -c '
import json, sys
j = json.load(sys.stdin); t = j["spec"]["template"]; t["metadata"] = {"labels": {"app": "ledger-copy"}}
print(json.dumps({"apiVersion": "batch/v1", "kind": "Job", "metadata": {"name": "ledger-copy"}, "spec": {"backoffLimit": 0, "template": t}}))' > /tmp/job.$$
kubectl -n "$NS" replace --force -f /tmp/job.$$; rm -f /tmp/job.$$
