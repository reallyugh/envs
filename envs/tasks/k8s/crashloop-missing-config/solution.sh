#!/usr/bin/env bash
set -euo pipefail
kubectl -n "$NS" patch configmap worker-config --type merge -p '{"data":{"QUEUE_URL":"amqp://queue.internal:5672/jobs"}}'
kubectl -n "$NS" rollout restart deploy/worker
kubectl -n "$NS" rollout status deploy/worker --timeout=180s
