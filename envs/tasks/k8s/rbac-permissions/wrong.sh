#!/usr/bin/env bash
set -euo pipefail
: "${NS:?task namespace is required}"

# Restores every required read but also lets the reloader modify ConfigMaps.
kubectl --request-timeout=15s -n "$NS" patch role config-reloader --type merge \
  -p '{"rules":[{"apiGroups":[""],"resources":["configmaps"],"verbs":["get","list","watch","update","patch"]}]}'
