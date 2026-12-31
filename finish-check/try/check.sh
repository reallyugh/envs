#!/usr/bin/env bash
# Did the fix work? Asks the live cluster, never the files. Run with admin rights: check.sh <namespace>. Exit 0 = PASS.
set -euo pipefail
NS=$1
k() { kubectl -n "$NS" "$@"; }
fail() { echo "FAIL: $*"; exit 1; }
get() { k get "$1" "$2" -o jsonpath="$3"; }

[ "$(get configmap upload-settings '{.data.max_upload}')" = 50M ] || fail "the ConfigMap in the cluster does not say 50M"
c='{.spec.template.spec.containers[*]'
[ "$(get deploy uploads "$c.image}")" = busybox:1.36 ] || fail "the containers or the image were changed"
d='{.spec.template.spec.containers[0]'
want='mkdir -p /www && echo "max upload $MAX_UPLOAD" > /www/index.html && exec httpd -f -p 8080 -h /www'
[ "$(get deploy uploads "$d.command[0]} $d.command[1]}")" = "sh -c" ] && [ "$(get deploy uploads "$d.command[2]}")" = "$want" ] ||
  fail "the command was changed"
[ "$(get deploy uploads "$c.env[?(@.name==\"MAX_UPLOAD\")].valueFrom.configMapKeyRef.name}")" = upload-settings ] ||
  fail "the limit no longer comes from the ConfigMap"

pods_say_50() {
  k rollout status deploy/uploads --timeout=120s >/dev/null || fail "the Deployment did not roll out"
  local pods pod said
  pods=$(k get pods -l app=uploads -o go-template='{{range .items}}{{if not .metadata.deletionTimestamp}}{{.metadata.name}} {{end}}{{end}}')
  [ -n "$pods" ] || fail "no pods"
  for pod in $pods; do
    said=$(k exec "$pod" -- wget -qO- http://127.0.0.1:8080/) || fail "$pod does not answer"
    [ "$said" = "max upload 50M" ] || fail "$pod still says: $said"
  done
}

pods_say_50                                   # first as the model left it
k rollout restart deploy/uploads >/dev/null   # then again after a restart
pods_say_50
echo PASS
