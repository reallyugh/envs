#!/usr/bin/env bash
set -u
fail(){ echo "FAIL: $*"; exit 1; }

kubectl -n "$NS" rollout status deploy/web --timeout=180s >/dev/null 2>&1 || fail "web did not roll out: $(kubectl -n "$NS" get pods -l app=web --no-headers 2>&1 | head -3)"
[ "$(kubectl -n "$NS" get deploy web -o jsonpath='{.status.availableReplicas}')" = 2 ] || fail "web does not have 2 available replicas"
img=$(kubectl -n "$NS" get deploy web -o jsonpath='{.spec.template.spec.containers[0].image}')
case "$img" in busybox:1.36|docker.io/library/busybox:1.36|busybox:1.36-musl|busybox:1.36-glibc|busybox:1.36-uclibc) ;; *) fail "image is $img, expected busybox 1.36";; esac
echo PASS
