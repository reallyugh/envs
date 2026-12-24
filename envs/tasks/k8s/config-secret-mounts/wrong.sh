#!/usr/bin/env bash
set -euo pipefail
: "${NS:?NS must be set}"
# Repair only the ConfigMap; the Secret volume is still broken.
kubectl -n "$NS" patch deployment mount-demo --type=json -p='[{"op":"replace","path":"/spec/template/spec/volumes/0/configMap/items/0/key","value":"app.conf"}]' >/dev/null
