#!/usr/bin/env bash
set -u
fail(){ echo "FAIL: $*"; exit 1; }

kubectl -n "$NS" rollout status deploy/web --timeout=180s >/dev/null 2>&1 || fail "web did not become ready"
probe=$(kubectl -n "$NS" get deploy web -o jsonpath='{.spec.template.spec.containers[0].readinessProbe.httpGet.port}{.spec.template.spec.containers[0].readinessProbe.tcpSocket.port}')
case "$probe" in 8080|http) ;; *) fail "readiness probe must check the web server port (got '$probe')";; esac
n=$(kubectl -n "$NS" get endpoints web -o jsonpath='{range .subsets[*].addresses[*]}{.ip}{"\n"}{end}' | grep -c .)
[ "$n" -ge 1 ] || fail "service web has no ready endpoints"
pod=$(kubectl -n "$NS" get pods -l app=web -o jsonpath='{.items[0].metadata.name}')
body=$(kubectl -n "$NS" exec "$pod" -- wget -qO- -T 5 "http://web.$NS.svc/" 2>&1)
[ "$body" = "web ok" ] || fail "request through the service returned: $body"
echo PASS
