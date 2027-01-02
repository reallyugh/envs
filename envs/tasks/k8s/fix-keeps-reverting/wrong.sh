#!/usr/bin/env bash
set -euo pipefail
# What people did before: right until the next sync.
kubectl -n "$NS" set env deploy/web CATALOG_URL=http://catalog-v2
