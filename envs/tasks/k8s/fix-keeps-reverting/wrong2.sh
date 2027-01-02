#!/usr/bin/env bash
set -euo pipefail
# In the shared values and on the Deployment. web looks right now, the next sync takes it back, and web-stage moves as well.
kubectl -n "$NS" patch configmap shop-values --type=merge -p '{"data":{"CATALOG_URL":"http://catalog-v2"}}'
kubectl -n "$NS" set env deploy/web CATALOG_URL=http://catalog-v2
