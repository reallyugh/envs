#!/usr/bin/env bash
set -euo pipefail
mkdir -p /work/manifests && cp /task/*.yaml /work/manifests/ && rm -rf /task
# The cluster runs last year's version; the file already has this year's.
sed 's/value: "2027"/value: "2026"/' /work/manifests/pricing.yaml | kubectl -n "$NS" apply -f - >/dev/null
sleep 5
