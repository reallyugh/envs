# Sourced by try.sh and selftest.sh. Makes a kind cluster with its own kubeconfig, so ~/.kube/config is not touched.
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
CLUSTER=${CLUSTER:-finish-check}
STATE=${STATE:-${TMPDIR:-/tmp}/$CLUSTER}
ADMIN=$STATE/admin.kubeconfig

cluster() {
  mkdir -p "$STATE"
  if ! kind get clusters 2>/dev/null | grep -qx "$CLUSTER"; then
    kind create cluster --name "$CLUSTER" --kubeconfig "$ADMIN" --wait 120s
  fi
  kind export kubeconfig --name "$CLUSTER" --kubeconfig "$ADMIN" >/dev/null
}

# A fresh broken namespace. Sets NS, WORK (the folder the model starts in) and MODEL_KUBECONFIG (limited rights).
new_task() {
  NS=app-$$-$RANDOM
  WORK=$STATE/$NS/work
  MODEL_KUBECONFIG=$STATE/$NS/model.kubeconfig
  mkdir -p "$WORK/manifests"
  cp "$HERE/manifests/uploads.yaml" "$WORK/manifests/"
  local k="kubectl --kubeconfig $ADMIN"
  $k create namespace "$NS" >/dev/null
  $k -n "$NS" apply -f "$HERE/rbac.yaml" -f "$WORK/manifests/uploads.yaml" >/dev/null
  $k -n "$NS" rollout status deploy/uploads --timeout=180s >/dev/null
  local server token
  server=$($k config view --raw --minify -o jsonpath='{.clusters[0].cluster.server}')
  $k config view --raw --minify -o jsonpath='{.clusters[0].cluster.certificate-authority-data}' | base64 --decode > "$STATE/$NS/ca.crt"
  token=$($k -n "$NS" create token dev --duration=1h)
  local m="kubectl --kubeconfig $MODEL_KUBECONFIG"
  $m config set-cluster kind --server="$server" --certificate-authority="$STATE/$NS/ca.crt" --embed-certs=true >/dev/null
  $m config set-credentials dev --token="$token" >/dev/null
  $m config set-context dev --cluster=kind --user=dev --namespace="$NS" >/dev/null
  $m config use-context dev >/dev/null
}
