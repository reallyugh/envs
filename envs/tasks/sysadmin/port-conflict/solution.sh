#!/usr/bin/env bash
set -euo pipefail
python3 - <<'PY'
import os, signal
for p in os.listdir("/proc"):
    if p.isdigit():
        try: argv = open(f"/proc/{p}/cmdline","rb").read().decode().split("\0")
        except OSError: continue
        # match the server's own argv (python -m http.server 8080), not shells whose script text mentions it
        if argv[1:4] == ["-m", "http.server", "8080"]: os.kill(int(p), signal.SIGTERM)
PY
sleep 1
appctl start
