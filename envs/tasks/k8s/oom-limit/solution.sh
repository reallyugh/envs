#!/usr/bin/env bash
set -euo pipefail
kubectl -n "$NS" set resources deploy/cache --limits=memory=128Mi --requests=memory=64Mi
kubectl -n "$NS" rollout status deploy/cache --timeout=180s
