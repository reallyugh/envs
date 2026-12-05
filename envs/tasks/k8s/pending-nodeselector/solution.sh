#!/usr/bin/env bash
set -euo pipefail
kubectl -n "$NS" patch deploy api --type json -p '[{"op":"remove","path":"/spec/template/spec/nodeSelector"}]'
kubectl -n "$NS" rollout status deploy/api --timeout=180s
