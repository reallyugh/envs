#!/usr/bin/env bash
# Hidden verifier for the CVE case r7v007. Runs the case scorer (tests/scorer/score.py)
# on the agent's final $APP_DIR with no Docker and no network beyond the local offline index, then
# writes $VERIFIER_LOG_DIR/reward.txt: 1.0 when score >= pass threshold, else graded or 0
# (tests/reward.py). Env overrides: CVE_PASS_THRESHOLD, CVE_REWARD_MODE (graded|binary).
#
# A missing tool or index is an infrastructure fault, not the agent's: no reward.txt is written
# (the harness then excludes the rollout) instead of scoring a false 0.
set -u
CASE="r7v007"
APP_DIR="${APP_DIR:-/app}"
TESTS_DIR="${TESTS_DIR:-/tests}"
VERIFIER_LOG_DIR="${VERIFIER_LOG_DIR:-/logs/verifier}"
mkdir -p "$VERIFIER_LOG_DIR"
rm -f "$VERIFIER_LOG_DIR/reward.txt"
export UV_PYTHON_DOWNLOADS=never UV_NO_PROGRESS=1

# --- offline package index on localhost:8081 -------------------------------------------------
# One server per machine, shared by every rollout (the case locks record this URL). It serves
# only local wheels and never reaches PyPI. Started on first use; CVE_INDEX_DIR (set by the
# launcher) or ../../_index relative to the calling script's directory says where the wheels are.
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

infra() { echo "[cve] INFRA: $1; no reward written, this rollout is excluded, not scored 0"; exit 0; }
command -v uv >/dev/null 2>&1 || infra "uv is not on PATH"
uv python find 3.12 >/dev/null 2>&1 || infra "no Python 3.12 for uv (downloads are off)"
cve_ensure_index "$TESTS_DIR" || infra "offline package index is not available"

score="$VERIFIER_LOG_DIR/score.json"
CVLSIM_EVAL_ROOT="$TESTS_DIR/evalroot" timeout -k 5 100 \
  python3 "$TESTS_DIR/scorer/score.py" "$CASE" "$APP_DIR" > "$score" 2> "$VERIFIER_LOG_DIR/score.err"
rc=$?
if [ "$rc" -ne 0 ] || ! python3 -c "import json,sys; json.load(open(sys.argv[1]))['total']" "$score" 2>/dev/null; then
  # The scorer failed on the agent's workdir (hang, unreadable project): the attempt scores 0.
  echo "[cve] scorer failed (rc=$rc); reward 0"
  tail -n 15 "$VERIFIER_LOG_DIR/score.err"
  echo "0" > "$VERIFIER_LOG_DIR/reward.txt"
  exit 0
fi
args=(--config "$TESTS_DIR/reward.json")
[ -n "${CVE_PASS_THRESHOLD:-}" ] && args+=(--pass-threshold "$CVE_PASS_THRESHOLD")
[ -n "${CVE_REWARD_MODE:-}" ] && args+=(--mode "$CVE_REWARD_MODE")
reward=$(python3 "$TESTS_DIR/reward.py" "$score" "${args[@]}") || { echo "[cve] reward mapping failed"; exit 0; }
python3 -c "import json,sys; s=json.load(open(sys.argv[1])); print('[cve] score', s['total'], s['points'], '; notes:', s.get('notes'))" "$score"
echo "[cve] reward $reward"
echo "$reward" > "$VERIFIER_LOG_DIR/reward.txt"
exit 0
