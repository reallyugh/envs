#!/usr/bin/env bash
set -euo pipefail

# web-values wins over shop-values for web, and web-stage reads shop-values. So the change belongs in web-values.
kubectl -n "$NS" patch configmap web-values --type=merge -p '{"data":{"CATALOG_URL":"http://catalog-v2"}}'
bash /work/manifests/sync.sh
