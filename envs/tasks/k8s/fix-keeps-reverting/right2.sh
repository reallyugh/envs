#!/usr/bin/env bash
set -euo pipefail

# Typed into web's own template.
kubectl -n "$NS" get configmap web-template -o json | sed 's#${CATALOG_URL}#http://catalog-v2#' | kubectl -n "$NS" replace -f -
