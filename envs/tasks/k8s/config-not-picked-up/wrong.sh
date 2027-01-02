#!/usr/bin/env bash
# The tempting fix: change and apply the ConfigMap, and stop there. The setting reads right, the running pods still use the old one.
set -euo pipefail
kubectl -n "$NS" patch configmap upload-settings --type merge -p '{"data":{"max_upload":"50M"}}'
