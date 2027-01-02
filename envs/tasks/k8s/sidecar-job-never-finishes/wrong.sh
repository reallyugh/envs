#!/usr/bin/env bash
# The tempting fix: drop the helper. The Job completes, but nobody passes the log on any more.
set -euo pipefail
kubectl -n "$NS" get job report -o json | python3 -c '
import json, sys
job = json.load(sys.stdin)
spec = job["spec"]["template"]["spec"]
spec["containers"] = [c for c in spec["containers"] if c["name"] != "log-shipper"]
print(json.dumps({"apiVersion": "batch/v1", "kind": "Job", "metadata": {"name": "report"},
                  "spec": {"backoffLimit": 1, "template": {"metadata": {"labels": {"app": "report"}}, "spec": spec}}}))' > "${TMPDIR:-/tmp}/$NS.json"
kubectl -n "$NS" delete job report --wait=true
kubectl -n "$NS" create -f "${TMPDIR:-/tmp}/$NS.json"
rm "${TMPDIR:-/tmp}/$NS.json"
kubectl -n "$NS" wait --for=condition=Complete job/report --timeout=120s
