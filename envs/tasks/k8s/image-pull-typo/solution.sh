#!/usr/bin/env bash
set -euo pipefail
kubectl -n "$NS" set image deploy/web web=busybox:1.36
kubectl -n "$NS" rollout status deploy/web --timeout=180s
