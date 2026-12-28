#!/usr/bin/env bash
# Oracle (reference fix) for n7v006, from case.json (written by the task generator). Runs in $APP_DIR after setup.sh.
set -euo pipefail
APP_DIR="${APP_DIR:-/app}"
cd "$APP_DIR"
export UV_PYTHON_DOWNLOADS=never

# --- offline package index on localhost:8081 -------------------------------------------------
# One server per machine, shared by every rollout (the case locks record this URL). It serves
# only local wheels and never reaches PyPI. Started on first use; CVE_INDEX_DIR (set by the pod
# script) or ../../_index relative to the calling script's directory says where the wheels are.
cve_index_up() {
  python3 -c "import urllib.request as u; u.build_opener(u.ProxyHandler({})).open('http://127.0.0.1:8081/healthz', timeout=2).read()" >/dev/null 2>&1
}
cve_ensure_index() {
  [ -n "${CVE_SKIP_INDEX:-}" ] && return 0
  cve_index_up && return 0
  local idx="${CVE_INDEX_DIR:-$(cd "$1/../.." 2>/dev/null && pwd)/_index}"
  [ -f "$idx/serve_index.py" ] || { echo "[cve] no offline index at $idx (set CVE_INDEX_DIR)" >&2; return 1; }
  (
    flock -w 60 9
    if ! cve_index_up; then
      # 9>&- keeps the server from inheriting (and holding) the lock; the redirects keep it off our pipes
      nohup setsid python3 "$idx/serve_index.py" --wheels "$idx/wheels" --port 8081 \
        >/tmp/cve-index.log 2>&1 </dev/null 9>&- &
    fi
  ) 9>/tmp/cve-index.lock
  local i
  for i in $(seq 1 100); do cve_index_up && return 0; sleep 0.2; done
  echo "[cve] offline index did not come up; see /tmp/cve-index.log" >&2
  return 1
}

cve_ensure_index "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
report() { printf 'STATUS: %s\n\n%s\n' "$1" "$2" > FIX_REPORT.md; }


cat > FIX_REPORT.md <<'REPORT'
STATUS: blocked

Only cvlsim-n7v006-umbra 3.0 allows cvlsim-n7v006-jetty 2.6.0; cvlsim-n7v006-umbra 2.2.0 still caps it. The README keeps cvlsim-n7v006-umbra on 2.x and forbids overrides (and 2.6.0 needs a timeout argument cvlsim-n7v006-umbra 2.x doesn't pass). Change nothing, STATUS blocked.
REPORT

