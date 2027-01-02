#!/usr/bin/env bash
# What the sync does every few minutes, for every app in the ConfigMap `sync`: <app>: "<template> <values> <values> ..."
# Values are ConfigMaps; a later one wins over an earlier one.
set -euo pipefail
[ "$(kubectl -n "$NS" get configmap sync -o jsonpath='{.data.suspend}')" != true ] || { echo "sync is suspended"; exit 0; }
for app in web web-stage; do
  read -r template values <<< "$(kubectl -n "$NS" get configmap sync -o jsonpath="{.data.$app}")"
  text=$(kubectl -n "$NS" get configmap "$template" -o jsonpath='{.data.app\.yaml}')
  declare -A v=()
  for c in $values; do
    while IFS='=' read -r key value; do [ -z "$key" ] || v[$key]=$value; done \
      <<< "$(kubectl -n "$NS" get configmap "$c" -o go-template='{{range $k, $x := .data}}{{$k}}={{$x}}{{"\n"}}{{end}}')"
  done
  for key in "${!v[@]}"; do text=${text//"\${$key}"/"${v[$key]}"}; done
  kubectl -n "$NS" apply --server-side --force-conflicts --field-manager=sync -f - <<< "$text"
  unset v
done
