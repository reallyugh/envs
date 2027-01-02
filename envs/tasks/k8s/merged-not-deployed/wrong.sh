#!/usr/bin/env bash
# The tempting fix: the file already says 2027, so the pods must be old: restart them. They come back with the cluster's old version.
set -euo pipefail
kubectl -n "$NS" rollout restart deploy/pricing
kubectl -n "$NS" rollout status deploy/pricing --timeout=180s
