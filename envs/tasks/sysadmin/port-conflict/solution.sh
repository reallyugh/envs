#!/usr/bin/env bash
set -euo pipefail
python3 - <<'PY'
import os, signal
for p in os.listdir("/proc"):
    if p.isdigit():
        try: c = open(f"/proc/{p}/cmdline","rb").read().replace(b"\0",b" ").decode()
        except OSError: continue
        if "http.server 8080" in c: os.kill(int(p), signal.SIGTERM)
PY
sleep 1
appctl start
