#!/usr/bin/env bash
set -euo pipefail
mkdir -p /work/manifests && cp /task/* /work/manifests/ && rm -rf /task

kubectl -n "$NS" apply -f /work/manifests/settings.yaml >/dev/null
kubectl -n "$NS" apply -f /work/manifests/ >/dev/null
# The job has run with the old host before anybody looks. Without this, a slow cluster could start it after the repair.
kubectl -n "$NS" wait --for=condition=Complete job/ledger-copy --timeout=120s >/dev/null
