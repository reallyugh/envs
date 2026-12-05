#!/usr/bin/env bash
set -u
fail(){ echo "FAIL: $*"; exit 1; }

kubectl -n "$NS" rollout status deploy/cache --timeout=180s >/dev/null 2>&1 || fail "cache did not roll out"
lim=$(kubectl -n "$NS" get deploy cache -o jsonpath='{.spec.template.spec.containers[0].resources.limits.memory}')
[ -n "$lim" ] || fail "no memory limit set"
python3 - "$lim" <<'PY' || fail "memory limit $lim must be between 64Mi and 1Gi"
import re,sys
m=re.fullmatch(r"(\d+)(Ki|Mi|Gi|K|M|G)?",sys.argv[1]); v=int(m.group(1)); u=m.group(2) or ""
b=v*{"":1,"Ki":1024,"Mi":1024**2,"Gi":1024**3,"K":1e3,"M":1e6,"G":1e9}[u]
sys.exit(0 if 64*1024**2<=b<=1024**3 else 1)
PY
sleep 20
kubectl -n "$NS" get pods -l app=cache -o json | python3 -c '
import json,sys
pods=[p for p in json.load(sys.stdin)["items"] if not p["metadata"].get("deletionTimestamp")]
bad=[p["metadata"]["name"] for p in pods for c in p["status"].get("containerStatuses",[]) if c.get("restartCount",0)>0 or not c.get("ready")]
sys.exit(1 if bad or not pods else 0)' || fail "cache pods still restarting or not ready"
echo PASS
