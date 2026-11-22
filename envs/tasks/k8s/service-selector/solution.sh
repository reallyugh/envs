#!/usr/bin/env bash
set -euo pipefail
kubectl -n "$NS" patch service frontend --type merge -p '{"spec":{"selector":{"app":"frontend","tier":"web"}}}'
