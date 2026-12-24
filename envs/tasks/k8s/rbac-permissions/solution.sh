#!/usr/bin/env bash
set -euo pipefail
: "${NS:?task namespace is required}"

kubectl --request-timeout=15s -n "$NS" patch role config-reloader --type merge \
  -p '{"rules":[{"apiGroups":[""],"resources":["configmaps"],"verbs":["get","list","watch"]}]}'
