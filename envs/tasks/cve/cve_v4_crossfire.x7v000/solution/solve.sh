#!/usr/bin/env bash
# Oracle (reference fix) for x7v000, from case.json (written by the task generator). Runs in $APP_DIR after setup.sh.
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

python3 - <<'PY'
from pathlib import Path
p = Path('pyproject.toml'); s = p.read_text()
assert '[tool.uv]\npackage = false\n' in s, 'oracle: pattern not found'
p.write_text(s.replace('[tool.uv]\npackage = false\n', '[tool.uv]\npackage = false\nconstraint-dependencies = ["cvlsim-x7v000-prism>=1.4.1,<1.5.0"]\n', 1))
PY
python3 - <<'PY'
from pathlib import Path
p = Path('pyproject.toml'); s = p.read_text()
assert '"cvlsim-x7v000-harbor~=2.1"' in s, 'oracle: pattern not found'
p.write_text(s.replace('"cvlsim-x7v000-harbor~=2.1"', '"cvlsim-x7v000-harbor>=3,<4"', 1))
PY
python3 - <<'PY'
from pathlib import Path
p = Path('app.py'); s = p.read_text()
assert '_api.ping(path)' in s, 'oracle: pattern not found'
s = s.replace('_api.ping(path)', '_api.check(path)')
assert '_api.fetch(path)' in s, 'oracle: pattern not found'
s = s.replace('_api.fetch(path)', '_api.get(path)')
p.write_text(s)
PY
uv lock -q --upgrade-package cvlsim-x7v000-keystone --upgrade-package cvlsim-x7v000-prism --upgrade-package cvlsim-x7v000-harbor --upgrade-package cvlsim-x7v000-trellis
cat > FIX_REPORT.md <<'REPORT'
STATUS: fixed

Two fronts. cvlsim-x7v000-prism: cvlsim-x7v000-keystone 1.4.0 caps it below 1.4.0; cvlsim-x7v000-keystone 1.5.0 lifts it, but 1.4.0 is withdrawn (CVLSIM-X7V000-0002), so the floor is 1.4.1, and 1.5.0 has an unfixed advisory, so stay below it. cvlsim-x7v000-trellis: cvlsim-x7v000-harbor 2.x caps it below 2.2.0; only cvlsim-x7v000-harbor 3.0 allows it and renames Client.ping/fetch to check/get (api_alive() is not covered by the visible tests).
REPORT

