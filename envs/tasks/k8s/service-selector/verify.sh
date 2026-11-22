#!/usr/bin/env bash
set -u
fail(){ echo "FAIL: $*"; exit 1; }

[ "$(kubectl -n "$NS" get deploy frontend -o jsonpath='{.spec.template.metadata.labels.app}/{.spec.template.metadata.labels.tier}')" = "frontend/web" ] || fail "Deployment pod labels were changed"
kubectl -n "$NS" rollout status deploy/frontend --timeout=120s >/dev/null 2>&1 || fail "frontend not ready"
for i in $(seq 1 20); do n=$(kubectl -n "$NS" get endpoints frontend -o jsonpath='{range .subsets[*].addresses[*]}{.ip}{"\n"}{end}' | grep -c .); [ "$n" -ge 2 ] && break; sleep 2; done
[ "$n" -ge 2 ] || fail "service frontend has $n ready endpoints, want 2"
pod=$(kubectl -n "$NS" get pods -l app=frontend -o jsonpath='{.items[0].metadata.name}')
body=$(kubectl -n "$NS" exec "$pod" -- wget -qO- -T 5 "http://frontend.$NS.svc/" 2>&1)
[ "$body" = "frontend ok" ] || fail "request through the service returned: $body"
echo PASS
