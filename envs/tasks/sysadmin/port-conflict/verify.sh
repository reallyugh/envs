#!/usr/bin/env bash
set -u
grep -qx 'PORT=8080' /etc/app/app.conf || { echo "FAIL: port changed in app.conf"; exit 1; }
body=$(python3 -c "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:8080/health',timeout=5).read().decode().strip())" 2>&1)
[ "$body" = "app ok" ] || { echo "FAIL: /health returned: $body"; exit 1; }
python3 - <<'PY' || exit 1
import os
cmds = []
for p in os.listdir("/proc"):
    if p.isdigit():
        try: cmds.append(open(f"/proc/{p}/cmdline","rb").read().replace(b"\0",b" ").decode())
        except OSError: pass
if not any("/srv/app/app.py" in c for c in cmds):
    print("FAIL: app.py is not running"); raise SystemExit(1)
if any("http.server 8080" in c for c in cmds):
    print("FAIL: the stray server is still running"); raise SystemExit(1)
print("PASS")
PY
