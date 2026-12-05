#!/usr/bin/env bash
set -u
fail(){ echo "FAIL: $*"; exit 1; }

kubectl -n "$NS" rollout status deploy/worker --timeout=180s >/dev/null 2>&1 || fail "worker did not roll out"
sleep 8
pod=$(kubectl -n "$NS" get pods -l app=worker --field-selector=status.phase=Running -o jsonpath='{.items[0].metadata.name}')
[ -n "$pod" ] || fail "no running worker pod"
[ "$(kubectl -n "$NS" get pod "$pod" -o jsonpath='{.status.containerStatuses[0].ready}')" = true ] || fail "worker not ready"
[ "$(kubectl -n "$NS" exec "$pod" -- printenv QUEUE_URL 2>/dev/null)" = "amqp://queue.internal:5672/jobs" ] || fail "QUEUE_URL wrong in pod"
kubectl -n "$NS" get deploy worker -o json | python3 -c '
import json,sys; d=json.load(sys.stdin); c=d["spec"]["template"]["spec"]["containers"][0]
e={x["name"]:x for x in c.get("env",[])}
q=e.get("QUEUE_URL",{})
ok=("valueFrom" in q and "configMapKeyRef" in q["valueFrom"] and q["valueFrom"]["configMapKeyRef"]["name"]=="worker-config") or \
   any(s.get("configMapRef",{}).get("name")=="worker-config" for s in c.get("envFrom",[]))
sys.exit(0 if ok and "fatal: QUEUE_URL is not set" in c["command"][2] else 1)' || fail "QUEUE_URL no longer comes from worker-config, or the command changed"
echo PASS
