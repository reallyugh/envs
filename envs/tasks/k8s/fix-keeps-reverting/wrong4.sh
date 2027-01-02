#!/usr/bin/env bash
# The value is changed where it belongs, and the sync is switched off with "true" and a line end, as a YAML block writes it.
set -euo pipefail
kubectl -n "$NS" patch configmap web-values --type=merge -p '{"data":{"CATALOG_URL":"http://catalog-v2"}}'
kubectl -n "$NS" patch configmap sync --type=merge -p '{"data":{"suspend":"true\n"}}'
