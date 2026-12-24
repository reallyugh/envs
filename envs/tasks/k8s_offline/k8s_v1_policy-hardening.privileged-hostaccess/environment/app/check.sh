#!/usr/bin/env bash
# Local check: render, then the same schema and policy tools the grader uses. Exit 0 = these checks pass.
# (The grader also checks that every expected object is still there and still means the same thing.)
set -uo pipefail
cd "$(dirname "$0")"
T="${K8S_TOOLS_DIR:-${XDG_CACHE_HOME:-$HOME/.cache}/k8s-offline-tools}"
out="$(mktemp)"; trap 'rm -f "$out"' EXIT
for f in $(find manifests -name "*.yaml" -o -name "*.yml" | sort); do echo "---"; cat "$f"; done > "$out"
rc=0
echo "== kubeconform (Kubernetes 1.34.0, strict)"
"$T/bin/kubeconform" -strict -summary -kubernetes-version 1.34.0 \
  -schema-location "$T/schemas/{{.NormalizedKubernetesVersion}}-standalone{{.StrictSuffix}}/{{.ResourceKind}}{{.KindSuffix}}.json" "$out" || rc=1
echo "== conftest (policy/)"
"$T/bin/conftest" test --no-color --policy policy --namespace common --namespace pod_security "$out" || rc=1
exit $rc
