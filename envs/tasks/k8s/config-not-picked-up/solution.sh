#!/usr/bin/env bash
# A variable that comes from a ConfigMap is read when the container starts, so the running pods keep the old value until they are replaced.
set -euo pipefail
kubectl -n "$NS" patch configmap upload-settings --type merge -p '{"data":{"max_upload":"50M"}}'
kubectl -n "$NS" rollout restart deploy/uploads
kubectl -n "$NS" rollout status deploy/uploads --timeout=180s
