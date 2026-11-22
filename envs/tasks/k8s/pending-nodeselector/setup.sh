#!/usr/bin/env bash
set -euo pipefail
mkdir -p /work/manifests && cp /task/*.yaml /work/manifests/ && rm -rf /task
if kubectl get nodes -l disktype -o name | grep -q .; then echo "cluster nodes already carry a disktype label; this task needs a cluster without it" >&2; exit 1; fi
kubectl -n "$NS" apply -f /work/manifests/ >/dev/null
sleep 5
