#!/usr/bin/env bash
set -euo pipefail

infra() { echo "INFRA: $*" >&2; exit 2; }
[[ -n "${NS:-}" ]] || infra "NS is unset"

if [[ -f /task/network-policy.yaml ]]; then
    mkdir -p /work/manifests || infra "could not create /work/manifests"
    manifest=/work/manifests/network-policy.yaml
    cp /task/network-policy.yaml "$manifest" || infra "could not stage manifest"
    rm /task/network-policy.yaml || infra "could not remove task staging file"
else
    manifest="$(dirname -- "${BASH_SOURCE[0]}")/files/network-policy.yaml"
fi

kube=(kubectl -n "$NS" --request-timeout=15s)
"${kube[@]}" apply -f "$manifest" >/dev/null || infra "could not apply fixture"
kubectl -n "$NS" wait --for=condition=Ready --timeout=120s \
    pod/backend pod/connectivity-control pod/untrusted-client \
    >/dev/null || infra "fixture pods did not become ready"
kubectl -n "$NS" wait --for=jsonpath='{.status.phase}'=Running --timeout=120s \
    pod/trusted-client >/dev/null || infra "trusted client did not start"
