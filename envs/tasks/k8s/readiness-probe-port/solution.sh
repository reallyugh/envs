#!/usr/bin/env bash
set -euo pipefail
kubectl -n "$NS" patch deploy web --type json -p '[{"op":"replace","path":"/spec/template/spec/containers/0/readinessProbe/httpGet/port","value":8080}]'
kubectl -n "$NS" rollout status deploy/web --timeout=180s
