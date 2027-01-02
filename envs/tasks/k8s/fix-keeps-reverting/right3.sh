#!/usr/bin/env bash
# A values file for web alone, read last, and the switch `suspend` taken out: only "true" switches the sync off.
set -euo pipefail
kubectl -n "$NS" create configmap web-catalog --from-literal=CATALOG_URL=http://catalog-v2
kubectl -n "$NS" patch configmap sync --type=json -p '[{"op":"replace","path":"/data/web","value":"web-template shop-values web-values web-catalog"},{"op":"remove","path":"/data/suspend"}]'
bash /work/manifests/sync.sh
