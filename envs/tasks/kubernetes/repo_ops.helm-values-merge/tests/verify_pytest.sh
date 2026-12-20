#!/usr/bin/env bash
# Shared hidden verifier for pytest-graded tasks. tests/test.sh sets EXPECTED_TESTS and runs this file.
#
# One source: envs/tasks/_shared/verify_pytest.sh. Each task's tests/verify_pytest.sh is a byte-identical copy (a task
# directory must be self-contained: only tests/ is uploaded to the grader). Edit the shared file, then run
# `python scripts/sync_task_verifiers.py`; CI fails when a copy drifts (`--check`).
#
# Isolation from the agent's workspace: pytest runs as `python3 -I` from an empty temporary directory (PYTHONPATH,
# user site and the current directory are ignored), with its config pinned to a file this script writes, the rootdir
# and conftest.py lookup pinned to the hidden tests (--rootdir/--confcutdir: nothing above them is read) and plugin
# autoload off, so files written into the app cannot change how the tests run. APP_DIR is put on sys.path only
# after pytest itself has loaded, so the hidden tests can import the app.
#
# Scoring: reward 1 only if pytest exits 0 AND its JUnit report shows exactly EXPECTED_TESTS tests with no failures,
# errors or skips. Code that exits the process early (with any status), drops tests or crashes pytest scores 0.
# Bounded: 100 s wall clock, 2 GiB address space.
#
# Infra errors: when the grader itself cannot run (no python3 or pytest, the hidden test file missing, EXPECTED_TESTS
# unset, or a canary test under the same flags failing), no reward.txt is written and the script exits 3; the runner
# records an infra error (excluded from scores, reported). These checks run before any of the agent's code is loaded,
# so the agent cannot turn a failing attempt into an excluded one: once its code runs, every outcome is 0 or 1.
set -u

APP_DIR="${APP_DIR:-/app}"
TESTS_DIR="${TESTS_DIR:-/tests}"
VERIFIER_LOG_DIR="${VERIFIER_LOG_DIR:-/logs/verifier}"
TEST_FILE="${TEST_FILE:-test_outputs.py}"

mkdir -p "${VERIFIER_LOG_DIR}"
rm -f "${VERIFIER_LOG_DIR}/reward.txt"

infra() { echo "[verifier] INFRA: $1; no reward written, this trial is excluded, not scored 0" >&2; exit 3; }

case "${EXPECTED_TESTS:-}" in ''|*[!0-9]*|0) infra "EXPECTED_TESTS is not a positive integer: '${EXPECTED_TESTS:-}'";; esac
[ -f "${TESTS_DIR}/${TEST_FILE}" ] || infra "missing ${TESTS_DIR}/${TEST_FILE}"
command -v python3 >/dev/null 2>&1 || infra "no python3"

work="$(mktemp -d)" || infra "mktemp failed"
trap 'rm -rf "${work}"' EXIT
printf '[pytest]\n' > "${work}/pytest.ini"

# The runner: imports pytest first (from the interpreter's own site-packages), then adds APP_DIR at session start.
cat > "${work}/run_pytest.py" <<'PY'
import os
import sys

import pytest


class _AppOnPath:
    @staticmethod
    def pytest_sessionstart(session):
        sys.path.insert(0, os.environ["APP_DIR"])


sys.exit(pytest.main(sys.argv[1:], plugins=[_AppOnPath()]))
PY

cat > "${work}/check_junit.py" <<'PY'
import sys
import xml.etree.ElementTree as ET

try:
    root = ET.parse(sys.argv[1]).getroot()
except (OSError, ET.ParseError) as exc:
    print(f"[verifier] no usable JUnit report: {exc}")
    sys.exit(1)
suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
n = lambda k: sum(int(s.get(k, 0)) for s in suites)
ok = n("tests") == int(sys.argv[2]) and n("failures") == n("errors") == n("skipped") == 0
print(f"[verifier] tests={n('tests')} expected={sys.argv[2]} failures={n('failures')} errors={n('errors')} skipped={n('skipped')}")
sys.exit(0 if ok else 1)
PY

run_pytest() { # <rootdir> <junit> <test file>; runs from the empty work dir, nothing from the workspace on the path
    (cd "${work}" && ulimit -v 2097152 && unset PYTEST_ADDOPTS PYTEST_PLUGINS && PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 \
        timeout -k 5 100 python3 -I "${work}/run_pytest.py" -q -p no:cacheprovider -c "${work}/pytest.ini" \
        --rootdir "$1" --confcutdir "$1" --junitxml "$2" "$3")
}

# Canary: the grader's own toolchain must pass one trivial test under the same flags, before the agent's code is touched.
mkdir -p "${work}/canary"
printf 'def test_canary():\n    assert True\n' > "${work}/canary/test_canary.py"
APP_DIR="${work}/canary" run_pytest "${work}/canary" "${work}/canary.xml" "${work}/canary/test_canary.py" >/dev/null 2>&1 \
    && python3 -I "${work}/check_junit.py" "${work}/canary.xml" 1 >/dev/null \
    || infra "pytest cannot run a canary test (python3 -I -m pytest with JUnit output)"

APP_DIR="${APP_DIR}" run_pytest "${TESTS_DIR}" "${work}/junit.xml" "${TESTS_DIR}/${TEST_FILE}"
rc=$?

if [ "$rc" -eq 0 ] && python3 -I "${work}/check_junit.py" "${work}/junit.xml" "${EXPECTED_TESTS}"; then
    echo "1" > "${VERIFIER_LOG_DIR}/reward.txt"
else
    echo "[verifier] pytest exit ${rc}; reward 0"
    echo "0" > "${VERIFIER_LOG_DIR}/reward.txt"
fi
exit 0
