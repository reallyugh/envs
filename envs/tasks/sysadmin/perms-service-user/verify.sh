#!/usr/bin/env bash
set -u
[ "$(sha256sum /opt/ingest/run.sh | cut -d' ' -f1)" = "511cee8eef4af3c94d6515cbbdea147262d04ff97c4de77b4b0da368a7c4e7c8" ] || { echo "FAIL: run.sh was edited"; exit 1; }
out=$(runuser -u svc -- /opt/ingest/run.sh 2>&1) || { echo "FAIL: job failed as svc: $out"; exit 1; }
grep -q '"processed": 2' /var/lib/ingest/state.json || { echo "FAIL: state.json: $(cat /var/lib/ingest/state.json)"; exit 1; }
ww=$(find /var/lib/ingest /var/log/ingest /opt/ingest -perm -o+w ! -type l 2>/dev/null)
[ -z "$ww" ] || { echo "FAIL: world-writable: $ww"; exit 1; }
[ "$(stat -c %U /opt/ingest/run.sh)" = root ] || { echo "FAIL: run.sh ownership changed"; exit 1; }
echo PASS
