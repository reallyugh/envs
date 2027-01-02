#!/usr/bin/env bash
set -euo pipefail
mkdir -p /work/manifests && cp /task/*.yaml /work/manifests/ && rm -rf /task
kubectl -n "$NS" apply -f /work/manifests/ >/dev/null
sleep 5
