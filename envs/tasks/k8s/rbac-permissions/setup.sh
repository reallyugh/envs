#!/usr/bin/env bash
set -euo pipefail
: "${NS:?task namespace is required}"

kubectl --request-timeout=15s -n "$NS" apply -f - <<YAML
apiVersion: v1
kind: ServiceAccount
metadata:
  name: config-reloader
---
apiVersion: v1
kind: ConfigMap
metadata:
  name: runtime-config
data:
  refresh-interval: "30"
---
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata:
  name: config-reloader
rules:
  - apiGroups: [""]
    resources: ["services"]
    verbs: ["get", "list", "watch"]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: RoleBinding
metadata:
  name: config-reloader
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: Role
  name: config-reloader
subjects:
  - kind: ServiceAccount
    name: config-reloader
    namespace: "$NS"
YAML

# Record a historical warning from the seeded authorization failure for kmon.
if result=$(kubectl --request-timeout=8s -n "$NS" auth can-i get configmaps/runtime-config \
  --as="system:serviceaccount:$NS:config-reloader" \
  --as-group=system:authenticated --as-group=system:serviceaccounts \
  --as-group="system:serviceaccounts:$NS"); then
  echo "setup expected ConfigMap access to be denied" >&2
  exit 1
fi
if [ "$result" != no ]; then
  echo "setup could not check the seeded ConfigMap permission" >&2
  exit 1
fi

account_uid=$(kubectl --request-timeout=8s -n "$NS" get serviceaccount config-reloader -o jsonpath='{.metadata.uid}')
timestamp=$(date -u +%Y-%m-%dT%H:%M:%SZ)
kubectl --request-timeout=15s -n "$NS" apply -f - <<YAML
apiVersion: v1
kind: Event
metadata:
  name: config-reloader-forbidden
involvedObject:
  apiVersion: v1
  kind: ServiceAccount
  name: config-reloader
  namespace: "$NS"
  uid: "$account_uid"
type: Warning
reason: ConfigMapReadForbidden
message: "The config-reloader ServiceAccount was denied get access to ConfigMap runtime-config."
source:
  component: config-reloader
firstTimestamp: "$timestamp"
lastTimestamp: "$timestamp"
count: 1
YAML
