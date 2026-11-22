#!/usr/bin/env bash
set -euo pipefail
# /etc/hosts is a bind mount in Docker, so edit in place instead of sed -i (which renames).
python3 - <<'PY'
p = "/etc/hosts"
lines = open(p).read().splitlines()
out = []
for l in lines:
    if l.startswith("10.20.0.51"):
        continue
    if l.startswith("10.20.0.15"):
        l = "10.20.0.15  db.internal db"
    out.append(l)
open(p, "w").write("\n".join(out) + "\n")
PY
dbcheck
