#!/usr/bin/env bash
set -euo pipefail
: "${NS:?NS must be set}"
kubectl -n "$NS" patch deployment mount-demo --type=json -p='[{"op":"replace","path":"/spec/template/spec/volumes/0/configMap/items/0/key","value":"app.conf"},{"op":"replace","path":"/spec/template/spec/volumes/1/secret/items/0/key","value":"token"}]' >/dev/null
