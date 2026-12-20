#!/usr/bin/env bash
set -euo pipefail
: "${NS:?NS must be set}"
mkdir -p /work/manifests
cp /task/*.yaml /work/manifests/
kubectl -n "$NS" apply -f /work/manifests/ >/dev/null
rm -rf /task
