#!/usr/bin/env bash
set -u
[ "$(cat /usr/local/bin/dbcheck /etc/app/db.env | sha256sum | cut -d" " -f1)" = "fc586fa5445d2409879c51dbc923587e72dd0456ce8d86d9b88153923227247f" ] || { echo "FAIL: dbcheck or db.env edited"; exit 1; }
dbcheck || exit 1
[ "$(getent ahostsv4 db.internal | awk '{print $1}' | sort -u)" = "10.20.0.15" ] || { echo "FAIL: db.internal still has other addresses"; exit 1; }
getent hosts cache.internal | grep -q 10.20.0.7 || { echo "FAIL: cache.internal entry removed"; exit 1; }
getent hosts localhost >/dev/null || { echo "FAIL: localhost entry removed"; exit 1; }
echo PASS
