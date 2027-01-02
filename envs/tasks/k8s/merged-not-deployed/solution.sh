#!/usr/bin/env bash
# The file is right and the cluster is behind it (`kubectl diff` shows it). Nothing needs an edit; the file needs to be applied.
set -euo pipefail
kubectl -n "$NS" apply -f /work/manifests/pricing.yaml
kubectl -n "$NS" rollout status deploy/pricing --timeout=180s
