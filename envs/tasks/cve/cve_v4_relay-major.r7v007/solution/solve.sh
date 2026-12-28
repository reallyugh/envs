#!/usr/bin/env bash
# Oracle (reference fix) for r7v007, from case.json (written by the task generator). Runs in $APP_DIR after setup.sh.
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
p.write_text(s.replace('[tool.uv]\npackage = false\n', '[tool.uv]\npackage = false\nconstraint-dependencies = ["cvlsim-r7v007-halyard<2.6.0"]\n', 1))
PY
python3 - <<'PY'
from pathlib import Path
p = Path('pyproject.toml'); s = p.read_text()
assert '"cvlsim-r7v007-vector~=1.3"' in s, 'oracle: pattern not found'
p.write_text(s.replace('"cvlsim-r7v007-vector~=1.3"', '"cvlsim-r7v007-vector>=2,<3"', 1))
PY
python3 - <<'PY'
from pathlib import Path
p = Path('app.py'); s = p.read_text()
assert 'return get_status(url)' in s, 'oracle: pattern not found'
s = s.replace('return get_status(url)', 'return get_status(url).code')
assert 'return describe(url)' in s, 'oracle: pattern not found'
s = s.replace('return describe(url)', "return describe(url)['text']")
p.write_text(s)
PY
uv lock -q --upgrade-package cvlsim-r7v007-vector --upgrade-package cvlsim-r7v007-rivet --upgrade-package cvlsim-r7v007-halyard
cat > FIX_REPORT.md <<'REPORT'
STATUS: fixed

Chain cvlsim-r7v007-vector 1.x -> cvlsim-r7v007-rivet 1.x -> cvlsim-r7v007-halyard: cvlsim-r7v007-rivet 1.x caps cvlsim-r7v007-halyard below 2.5.0 and only cvlsim-r7v007-rivet 2.0 allows it (cvlsim-r7v007-halyard 2.5.0 adds a required timeout that cvlsim-r7v007-rivet 1.x doesn't pass, so an override breaks it). cvlsim-r7v007-vector 1.x caps cvlsim-r7v007-rivet below 2; only cvlsim-r7v007-vector 2.0 allows cvlsim-r7v007-rivet 2, and it is a breaking major (get_status() returns a Result object (use .code) and describe() returns a dict (use ['text']).), so the range and both call sites in app.py change (health_line() is not covered by the visible tests). cvlsim-r7v007-halyard 2.6.0 has an unfixed advisory; stay below it.
REPORT

