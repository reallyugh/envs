#!/usr/bin/env bash
set -euo pipefail
mkdir -p /work/manifests && cp /task/* /work/manifests/ && rm -rf /task

kubectl -n "$NS" apply -f /work/manifests/apps.yaml >/dev/null
bash /work/manifests/sync.sh >/dev/null
